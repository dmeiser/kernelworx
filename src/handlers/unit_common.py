from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, AbstractSet, Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, cast

from botocore.exceptions import BotoCoreError, ClientError

try:  # pragma: no cover
    from utils import (  # noqa: F401
        allocation_models,
        inventory_models,
        order_fulfillment_models,
        qr_objects,
        sale_payment_models,
        show_and_sell_finalization_models,
        show_and_sell_models,
        show_and_sell_sale_models,
        unit_auth,
        unit_campaign_models,
        unit_models,
        unit_payment_models,
    )
    from utils.import_fallback import import_from_utils
except ModuleNotFoundError:  # pragma: no cover
    from ..utils import (  # noqa: F401
        allocation_models,
        inventory_models,
        order_fulfillment_models,
        qr_objects,
        sale_payment_models,
        show_and_sell_finalization_models,
        show_and_sell_models,
        show_and_sell_sale_models,
        unit_auth,
        unit_campaign_models,
        unit_models,
        unit_payment_models,
    )
    from ..utils.import_fallback import import_from_utils


AppError, ErrorCode = import_from_utils("errors", "AppError", "ErrorCode")


get_caller_id = import_from_utils("appsync_types", "get_caller_id")


tables = import_from_utils("dynamodb", "tables")


batch_get_chunked = import_from_utils("dynamodb", "batch_get_chunked")


get_dynamodb_client = import_from_utils("dynamodb", "get_dynamodb_client")


get_required_env = import_from_utils("dynamodb", "get_required_env")


ensure_account_id = import_from_utils("ids", "ensure_account_id")


ensure_campaign_id = import_from_utils("ids", "ensure_campaign_id")


ensure_catalog_id = import_from_utils("ids", "ensure_catalog_id")


ensure_profile_id = import_from_utils("ids", "ensure_profile_id")


batch_check_profile_access = import_from_utils("auth", "batch_check_profile_access")


check_profile_access = import_from_utils("auth", "check_profile_access")


require_profile_access = import_from_utils("auth", "require_profile_access")


cursor_scope = import_from_utils("pagination", "cursor_scope")


decode_string_cursor = import_from_utils("pagination", "decode_string_cursor")


keyset_page_response = import_from_utils("pagination", "keyset_page_response")


paginate_page = import_from_utils("pagination", "paginate_page")


paginate_keyset_page = import_from_utils("pagination", "paginate_keyset_page")


decode_keyset_cursor = import_from_utils("pagination", "decode_keyset_cursor")


encode_keyset_cursor = import_from_utils("pagination", "encode_keyset_cursor")


parse_page_cursor = import_from_utils("pagination", "parse_page_cursor")


parse_page_limit = import_from_utils("pagination", "parse_page_limit")


get_logger = import_from_utils("logging", "get_logger")


(
    BOOTSTRAP_SCOPE,
    IdempotentMutationRunner,
    MAX_TRANSACTION_ACTIONS,
    WritePlan,
    classify_transaction_error,
    marker_keys,
    normalized_fingerprint,
    put_new_item_action,
    utc_now_iso,
    versioned_update_action,
    wire_item,
    wire_key,
    wire_value,
) = import_from_utils(
    "mutations",
    "BOOTSTRAP_SCOPE",
    "IdempotentMutationRunner",
    "MAX_TRANSACTION_ACTIONS",
    "WritePlan",
    "classify_transaction_error",
    "marker_keys",
    "normalized_fingerprint",
    "put_new_item_action",
    "utc_now_iso",
    "versioned_update_action",
    "wire_item",
    "wire_key",
    "wire_value",
)


if TYPE_CHECKING:  # pragma: no cover
    from ..utils.errors import AppError as AppErrorType
    from ..utils.handlers import lambda_handler as with_error_handling
else:  # pragma: no cover
    with_error_handling = import_from_utils("handlers", "lambda_handler")


def route_unit_event(
    event: Dict[str, Any],
    resolvers: Mapping[str, Callable[[Dict[str, Any], str], Any]],
) -> Any:
    field_name = str((event.get("info") or {}).get("fieldName", ""))
    resolver = resolvers.get(field_name)
    if resolver is None:
        raise AppError(ErrorCode.INTERNAL_ERROR, f"Unsupported operation: {field_name}")

    caller_id = get_caller_id(event)
    if not caller_id:
        raise AppError(ErrorCode.UNAUTHORIZED, "A signed-in account is required")

    get_logger(__name__).debug("Unit request received", field_name=field_name, caller_id=caller_id)
    return resolver(event, caller_id)


