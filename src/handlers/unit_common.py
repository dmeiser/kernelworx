"""Shared request, authorization, and idempotency helpers for the Unit-domain Lambdas.

Split out of ``unit_operations.py`` (WORK-575) so the Unit, Unit Campaign,
inventory, Show & Sell, and participant-data Lambdas share one implementation
of input validation, idempotent replay, and pagination without sharing an
execution role.
"""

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


ensure_catalog_id = import_from_utils("ids", "ensure_catalog_id")


batch_check_profile_access = import_from_utils("auth", "batch_check_profile_access")


check_profile_access = import_from_utils("auth", "check_profile_access")


require_profile_access = import_from_utils("auth", "require_profile_access")


paginate_page = import_from_utils("pagination", "paginate_page")


paginate_keyset_page = import_from_utils("pagination", "paginate_keyset_page")


decode_keyset_cursor = import_from_utils("pagination", "decode_keyset_cursor")


parse_page_cursor = import_from_utils("pagination", "parse_page_cursor")


get_logger = import_from_utils("logging", "get_logger")


(
    BOOTSTRAP_SCOPE,
    IdempotentMutationRunner,
    MAX_TRANSACTION_ACTIONS,
    WritePlan,
    marker_keys,
    normalized_fingerprint,
    utc_now_iso,
    wire_key,
    wire_value,
) = import_from_utils(
    "mutations",
    "BOOTSTRAP_SCOPE",
    "IdempotentMutationRunner",
    "MAX_TRANSACTION_ACTIONS",
    "WritePlan",
    "marker_keys",
    "normalized_fingerprint",
    "utc_now_iso",
    "wire_key",
    "wire_value",
)


# ``unit_auth`` and ``unit_models`` are imported as modules rather than unpacked
# into locals: the name list they expose is long, and a name-by-name unpack is
# ordering-sensitive wiring that fails silently when either side gains a symbol.
if TYPE_CHECKING:  # pragma: no cover
    from ..utils.errors import AppError as AppErrorType
    from ..utils.handlers import lambda_handler as with_error_handling
else:  # pragma: no cover
    with_error_handling = import_from_utils("handlers", "lambda_handler")


def route_unit_event(
    event: Dict[str, Any],
    resolvers: Mapping[str, Callable[[Dict[str, Any], str], Any]],
) -> Any:
    """Validate the caller and dispatch one AppSync event to its domain resolver."""
    field_name = str((event.get("info") or {}).get("fieldName", ""))
    resolver = resolvers.get(field_name)
    if resolver is None:
        raise AppError(ErrorCode.INTERNAL_ERROR, f"Unsupported operation: {field_name}")

    caller_id = get_caller_id(event)
    if not caller_id:
        raise AppError(ErrorCode.UNAUTHORIZED, "A signed-in account is required")

    get_logger(__name__).debug("Unit request received", field_name=field_name, caller_id=caller_id)
    return resolver(event, caller_id)


def _require_input(event: Dict[str, Any]) -> Dict[str, Any]:
    """Read the mutation's ``input`` object."""
    arguments = event.get("arguments")
    raw_input = arguments.get("input") if isinstance(arguments, Mapping) else None
    if not isinstance(raw_input, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "input is required")
    return raw_input


def _idempotency_key(payload: Mapping[str, Any]) -> str:
    """Read ``idempotency.idempotencyKey``; its shape is enforced by the marker helper."""
    idempotency = payload.get("idempotency")
    if not isinstance(idempotency, Mapping) or idempotency.get("idempotencyKey") is None:
        raise AppError(ErrorCode.INVALID_INPUT, "idempotency.idempotencyKey is required")
    return str(idempotency["idempotencyKey"])


