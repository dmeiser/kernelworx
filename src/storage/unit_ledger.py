from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from boto3.dynamodb.conditions import Key

if TYPE_CHECKING:  # pragma: no cover
    from src.domain import inventory as inv_d
    from src.storage.uow import IdempotencyGuard, TransactUnitOfWork, expected_version_condition
    from src.utils import ids
    from src.utils.dynamodb import batch_get_chunked, tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.pagination import query_all_items
else:  # pragma: no cover
    try:
        from domain import inventory as inv_d
        from storage.uow import IdempotencyGuard, TransactUnitOfWork, expected_version_condition
        from utils import ids
        from utils.dynamodb import batch_get_chunked, tables
        from utils.errors import AppError, ErrorCode
        from utils.pagination import query_all_items
    except ModuleNotFoundError:
        from ..domain import inventory as inv_d
        from ..utils import ids
        from ..utils.dynamodb import batch_get_chunked, tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.pagination import query_all_items
        from .uow import IdempotencyGuard, TransactUnitOfWork, expected_version_condition

VERSION_MISMATCH_MSG = "Inventory was modified concurrently — please refresh and try again"
_MOVEMENT_OPTIONAL_STRING_FIELDS: tuple[str, ...] = (
    "orderId",
    "lineItemId",
    "fulfillmentId",
    "source",
    "showAndSellId",
    "saleId",
    "weOweId",
)


def _is_integral_decimal(value: Any) -> bool:
    return isinstance(value, Decimal) and value.is_finite() and value == value.to_integral_value()


def as_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if _is_integral_decimal(value):
        return int(value)
    return default


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _require_prefixed_id(normalizer: Callable[[str | None], str | None], raw: str, label: str) -> str:
    if not isinstance(raw, str):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} is invalid")
    normalized = normalizer(raw.strip())
    if not normalized or not ids.is_safe_id_part(ids.strip_prefix(normalized)):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} is invalid")
    return normalized


def _is_valid_product_id_value(value: str) -> bool:
    if "#" not in value:
        return ids.is_safe_id_part(value)
    prefix, _, suffix = value.partition("#")
    return len(value) <= ids.MAX_SAFE_ID_LENGTH and ids.is_safe_id_part(prefix) and ids.is_safe_id_part(suffix)


def require_product_id(raw: Any) -> str:
    if not isinstance(raw, str) or not _is_valid_product_id_value(raw):
        raise AppError(ErrorCode.INVALID_INPUT, "productId is invalid")
    return raw


def balance_sk(product_id: str) -> str:
    return f"BAL#{require_product_id(product_id)}"


def custody_sk(profile_id: str, product_id: str) -> str:
    norm_profile = _require_prefixed_id(ids.ensure_profile_id, profile_id, "profileId")
    return f"CUSTODY#{norm_profile}#{require_product_id(product_id)}"


def movement_sk(occurred_at: str, movement_id: str) -> str:
    return f"MOV#{occurred_at}#{movement_id}"


def alloc_sk(product_id: str, show_and_sell_id: str) -> str:
    norm_product = _require_prefixed_id(ids.ensure_product_id, product_id, "productId")
    norm_event = _require_prefixed_id(ids.ensure_show_and_sell_id, show_and_sell_id, "showAndSellId")
    return f"ALLOC#{norm_product}#{norm_event}"


def event_sk(show_and_sell_id: str) -> str:
    return _require_prefixed_id(ids.ensure_show_and_sell_id, show_and_sell_id, "showAndSellId")


def event_lookup_pk(show_and_sell_id: str) -> str:
    return f"EVENT_LOOKUP#{event_sk(show_and_sell_id)}"


def signup_sk(show_and_sell_id: str, slot_id: str, profile_id: str) -> str:
    norm_event = _require_prefixed_id(ids.ensure_show_and_sell_id, show_and_sell_id, "showAndSellId")
    norm_slot = _require_prefixed_id(ids.ensure_slot_id, slot_id, "slotId")
    norm_profile = _require_prefixed_id(ids.ensure_profile_id, profile_id, "profileId")
    return f"SIGNUP#{norm_event}#{norm_slot}#{norm_profile}"


def scout_commit_pk(profile_id: str) -> str:
    norm_profile = _require_prefixed_id(ids.ensure_profile_id, profile_id, "profileId")
    return f"SCOUT_COMMIT#{norm_profile}"