def require_input(event: Dict[str, Any]) -> Dict[str, Any]:
    arguments = event.get("arguments")
    raw_input = arguments.get("input") if isinstance(arguments, Mapping) else None
    if not isinstance(raw_input, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "input is required")
    return raw_input


def idempotency_key(payload: Mapping[str, Any]) -> str:
    idempotency = payload.get("idempotency")
    if not isinstance(idempotency, Mapping) or idempotency.get("idempotencyKey") is None:
        raise AppError(ErrorCode.INVALID_INPUT, "idempotency.idempotencyKey is required")
    return str(idempotency["idempotencyKey"])


def read_expected_version(payload: Mapping[str, Any], field: str) -> Optional[int]:
    version_input = payload.get(field)
    if version_input is None:
        return None
    if not isinstance(version_input, Mapping) or version_input.get("expectedVersion") is None:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field}.expectedVersion is required")
    value = version_input["expectedVersion"]
    if isinstance(value, bool) or not isinstance(value, (int, str, Decimal)):
        raise AppError(ErrorCode.INVALID_INPUT, f"{field}.expectedVersion must be an integer")
    if isinstance(value, Decimal):
        if not value.is_finite() or value != value.to_integral_value():
            raise AppError(ErrorCode.INVALID_INPUT, f"{field}.expectedVersion must be an integer")
        return int(value)
    try:
        return int(value)
    except ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field}.expectedVersion must be an integer") from None


def expected_version(payload: Mapping[str, Any]) -> int:
    value = read_expected_version(payload, "version")
    if value is None:
        raise AppError(ErrorCode.INVALID_INPUT, "version.expectedVersion is required")
    return value


def require_expected_version(payload: Mapping[str, Any], field: str, *, minimum: int = 1) -> int:
    value = read_expected_version(payload, field)
    if value is None:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field}.expectedVersion is required")
    if value < minimum:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field}.expectedVersion must not be below {minimum}")
    return value


def fingerprint(payload: Mapping[str, Any]) -> str:
    return str(normalized_fingerprint(payload, drop_none=True))


def update_fingerprint(payload: Mapping[str, Any]) -> str:
    return str(normalized_fingerprint(payload))


def resource_id(payload: Mapping[str, Any], field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} is required")
    return value.strip()


def number(value: Any) -> int:
    return int(value)


def unit_payload(unit: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "unitId": unit["unitId"],
        "unitType": unit["unitType"],
        "unitNumber": number(unit["unitNumber"]),
        "city": unit["city"],
        "state": unit["state"],
        "displayName": unit.get("displayName"),
        "metadataKey": unit.get("metadataKey"),
        "timezone": unit["timezone"],
        "splitDefault": unit["splitDefault"],
        "councilNeedBasis": unit["councilNeedBasis"],
        "adminCount": number(unit["adminCount"]),
        "version": number(unit["version"]),
        "createdAt": unit["createdAt"],
        "updatedAt": unit["updatedAt"],
        "createdByAccountId": unit["createdByAccountId"],
    }


def grant_payload(grant: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "unitId": grant["unitId"],
        "accountId": grant["accountId"],
        "role": grant["role"],
        "createdByAccountId": grant["createdByAccountId"],
        "createdAt": grant["createdAt"],
    }


def duplicate_gate(metadata_key: str, confirmed: Any, *, exclude_unit_id: Optional[str] = None) -> None:
    if confirmed is True:
        return
    matches = [
        match for match in unit_models.find_units_with_metadata(metadata_key) if match.get("unitId") != exclude_unit_id
    ]
    if not matches:
        return
    raise AppError(
        ErrorCode.INVALID_INPUT,
        "A Unit with exactly this type, number, city, and state already exists. "
        "Resend with duplicateConfirmed set to true to create a separate Unit.",
        details={"subcode": "DUPLICATE_UNIT_METADATA", "existingUnitCount": len(matches)},
    )