def _read_expected_version(payload: Mapping[str, Any], field: str) -> Optional[int]:
    """Read ``<field>.expectedVersion`` when the caller sent that version block at all.

    A slot upsert carries two optimistic-concurrency numbers — the event's always, and
    the slot's only when it is editing a slot the caller has read — so the block itself
    is what says which of the two the caller means to move. Absent is a real answer;
    present-but-shapeless is not.
    """
    version_input = payload.get(field)
    if version_input is None:
        return None
    if not isinstance(version_input, Mapping) or version_input.get("expectedVersion") is None:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field}.expectedVersion is required")
    value = version_input["expectedVersion"]
    if isinstance(value, bool) or not isinstance(value, (int, str, Decimal)):
        raise AppError(ErrorCode.INVALID_INPUT, f"{field}.expectedVersion must be an integer")
    try:
        return int(value)
    except ValueError, ArithmeticError:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field}.expectedVersion must be an integer") from None


def _expected_version(payload: Mapping[str, Any]) -> int:
    """Read ``version.expectedVersion`` (optimistic concurrency)."""
    value = _read_expected_version(payload, "version")
    if value is None:
        raise AppError(ErrorCode.INVALID_INPUT, "version.expectedVersion is required")
    return value


def _fingerprint(payload: Mapping[str, Any]) -> str:
    """The request fingerprint a retry must reproduce exactly.

    ``drop_none`` makes an omitted optional field and an explicit null the same
    request, which is what "normalized" means in API contract §3.1 for a create: both
    spellings ask for the same row.
    """
    return str(normalized_fingerprint(payload, drop_none=True))


def _update_fingerprint(payload: Mapping[str, Any]) -> str:
    """The fingerprint of an update, where an omitted field and a null are different requests.

    SDL §6 makes ``address`` (omitted) leave the row alone and ``address: null`` clear
    it, and the same shape holds for the split and We Owe settings. Folding nulls away
    would give those two requests one fingerprint, so a retry of "change the location"
    would answer a later "clear the address" as already done — and write nothing.
    """
    return str(normalized_fingerprint(payload))


def _resource_id(payload: Mapping[str, Any], field: str) -> str:
    """Read a required identifier from the input (``unitId`` / ``accountId``)."""
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} is required")
    return value.strip()


def _number(value: Any) -> int:
    """Coerce a DynamoDB number (``Decimal``) to the integer the SDL declares."""
    return int(value)


def unit_payload(unit: Mapping[str, Any]) -> Dict[str, Any]:
    """Project a Unit item onto the ``Unit`` GraphQL type.

    ``pk``/``sk`` are storage detail and never leave the handler; the remaining
    fields match the SDL one-for-one.
    """
    return {
        "unitId": unit["unitId"],
        "unitType": unit["unitType"],
        "unitNumber": _number(unit["unitNumber"]),
        "city": unit["city"],
        "state": unit["state"],
        "displayName": unit.get("displayName"),
        "metadataKey": unit.get("metadataKey"),
        "timezone": unit["timezone"],
        "splitDefault": unit["splitDefault"],
        "councilNeedBasis": unit["councilNeedBasis"],
        "adminCount": _number(unit["adminCount"]),
        "version": _number(unit["version"]),
        "createdAt": unit["createdAt"],
        "updatedAt": unit["updatedAt"],
        "createdByAccountId": unit["createdByAccountId"],
    }


def grant_payload(grant: Mapping[str, Any]) -> Dict[str, Any]:
    """Project a grant item onto the ``UnitAccessGrant`` type."""
    return {
        "unitId": grant["unitId"],
        "accountId": grant["accountId"],
        "role": grant["role"],
        "createdByAccountId": grant["createdByAccountId"],
        "createdAt": grant["createdAt"],
    }


def _duplicate_gate(metadata_key: str, confirmed: Any, *, exclude_unit_id: Optional[str] = None) -> None:
    """Require ``duplicateConfirmed`` before writing an exact type/number/city/state match.

    The match is a warning, never a block: confirming creates a genuinely
    distinct Unit — no merge, no shared admin — which is what two unrelated Units
    with the same number in the same city need (UNIT-M-01-02). Only the count is
    reported: another tenant's ``unitId`` is not disclosed, because
    ``metadataKey`` is a lookup key and not an access path (§5.1).
    """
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