def scout_commit_sk(start_at: str, show_and_sell_id: str, slot_id: str) -> str:
    if not isinstance(start_at, str) or not ids.is_safe_id_part(start_at.strip()):
        raise AppError(ErrorCode.INVALID_INPUT, "startAt is invalid")
    norm_event = _require_prefixed_id(ids.ensure_show_and_sell_id, show_and_sell_id, "showAndSellId")
    norm_slot = _require_prefixed_id(ids.ensure_slot_id, slot_id, "slotId")
    return f"COMMIT#{start_at.strip()}#{norm_event}#{norm_slot}"


def sale_sk(show_and_sell_id: str, sale_id: str) -> str:
    norm_event = _require_prefixed_id(ids.ensure_show_and_sell_id, show_and_sell_id, "showAndSellId")
    norm_sale = _require_prefixed_id(ids.ensure_sale_id, sale_id, "saleId")
    return f"SALE#{norm_event}#{norm_sale}"


def we_owe_sk(we_owe_id: str) -> str:
    return _require_prefixed_id(ids.ensure_we_owe_id, we_owe_id, "weOweId")


def we_owe_lookup_pk(we_owe_id: str) -> str:
    return f"WE_OWE_LOOKUP#{we_owe_sk(we_owe_id)}"


def finalization_sk(show_and_sell_id: str, version_number: int) -> str:
    norm_event = _require_prefixed_id(ids.ensure_show_and_sell_id, show_and_sell_id, "showAndSellId")
    if isinstance(version_number, bool) or not isinstance(version_number, int) or version_number < 1:
        raise AppError(ErrorCode.INVALID_INPUT, "versionNumber must be a positive integer")
    return f"FINAL#{norm_event}#{version_number:06d}"


def credit_summary_sk(campaign_id: str) -> str:
    norm_campaign = _require_prefixed_id(ids.ensure_campaign_id, campaign_id, "campaignId")
    return f"CREDIT_SUMMARY#{norm_campaign}"


def get_ledger_item(unit_campaign_pk: str, sk: str) -> dict[str, Any] | None:
    item = tables.unit_campaign_ledger.get_item(
        Key={"pk": unit_campaign_pk, "sk": sk},
        ConsistentRead=True,
    ).get("Item")
    return dict(item) if isinstance(item, Mapping) else None


def balance_from_item(product_id: str, item: Mapping[str, Any] | None) -> inv_d.ProductBalance:
    if item is None:
        return inv_d.ProductBalance(product_id=product_id)
    return inv_d.ProductBalance(
        product_id=product_id,
        kernel_physical_qty=as_int(item.get("kernelPhysicalQty")),
        sold_in_possession_qty=as_int(item.get("soldInPossessionQty")),
        council_on_order_qty=as_int(item.get("councilOnOrderQty")),
        version=as_int(item.get("version")),
    )


def custody_item_version(custody: Mapping[str, Any] | None) -> int:
    return as_int(custody.get("version")) if custody is not None else 0


def query_ledger_prefix(unit_campaign_pk: str, prefix: str) -> list[dict[str, Any]]:
    return query_all_items(
        tables.unit_campaign_ledger,
        {
            "KeyConditionExpression": Key("pk").eq(unit_campaign_pk) & Key("sk").begins_with(prefix),
            "ConsistentRead": True,
        },
    )


def batch_get_ledger_items(unit_campaign_pk: str, sks: Sequence[str]) -> list[dict[str, Any]]:
    if not sks:
        return []
    keys = [{"pk": unit_campaign_pk, "sk": sk} for sk in sks]
    items: list[dict[str, Any]] = []
    batch_get_chunked(
        tables.unit_campaign_ledger.table_name,
        keys,
        lambda row: items.append(dict(row)),
    )
    return items


def load_catalog(catalog_id: str) -> dict[str, Any]:
    item = tables.catalogs.get_item(Key={"catalogId": catalog_id}, ConsistentRead=True).get("Item")
    if not isinstance(item, Mapping):
        raise AppError(ErrorCode.NOT_FOUND, "Catalog not found")
    return dict(item)