def table_marker(table_key: str, *, caller_id: str, operation: str, scope: str, idempotency_key: str) -> Any:
    return marker_keys(
        table_key=table_key,
        table_name=getattr(tables, table_key).table_name,
        actor_id=caller_id,
        operation=operation,
        scope=scope,
        idempotency_key=idempotency_key,
    )


def marker(*, caller_id: str, operation: str, scope: str, idempotency_key: str) -> Any:
    return table_marker("units", caller_id=caller_id, operation=operation, scope=scope, idempotency_key=idempotency_key)


def once(builder: Callable[[], Dict[str, Any]]) -> Callable[[], Dict[str, Any]]:
    stored: Dict[str, Dict[str, Any]] = {}

    def read() -> Dict[str, Any]:
        if not stored:
            stored["value"] = builder()
        return stored["value"]

    return read


def replay(
    runner: Any, keys: Any, fingerprint: str, operation: str, load_result: Callable[[str], Any]
) -> Optional[Dict[str, Any]]:
    handled, replayed = runner.replay_or_reject(keys, fingerprint, operation=operation, load_result=load_result)
    return cast(Optional[Dict[str, Any]], replayed) if handled else None


def refuse_unless_committed(
    runner: Any, keys: Any, fingerprint: str, operation: str, load_result: Callable[[str], Any]
) -> Callable[[Any], Dict[str, Any]]:

    def refuse(error: Any) -> Dict[str, Any]:
        handled, replayed = runner.replay_or_reject(keys, fingerprint, operation=operation, load_result=load_result)
        if handled:
            return cast(Dict[str, Any], replayed)
        raise error

    return refuse


def unit_from_input(payload: Mapping[str, Any], *, unit_id: str, caller_id: str, now_iso: str) -> Dict[str, Any]:
    return dict(
        unit_models.build_unit_item(
            unit_id=unit_id,
            unit_type=payload.get("unitType"),
            unit_number=payload.get("unitNumber"),
            city=payload.get("city"),
            state=payload.get("state"),
            timezone_name=payload.get("timezone"),
            created_by_account_id=caller_id,
            now_iso=now_iso,
            split_default=payload.get("splitDefault"),
            council_need_basis=payload.get("councilNeedBasis"),
            display_name=payload.get("displayName"),
        )
    )


def put_action(item: Mapping[str, Any]) -> Dict[str, Any]:
    _, action = put_new_item_action(tables.units.table_name, item)
    return cast(Dict[str, Any], action)


def loaded_or_internal(row: Optional[Mapping[str, Any]], what: str) -> Dict[str, Any]:
    if row is None:
        raise AppError(ErrorCode.INTERNAL_ERROR, f"{what}")
    return dict(row)


def create_payload(unit_id: str) -> Dict[str, Any]:
    unit = loaded_or_internal(unit_models.read_unit(unit_id), "created Unit could not be loaded")
    grant = loaded_or_internal(
        unit_auth.read_grant(str(unit["unitId"]), str(unit["createdByAccountId"])),
        "creator access grant could not be loaded",
    )
    return {"unit": unit_payload(unit), "grant": grant_payload(grant)}


def require_active_admin(caller_id: str, unit_id: str) -> Dict[str, Any]:
    unit_auth.require_unit_admin(caller_id, unit_id)
    return dict(unit_models.load_unit_or_not_found(unit_id))


def page_argument(event: Dict[str, Any]) -> Optional[Mapping[str, Any]]:
    arguments = event.get("arguments")
    page = arguments.get("page") if isinstance(arguments, Mapping) else None
    if page is None:
        return None
    if not isinstance(page, Mapping):
        raise AppError(ErrorCode.INVALID_INPUT, "page must be an object")
    return page


def query_argument(event: Dict[str, Any], name: str) -> str:
    arguments = event.get("arguments")
    value = arguments.get(name) if isinstance(arguments, Mapping) else None
    if not isinstance(value, str) or not value.strip():
        raise AppError(ErrorCode.INVALID_INPUT, f"{name} is required")
    return value.strip()