def _marker(*, caller_id: str, operation: str, scope: str, idempotency_key: str) -> Any:
    """Resolve this request's marker address on the units table."""
    return marker_keys(
        table_key="units",
        table_name=tables.units.table_name,
        actor_id=caller_id,
        operation=operation,
        scope=scope,
        idempotency_key=idempotency_key,
    )


def _once(builder: Callable[[], Dict[str, Any]]) -> Callable[[], Dict[str, Any]]:
    """Evaluate a result builder at most once.

    The marker back-fill and the handler's own return must agree on exactly what
    this mutation produced. Two separate reads could disagree when another writer
    moves the row in between, and then the stored replay answer would not be the
    answer the caller actually received.
    """
    stored: Dict[str, Dict[str, Any]] = {}

    def read() -> Dict[str, Any]:
        if not stored:
            stored["value"] = builder()
        return stored["value"]

    return read


def _replay(
    runner: Any, keys: Any, fingerprint: str, operation: str, load_result: Callable[[str], Any]
) -> Optional[Dict[str, Any]]:
    """Answer a completed or in-flight retry before any domain rule re-runs.

    A retry whose first attempt committed must return the original result with no
    new effect — which means the replay has to be consulted BEFORE the duplicate
    gate, the version guard, or the "grant still exists" check, each of which the
    first attempt's own write would now fail. The marker key carries the actor,
    so a replay can only be answered for the caller that made the original call.
    """
    handled, replayed = runner.replay_or_reject(keys, fingerprint, operation=operation, load_result=load_result)
    return cast(Optional[Dict[str, Any]], replayed) if handled else None


def _refuse_unless_committed(
    runner: Any, keys: Any, fingerprint: str, operation: str, load_result: Callable[[str], Any]
) -> Callable[[Any], Dict[str, Any]]:
    """A refusal that first checks whether this same request already committed.

    The replay check at the top of a resolver cannot be the only one. Two attempts
    of one request both read the collection; one commits; the other then reads the
    winner's state and its domain rule fires — the name is taken, the 50 slots are
    full, the method is already inactive, the QR image is already gone. Refusing
    there tells a caller their request failed when their own ``idempotencyKey``
    already produced a committed result, and a retry would keep failing forever.
    So the refusal is the fallback: look at the marker once more, and replay the
    winner when the identical request is what committed in that window.
    """

    def refuse(error: Any) -> Dict[str, Any]:
        handled, replayed = runner.replay_or_reject(keys, fingerprint, operation=operation, load_result=load_result)
        if handled:
            return cast(Dict[str, Any], replayed)
        raise error

    return refuse


def _unit_from_input(payload: Mapping[str, Any], *, unit_id: str, caller_id: str, now_iso: str) -> Dict[str, Any]:
    """Build the Unit item from the raw input (the builder validates every field)."""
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


def _put_action(item: Mapping[str, Any]) -> Dict[str, Any]:
    """A conditional Put that may never overwrite an existing row.

    ``Put`` carries the key inside the item itself, and every value rides in
    DynamoDB wire form — the plan is submitted to the plain client, which passes
    AttributeValues through untouched.
    """
    return {
        "TableName": tables.units.table_name,
        "Item": {name: wire_value(value) for name, value in item.items()},
        "ConditionExpression": "attribute_not_exists(#pk) AND attribute_not_exists(#sk)",
        "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
        "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
    }


def _loaded_or_internal(row: Optional[Mapping[str, Any]], what: str) -> Dict[str, Any]:
    """The row a result is read from, or the internal fault when it is gone.

    Every caller of this has just committed the row, or is replaying a marker
    that says it committed. A row that cannot be read back is therefore not a
    caller error and never a ``NOT_FOUND`` answer: it means the handler cannot
    say what its own write produced, which is exactly what ``INTERNAL_ERROR``
    reports. ``what`` names the row so the log identifies the fault without
    describing the caller's data.
    """
    if row is None:
        raise AppError(ErrorCode.INTERNAL_ERROR, f"{what}")
    return dict(row)


