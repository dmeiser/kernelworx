"""Show & Sell storage primitives: table access, row keys, views, auth context, and the write skeleton.

Tables resolve per call (``_ledger()``/``_units()``) so moto mocks installed after import always
win; reads are strongly consistent and prefix queries paginate to completion. Policy lives in
``domain.show_and_sell`` and the handler layers above -- never here.
"""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional, Tuple

from botocore.exceptions import ClientError

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from domain import inventory as inventory_rules
    from domain import show_and_sell as ss_rules
    from domain import units as unit_rules
    from handlers import inventory_ledger_ops as ledger
    from handlers import unit_campaign_ops as campaign
    from handlers import unit_payment_ops as payment
    from storage import uow
    from storage.uow import TransactUnitOfWork
    from utils import auth, dynamodb, errors, unit_auth
except ModuleNotFoundError:  # pragma: no cover
    from ..domain import inventory as inventory_rules
    from ..domain import show_and_sell as ss_rules
    from ..domain import units as unit_rules
    from ..handlers import inventory_ledger_ops as ledger
    from ..handlers import unit_campaign_ops as campaign
    from ..handlers import unit_payment_ops as payment
    from ..storage import uow
    from ..storage.uow import TransactUnitOfWork
    from ..utils import auth, dynamodb, errors, unit_auth

tables = dynamodb.tables
AppError, ErrorCode = errors.AppError, errors.ErrorCode
require_unit_admin = unit_auth.require_unit_admin
require_profile_access = auth.require_profile_access
canonical_utc_iso = inventory_rules.canonical_utc_iso
ledger_pk = inventory_rules.ledger_pk

# Row-key vocabulary of the show-and-sell ledger partitions.
_EVENT_PREFIX, _LOOKUP_PREFIX, _SIGNUP_PREFIX = "EVENT#", "EVENT_LOOKUP#", "SIGNUP#"
_ALLOC_PREFIX, _BAL_PREFIX, _MOV_PREFIX = "ALLOC#", "BAL#", "MOV#"
_COMMIT_PREFIX, _COMMIT_PK_PREFIX, _GUARD_SK, _POINTER_SK = "COMMIT#", "SCOUT_COMMIT#", "GUARD", "POINTER"
_UNIT_PK_PREFIX, _METADATA_SK = "UNIT#", "METADATA"
_SALE_PREFIX = "SALE#"
# Numeric fields coerced to plain ints for a GraphQL sale-line view.
_LINE_QTY_FIELDS = ("unitPriceCentsSnapshot", "immediateQty", "subtotalCents")

# A queued write step returns the stored view plus the optional cancellation hook.
WriteQueue = Callable[
    [TransactUnitOfWork], Tuple[Optional[Dict[str, Any]], Optional[Callable[[List[Dict[str, Any]], ClientError], None]]]
]


def _ledger() -> Any:
    """Resolve the ledger table per call so moto mocks installed after import win."""
    return tables.unit_campaign_ledger


def _units() -> Any:
    """Resolve the units table per call so moto mocks installed after import win."""
    return tables.units


def _int_of(value: Any) -> int:
    """A DynamoDB number as a plain int; bool and anything else degrade to 0."""
    if isinstance(value, bool):
        return 0
    return int(value) if isinstance(value, (int, Decimal)) else 0


def _require_non_neg_int(raw: Any, name: str) -> int:
    """A true int >= 0 argument; bool is not an int here."""
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        raise AppError(ErrorCode.INVALID_INPUT, f"{name} must be a non-negative integer")
    return raw


def _now_canonical() -> str:
    """The current UTC instant in the canonical ``%Y-%m-%dT%H:%M:%S.%fZ`` form."""
    now: str = canonical_utc_iso(datetime.now(timezone.utc))
    return now