def positive_int(payload: Mapping[str, Any], field: str, *, minimum: int = 1) -> int:
    value = payload.get(field)
    if value is None:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} is required")
    if isinstance(value, bool) or not isinstance(value, (int, str, Decimal)):
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be an integer")
    try:
        number = int(value)
    except ValueError, ArithmeticError:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be an integer") from None
    if number < minimum:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must not be below {minimum}")
    return number


def require_unit_admin_or_not_found(caller_id: str, unit_id: str, message: str) -> Dict[str, Any]:
    try:
        return cast(Dict[str, Any], unit_auth.require_unit_admin(caller_id, unit_id))
    except AppError as refused:
        if refused.error_code == ErrorCode.NOT_FOUND:
            raise AppError(ErrorCode.NOT_FOUND, message) from None
        raise


def campaign_admin_guard(event: Dict[str, Any], caller_id: str, name: str) -> Dict[str, Any]:
    unit_campaign_id = query_argument(event, name)
    campaign: Dict[str, Any] = dict(unit_campaign_models.load_unit_campaign_or_not_found(unit_campaign_id))
    require_unit_admin_or_not_found(caller_id, str(campaign["unitId"]), "Unit Campaign not found")
    return campaign


def optional_boolean(event: Dict[str, Any], name: str) -> Optional[bool]:
    arguments = event.get("arguments")
    value = arguments.get(name) if isinstance(arguments, Mapping) else None
    if value is None:
        return None
    if not isinstance(value, bool):
        raise AppError(ErrorCode.INVALID_INPUT, f"{name} must be a boolean")
    return value


def catalog_products(catalog: Mapping[str, Any]) -> List[Dict[str, Any]]:
    products = [item for item in (catalog.get("products") or []) if isinstance(item, Mapping)]
    return [
        {
            "productId": str(item["productId"]),
            "productName": str(item["productName"]),
            "description": item.get("description"),
            "price": float(item["price"]),
            "sortOrder": int(item["sortOrder"]),
        }
        for item in sorted(products, key=lambda product: int(product["sortOrder"]))
    ]


def catalog_product_ids(catalog: Mapping[str, Any]) -> set[str]:
    products = catalog.get("products") or []
    return {str(item["productId"]) for item in products if isinstance(item, Mapping) and item.get("productId")}


def catalog_or_not_found(campaign: Mapping[str, Any]) -> Mapping[str, Any]:
    catalog = cast(Optional[Mapping[str, Any]], unit_campaign_models.read_catalog(str(campaign["catalogId"])))
    if catalog is None:
        raise AppError(ErrorCode.NOT_FOUND, "The campaign's catalog could not be loaded")
    return catalog


def require_catalog_product(campaign: Mapping[str, Any], product_id: str) -> None:
    catalog = catalog_or_not_found(campaign)
    if product_id not in catalog_product_ids(catalog):
        raise AppError(ErrorCode.INVALID_INPUT, "productId is not a product of this campaign's catalog")


def require_catalog_products(campaign: Mapping[str, Any], product_ids: Sequence[str]) -> None:
    offered = catalog_product_ids(catalog_or_not_found(campaign))
    missing = sorted({product_id for product_id in product_ids if product_id not in offered})
    if missing:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "productId is not a product of this campaign's catalog: " + ", ".join(missing),
        )


def optional_argument(event: Dict[str, Any], name: str) -> Any:
    arguments = event.get("arguments")
    return arguments.get(name) if isinstance(arguments, Mapping) else None


SHOW_AND_SELL_ID_ARGUMENT = "showAndSellId"


def inventory_marker(*, caller_id: str, operation: str, scope: str, idempotency_key: str) -> Any:
    return table_marker(
        "inventory", caller_id=caller_id, operation=operation, scope=scope, idempotency_key=idempotency_key
    )


def show_and_sell_marker(*, caller_id: str, operation: str, scope: str, idempotency_key: str) -> Any:
    return table_marker(
        "show_and_sells", caller_id=caller_id, operation=operation, scope=scope, idempotency_key=idempotency_key
    )


def position_sections(unit_campaign_id: str, product_id: str) -> Dict[str, List[Dict[str, Any]]]:
    return dict(inventory_models.inventory_position_rows(unit_campaign_id, product_id))