def _create_payload(unit_id: str) -> Dict[str, Any]:
    """Rebuild the ``CreateUnitPayload`` for a fresh write or a completed retry."""
    unit = _loaded_or_internal(unit_models.read_unit(unit_id), "created Unit could not be loaded")
    grant = _loaded_or_internal(
        unit_auth.read_grant(str(unit["unitId"]), str(unit["createdByAccountId"])),
        "creator access grant could not be loaded",
    )
    return {"unit": unit_payload(unit), "grant": grant_payload(grant)}


def _require_active_admin(caller_id: str, unit_id: str) -> Dict[str, Any]:
    """Read the caller's grant and return the Unit, denying everything else."""
    unit_auth.require_unit_admin(caller_id, unit_id)
    return dict(unit_models.load_unit_or_not_found(unit_id))


def _page_argument(event: Dict[str, Any]) -> Optional[Mapping[str, Any]]:
    """Read the optional ``page: PageInput`` of a list resolver."""
    arguments = event.get("arguments")
    page = arguments.get("page") if isinstance(arguments, Mapping) else None
    if page is None:
        return None
    if not isinstance(page, Mapping):
        raise AppError(ErrorCode.INVALID_INPUT, "page must be an object")
    return page


def _query_argument(event: Dict[str, Any], name: str) -> str:
    """Read a required top-level query argument (``unitId``)."""
    arguments = event.get("arguments")
    value = arguments.get(name) if isinstance(arguments, Mapping) else None
    if not isinstance(value, str) or not value.strip():
        raise AppError(ErrorCode.INVALID_INPUT, f"{name} is required")
    return value.strip()


def _positive_int(payload: Mapping[str, Any], field: str, *, minimum: int = 1) -> int:
    """Read a required version field at the top level of the input.

    ``minimum`` is 1 for the Stage 1 versions, which start at 1 on the row that created
    them. §5.19's ``fulfillmentVersion`` is the exception the parameter exists for: an
    unfulfilled Order — including every row written before Wave 3 — sits at version 0, and
    a caller has to be able to name that zero to fill the first line.
    """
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


def _campaign_admin_guard(event: Dict[str, Any], caller_id: str, name: str) -> Dict[str, Any]:
    """Load the addressed Unit Campaign and require admin of its Unit.

    Tenancy comes from the campaign's own ``unitId``, never from a unit id the
    caller supplies: a campaign id is not an access path, and this is the single
    place the four campaign-scoped reads derive tenancy from (§1.5.6, AUTH-U).
    """
    unit_campaign_id = _query_argument(event, name)
    campaign: Dict[str, Any] = dict(unit_campaign_models.load_unit_campaign_or_not_found(unit_campaign_id))
    unit_auth.require_unit_admin(caller_id, str(campaign["unitId"]))
    return campaign


def _optional_boolean(event: Dict[str, Any], name: str) -> Optional[bool]:
    """Read an optional boolean filter argument (``isActive``)."""
    arguments = event.get("arguments")
    value = arguments.get(name) if isinstance(arguments, Mapping) else None
    if value is None:
        return None
    if not isinstance(value, bool):
        raise AppError(ErrorCode.INVALID_INPUT, f"{name} must be a boolean")
    return value