def _get_item(table: Any, key: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A strongly consistent base-table read; None when the row is missing."""
    item: Optional[Dict[str, Any]] = table.get_item(Key=key, ConsistentRead=True).get("Item")
    return item


def _prefix_rows(pk: str, prefix: str) -> List[Dict[str, Any]]:
    """Every ledger row under ``pk`` whose sort key starts with ``prefix`` (paginated)."""
    cond = "pk = :pk AND begins_with(sk, :prefix)"
    vals: Dict[str, Any] = {":pk": pk, ":prefix": prefix}
    rows: List[Dict[str, Any]] = []
    key: Optional[Dict[str, Any]] = None
    while True:
        spec: Dict[str, Any] = {"KeyConditionExpression": cond, "ConsistentRead": True}
        spec["ExpressionAttributeValues"] = vals
        if key is not None:
            spec["ExclusiveStartKey"] = key
        response: Dict[str, Any] = _ledger().query(**spec)
        rows.extend(response.get("Items", []))
        key = response.get("LastEvaluatedKey")
        if key is None:
            return rows


def _event_key(pk: str, event_id: str) -> Dict[str, Any]:
    """The base-table key of the ``EVENT#<id>`` row under its ledger partition."""
    return {"pk": pk, "sk": f"{_EVENT_PREFIX}{event_id}"}


def _lookup_key(event_id: str) -> Dict[str, Any]:
    """The key of the ``EVENT_LOOKUP#<id>/POINTER`` row that locates an event."""
    return {"pk": f"{_LOOKUP_PREFIX}{event_id}", "sk": _POINTER_SK}


def _alloc_sk(product_id: str, event_id: str) -> str:
    """The sort key of the ``ALLOC#<productId>#<eventId>`` row."""
    return f"{_ALLOC_PREFIX}{product_id}#{event_id}"


def _signup_sk(event_id: str, slot_id: str, profile_id: str) -> str:
    """The sort key of the ``SIGNUP#<eventId>#<slotId>#<profileId>`` row."""
    return f"{_SIGNUP_PREFIX}{event_id}#{slot_id}#{profile_id}"


def _signup_key(pk: str, event_id: str, slot_id: str, profile_id: str) -> Dict[str, Any]:
    """The base-table key of one signup row under the ledger partition."""
    return {"pk": pk, "sk": _signup_sk(event_id, slot_id, profile_id)}


def _commit_pk(profile_id: str) -> str:
    """The partition key of one scout's ``SCOUT_COMMIT#`` rows."""
    return f"{_COMMIT_PK_PREFIX}{profile_id}"


def _commit_sk(start_at: str, event_id: str, slot_id: str) -> str:
    """The sort key of one ``COMMIT#<canonicalStart>#<eventId>#<slotId>`` row."""
    return f"{_COMMIT_PREFIX}{start_at}#{event_id}#{slot_id}"


def _guard_key(profile_id: str) -> Dict[str, Any]:
    """The key of the scout's ``SCOUT_COMMIT#<profileId>/GUARD`` version row."""
    return {"pk": _commit_pk(profile_id), "sk": _GUARD_SK}


def _commit_rows(profile_id: str) -> List[Dict[str, Any]]:
    """Every COMMIT# row of one scout (strongly consistent, paginated)."""
    return _prefix_rows(_commit_pk(profile_id), _COMMIT_PREFIX)


def _read_commit_guard(profile_id: str) -> Dict[str, Any]:
    """The scout's GUARD row, or an empty dict when it has never been bumped."""
    return _get_item(_ledger(), _guard_key(profile_id)) or {}


def _guard_version(profile_id: str) -> int:
    """The scout's current GUARD version (0 when the row is absent)."""
    return _int_of(_read_commit_guard(profile_id).get("version"))


def _bal_sk(product_id: str) -> str:
    """The sort key of the product's ``BAL#`` row under a ledger partition."""
    return f"{_BAL_PREFIX}{product_id}"


def _mov_sk(occurred_at: str, movement_id: str) -> str:
    """The sort key of one ``MOV#`` ledger movement row."""
    return f"{_MOV_PREFIX}{occurred_at}#{movement_id}"


def _unit_campaign_context(unit_campaign_id: str, caller_id: str) -> Dict[str, Any]:
    """The unit-admin context for one unit campaign: ids, rows, metadata, ledger pk."""
    unit_id, uc_sk = campaign._split_unit_campaign_id(unit_campaign_id)
    metadata = require_unit_admin(unit_id, caller_id)
    row = campaign._load_unit_campaign(unit_id, uc_sk)
    uc_id = str(row.get("unitCampaignId", ""))
    return {
        "unitId": unit_id,
        "ucSk": uc_sk,
        "ucId": uc_id,
        "catalogId": str(row.get("catalogId", "")),
        "metadata": metadata,
        "pk": ledger_pk(uc_id),
    }


def _load_event_bundle(show_and_sell_id: str) -> Dict[str, Any]:
    """Locate one event and its hosting unit without any authorization check."""
    pointer = _get_item(_ledger(), _lookup_key(show_and_sell_id))
    if pointer is None:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell event not found")
    uc_id = str(pointer.get("unitCampaignId", ""))
    event = _get_item(_ledger(), _event_key(ledger_pk(uc_id), show_and_sell_id))
    if event is None:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell event not found")
    unit_id, uc_sk = campaign._split_unit_campaign_id(uc_id)
    campaign_row = campaign._load_unit_campaign(unit_id, uc_sk)
    metadata = _get_item(_units(), {"pk": f"{_UNIT_PK_PREFIX}{unit_id}", "sk": _METADATA_SK})
    if metadata is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit not found")
    return {
        "event": event,
        "unitId": unit_id,
        "ucSk": uc_sk,
        "ucId": uc_id,
        "catalogId": str(campaign_row.get("catalogId", "")),
        "metadata": metadata,
        "pk": ledger_pk(uc_id),
    }


def _event_admin_context(show_and_sell_id: str, caller_id: str) -> Dict[str, Any]:
    """The event bundle plus the caller's unit-admin proof on its hosting unit."""
    bundle = _load_event_bundle(show_and_sell_id)
    require_unit_admin(bundle["unitId"], caller_id)
    return bundle


def _authorize_unit_or_profile_write(unit_id: str, db_profile_id: str, caller_id: str) -> bool:
    """True for a unit admin; else the caller needs WRITE on the scout's profile."""
    try:
        require_unit_admin(unit_id, caller_id)
        return True
    except AppError as error:
        if error.error_code not in (ErrorCode.NOT_FOUND, ErrorCode.FORBIDDEN):
            raise
        require_profile_access(caller_id, db_profile_id, "WRITE")
        return False


def _replay_common(arguments: Dict[str, Any], caller_id: str, operation: str) -> Dict[str, Any]:
    """The marker key parts every show-and-sell write shares."""
    return {
        "actor_id": payment._db_caller(caller_id),
        "operation": operation,
        "scope": unit_rules.validate_idempotency_key(arguments.get("idempotencyKey")),
        "request_fingerprint": uow.compute_request_fingerprint(arguments),
    }


def _check_replay(arguments: Dict[str, Any], caller_id: str, operation: str) -> Optional[Dict[str, Any]]:
    """The stored result of a prior committed write under this idempotency key, or None."""
    replay: Optional[Dict[str, Any]] = uow.check_idempotency_replay(
        _ledger(), **_replay_common(arguments, caller_id, operation)
    )
    return replay


def _commit_write(arguments: Dict[str, Any], caller_id: str, operation: str, result_id: str, queue: WriteQueue) -> Any:
    """Run the queued writes and the idempotency marker (scope=idem_key) as ONE transaction."""
    common = _replay_common(arguments, caller_id, operation)
    unit = TransactUnitOfWork()
    view, hook = queue(unit)
    unit.add_idempotency_marker(_ledger().table_name, result_id=result_id, result_payload=view, **common)
    unit.commit(on_cancellation=hook)
    return view


def _slot_view(slot: Dict[str, Any]) -> Dict[str, Any]:
    """The public ShowAndSellSlot projection of one stored slot."""
    view: Dict[str, Any] = {"slotId": str(slot.get("slotId", "")), "label": slot.get("label")}
    view.update({"startAt": str(slot.get("startAt", "")), "endAt": str(slot.get("endAt", ""))})
    view.update({"capacity": _int_of(slot.get("capacity")), "activeCount": _int_of(slot.get("activeCount"))})
    return {**view, "version": _int_of(slot.get("version"))}


def _effective_status(row: Dict[str, Any], now_iso: str) -> str:
    """The caller-visible status of one stored event row at ``now_iso``."""
    status, start, end = str(row.get("status", "")), str(row.get("startAt", "")), str(row.get("endAt", ""))
    effective: str = ss_rules.derive_effective_status(status, start, end, now_iso)
    return effective


def _draft_list(row: Dict[str, Any]) -> List[Dict[str, Any]]:
    draft = row.get("roundingDraftByProfileId") or {}
    return [{"profileId": str(k), "cents": _int_of(v)} for k, v in sorted(draft.items()) if _int_of(v) > 0]


def _event_view(row: Dict[str, Any], now_iso: str) -> Dict[str, Any]:
    """The public ShowAndSell projection of one stored event row."""
    view: Dict[str, Any] = {"showAndSellId": str(row.get("showAndSellId", "")), "unitId": str(row.get("unitId", ""))}
    view.update(
        {"unitCampaignId": str(row.get("unitCampaignId", "")), "locationName": str(row.get("locationName", ""))}
    )
    view.update(
        {"address": row.get("address"), "startAt": str(row.get("startAt", "")), "endAt": str(row.get("endAt", ""))}
    )
    view.update({"status": str(row.get("status", "")), "effectiveStatus": _effective_status(row, now_iso)})
    view.update({"splitMethod": str(row.get("splitMethod", ""))})
    view.pop("weOweEnabled", None)  # a legacy row may still carry the retired We Owe flag
    view.update({"roundingDraft": _draft_list(row), "slots": [_slot_view(slot) for slot in row.get("slots") or []]})
    view.update({"productIds": [str(pid) for pid in row.get("productIds") or []]})
    view.update(
        {
            "approvedFinalizationId": row.get("approvedFinalizationId"),
            "latestFinalizationId": row.get("latestFinalizationId"),
        }
    )
    view.update({"cancellationReason": row.get("cancellationReason"), "version": _int_of(row.get("version"))})
    view.update({"createdAt": str(row.get("createdAt", "")), "updatedAt": str(row.get("updatedAt", ""))})
    return view


def _allocation_view(row: Dict[str, Any], product_names: Dict[str, str]) -> Dict[str, Any]:
    """The public EventInventoryAllocation projection of one stored allocation row."""
    pid = str(row.get("productId", ""))
    return {
        "unitCampaignId": str(row.get("unitCampaignId", "")),
        "showAndSellId": str(row.get("showAndSellId", "")),
        "productId": pid,
        "productName": product_names.get(pid, pid),
        "startAt": str(row.get("startAt", "")),
        "endAt": str(row.get("endAt", "")),
        "status": str(row.get("status", "")),
        "allocatedQty": _int_of(row.get("allocatedQty")),
        "soldQty": _int_of(row.get("soldQty")),
        "releasedQty": _int_of(row.get("releasedQty")),
        "remainingQty": _int_of(row.get("remainingQty")),
        "version": _int_of(row.get("version")),
        "updatedAt": row.get("updatedAt"),
    }


def _signup_view(row: Dict[str, Any]) -> Dict[str, Any]:
    """The admin-visible ShowAndSellSignup projection of one stored signup row."""
    profile_id = str(row.get("profileId", ""))
    return {
        "showAndSellId": str(row.get("showAndSellId", "")),
        "slotId": str(row.get("slotId", "")),
        "unitCampaignId": str(row.get("unitCampaignId", "")),
        "profileId": profile_id,
        "sellerName": ledger._seller_name(profile_id),
        "campaignId": str(row.get("campaignId", "")),
        "status": str(row.get("status", "")),
        "actualMinutes": _int_of(row.get("actualMinutes")),
        "confirmedByAccountId": row.get("confirmedByAccountId"),
        "confirmedAt": row.get("confirmedAt"),
        "version": _int_of(row.get("version")),
        "createdAt": str(row.get("createdAt", "")),
        "updatedAt": str(row.get("updatedAt", "")),
    }


def _sale_key(pk: str, event_id: str, sale_id: str) -> Dict[str, Any]:
    """The base-table key of one ``SALE#<eventId>#<saleId>`` row."""
    return {"pk": pk, "sk": f"{_SALE_PREFIX}{event_id}#{sale_id}"}


def _get_row(key: Dict[str, Any], what: str) -> Dict[str, Any]:
    """A strongly consistent base-table read, or NOT_FOUND when the row is gone."""
    item = _get_item(_ledger(), key)
    if item is None:
        raise AppError(ErrorCode.NOT_FOUND, f"{what} not found")
    return item


def _catalog_products_full(catalog_id: str) -> Dict[str, Dict[str, Any]]:
    """The catalog's products in sale-validation shape, keyed by productId."""
    row = campaign._catalog_row(catalog_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "Catalog not found")
    products: Dict[str, Dict[str, Any]] = {}
    for product in row.get("products", []):
        pid = str(product.get("productId", ""))
        price = _int_of(product.get("priceCents"))
        products[pid] = {"productId": pid, "productName": str(product.get("productName", "")), "priceCents": price}
        products[pid].update({"description": product.get("description"), "unitPriceCents": price})
        products[pid]["sortOrder"] = _int_of(product.get("sortOrder"))
    return products


def _line_view(line: Dict[str, Any]) -> Dict[str, Any]:
    """The ShowAndSellSaleLine projection of one stored sale line."""
    view: Dict[str, Any] = {**line}
    view.pop("weOweQty", None)  # a legacy line may still carry the retired We Owe field
    for field in _LINE_QTY_FIELDS:
        view[field] = _int_of(line.get(field))
    return view


def _payment_view(leg: Dict[str, Any]) -> Dict[str, Any]:
    """The SalePaymentSnapshot projection of one stored payment leg."""
    view: Dict[str, Any] = {**leg}
    view["amountCents"] = _int_of(leg.get("amountCents"))
    return view


def _payments_view(row: Dict[str, Any], total_cents: int) -> List[Dict[str, Any]]:
    """The sale's payment legs: the stored split, or one synthesized leg for a legacy row.

    A legacy row written before split payments carries only its
    ``paymentMethodSnapshot``; its single leg tendered the whole total. Every
    projected sale therefore carries a valid, non-null ``payments`` list.
    """
    payments = row.get("payments")
    if payments:
        return [_payment_view(leg) for leg in payments]
    snapshot = row.get("paymentMethodSnapshot") or {}
    return [{**snapshot, "amountCents": total_cents}]


def _revision_view(rev: Dict[str, Any]) -> Dict[str, Any]:
    """The ShowAndSellSaleRevision projection of one stored correction."""
    view: Dict[str, Any] = {**rev}
    view["revision"] = _int_of(rev.get("revision"))
    view["totalCents"] = _int_of(rev.get("totalCents"))
    view["lineItems"] = [_line_view(line) for line in rev.get("lineItems") or []]
    view["payments"] = _payments_view(rev, view["totalCents"])
    return view


def _sale_view(row: Dict[str, Any]) -> Dict[str, Any]:
    """The exact GraphQL ShowAndSellSale projection of one stored sale row."""
    view: Dict[str, Any] = {**row}
    view.pop("pk", None)
    view.pop("sk", None)
    view["revision"] = _int_of(row.get("revision"))
    view["totalCents"] = _int_of(row.get("totalCents"))
    view["version"] = _int_of(row.get("version"))
    view["lineItems"] = [_line_view(line) for line in row.get("lineItems") or []]
    view["priorRevisions"] = [_revision_view(rev) for rev in row.get("priorRevisions") or []]
    view["payments"] = _payments_view(row, view["totalCents"])
    return view


def _event_sales(pk: str, event_id: str) -> List[Dict[str, Any]]:
    """Every sale recorded for one event, ordered by (saleAt, saleId)."""
    views = [_sale_view(row) for row in _prefix_rows(pk, f"{_SALE_PREFIX}{event_id}#")]
    views.sort(key=lambda view: (view["saleAt"], view["saleId"]))
    return views


def _version_clause(expected: int) -> str:
    """The optimistic-lock condition for a stored ``version``; 0 accepts a missing row."""
    base = "#v = :expectedVersion"
    return f"(attribute_not_exists(#v) OR {base})" if expected == 0 else base


def _queue_event_fields_update(
    unit: TransactUnitOfWork, pk: str, event_id: str, updates: Dict[str, Any], expected_version: int, now: str
) -> None:
    """Queue the version-guarded event-row update carrying the given field changes."""
    names: Dict[str, Any] = {"#v": "version", "#updatedAt": "updatedAt"}
    vals: Dict[str, Any] = {":one": 1, ":now": now, ":expectedVersion": expected_version}
    parts: List[str] = []
    for attr, value in updates.items():
        names[f"#{attr}"] = attr
        vals[f":{attr}"] = value
        parts.append(f"#{attr} = :{attr}")
    expr = f"SET {', '.join(parts)}, " if parts else "SET "
    expr += "#updatedAt = :now, #v = #v + :one"
    table = _ledger()
    unit.update(
        table.table_name,
        _event_key(pk, event_id),
        expr,
        condition=_version_clause(expected_version),
        expr_names=names,
        expr_values=vals,
    )


def _queue_event_slots_version(
    unit: TransactUnitOfWork, pk: str, event_id: str, slots: List[Dict[str, Any]], expected_version: int, now: str
) -> None:
    """Queue the event-row update replacing ``slots`` and bumping the version."""
    _queue_event_fields_update(unit, pk, event_id, {"slots": slots}, expected_version, now)


def _queue_versioned_put(unit: TransactUnitOfWork, table: str, row: Dict[str, Any], expected_version: int) -> None:
    """Put a rewritten ledger row, refused when its version moved since the read.

    The cancel cascade and the reschedule rewrite allocation and signup rows
    they read moments earlier; under the any-unlocked-event contract a
    concurrent sale or signup write may have versioned one of them in between,
    so every rewrite carries its read version as a CAS. A lost CAS fails the
    whole TransactWriteItems, and the admin retries against a fresh read.
    """
    unit.put(
        table,
        row,
        condition=_version_clause(expected_version),
        expr_names={"#v": "version"},
        expr_values={":expectedVersion": expected_version},
    )


def _queue_commit_guard_bump(unit: TransactUnitOfWork, profile_id: str, expected_guard_version: int, now: str) -> None:
    """Queue the scout's GUARD version bump, linearizing overlapping commitment races."""
    names: Dict[str, Any] = {"#v": "version", "#updatedAt": "updatedAt"}
    vals: Dict[str, Any] = {":zero": 0, ":one": 1, ":expectedVersion": expected_guard_version, ":now": now}
    expr = "SET #v = if_not_exists(#v, :zero) + :one, #updatedAt = :now"
    table = _ledger()
    unit.update(
        table.table_name,
        _guard_key(profile_id),
        expr,
        condition=_version_clause(expected_guard_version),
        expr_names=names,
        expr_values=vals,
    )