def catalog_products_map(catalog: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    products_map: dict[str, dict[str, Any]] = {}
    for entry in catalog.get("products") or []:
        if isinstance(entry, Mapping) and entry.get("productId"):
            products_map[str(entry["productId"])] = dict(entry)
    return products_map


def load_catalog_products(catalog_id: str) -> dict[str, dict[str, Any]]:
    return catalog_products_map(load_catalog(catalog_id))


def load_uc_members(unit_campaign_pk: str) -> list[dict[str, Any]]:
    return query_all_items(
        tables.units,
        {
            "KeyConditionExpression": Key("pk").eq(unit_campaign_pk) & Key("sk").begins_with("MEMBER#"),
            "ConsistentRead": True,
        },
    )


def append_guard_bump(
    uow: TransactUnitOfWork,
    pk: str,
    sk: str,
    guard_item: Mapping[str, Any] | None,
    now: str,
    *,
    create_attrs: Mapping[str, Any] | None = None,
) -> None:
    if guard_item is None:
        item: dict[str, Any] = {"pk": pk, "sk": sk, **(create_attrs or {}), "version": 1, "updatedAt": now}
        uow.put(tables.unit_campaign_ledger.table_name, item, condition_expression="attribute_not_exists(pk)")
        return
    cond, vals = expected_version_condition(as_int(guard_item.get("version")))
    uow.update(
        tables.unit_campaign_ledger.table_name,
        {"pk": pk, "sk": sk},
        "SET version = version + :o, updatedAt = :n",
        condition_expression=cond,
        expression_attribute_values={**vals, ":o": 1, ":n": now},
    )


def _has_valid_alloc_tail(tail: str) -> bool:
    if not tail:
        return False
    if tail.startswith("EVENT#"):
        return bool(tail[len("EVENT#") :])
    return True


def _split_alloc_segment(segment: str) -> tuple[str, str]:
    pid, _, tail = segment.partition("#")
    if not pid or not _has_valid_alloc_tail(tail):
        return "", ""
    return pid, tail


def _parse_alloc_product_id(body: str) -> str:
    if body.startswith("PRODUCT#"):
        pid, _ = _split_alloc_segment(body[len("PRODUCT#") :])
        return f"PRODUCT#{pid}" if pid else ""
    if body.startswith("EVENT#"):
        return ""
    pid, _ = _split_alloc_segment(body)
    return pid


def parse_product_id_from_sk(sk: str, prefix: str) -> str:
    if not sk.startswith(prefix):
        return ""
    body = sk[len(prefix) :]
    if prefix == "BAL#":
        return body
    if prefix == "ALLOC#":
        return _parse_alloc_product_id(body)
    return ""


def _row_product_id(row: Mapping[str, Any], sk: str) -> str:
    explicit = row.get("productId")
    if explicit:
        return str(explicit)
    if sk.startswith("BAL#"):
        return parse_product_id_from_sk(sk, "BAL#")
    if sk.startswith("ALLOC#"):
        return parse_product_id_from_sk(sk, "ALLOC#")
    return ""


def _record_open_ledger_row(
    row: Mapping[str, Any],
    sk: str,
    product_id: str,
    assigned_open: dict[str, int],
    we_owe_remaining: dict[str, int],
    we_owe_reserved: dict[str, int],
) -> None:
    if row.get("status") != "OPEN":
        return
    if sk.startswith("ALLOC#"):
        assigned_open[product_id] = assigned_open.get(product_id, 0) + as_int(row.get("remainingQty"))
    elif sk.startswith("WE_OWE#"):
        we_owe_remaining[product_id] = we_owe_remaining.get(product_id, 0) + as_int(row.get("remainingQty"))
        we_owe_reserved[product_id] = we_owe_reserved.get(product_id, 0) + as_int(row.get("reservedQty"))


def partition_ledger_rows(
    rows: Sequence[Mapping[str, Any]],
) -> tuple[
    dict[str, inv_d.ProductBalance],
    list[dict[str, Any]],
    dict[str, int],
    dict[str, int],
    dict[str, int],
]:
    balances: dict[str, inv_d.ProductBalance] = {}
    custody_rows: list[dict[str, Any]] = []
    assigned_open: dict[str, int] = {}
    we_owe_remaining: dict[str, int] = {}
    we_owe_reserved: dict[str, int] = {}
    for row in rows:
        sk = str(row.get("sk", ""))
        product_id = _row_product_id(row, sk)
        if not product_id:
            continue
        if sk.startswith("BAL#"):
            balances[product_id] = balance_from_item(product_id, row)
        elif sk.startswith("CUSTODY#"):
            custody_rows.append(dict(row))
        else:
            _record_open_ledger_row(row, sk, product_id, assigned_open, we_owe_remaining, we_owe_reserved)
    return balances, custody_rows, assigned_open, we_owe_remaining, we_owe_reserved


def _attach_optional_strings(item: dict[str, Any], pairs: Sequence[tuple[str, str | None]]) -> None:
    for key, value in pairs:
        if value:
            item[key] = value


def _or_zero(value: int | None) -> int:
    return 0 if value is None else value


def _resolve_movement_bucket_deltas(
    movement_type: str,
    quantity_delta: int,
    source: str | None,
    overrides: tuple[int | None, int | None, int | None, int | None],
) -> tuple[int, int, int, int]:
    if all(value is None for value in overrides):
        return inv_d.derive_movement_bucket_deltas(movement_type, quantity_delta, source=source)
    physical_delta, sold_delta, council_delta, custody_delta = overrides
    return (_or_zero(physical_delta), _or_zero(sold_delta), _or_zero(council_delta), _or_zero(custody_delta))


def build_movement_item(
    *,
    unit_campaign_pk: str,
    movement_type: str,
    product_id: str,
    quantity_delta: int,
    actor_account_id: str,
    actor_label: str,
    reason: str,
    occurred_at: str,
    movement_id: str | None = None,
    profile_id: str | None = None,
    order_id: str | None = None,
    line_item_id: str | None = None,
    fulfillment_id: str | None = None,
    source: str | None = None,
    show_and_sell_id: str | None = None,
    sale_id: str | None = None,
    we_owe_id: str | None = None,
    new_council_on_order_qty: int | None = None,
    physical_delta: int | None = None,
    sold_in_possession_delta: int | None = None,
    council_on_order_delta: int | None = None,
    custody_delta: int | None = None,
) -> dict[str, Any]:
    resolved_id = movement_id if movement_id is not None else str(uuid.uuid4())
    physical_d, sold_d, council_d, custody_d = _resolve_movement_bucket_deltas(
        movement_type,
        quantity_delta,
        source,
        (physical_delta, sold_in_possession_delta, council_on_order_delta, custody_delta),
    )
    item: dict[str, Any] = {
        "pk": unit_campaign_pk,
        "sk": movement_sk(occurred_at, resolved_id),
        "movementId": resolved_id,
        "unitCampaignId": unit_campaign_pk,
        "movementType": movement_type,
        "productId": product_id,
        "quantityDelta": quantity_delta,
        "physicalDelta": physical_d,
        "soldInPossessionDelta": sold_d,
        "councilOnOrderDelta": council_d,
        "custodyDelta": custody_d,
        "actorAccountId": actor_account_id,
        "actorLabel": actor_label,
        "reason": reason,
        "occurredAt": occurred_at,
    }
    # Store Scout profile under scoutProfileId so profileId-sk-index stays strictly sparse.
    _attach_optional_strings(
        item,
        (
            ("scoutProfileId", profile_id),
            ("orderId", order_id),
            ("lineItemId", line_item_id),
            ("fulfillmentId", fulfillment_id),
            ("source", source),
            ("showAndSellId", show_and_sell_id),
            ("saleId", sale_id),
            ("weOweId", we_owe_id),
        ),
    )
    if new_council_on_order_qty is not None:
        item["newCouncilOnOrderQty"] = new_council_on_order_qty
    return item


def _resolve_movement_profile_id(item: Mapping[str, Any]) -> str:
    raw = item.get("scoutProfileId")
    if raw:
        return str(raw)
    legacy = item.get("profileId")
    return str(legacy) if legacy else ""


def _format_movement_bucket_deltas(item: Mapping[str, Any]) -> dict[str, int]:
    derived = inv_d.derive_movement_bucket_deltas(
        str(item.get("movementType", "")),
        as_int(item.get("quantityDelta")),
        source=str(item["source"]) if item.get("source") else None,
    )
    keys = ("physicalDelta", "soldInPossessionDelta", "councilOnOrderDelta", "custodyDelta")
    return {key: as_int(item[key]) if item.get(key) is not None else derived[idx] for idx, key in enumerate(keys)}


def format_movement(item: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {
        "movementId": str(item["movementId"]),
        "unitCampaignId": str(item["unitCampaignId"]),
        "movementType": str(item["movementType"]),
        "productId": str(item["productId"]),
        "quantityDelta": as_int(item.get("quantityDelta")),
        **_format_movement_bucket_deltas(item),
        "actorAccountId": str(item.get("actorAccountId", "")),
        "actorLabel": str(item.get("actorLabel", "")),
        "reason": str(item.get("reason", "")),
        "occurredAt": str(item.get("occurredAt", "")),
    }
    profile_id = _resolve_movement_profile_id(item)
    if profile_id:
        result["profileId"] = profile_id
    for field in _MOVEMENT_OPTIONAL_STRING_FIELDS:
        if item.get(field):
            result[field] = str(item[field])
    if item.get("newCouncilOnOrderQty") is not None:
        result["newCouncilOnOrderQty"] = as_int(item["newCouncilOnOrderQty"])
    return result


@dataclass(frozen=True)
class IdempotencyCheck:
    guard: IdempotencyGuard
    fingerprint: str
    replay: dict[str, Any] | None


def prepare_idempotency_check(
    actor_id: str,
    operation: str,
    unit_campaign_pk: str,
    idempotency_key: str | None,
    payload: Any,
) -> IdempotencyCheck | None:
    if idempotency_key is None:
        return None
    guard = IdempotencyGuard(tables.unit_campaign_ledger.table_name)
    fingerprint, replay = guard.check(
        actor_id=actor_id,
        op=operation,
        scope=f"{unit_campaign_pk}#{idempotency_key}",
        payload=payload,
    )
    return IdempotencyCheck(guard=guard, fingerprint=fingerprint, replay=replay)


def commit_uow_with_status(
    uow: TransactUnitOfWork,
    *,
    actor_id: str,
    operation: str,
    unit_campaign_pk: str,
    idempotency_key: str | None,
    payload: Any,
    result_payload: dict[str, Any],
    conflict_subcode: str = "VERSION_MISMATCH",
    conflict_message: str = VERSION_MISMATCH_MSG,
    idempotency_check: IdempotencyCheck | None = None,
) -> tuple[dict[str, Any], bool]:
    if idempotency_key is not None:
        guard = (
            idempotency_check.guard
            if idempotency_check is not None
            else IdempotencyGuard(tables.unit_campaign_ledger.table_name)
        )
        checked_fp = idempotency_check.fingerprint if idempotency_check is not None else None
        return guard.commit_idempotent_with_status(
            uow,
            actor_id=actor_id,
            op=operation,
            scope=f"{unit_campaign_pk}#{idempotency_key}",
            payload=payload,
            result_payload=result_payload,
            conflict_subcode=conflict_subcode,
            conflict_message=conflict_message,
            checked_fingerprint=checked_fp,
        )
    uow.commit(conflict_subcode=conflict_subcode, conflict_message=conflict_message)
    return result_payload, False


def commit_uow(
    uow: TransactUnitOfWork,
    *,
    actor_id: str,
    operation: str,
    unit_campaign_pk: str,
    idempotency_key: str | None,
    payload: Any,
    result_payload: dict[str, Any],
    conflict_subcode: str = "VERSION_MISMATCH",
    conflict_message: str = VERSION_MISMATCH_MSG,
    idempotency_check: IdempotencyCheck | None = None,
) -> dict[str, Any]:
    result, _ = commit_uow_with_status(
        uow,
        actor_id=actor_id,
        operation=operation,
        unit_campaign_pk=unit_campaign_pk,
        idempotency_key=idempotency_key,
        payload=payload,
        result_payload=result_payload,
        conflict_subcode=conflict_subcode,
        conflict_message=conflict_message,
        idempotency_check=idempotency_check,
    )
    return result


def assert_version_matches(actual: int, expected: int, message: str = VERSION_MISMATCH_MSG) -> None:
    if actual != expected:
        raise AppError(ErrorCode.CONFLICT, message, details={"subcode": "VERSION_MISMATCH"})


def assert_sellable_available(balance: inv_d.ProductBalance, required_qty: int) -> None:
    sellable = balance.kernel_physical_qty - balance.sold_in_possession_qty
    if sellable < required_qty:
        raise AppError(
            ErrorCode.CONFLICT,
            "Insufficient sellable Kernel stock",
            details={"subcode": "INSUFFICIENT_SELLABLE_STOCK"},
        )


def assert_unassigned_available(balance: inv_d.ProductBalance, assigned_open_qty: int, required_qty: int) -> None:
    assert_sellable_available(balance, required_qty)
    unassigned = max(0, (balance.kernel_physical_qty - balance.sold_in_possession_qty) - max(0, assigned_open_qty))
    if unassigned < required_qty:
        raise AppError(
            ErrorCode.CONFLICT,
            "Insufficient unassigned Kernel stock; stock is allocated to open Show & Sell events",
            details={"subcode": "INSUFFICIENT_UNASSIGNED_STOCK"},
        )


def load_open_allocations_for_product(unit_campaign_pk: str, product_id: str) -> tuple[int, list[dict[str, Any]]]:
    rows = query_all_items(
        tables.unit_campaign_ledger,
        {
            "KeyConditionExpression": Key("pk").eq(unit_campaign_pk) & Key("sk").begins_with("ALLOC#"),
            "ConsistentRead": True,
        },
    )
    matched = [
        dict(row)
        for row in rows
        if row.get("status") == "OPEN" and _row_product_id(row, str(row.get("sk", ""))) == product_id
    ]
    return sum(max(0, as_int(r.get("remainingQty"))) for r in matched), matched


def append_open_alloc_condition_checks(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    open_alloc_rows: Sequence[Mapping[str, Any]],
) -> None:
    for row in open_alloc_rows:
        uow.condition_check(
            tables.unit_campaign_ledger.table_name,
            {"pk": unit_campaign_pk, "sk": str(row["sk"])},
            "version = :expected_v AND #st = :open AND remainingQty = :rem",
            expression_attribute_names={"#st": "status"},
            expression_attribute_values={
                ":expected_v": as_int(row.get("version")),
                ":open": "OPEN",
                ":rem": as_int(row.get("remainingQty")),
            },
        )


def _normalize_optional_id(normalizer: Callable[[str | None], str | None], value: str | None) -> str | None:
    if not value:
        return None
    normalized = normalizer(value.strip())
    return normalized if normalized and ids.strip_prefix(normalized) else None


def _custody_matches_scope(
    item: Mapping[str, Any],
    db_campaign_id: str | None,
    uc_pk: str | None,
) -> bool:
    if db_campaign_id is None:
        return True
    raw_cid = item.get("campaignId")
    if not raw_cid or ids.ensure_campaign_id(str(raw_cid)) == db_campaign_id:
        return True
    return bool(uc_pk and item.get("pk") == uc_pk)


def _is_positive_scoped_custody(
    item: Mapping[str, Any] | None,
    db_campaign_id: str | None,
    uc_pk: str | None,
) -> bool:
    if item is None or as_int(item.get("withScoutQty")) <= 0:
        return False
    return _custody_matches_scope(item, db_campaign_id, uc_pk)


def _is_confirmed_positive_custody(
    row: Mapping[str, Any],
    db_campaign_id: str | None,
    uc_pk: str | None,
) -> bool:
    if not _is_positive_scoped_custody(row, db_campaign_id, uc_pk):
        return False
    fresh = get_ledger_item(str(row["pk"]), str(row["sk"]))
    return _is_positive_scoped_custody(fresh, db_campaign_id, uc_pk)


def confirm_positive_custody_for_profile(
    profile_id: str,
    *,
    campaign_id: str | None = None,
    unit_campaign_id: str | None = None,
) -> bool:
    db_profile_id = _normalize_optional_id(ids.ensure_profile_id, profile_id)
    if db_profile_id is None:
        return False
    db_campaign_id = _normalize_optional_id(ids.ensure_campaign_id, campaign_id)
    uc_pk = _normalize_optional_id(ids.ensure_unit_campaign_id, unit_campaign_id)
    rows = query_all_items(
        tables.unit_campaign_ledger,
        {
            "IndexName": "profileId-sk-index",
            "KeyConditionExpression": Key("profileId").eq(db_profile_id) & Key("sk").begins_with("CUSTODY#"),
        },
    )
    return any(_is_confirmed_positive_custody(row, db_campaign_id, uc_pk) for row in rows)


def load_custody_for_debit(unit_campaign_pk: str, profile_id: str, product_id: str, quantity: int) -> dict[str, Any]:
    custody = get_ledger_item(unit_campaign_pk, custody_sk(profile_id, product_id))
    if custody is None:
        raise AppError(
            ErrorCode.CONFLICT,
            "Insufficient Scout custody quantity",
            details={"subcode": "INSUFFICIENT_CUSTODY_STOCK"},
        )
    if custody.get("profileId") != profile_id or custody.get("productId") != product_id:
        raise AppError(
            ErrorCode.CONFLICT,
            "Custody record key mismatch",
            details={"subcode": "CUSTODY_MISMATCH"},
        )
    if as_int(custody.get("withScoutQty")) < quantity:
        raise AppError(
            ErrorCode.CONFLICT,
            "Insufficient Scout custody quantity",
            details={"subcode": "INSUFFICIENT_CUSTODY_STOCK"},
        )
    return custody


def append_balance_put(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    product_id: str,
    *,
    kernel_physical_qty: int,
    council_on_order_qty: int,
    now: str,
) -> dict[str, Any]:
    item = {
        "pk": unit_campaign_pk,
        "sk": balance_sk(product_id),
        "productId": product_id,
        "kernelPhysicalQty": kernel_physical_qty,
        "soldInPossessionQty": 0,
        "councilOnOrderQty": council_on_order_qty,
        "version": 1,
        "updatedAt": now,
    }
    uow.put(
        tables.unit_campaign_ledger.table_name,
        item,
        condition_expression="attribute_not_exists(pk)",
    )
    return item


def append_balance_delta_update(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    balance: inv_d.ProductBalance,
    *,
    quantity_delta: int,
    now: str,
) -> dict[str, Any]:
    cond_expr, cond_vals = expected_version_condition(balance.version)
    values: dict[str, Any] = {
        **cond_vals,
        ":delta": quantity_delta,
        ":one": 1,
        ":now": now,
    }
    if quantity_delta < 0:
        cond_expr += " AND kernelPhysicalQty >= :min_physical AND soldInPossessionQty = :expected_sold"
        values[":min_physical"] = balance.sold_in_possession_qty - quantity_delta
        values[":expected_sold"] = balance.sold_in_possession_qty
    uow.update(
        tables.unit_campaign_ledger.table_name,
        {"pk": unit_campaign_pk, "sk": balance_sk(balance.product_id)},
        "SET kernelPhysicalQty = kernelPhysicalQty + :delta, version = version + :one, updatedAt = :now",
        condition_expression=cond_expr,
        expression_attribute_values=values,
    )
    return {
        "productId": balance.product_id,
        "kernelPhysicalQty": balance.kernel_physical_qty + quantity_delta,
        "soldInPossessionQty": balance.sold_in_possession_qty,
        "councilOnOrderQty": balance.council_on_order_qty,
        "version": balance.version + 1,
        "updatedAt": now,
    }


def append_custody_put(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    profile_id: str,
    campaign_id: str,
    product_id: str,
    *,
    quantity: int,
    now: str,
) -> dict[str, Any]:
    item = {
        "pk": unit_campaign_pk,
        "sk": custody_sk(profile_id, product_id),
        "profileId": profile_id,
        "campaignId": campaign_id,
        "productId": product_id,
        "withScoutQty": quantity,
        "version": 1,
        "updatedAt": now,
    }
    uow.put(
        tables.unit_campaign_ledger.table_name,
        item,
        condition_expression="attribute_not_exists(pk)",
    )
    return item


def append_custody_delta_update(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    custody: Mapping[str, Any],
    *,
    quantity_delta: int,
    now: str,
) -> dict[str, Any]:
    current_version = as_int(custody.get("version"))
    current_qty = as_int(custody.get("withScoutQty"))
    profile_id = str(custody["profileId"])
    product_id = str(custody["productId"])
    cond_expr, cond_vals = expected_version_condition(current_version)
    values: dict[str, Any] = {
        **cond_vals,
        ":delta": quantity_delta,
        ":one": 1,
        ":now": now,
    }
    if quantity_delta < 0:
        cond_expr += " AND withScoutQty >= :required_qty"
        values[":required_qty"] = -quantity_delta
    uow.update(
        tables.unit_campaign_ledger.table_name,
        {"pk": unit_campaign_pk, "sk": custody_sk(profile_id, product_id)},
        "SET withScoutQty = withScoutQty + :delta, version = version + :one, updatedAt = :now",
        condition_expression=cond_expr,
        expression_attribute_values=values,
    )
    return {
        "profileId": profile_id,
        "campaignId": str(custody.get("campaignId", "")),
        "productId": product_id,
        "withScoutQty": current_qty + quantity_delta,
        "version": current_version + 1,
        "updatedAt": now,
    }