def _balance_payload(balance: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "unitCampaignId": str(balance["unitCampaignId"]),
        "productId": str(balance["productId"]),
        "kernelPhysicalQty": number(balance[inventory_models.KERNEL_PHYSICAL_QTY]),
        "soldInPossessionQty": number(balance[inventory_models.SOLD_IN_POSSESSION_QTY]),
        "councilOnOrderQty": number(balance[inventory_models.COUNCIL_ON_ORDER_QTY]),
        "version": number(balance[inventory_models.VERSION_ATTRIBUTE]),
        "createdAt": str(balance["createdAt"]),
        "updatedAt": str(balance["updatedAt"]),
    }


def _zero_position(unit_campaign_id: str, product_id: str) -> Dict[str, Any]:
    return {
        "unitCampaignId": unit_campaign_id,
        "productId": product_id,
        "kernelPhysicalQty": 0,
        "soldInPossessionQty": 0,
        "councilOnOrderQty": 0,
        "version": 0,
        "createdAt": None,
        "updatedAt": None,
    }


def position_payload(
    unit_campaign_id: str,
    product_id: str,
    sections: Optional[Mapping[str, List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    buckets = sections if sections is not None else position_sections(unit_campaign_id, product_id)
    balance = buckets["balance"][0] if buckets["balance"] else None
    derived = inventory_models.derived_inventory_quantities(balance, buckets["allocations"], buckets["custody"])
    stored = _balance_payload(balance) if balance is not None else _zero_position(unit_campaign_id, product_id)
    return {**stored, **derived}


def custody_payload(custody: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "unitCampaignId": str(custody[inventory_models.UNIT_CAMPAIGN_ID_ATTRIBUTE]),
        "productId": str(custody[inventory_models.PRODUCT_ID_ATTRIBUTE]),
        "profileId": str(custody[inventory_models.PROFILE_ID_ATTRIBUTE]),
        "campaignId": str(custody[inventory_models.CAMPAIGN_ID_ATTRIBUTE]),
        "withScoutQty": number(custody.get(inventory_models.WITH_SCOUT_QTY, 0)),
        "version": number(custody[inventory_models.VERSION_ATTRIBUTE]),
        "createdAt": str(custody[inventory_models.CREATED_AT_ATTRIBUTE]),
        "updatedAt": str(custody[inventory_models.UPDATED_AT_ATTRIBUTE]),
    }


def scout_campaign_read_scope(
    event: Dict[str, Any],
    caller_id: str,
    *,
    subject: str = "credit",
    allow_campaign_owner: bool = False,
) -> Tuple[str, Optional[str], Optional[set[str]]]:
    campaign_id = inventory_models.normalize_inventory_id(
        ensure_campaign_id(
            inventory_models.normalize_inventory_id(
                query_argument(event, "campaignId"), "campaignId", unit_models.MAX_CAMPAIGN_ID_LENGTH
            )
        ),
        "campaignId",
        unit_models.MAX_CAMPAIGN_ID_LENGTH,
    )
    raw_unit_campaign = optional_argument(event, "unitCampaignId")
    unit_campaign_id = (
        None
        if raw_unit_campaign is None
        else inventory_models.normalize_inventory_id(raw_unit_campaign, "unitCampaignId")
    )
    if unit_campaign_id is None:
        accessible = _campaign_roster_access(campaign_id, caller_id, allow_campaign_owner=allow_campaign_owner)
        if not accessible:
            raise AppError(
                ErrorCode.FORBIDDEN,
                f"Unit Admins must specify a unitCampaignId when reading {subject}.",
                details={"subcode": "SCOPE_REQUIRED", "campaignId": campaign_id},
            )
        return campaign_id, None, accessible
    campaign = dict(unit_campaign_models.load_unit_campaign_or_not_found(unit_campaign_id))
    if unit_auth.is_unit_admin(caller_id, str(campaign["unitId"])):
        return campaign_id, unit_campaign_id, None
    accessible = _campaign_roster_access(campaign_id, caller_id, within_unit_campaign=unit_campaign_id)
    if not accessible:
        raise AppError(
            ErrorCode.NOT_FOUND,
            "Unit Campaign not found",
            details={"subcode": "SCOPE_NOT_AUTHORIZED", "unitCampaignId": unit_campaign_id},
        )
    return campaign_id, unit_campaign_id, accessible


def _campaign_roster_access(
    campaign_id: str,
    caller_id: str,
    *,
    within_unit_campaign: Optional[str] = None,
    allow_campaign_owner: bool = False,
) -> set[str]:
    roster = unit_campaign_models.list_memberships_for_campaign(campaign_id)
    profile_ids = sorted(
        {
            str(row["profileId"])
            for row in roster
            if within_unit_campaign is None or str(row.get("unitCampaignId") or "") == within_unit_campaign
        }
    )
    if not profile_ids and within_unit_campaign is None and allow_campaign_owner:
        profile_ids = _scout_campaign_owner_profile_ids(campaign_id)
    return cast(set[str], batch_check_profile_access(caller_id, profile_ids, "READ")) if profile_ids else set()


def _scout_campaign_owner_profile_ids(campaign_id: str) -> List[str]:
    canonical_campaign_id = str(ensure_campaign_id(campaign_id))
    response = tables.campaigns.query(
        IndexName="campaignId-index",
        KeyConditionExpression="campaignId = :campaignId",
        ExpressionAttributeValues={":campaignId": canonical_campaign_id},
        Limit=1,
    )
    items = response.get("Items", [])
    owner = items[0].get("profileId") if items else None
    return [str(owner)] if owner else []


__all__ = [
    "AbstractSet",
    "Any",
    "AppError",
    "AppErrorType",
    "BOOTSTRAP_SCOPE",
    "BotoCoreError",
    "Callable",
    "ClientError",
    "Decimal",
    "Dict",
    "ErrorCode",
    "IdempotentMutationRunner",
    "List",
    "MAX_TRANSACTION_ACTIONS",
    "Mapping",
    "Optional",
    "ROUND_HALF_UP",
    "Sequence",
    "SHOW_AND_SELL_ID_ARGUMENT",
    "TYPE_CHECKING",
    "Tuple",
    "WritePlan",
    "campaign_admin_guard",
    "catalog_or_not_found",
    "catalog_product_ids",
    "catalog_products",
    "create_payload",
    "duplicate_gate",
    "expected_version",
    "fingerprint",
    "idempotency_key",
    "loaded_or_internal",
    "marker",
    "number",
    "once",
    "optional_argument",
    "optional_boolean",
    "page_argument",
    "positive_int",
    "put_action",
    "query_argument",
    "read_expected_version",
    "refuse_unless_committed",
    "replay",
    "require_active_admin",
    "require_catalog_product",
    "require_catalog_products",
    "require_input",
    "require_unit_admin_or_not_found",
    "resource_id",
    "unit_from_input",
    "update_fingerprint",
    "allocation_models",
    "annotations",
    "batch_check_profile_access",
    "batch_get_chunked",
    "cast",
    "check_profile_access",
    "classify_transaction_error",
    "cursor_scope",
    "custody_payload",
    "datetime",
    "decode_keyset_cursor",
    "decode_string_cursor",
    "encode_keyset_cursor",
    "ensure_account_id",
    "ensure_campaign_id",
    "ensure_catalog_id",
    "ensure_profile_id",
    "get_caller_id",
    "get_dynamodb_client",
    "get_logger",
    "get_required_env",
    "grant_payload",
    "hashlib",
    "import_from_utils",
    "inventory_marker",
    "inventory_models",
    "json",
    "keyset_page_response",
    "marker_keys",
    "normalized_fingerprint",
    "order_fulfillment_models",
    "paginate_keyset_page",
    "paginate_page",
    "parse_page_cursor",
    "parse_page_limit",
    "position_payload",
    "position_sections",
    "put_new_item_action",
    "qr_objects",
    "require_profile_access",
    "route_unit_event",
    "sale_payment_models",
    "scout_campaign_read_scope",
    "show_and_sell_finalization_models",
    "show_and_sell_marker",
    "show_and_sell_models",
    "show_and_sell_sale_models",
    "table_marker",
    "tables",
    "timezone",
    "unit_auth",
    "unit_campaign_models",
    "unit_models",
    "unit_payload",
    "unit_payment_models",
    "utc_now_iso",
    "versioned_update_action",
    "wire_item",
    "wire_key",
    "wire_value",
    "with_error_handling",
]