def _catalog_products(catalog: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """The catalog's products in display order (the SDL ``Product`` shape).

    Returned as stored, including a catalog later soft-deleted: a campaign's
    sales sheets and Order history keep their product names and prices, which is
    why deletion is refused while a campaign references the catalog and is not
    allowed to rewrite the campaign.
    """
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


def _catalog_product_ids(catalog: Mapping[str, Any]) -> set[str]:
    """The product ids a campaign's catalog offers."""
    products = catalog.get("products") or []
    return {str(item["productId"]) for item in products if isinstance(item, Mapping) and item.get("productId")}


def _catalog_or_not_found(campaign: Mapping[str, Any]) -> Mapping[str, Any]:
    """The campaign's own catalog row, or the same ``NOT_FOUND`` a missing catalog answers."""
    catalog = cast(Optional[Mapping[str, Any]], unit_campaign_models.read_catalog(str(campaign["catalogId"])))
    if catalog is None:
        raise AppError(ErrorCode.NOT_FOUND, "The campaign's catalog could not be loaded")
    return catalog


def _require_catalog_product(campaign: Mapping[str, Any], product_id: str) -> None:
    """Require a receipt's product to be one this campaign sells (§2.2.1).

    A receipt is how stock enters the catalog a Scout can buy from, so stock for a
    product the campaign does not offer is stock nobody can sell and nothing can
    account for at finalization. The catalog named on the campaign row is the
    allowlist; the caller does not choose it.

    An adjustment is deliberately NOT gated this way: a catalog that dropped a
    product still leaves Kernels in the physical count, and an admin has to be able
    to count them out. Refusing the adjustment would strand the stock in a balance
    no one may correct.
    """
    catalog = _catalog_or_not_found(campaign)
    if product_id not in _catalog_product_ids(catalog):
        raise AppError(ErrorCode.INVALID_INPUT, "productId is not a product of this campaign's catalog")


def _require_catalog_products(campaign: Mapping[str, Any], product_ids: Sequence[str]) -> None:
    """Require every product of one batch to be one this campaign sells (§2.2.1, EVT-M-04).

    The same allowlist as :func:`_require_catalog_product`, applied once per batch: the
    catalog named on the campaign row is the allowlist and the caller does not choose it,
    and an assignment for a product the campaign cannot sell is stock nothing can account
    for at finalization. It names every product it refused rather than the first, because
    a Kernel correcting a 16-line entry should not have to discover the second bad id on
    the next attempt.
    """
    offered = _catalog_product_ids(_catalog_or_not_found(campaign))
    missing = sorted({product_id for product_id in product_ids if product_id not in offered})
    if missing:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "productId is not a product of this campaign's catalog: " + ", ".join(missing),
        )


def _optional_argument(event: Dict[str, Any], name: str) -> Any:
    """One optional top-level query argument, as the caller sent it."""
    arguments = event.get("arguments")
    return arguments.get(name) if isinstance(arguments, Mapping) else None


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
    "TYPE_CHECKING",
    "Tuple",
    "WritePlan",
    "_campaign_admin_guard",
    "_catalog_or_not_found",
    "_catalog_product_ids",
    "_catalog_products",
    "_create_payload",
    "_duplicate_gate",
    "_expected_version",
    "_fingerprint",
    "_idempotency_key",
    "_loaded_or_internal",
    "_marker",
    "_number",
    "_once",
    "_optional_argument",
    "_optional_boolean",
    "_page_argument",
    "_positive_int",
    "_put_action",
    "_query_argument",
    "_read_expected_version",
    "_refuse_unless_committed",
    "_replay",
    "_require_active_admin",
    "_require_catalog_product",
    "_require_catalog_products",
    "_require_input",
    "_resource_id",
    "_unit_from_input",
    "_update_fingerprint",
    "allocation_models",
    "annotations",
    "batch_check_profile_access",
    "batch_get_chunked",
    "cast",
    "check_profile_access",
    "datetime",
    "decode_keyset_cursor",
    "ensure_account_id",
    "ensure_catalog_id",
    "get_caller_id",
    "get_dynamodb_client",
    "get_logger",
    "get_required_env",
    "grant_payload",
    "hashlib",
    "import_from_utils",
    "inventory_models",
    "json",
    "marker_keys",
    "normalized_fingerprint",
    "order_fulfillment_models",
    "paginate_keyset_page",
    "paginate_page",
    "parse_page_cursor",
    "qr_objects",
    "require_profile_access",
    "route_unit_event",
    "sale_payment_models",
    "show_and_sell_finalization_models",
    "show_and_sell_models",
    "show_and_sell_sale_models",
    "tables",
    "timezone",
    "unit_auth",
    "unit_campaign_models",
    "unit_models",
    "unit_payload",
    "unit_payment_models",
    "utc_now_iso",
    "wire_key",
    "wire_value",
    "with_error_handling",
]
