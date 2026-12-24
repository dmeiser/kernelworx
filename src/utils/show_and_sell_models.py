from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import AbstractSet, Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, TypeGuard

from botocore.exceptions import ClientError

from . import inventory_models
from .dynamodb import batch_get_chunked, tables
from .errors import AppError, ErrorCode
from .ids import ensure_campaign_id, ensure_profile_id
from .inventory_models import (
    ALLOCATED_QTY,
    ALLOCATION_CANCELLED,
    ALLOCATION_ENTITY_TYPE,
    ALLOCATION_OPEN,
    ALLOCATION_RELEASED,
    PRODUCT_ID_ATTRIBUTE,
    RELEASED_QTY,
    REMAINING_QTY,
    SOLD_QTY,
    require_allocation_transition,
)
from .inventory_models import (
    normalize_moment as normalize_moment,
)
from .mutations import put_new_item_action, versioned_update_action, wire_item, wire_key
from .pagination import _call_with_retry, query_all_items, query_keyset_page
from .unit_models import (
    MAX_CAMPAIGN_ID_LENGTH,
    MAX_ID_LENGTH,
    METADATA_SK,
    invalid_input,
    normalize_enum,
    normalize_key_id,
    normalize_optional_text,
    normalize_required_text,
)

SHOW_AND_SELL_PK_PREFIX = "SHOW_AND_SELL"
SLOT_SK_PREFIX = "SLOT"
SIGNUP_SK_PREFIX = "SIGNUP"
SALE_SK_PREFIX = "SALE"
FINALIZATION_SK_PREFIX = "FINALIZATION"
CREDIT_SK_PREFIX = "CREDIT"
WE_OWE_SK_PREFIX = "WE_OWE"
WE_OWE_FULFILLMENT_SK_PREFIX = "FULFILLMENT"
WE_OWE_FULFILLMENT_SK_MARKER = f"#{WE_OWE_FULFILLMENT_SK_PREFIX}#"


STATUS_SCHEDULED = "SCHEDULED"
STATUS_ACTIVE = "ACTIVE"
STATUS_ENDED = "ENDED"
STATUS_REOPENED = "REOPENED"
STATUS_FINALIZED = "FINALIZED"
STATUS_CANCELLED = "CANCELLED"

EVENT_STATUSES: frozenset[str] = frozenset(
    {
        STATUS_SCHEDULED,
        STATUS_ACTIVE,
        STATUS_ENDED,
        STATUS_REOPENED,
        STATUS_FINALIZED,
        STATUS_CANCELLED,
    }
)

DERIVED_STATUSES: frozenset[str] = frozenset({STATUS_SCHEDULED, STATUS_ACTIVE, STATUS_ENDED})

NEVER_STORED_STATUSES: frozenset[str] = frozenset({STATUS_ACTIVE, STATUS_ENDED})

EDITABLE_STATUSES: frozenset[str] = frozenset({STATUS_SCHEDULED, STATUS_ACTIVE, STATUS_ENDED, STATUS_REOPENED})

OPEN_STATUSES: frozenset[str] = frozenset({STATUS_SCHEDULED, STATUS_ACTIVE})

SPLIT_METHOD_EQUAL = "EQUAL"
SPLIT_METHOD_TIME_WORKED = "TIME_WORKED"
DEFAULT_SPLIT_METHOD = SPLIT_METHOD_EQUAL

WE_OWE_STATUS_OPEN = "OPEN"
WE_OWE_STATUS_CLOSED = "CLOSED"


ENTITY_TYPE_EVENT = "ShowAndSell"
ENTITY_TYPE_SLOT = "ShowAndSellSlot"
ENTITY_TYPE_SIGNUP = "ShowAndSellSignup"

SIGNUP_ACTIVE = "ACTIVE"
SIGNUP_CANCELLED = "CANCELLED"

SIGNUP_TRANSITIONS: Dict[str, frozenset[str]] = {
    SIGNUP_ACTIVE: frozenset({SIGNUP_CANCELLED}),
    SIGNUP_CANCELLED: frozenset(),
}

COMMITMENT_SK_PREFIX = "COMMITMENT"
COMMITMENT_GUARD_SK = "COMMITMENT_GUARD"

SHOW_AND_SELL_ID_ATTRIBUTE = "showAndSellId"
UNIT_ID_ATTRIBUTE = "unitId"
UNIT_CAMPAIGN_ID_ATTRIBUTE = "unitCampaignId"
LOCATION_NAME_ATTRIBUTE = "locationName"
ADDRESS_ATTRIBUTE = "address"
START_AT_ATTRIBUTE = "startAt"
END_AT_ATTRIBUTE = "endAt"
STATUS_ATTRIBUTE = "status"
SPLIT_METHOD_ATTRIBUTE = "splitMethod"
WE_OWE_ENABLED_ATTRIBUTE = "weOweEnabled"
PRODUCT_IDS_ATTRIBUTE = "productIds"
ROUNDING_DRAFT_ATTRIBUTE = "roundingDraftByProfileId"

ALLOCATION_DRAFT_ATTRIBUTE = "draftAllocationByProductId"
APPROVED_FINALIZATION_ID_ATTRIBUTE = "approvedFinalizationId"
LATEST_FINALIZATION_ID_ATTRIBUTE = "latestFinalizationId"
VERSION_ATTRIBUTE = "version"
CREATED_AT_ATTRIBUTE = "createdAt"
UPDATED_AT_ATTRIBUTE = "updatedAt"
CREATED_BY_ATTRIBUTE = "createdByAccountId"
UPDATED_BY_ATTRIBUTE = "updatedByAccountId"
CANCELLED_BY_ATTRIBUTE = "cancelledByAccountId"
CANCELLED_AT_ATTRIBUTE = "cancelledAt"
CANCELLATION_REASON_ATTRIBUTE = "cancellationReason"

SLOT_ID_ATTRIBUTE = "slotId"
PROFILE_ID_ATTRIBUTE = "profileId"
CAMPAIGN_ID_ATTRIBUTE = "campaignId"
LABEL_ATTRIBUTE = "label"
CAPACITY_ATTRIBUTE = "capacity"
ACTIVE_SIGNUP_COUNT_ATTRIBUTE = "activeSignupCount"
SLOT_COUNT_ATTRIBUTE = "slotCount"

ACTUAL_MINUTES_ATTRIBUTE = "actualMinutes"
SIGNED_UP_BY_ATTRIBUTE = "signedUpByAccountId"
CONFIRMED_BY_ATTRIBUTE = "confirmedByAccountId"
CONFIRMED_AT_ATTRIBUTE = "confirmedAt"

ENTITY_TYPE_COMMITMENT = "ScoutCommitment"
ENTITY_TYPE_COMMITMENT_GUARD = "ScoutCommitmentGuard"

COMMITMENT_ID_ATTRIBUTE = "commitmentId"

COMMITMENT_VERSION_ATTRIBUTE = "commitmentVersion"

EVENT_ROW_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "pk",
        "sk",
        "entityType",
        SHOW_AND_SELL_ID_ATTRIBUTE,
        UNIT_ID_ATTRIBUTE,
        UNIT_CAMPAIGN_ID_ATTRIBUTE,
        LOCATION_NAME_ATTRIBUTE,
        ADDRESS_ATTRIBUTE,
        START_AT_ATTRIBUTE,
        END_AT_ATTRIBUTE,
        STATUS_ATTRIBUTE,
        SPLIT_METHOD_ATTRIBUTE,
        WE_OWE_ENABLED_ATTRIBUTE,
        PRODUCT_IDS_ATTRIBUTE,
        SLOT_COUNT_ATTRIBUTE,
        ROUNDING_DRAFT_ATTRIBUTE,
        ALLOCATION_DRAFT_ATTRIBUTE,
        APPROVED_FINALIZATION_ID_ATTRIBUTE,
        LATEST_FINALIZATION_ID_ATTRIBUTE,
        VERSION_ATTRIBUTE,
        CREATED_AT_ATTRIBUTE,
        UPDATED_AT_ATTRIBUTE,
        CREATED_BY_ATTRIBUTE,
        UPDATED_BY_ATTRIBUTE,
        CANCELLED_BY_ATTRIBUTE,
        CANCELLED_AT_ATTRIBUTE,
        CANCELLATION_REASON_ATTRIBUTE,
    }
)

SLOT_ROW_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "pk",
        "sk",
        "entityType",
        SHOW_AND_SELL_ID_ATTRIBUTE,
        SLOT_ID_ATTRIBUTE,
        LABEL_ATTRIBUTE,
        START_AT_ATTRIBUTE,
        END_AT_ATTRIBUTE,
        CAPACITY_ATTRIBUTE,
        ACTIVE_SIGNUP_COUNT_ATTRIBUTE,
        VERSION_ATTRIBUTE,
        CREATED_AT_ATTRIBUTE,
        UPDATED_AT_ATTRIBUTE,
    }
)

SIGNUP_ROW_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "pk",
        "sk",
        "entityType",
        SHOW_AND_SELL_ID_ATTRIBUTE,
        SLOT_ID_ATTRIBUTE,
        PROFILE_ID_ATTRIBUTE,
        UNIT_CAMPAIGN_ID_ATTRIBUTE,
        CAMPAIGN_ID_ATTRIBUTE,
        STATUS_ATTRIBUTE,
        ACTUAL_MINUTES_ATTRIBUTE,
        SIGNED_UP_BY_ATTRIBUTE,
        CONFIRMED_BY_ATTRIBUTE,
        CONFIRMED_AT_ATTRIBUTE,
        VERSION_ATTRIBUTE,
        CREATED_AT_ATTRIBUTE,
        UPDATED_AT_ATTRIBUTE,
    }
)

COMMITMENT_ROW_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "pk",
        "sk",
        "entityType",
        PROFILE_ID_ATTRIBUTE,
        UNIT_CAMPAIGN_ID_ATTRIBUTE,
        COMMITMENT_ID_ATTRIBUTE,
        SHOW_AND_SELL_ID_ATTRIBUTE,
        SLOT_ID_ATTRIBUTE,
        START_AT_ATTRIBUTE,
        END_AT_ATTRIBUTE,
        STATUS_ATTRIBUTE,
        VERSION_ATTRIBUTE,
        CREATED_AT_ATTRIBUTE,
        UPDATED_AT_ATTRIBUTE,
    }
)

COMMITMENT_GUARD_ROW_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "pk",
        "sk",
        "entityType",
        PROFILE_ID_ATTRIBUTE,
        COMMITMENT_VERSION_ATTRIBUTE,
        UPDATED_AT_ATTRIBUTE,
    }
)

WRITABLE_FIELDS: frozenset[str] = frozenset(
    {
        LOCATION_NAME_ATTRIBUTE,
        ADDRESS_ATTRIBUTE,
        SPLIT_METHOD_ATTRIBUTE,
        WE_OWE_ENABLED_ATTRIBUTE,
    }
)

IMMUTABLE_FIELDS: frozenset[str] = frozenset(
    {
        SHOW_AND_SELL_ID_ATTRIBUTE,
        UNIT_ID_ATTRIBUTE,
        UNIT_CAMPAIGN_ID_ATTRIBUTE,
        START_AT_ATTRIBUTE,
        END_AT_ATTRIBUTE,
    }
)


MAX_LOCATION_NAME_LENGTH = 100
MAX_ADDRESS_LENGTH = 500
MAX_REASON_LENGTH = 500


MIN_SLOT_CAPACITY = 1
MAX_SLOT_CAPACITY = 100
MAX_SLOTS_PER_EVENT = 20
MAX_SLOT_LABEL_LENGTH = 100


def new_show_and_sell_id() -> str:
    return str(uuid.uuid4())


def new_slot_id() -> str:
    return str(uuid.uuid4())


def normalize_event_id(value: Any, field: str = SHOW_AND_SELL_ID_ATTRIBUTE, max_length: int = MAX_ID_LENGTH) -> str:
    return normalize_key_id(value, field, max_length)


def normalize_location_name(value: Any, field: str = LOCATION_NAME_ATTRIBUTE) -> str:
    return normalize_required_text(value, field, MAX_LOCATION_NAME_LENGTH)


def normalize_address(value: Any, field: str = ADDRESS_ATTRIBUTE) -> Optional[str]:
    return normalize_optional_text(value, field, MAX_ADDRESS_LENGTH)


def normalize_cancellation_reason(value: Any, field: str = CANCELLATION_REASON_ATTRIBUTE) -> str:
    return normalize_required_text(value, field, MAX_REASON_LENGTH)


def normalize_interval(start_at: Any, end_at: Any) -> Tuple[str, str]:
    start = normalize_moment(start_at, START_AT_ATTRIBUTE)
    end = normalize_moment(end_at, END_AT_ATTRIBUTE)
    if end <= start:
        raise invalid_input(END_AT_ATTRIBUTE, "must be after startAt")
    return (start, end)


def normalize_split_method(value: Any) -> str:
    return normalize_enum(
        value,
        SPLIT_METHOD_ATTRIBUTE,
        frozenset({SPLIT_METHOD_EQUAL, SPLIT_METHOD_TIME_WORKED}),
        DEFAULT_SPLIT_METHOD,
    )


def normalize_we_owe_enabled(value: Any) -> bool:
    if value is None:
        return False
    if not isinstance(value, bool):
        raise invalid_input(WE_OWE_ENABLED_ATTRIBUTE, "must be a boolean")
    return value


def normalize_event_status(value: Any, field: str = STATUS_ATTRIBUTE) -> str:
    text = normalize_required_text(value, field, 32).upper()
    if text not in EVENT_STATUSES:
        raise invalid_input(field, f"must be one of {', '.join(sorted(EVENT_STATUSES))}")
    return text


def normalize_product_ids(value: Any, field: str = PRODUCT_IDS_ATTRIBUTE) -> List[str]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple, set)):
        raise invalid_input(field, "must be a list of product ids")
    seen: List[str] = []
    for entry in value:
        product_id = normalize_event_id(entry, f"{field}[]")
        if product_id not in seen:
            seen.append(product_id)
    return seen


def merge_product_ids(existing: Any, additions: Iterable[str]) -> List[str]:
    merged = normalize_product_ids(existing)
    for product_id in normalize_product_ids(additions):
        if product_id not in merged:
            merged.append(product_id)
    return merged


def normalize_slot_id(value: Any, field: str = SLOT_ID_ATTRIBUTE) -> str:
    return normalize_event_id(value, field)


def normalize_label(value: Any, field: str = LABEL_ATTRIBUTE) -> Optional[str]:
    return normalize_optional_text(value, field, MAX_SLOT_LABEL_LENGTH)


def normalize_capacity(value: Any, field: str = CAPACITY_ATTRIBUTE) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise invalid_input(field, "must be an integer")
    number = int(value)
    if number < MIN_SLOT_CAPACITY or number > MAX_SLOT_CAPACITY:
        raise invalid_input(field, f"must be between {MIN_SLOT_CAPACITY} and {MAX_SLOT_CAPACITY}")
    return number


def normalize_active_count(value: Any, field: str = ACTIVE_SIGNUP_COUNT_ATTRIBUTE) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise invalid_input(field, "must be an integer")
    number = int(value)
    if number < 0:
        raise invalid_input(field, "must not be negative")
    return number


def normalize_actual_minutes(value: Any, field: str = ACTUAL_MINUTES_ATTRIBUTE) -> int:
    return normalize_active_count(value, field)


def show_and_sell_pk(show_and_sell_id: str) -> str:
    return f"{SHOW_AND_SELL_PK_PREFIX}#{show_and_sell_id}"


def event_metadata_key(show_and_sell_id: str) -> Dict[str, str]:
    return {"pk": show_and_sell_pk(show_and_sell_id), "sk": METADATA_SK}


def slot_sk(slot_id: str) -> str:
    return f"{SLOT_SK_PREFIX}#{slot_id}"


def slot_key(show_and_sell_id: str, slot_id: str) -> Dict[str, str]:
    return {"pk": show_and_sell_pk(show_and_sell_id), "sk": slot_sk(slot_id)}


def signup_sk(slot_id: str, profile_id: str) -> str:
    return f"{SIGNUP_SK_PREFIX}#{slot_id}#{ensure_profile_id(profile_id)}"


def build_show_and_sell_item(
    *,
    show_and_sell_id: Any,
    unit_id: Any,
    unit_campaign_id: Any,
    location_name: Any,
    start_at: Any,
    end_at: Any,
    created_by_account_id: Any,
    now_iso: Any,
    address: Any = None,
    split_method: Any = DEFAULT_SPLIT_METHOD,
    we_owe_enabled: Any = False,
    product_ids: Any = (),
    status: Any = STATUS_SCHEDULED,
    version: Any = 1,
) -> Dict[str, Any]:
    event_id = normalize_event_id(show_and_sell_id)
    start, end = normalize_interval(start_at, end_at)
    stamp = normalize_moment(now_iso, CREATED_AT_ATTRIBUTE)
    item: Dict[str, Any] = {
        "pk": show_and_sell_pk(event_id),
        "sk": METADATA_SK,
        "entityType": ENTITY_TYPE_EVENT,
        SHOW_AND_SELL_ID_ATTRIBUTE: event_id,
        UNIT_ID_ATTRIBUTE: normalize_event_id(unit_id, UNIT_ID_ATTRIBUTE),
        UNIT_CAMPAIGN_ID_ATTRIBUTE: normalize_event_id(unit_campaign_id, UNIT_CAMPAIGN_ID_ATTRIBUTE),
        LOCATION_NAME_ATTRIBUTE: normalize_location_name(location_name),
        START_AT_ATTRIBUTE: start,
        END_AT_ATTRIBUTE: end,
        STATUS_ATTRIBUTE: normalize_event_status(status),
        SPLIT_METHOD_ATTRIBUTE: normalize_split_method(split_method),
        WE_OWE_ENABLED_ATTRIBUTE: normalize_we_owe_enabled(we_owe_enabled),
        PRODUCT_IDS_ATTRIBUTE: normalize_product_ids(product_ids),
        SLOT_COUNT_ATTRIBUTE: 0,
        APPROVED_FINALIZATION_ID_ATTRIBUTE: None,
        LATEST_FINALIZATION_ID_ATTRIBUTE: None,
        VERSION_ATTRIBUTE: normalize_required_version(version),
        CREATED_AT_ATTRIBUTE: stamp,
        UPDATED_AT_ATTRIBUTE: stamp,
        CREATED_BY_ATTRIBUTE: normalize_event_id(created_by_account_id, CREATED_BY_ATTRIBUTE),
        UPDATED_BY_ATTRIBUTE: normalize_event_id(created_by_account_id, UPDATED_BY_ATTRIBUTE),
        CANCELLED_BY_ATTRIBUTE: None,
        CANCELLED_AT_ATTRIBUTE: None,
        CANCELLATION_REASON_ATTRIBUTE: None,
    }
    if address is not None:
        item[ADDRESS_ATTRIBUTE] = normalize_address(address)
    violations = event_invariant_violations(item)
    if violations:
        raise invalid_input(SHOW_AND_SELL_ID_ATTRIBUTE, f"would break the event invariants: {'; '.join(violations)}")
    return item


def normalize_required_version(value: Any, field: str = VERSION_ATTRIBUTE) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise invalid_input(field, "must be an integer")
    number = int(value)
    if number < 1:
        raise invalid_input(field, "must be a positive integer")
    return number


def _interval_violations(item: Mapping[str, Any]) -> List[str]:
    start = str(item.get(START_AT_ATTRIBUTE) or "")
    end = str(item.get(END_AT_ATTRIBUTE) or "")
    if not start or not end:
        return ["both startAt and endAt are required"]
    if end <= start:
        return ["endAt must be after startAt"]
    return []


def _state_violations(item: Mapping[str, Any]) -> List[str]:
    status = str(item.get(STATUS_ATTRIBUTE) or "")
    problems: List[str] = []
    if status not in EVENT_STATUSES:
        problems.append(f"status {status!r} is not one of {', '.join(sorted(EVENT_STATUSES))}")
    elif status in NEVER_STORED_STATUSES:
        problems.append(
            f"{status} is derived from the interval and must never be stored; store {STATUS_SCHEDULED} "
            "or the workflow state that actually happened"
        )
    approved = item.get(APPROVED_FINALIZATION_ID_ATTRIBUTE)
    if status == STATUS_FINALIZED and not approved:
        problems.append("a FINALIZED event requires approvedFinalizationId")
    if status == STATUS_REOPENED and approved:
        problems.append("a REOPENED event must have approvedFinalizationId cleared")
    if status == STATUS_CANCELLED and not item.get(CANCELLATION_REASON_ATTRIBUTE):
        problems.append("a CANCELLED event requires cancellationReason and its audit")
    return problems


def _row_shape_violations(item: Mapping[str, Any]) -> List[str]:
    problems: List[str] = []
    extra = set(item) - EVENT_ROW_ATTRIBUTES
    if extra:
        problems.append(f"attributes the model leaves out: {', '.join(sorted(extra))}")
    product_ids = item.get(PRODUCT_IDS_ATTRIBUTE)
    if not isinstance(product_ids, list):
        problems.append("productIds must be a list")
    elif len(set(product_ids)) != len(product_ids):
        problems.append("productIds must not repeat a product")
    return problems


def event_invariant_violations(item: Mapping[str, Any]) -> List[str]:
    return _interval_violations(item) + _state_violations(item) + _row_shape_violations(item)


def writable_changes(changes: Mapping[str, Any]) -> Dict[str, Any]:
    refused = sorted(key for key in changes if key not in WRITABLE_FIELDS)
    if refused:
        raise invalid_input(
            refused[0],
            f"cannot be changed after the event is created; only {', '.join(sorted(WRITABLE_FIELDS))} are writable",
        )
    return dict(changes)


def derive_event_status(item: Mapping[str, Any], now_iso: Optional[str] = None) -> str:
    stored = str(item.get(STATUS_ATTRIBUTE) or "")
    if stored not in DERIVED_STATUSES:
        return stored
    moment = now_iso if now_iso is not None else datetime.now(timezone.utc).isoformat()
    if moment < str(item[START_AT_ATTRIBUTE]):
        return STATUS_SCHEDULED
    if moment < str(item[END_AT_ATTRIBUTE]):
        return STATUS_ACTIVE
    return STATUS_ENDED


def event_is_editable(item: Mapping[str, Any], now_iso: Optional[str] = None) -> bool:
    return derive_event_status(item, now_iso) in EDITABLE_STATUSES


def require_editable(item: Mapping[str, Any], now_iso: Optional[str] = None) -> str:
    state = derive_event_status(item, now_iso)
    if state not in EDITABLE_STATUSES:
        raise AppError(
            ErrorCode.CONFLICT,
            f"A {state} event cannot be edited. Reopen a finalized event first, and a cancelled event is finished.",
            details={"subcode": "EVENT_STATE", "status": state},
        )
    return state


def require_cancellable(item: Mapping[str, Any], now_iso: Optional[str] = None) -> str:
    moment = now_iso if now_iso is not None else datetime.now(timezone.utc).isoformat()
    state = derive_event_status(item, moment)
    if state != STATUS_SCHEDULED or moment >= str(item[START_AT_ATTRIBUTE]):
        raise AppError(
            ErrorCode.CONFLICT,
            "Only an event that has not started can be cancelled. An event under way is finished by finalizing it.",
            details={"subcode": "EVENT_STATE", "status": state},
        )
    return state


def require_slots_writable(item: Mapping[str, Any], now_iso: Optional[str] = None) -> str:
    state = derive_event_status(item, now_iso)
    if state != STATUS_SCHEDULED:
        raise AppError(
            ErrorCode.CONFLICT,
            "Slots can only be changed while the event is scheduled. Once it has started, its slots stand as signed up.",
            details={"subcode": "EVENT_STATE", "status": state},
        )
    return state


def read_signup(show_and_sell_id: str, slot_id: str, profile_id: str) -> Optional[Dict[str, Any]]:
    response = tables.show_and_sells.get_item(
        Key={"pk": show_and_sell_pk(show_and_sell_id), "sk": signup_sk(slot_id, profile_id)}, ConsistentRead=True
    )
    item = response.get("Item")
    return dict(item) if isinstance(item, dict) else None


def require_signup_window(item: Mapping[str, Any], *, now_iso: Optional[str] = None) -> str:
    state = derive_event_status(item, now_iso)
    if state != STATUS_SCHEDULED:
        raise AppError(
            ErrorCode.CONFLICT,
            f"Signups close when the event starts. This event is {state}, so its slots are no longer places to take.",
            details={"subcode": "EVENT_STATE", "status": state},
        )
    return state


def slot_duration_minutes(slot_row: Mapping[str, Any]) -> int:
    start = datetime.fromisoformat(str(slot_row[START_AT_ATTRIBUTE]).replace("Z", "+00:00"))
    end = datetime.fromisoformat(str(slot_row[END_AT_ATTRIBUTE]).replace("Z", "+00:00"))
    return int((end - start).total_seconds() // 60)


def we_owe_disable_blocked(obligations: Iterable[Mapping[str, Any]]) -> bool:
    return any(str(row.get(STATUS_ATTRIBUTE) or "") == WE_OWE_STATUS_OPEN for row in obligations)


def read_show_and_sell(show_and_sell_id: str) -> Optional[Dict[str, Any]]:
    response = tables.show_and_sells.get_item(Key=event_metadata_key(show_and_sell_id), ConsistentRead=True)
    item = response.get("Item")
    return dict(item) if isinstance(item, dict) else None


def load_show_and_sell_or_not_found(show_and_sell_id: str) -> Dict[str, Any]:
    event = read_show_and_sell(show_and_sell_id)
    if event is None:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell not found")
    return event


def read_slot(show_and_sell_id: str, slot_id: str) -> Optional[Dict[str, Any]]:
    response = tables.show_and_sells.get_item(Key=slot_key(show_and_sell_id, slot_id), ConsistentRead=True)
    item = response.get("Item")
    return dict(item) if isinstance(item, dict) else None


def load_slot_or_not_found(show_and_sell_id: str, slot_id: str) -> Dict[str, Any]:
    slot = read_slot(show_and_sell_id, slot_id)
    if slot is None:
        raise AppError(ErrorCode.NOT_FOUND, "Slot not found for this Show & Sell")
    return slot


def load_events_by_ids(show_and_sell_ids: Iterable[str]) -> List[Dict[str, Any]]:
    ids = sorted({str(event_id) for event_id in show_and_sell_ids if event_id})
    if not ids:
        return []
    rows: List[Dict[str, Any]] = []
    batch_get_chunked(
        tables.show_and_sells.table_name,
        [event_metadata_key(event_id) for event_id in ids],
        rows.append,
        consistent_read=True,
    )
    events = [row for row in rows if row.get("entityType") == ENTITY_TYPE_EVENT]
    events.sort(
        key=lambda row: (
            str(row.get(START_AT_ATTRIBUTE) or ""),
            str(row.get(SHOW_AND_SELL_ID_ATTRIBUTE) or ""),
        )
    )
    return events


def _start_at_condition(
    names: Dict[str, str],
    values: Dict[str, Any],
    start_at: Optional[str],
    end_at: Optional[str],
) -> str:
    condition = "#unitCampaignId = :unitCampaignId"
    if start_at is not None and end_at is not None:
        names["#startAt"] = START_AT_ATTRIBUTE
        values[":startAt"] = start_at
        values[":endAt"] = end_at
        return f"{condition} AND #startAt BETWEEN :startAt AND :endAt"
    if start_at is not None:
        names["#startAt"] = START_AT_ATTRIBUTE
        values[":startAt"] = start_at
        return f"{condition} AND #startAt >= :startAt"
    if end_at is not None:
        names["#startAt"] = START_AT_ATTRIBUTE
        values[":endAt"] = end_at
        return f"{condition} AND #startAt <= :endAt"
    return condition


def _event_page_start_key(
    unit_campaign_id: str, cursor_start_at: Optional[str], cursor_pk: Optional[str]
) -> Optional[Dict[str, str]]:
    if cursor_start_at is None or cursor_pk is None:
        return None
    if not cursor_pk.startswith(f"{SHOW_AND_SELL_PK_PREFIX}#"):
        raise AppError(ErrorCode.INVALID_INPUT, "page.cursor is not a valid cursor")
    return {
        "unitCampaignId": unit_campaign_id,
        "startAt": cursor_start_at,
        "pk": cursor_pk,
        "sk": METADATA_SK,
    }


def _event_gsi_cursor(event_row: Mapping[str, Any], gsi_item: Mapping[str, Any]) -> List[str]:
    gsi_start = gsi_item.get(START_AT_ATTRIBUTE)
    gsi_pk = gsi_item.get("pk")
    return [
        str(gsi_start if gsi_start is not None else event_row.get(START_AT_ATTRIBUTE) or ""),
        str(gsi_pk if gsi_pk is not None else event_row.get("pk") or ""),
    ]


def _ordered_event_entries(items: Sequence[Mapping[str, Any]], seen: set[str]) -> List[Tuple[str, Mapping[str, Any]]]:
    entries: List[Tuple[str, Mapping[str, Any]]] = []
    for row in items:
        event_id = str(row.get(SHOW_AND_SELL_ID_ATTRIBUTE) or "")
        if not event_id or event_id in seen:
            continue
        seen.add(event_id)
        entries.append((event_id, row))
    return entries


def _collect_event_chunk(
    items: Sequence[Mapping[str, Any]],
    matched: List[Any],
    matched_cursors: List[List[str]],
    seen: set[str],
    limit: int,
    select: Optional[Callable[[Dict[str, Any]], Optional[Any]]],
) -> bool:
    offset = 0
    while offset < len(items):
        batch_size = min(100, max(limit + 1 - len(matched), 25))
        entries = _ordered_event_entries(items[offset : offset + batch_size], seen)
        offset += batch_size
        if not entries:
            continue
        fetched = {
            str(row[SHOW_AND_SELL_ID_ATTRIBUTE]): row
            for row in load_events_by_ids([event_id for event_id, _ in entries])
        }
        # Preserve GSI physical order and record the GSI entry key so tied startAt
        # rows and lagging-index reschedules cannot cause ExclusiveStartKey omissions.
        for event_id, gsi_item in entries:
            event_row = fetched.get(event_id)
            if event_row is None:
                continue
            selected = event_row if select is None else select(event_row)
            if selected is not None:
                matched.append(selected)
                matched_cursors.append(_event_gsi_cursor(event_row, gsi_item))
                if len(matched) > limit:
                    return True
    return False


def list_campaign_events_page(
    unit_campaign_id: str,
    *,
    limit: int,
    start_at: Optional[str] = None,
    end_at: Optional[str] = None,
    cursor_start_at: Optional[str] = None,
    cursor_pk: Optional[str] = None,
    select: Optional[Callable[[Dict[str, Any]], Optional[Any]]] = None,
    cursor_out: Optional[List[str]] = None,
) -> tuple[List[Any], bool]:
    names: Dict[str, str] = {"#unitCampaignId": UNIT_CAMPAIGN_ID_ATTRIBUTE, "#entityType": "entityType"}
    values: Dict[str, Any] = {":unitCampaignId": unit_campaign_id, ":eventType": ENTITY_TYPE_EVENT}
    kwargs: Dict[str, Any] = {
        "IndexName": "unitCampaignId-startAt-index",
        "KeyConditionExpression": _start_at_condition(names, values, start_at, end_at),
        "FilterExpression": "#entityType = :eventType",
        "ExpressionAttributeNames": names,
        "ExpressionAttributeValues": values,
    }
    start_key = _event_page_start_key(unit_campaign_id, cursor_start_at, cursor_pk)
    if start_key is not None:
        kwargs["ExclusiveStartKey"] = start_key
    matched: List[Any] = []
    matched_cursors: List[List[str]] = []
    seen: set[str] = set()
    method = getattr(tables.show_and_sells, "query")
    while True:
        remaining = limit + 1 - len(matched)
        kwargs["Limit"] = max(remaining * 4, 100)
        response = _call_with_retry(method, kwargs, "query")
        if _collect_event_chunk(response.get("Items", []), matched, matched_cursors, seen, limit, select):
            if cursor_out is not None and limit > 0:
                cursor_out[:] = matched_cursors[limit - 1]
            return matched[:limit], True
        last_evaluated_key = response.get("LastEvaluatedKey")
        if last_evaluated_key is None:
            return matched, False
        kwargs["ExclusiveStartKey"] = last_evaluated_key


def list_campaign_events(unit_campaign_id: str) -> List[Dict[str, Any]]:
    found = query_all_items(
        tables.show_and_sells,
        {
            "IndexName": "unitCampaignId-startAt-index",
            "KeyConditionExpression": "#unitCampaignId = :unitCampaignId",
            "ExpressionAttributeNames": {"#unitCampaignId": UNIT_CAMPAIGN_ID_ATTRIBUTE},
            "ExpressionAttributeValues": {":unitCampaignId": unit_campaign_id},
        },
    )
    return load_events_by_ids(
        str(row[SHOW_AND_SELL_ID_ATTRIBUTE]) for row in found if row.get(SHOW_AND_SELL_ID_ATTRIBUTE)
    )


def event_allocation_key(unit_campaign_id: str, product_id: str, show_and_sell_id: str) -> Dict[str, str]:
    return {
        "pk": inventory_models.inventory_pk(unit_campaign_id),
        "sk": inventory_models.allocation_sk(product_id, show_and_sell_id),
    }


def event_allocations(event: Mapping[str, Any]) -> List[Dict[str, Any]]:
    product_ids = normalize_product_ids(event.get(PRODUCT_IDS_ATTRIBUTE))
    if not product_ids:
        return []
    rows: List[Dict[str, Any]] = []
    batch_get_chunked(
        tables.inventory.table_name,
        [
            event_allocation_key(
                str(event[UNIT_CAMPAIGN_ID_ATTRIBUTE]), product_id, str(event[SHOW_AND_SELL_ID_ATTRIBUTE])
            )
            for product_id in product_ids
        ],
        rows.append,
        consistent_read=True,
    )
    return [row for row in rows if row.get("entityType") == ALLOCATION_ENTITY_TYPE]


def batch_event_allocations(events: Sequence[Mapping[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    keys: List[Dict[str, str]] = []
    for event in events:
        event_id = str(event[SHOW_AND_SELL_ID_ATTRIBUTE])
        unit_campaign_id = str(event[UNIT_CAMPAIGN_ID_ATTRIBUTE])
        grouped[event_id] = []
        for product_id in normalize_product_ids(event.get(PRODUCT_IDS_ATTRIBUTE)):
            keys.append(event_allocation_key(unit_campaign_id, product_id, event_id))
    if not keys:
        return grouped
    rows: List[Dict[str, Any]] = []
    batch_get_chunked(tables.inventory.table_name, keys, rows.append, consistent_read=True)
    for row in rows:
        if row.get("entityType") == ALLOCATION_ENTITY_TYPE:
            grouped[str(row[SHOW_AND_SELL_ID_ATTRIBUTE])].append(row)
    return grouped


def count_event_slots(show_and_sell_id: str) -> int:
    total = 0
    query_kwargs: Dict[str, Any] = {
        "KeyConditionExpression": "#pk = :pk AND begins_with(#sk, :prefix)",
        "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
        "ExpressionAttributeValues": {":pk": show_and_sell_pk(show_and_sell_id), ":prefix": f"{SLOT_SK_PREFIX}#"},
        "ConsistentRead": True,
        "Select": "COUNT",
    }
    while True:
        page = tables.show_and_sells.query(**query_kwargs)
        total += int(page.get("Count") or 0)
        last_key = page.get("LastEvaluatedKey")
        if not last_key:
            return total
        query_kwargs["ExclusiveStartKey"] = last_key


def backfill_event_slot_count(show_and_sell_id: str, slot_count: int, expected_version: int) -> bool:
    try:
        tables.show_and_sells.update_item(
            Key=event_metadata_key(show_and_sell_id),
            UpdateExpression="SET #slotCount = :slotCount",
            ConditionExpression="attribute_not_exists(#slotCount) AND #version = :expectedVersion",
            ExpressionAttributeNames={"#slotCount": SLOT_COUNT_ATTRIBUTE, "#version": VERSION_ATTRIBUTE},
            ExpressionAttributeValues={
                ":slotCount": max(0, int(slot_count)),
                ":expectedVersion": expected_version,
            },
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code", "") == "ConditionalCheckFailedException":
            return False
        raise
    return True


def query_partition_prefix_rows(
    table: Any,
    pk: str,
    sk_prefix: str,
    *,
    entity_type: Optional[str] = None,
) -> List[Dict[str, Any]]:
    rows = query_all_items(
        table,
        {
            "KeyConditionExpression": "#pk = :pk AND begins_with(#sk, :prefix)",
            "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
            "ExpressionAttributeValues": {":pk": pk, ":prefix": sk_prefix},
            "ConsistentRead": True,
        },
    )
    if entity_type is None:
        return rows
    return [dict(row) for row in rows if row.get("entityType") == entity_type]


def _partition_rows(show_and_sell_id: str, sk_prefix: str) -> List[Dict[str, Any]]:
    return query_partition_prefix_rows(
        tables.show_and_sells,
        show_and_sell_pk(show_and_sell_id),
        f"{sk_prefix}#",
    )


def event_slot_rows(show_and_sell_id: str) -> List[Dict[str, Any]]:
    return _partition_rows(show_and_sell_id, SLOT_SK_PREFIX)


def query_partition_prefix_rows_page(
    table: Any,
    pk: str,
    sk_prefix: str,
    *,
    limit: int,
    start_sk: Optional[str] = None,
    filter_expression: Optional[str] = None,
    expression_attribute_names: Optional[Dict[str, str]] = None,
    expression_attribute_values: Optional[Dict[str, Any]] = None,
    row_filter: Optional[Callable[[Dict[str, Any]], bool]] = None,
) -> tuple[List[Dict[str, Any]], bool]:
    start_key: Optional[Dict[str, str]] = None
    if start_sk is not None:
        if not start_sk.startswith(sk_prefix):
            raise AppError(ErrorCode.INVALID_INPUT, "page.cursor is not a valid cursor")
        start_key = {"pk": pk, "sk": start_sk}
    names: Dict[str, str] = {"#pk": "pk", "#sk": "sk"}
    values: Dict[str, Any] = {":pk": pk, ":prefix": sk_prefix}
    if expression_attribute_names:
        names.update(expression_attribute_names)
    if expression_attribute_values:
        values.update(expression_attribute_values)
    query_kwargs: Dict[str, Any] = {
        "KeyConditionExpression": "#pk = :pk AND begins_with(#sk, :prefix)",
        "ExpressionAttributeNames": names,
        "ExpressionAttributeValues": values,
        "ConsistentRead": True,
    }
    if filter_expression is not None:
        query_kwargs["FilterExpression"] = filter_expression
    return query_keyset_page(
        table,
        query_kwargs,
        limit=limit,
        start_key=start_key,
        row_filter=row_filter,
    )


def event_signup_rows(show_and_sell_id: str) -> List[Dict[str, Any]]:
    return _partition_rows(show_and_sell_id, SIGNUP_SK_PREFIX)


def event_signup_rows_page(
    show_and_sell_id: str,
    *,
    status: Optional[str] = None,
    limit: int,
    start_sk: Optional[str] = None,
) -> tuple[List[Dict[str, Any]], bool]:
    if status is not None:
        return query_partition_prefix_rows_page(
            tables.show_and_sells,
            show_and_sell_pk(show_and_sell_id),
            f"{SIGNUP_SK_PREFIX}#",
            limit=limit,
            start_sk=start_sk,
            filter_expression="#status = :status",
            expression_attribute_names={"#status": STATUS_ATTRIBUTE},
            expression_attribute_values={":status": status},
        )
    return query_partition_prefix_rows_page(
        tables.show_and_sells,
        show_and_sell_pk(show_and_sell_id),
        f"{SIGNUP_SK_PREFIX}#",
        limit=limit,
        start_sk=start_sk,
    )


def event_we_owe_rows(show_and_sell_id: str) -> List[Dict[str, Any]]:
    return [
        row
        for row in _partition_rows(show_and_sell_id, WE_OWE_SK_PREFIX)
        if WE_OWE_FULFILLMENT_SK_MARKER not in str(row.get("sk") or "")
    ]


def we_owe_fulfillment_rows(show_and_sell_id: str, we_owe_id: str) -> List[Dict[str, Any]]:
    return query_partition_prefix_rows(
        tables.show_and_sells,
        show_and_sell_pk(show_and_sell_id),
        f"{WE_OWE_SK_PREFIX}#{we_owe_id}{WE_OWE_FULFILLMENT_SK_MARKER}",
    )


def commitment_rows_page(
    profile_id: str,
    *,
    limit: int,
    start_sk: Optional[str] = None,
    include_cancelled: bool = False,
    campaign_ids: Optional[AbstractSet[str]] = None,
) -> tuple[List[Dict[str, Any]], bool]:
    row_filter = (
        None if campaign_ids is None else (lambda row: str(row.get(UNIT_CAMPAIGN_ID_ATTRIBUTE) or "") in campaign_ids)
    )
    if not include_cancelled:
        return query_partition_prefix_rows_page(
            tables.unit_campaigns,
            commitment_pk(profile_id),
            f"{COMMITMENT_SK_PREFIX}#",
            limit=limit,
            start_sk=start_sk,
            filter_expression="#status = :status",
            expression_attribute_names={"#status": STATUS_ATTRIBUTE},
            expression_attribute_values={":status": SIGNUP_ACTIVE},
            row_filter=row_filter,
        )
    return query_partition_prefix_rows_page(
        tables.unit_campaigns,
        commitment_pk(profile_id),
        f"{COMMITMENT_SK_PREFIX}#",
        limit=limit,
        start_sk=start_sk,
        row_filter=row_filter,
    )


def commitment_rows(profile_id: str, show_and_sell_id: Optional[str] = None) -> List[Dict[str, Any]]:
    rows = query_partition_prefix_rows(
        tables.unit_campaigns,
        commitment_pk(profile_id),
        f"{COMMITMENT_SK_PREFIX}#",
    )
    if show_and_sell_id is not None:
        rows = [row for row in rows if str(row.get(SHOW_AND_SELL_ID_ATTRIBUTE) or "") == show_and_sell_id]
    return rows


def active_commitments(profile_id: str, show_and_sell_id: str) -> List[Dict[str, Any]]:
    return [
        row
        for row in commitment_rows(profile_id, show_and_sell_id)
        if str(row.get(STATUS_ATTRIBUTE) or "") == SIGNUP_ACTIVE
    ]


def _slot_for(slots: Sequence[Mapping[str, Any]], signup: Mapping[str, Any]) -> Mapping[str, Any]:
    slot_id = str(signup.get(SLOT_ID_ATTRIBUTE) or "")
    for slot in slots:
        if str(slot.get(SLOT_ID_ATTRIBUTE) or "") == slot_id:
            return slot
    raise KeyError(f"signup names slot {slot_id!r}, which this event does not hold")


def read_commitment_guard(profile_id: str) -> Optional[Dict[str, Any]]:
    response = tables.unit_campaigns.get_item(Key=commitment_guard_key(profile_id), ConsistentRead=True)
    item = response.get("Item")
    return dict(item) if isinstance(item, dict) else None


def open_allocations(event: Mapping[str, Any]) -> List[Dict[str, Any]]:
    return [row for row in event_allocations(event) if str(row.get(STATUS_ATTRIBUTE) or "") == ALLOCATION_OPEN]


def active_signups(show_and_sell_id: str) -> List[Dict[str, Any]]:
    return [row for row in event_signup_rows(show_and_sell_id) if str(row.get(STATUS_ATTRIBUTE)) == SIGNUP_ACTIVE]


def slots_holding_signups(show_and_sell_id: str) -> List[Dict[str, Any]]:
    return [row for row in event_slot_rows(show_and_sell_id) if int(row.get(ACTIVE_SIGNUP_COUNT_ATTRIBUTE) or 0) > 0]


def put_show_and_sell_action(item: Mapping[str, Any]) -> Tuple[str, Dict[str, Any]]:
    return put_new_item_action(tables.show_and_sells.table_name, item, encoder=wire_item)


def update_event_settings_action(
    *,
    show_and_sell_id: str,
    expected_version: int,
    changes: Mapping[str, Any],
    updated_by_account_id: str,
    updated_at: str,
) -> Tuple[str, Dict[str, Any]]:
    sets: Dict[str, Any] = {
        **dict(changes),
        VERSION_ATTRIBUTE: expected_version + 1,
        UPDATED_BY_ATTRIBUTE: updated_by_account_id,
        UPDATED_AT_ATTRIBUTE: updated_at,
    }
    return versioned_update_action(
        tables.show_and_sells.table_name,
        event_metadata_key(show_and_sell_id),
        expected_version=expected_version,
        sets=sets,
    )


def reopen_event_action(
    *,
    show_and_sell_id: str,
    expected_version: int,
    updated_by_account_id: str,
    updated_at: str,
) -> Tuple[str, Dict[str, Any]]:
    return versioned_update_action(
        tables.show_and_sells.table_name,
        event_metadata_key(show_and_sell_id),
        expected_version=expected_version,
        sets={
            STATUS_ATTRIBUTE: STATUS_REOPENED,
            VERSION_ATTRIBUTE: expected_version + 1,
            UPDATED_BY_ATTRIBUTE: updated_by_account_id,
            UPDATED_AT_ATTRIBUTE: updated_at,
        },
        removes=(APPROVED_FINALIZATION_ID_ATTRIBUTE,),
        extra_conditions=((":finalizedCondition", "#status = :finalizedCondition", STATUS_FINALIZED),),
    )


def update_rounding_draft_action(
    *,
    show_and_sell_id: str,
    expected_version: int,
    draft: Mapping[str, int],
    updated_by_account_id: str,
    updated_at: str,
) -> Tuple[str, Dict[str, Any]]:
    if not draft:
        return versioned_update_action(
            tables.show_and_sells.table_name,
            event_metadata_key(show_and_sell_id),
            expected_version=expected_version,
            sets={
                VERSION_ATTRIBUTE: expected_version + 1,
                UPDATED_BY_ATTRIBUTE: updated_by_account_id,
                UPDATED_AT_ATTRIBUTE: updated_at,
            },
            removes=(ROUNDING_DRAFT_ATTRIBUTE,),
        )
    return versioned_update_action(
        tables.show_and_sells.table_name,
        event_metadata_key(show_and_sell_id),
        expected_version=expected_version,
        sets={
            ROUNDING_DRAFT_ATTRIBUTE: dict(draft),
            VERSION_ATTRIBUTE: expected_version + 1,
            UPDATED_BY_ATTRIBUTE: updated_by_account_id,
            UPDATED_AT_ATTRIBUTE: updated_at,
        },
    )


def cancel_event_action(
    *,
    show_and_sell_id: str,
    expected_version: int,
    cancelled_by_account_id: str,
    cancelled_at: str,
    reason: str,
) -> Tuple[str, Dict[str, Any]]:
    sets: Dict[str, Any] = {
        STATUS_ATTRIBUTE: STATUS_CANCELLED,
        VERSION_ATTRIBUTE: expected_version + 1,
        UPDATED_BY_ATTRIBUTE: cancelled_by_account_id,
        UPDATED_AT_ATTRIBUTE: cancelled_at,
        CANCELLED_BY_ATTRIBUTE: cancelled_by_account_id,
        CANCELLED_AT_ATTRIBUTE: cancelled_at,
        CANCELLATION_REASON_ATTRIBUTE: reason,
    }
    return versioned_update_action(
        tables.show_and_sells.table_name,
        event_metadata_key(show_and_sell_id),
        expected_version=expected_version,
        sets=sets,
        extra_conditions=((":stateCondition", "#status = :stateCondition", STATUS_SCHEDULED),),
    )


def cancel_allocation_action(
    *,
    allocation: Mapping[str, Any],
    released_total: int,
    updated_at: str,
) -> Tuple[str, Dict[str, Any]]:
    require_allocation_transition(allocation.get(STATUS_ATTRIBUTE), ALLOCATION_CANCELLED)
    return versioned_update_action(
        tables.inventory.table_name,
        {"pk": str(allocation["pk"]), "sk": str(allocation["sk"])},
        expected_version=normalize_required_version(allocation.get(VERSION_ATTRIBUTE, 1)),
        sets={
            VERSION_ATTRIBUTE: normalize_required_version(allocation.get(VERSION_ATTRIBUTE, 1)) + 1,
            RELEASED_QTY: released_total,
            REMAINING_QTY: 0,
            STATUS_ATTRIBUTE: ALLOCATION_CANCELLED,
            UPDATED_AT_ATTRIBUTE: updated_at,
        },
        extra_conditions=((":closedCondition", "#status <> :closedCondition", ALLOCATION_CANCELLED),),
    )


def release_allocation_action(
    *,
    allocation: Mapping[str, Any],
    released_total: int,
    updated_at: str,
) -> Tuple[str, Dict[str, Any]]:
    require_allocation_transition(allocation.get(STATUS_ATTRIBUTE), ALLOCATION_RELEASED)
    return versioned_update_action(
        tables.inventory.table_name,
        {"pk": str(allocation["pk"]), "sk": str(allocation["sk"])},
        expected_version=normalize_required_version(allocation.get(VERSION_ATTRIBUTE, 1)),
        sets={
            VERSION_ATTRIBUTE: normalize_required_version(allocation.get(VERSION_ATTRIBUTE, 1)) + 1,
            RELEASED_QTY: released_total,
            REMAINING_QTY: 0,
            STATUS_ATTRIBUTE: ALLOCATION_RELEASED,
            UPDATED_AT_ATTRIBUTE: updated_at,
        },
        extra_conditions=((":openCondition", "#status = :openCondition", ALLOCATION_OPEN),),
    )


def re_finalize_allocation_action(
    *,
    allocation: Mapping[str, Any],
    allocated_qty: int,
    sold_qty: int,
    released_total: int,
    updated_at: str,
) -> Tuple[str, Dict[str, Any]]:
    current_version = normalize_required_version(allocation.get(VERSION_ATTRIBUTE, 1))
    return versioned_update_action(
        tables.inventory.table_name,
        {"pk": str(allocation["pk"]), "sk": str(allocation["sk"])},
        expected_version=current_version,
        sets={
            ALLOCATED_QTY: allocated_qty,
            SOLD_QTY: sold_qty,
            RELEASED_QTY: released_total,
            REMAINING_QTY: 0,
            VERSION_ATTRIBUTE: current_version + 1,
            UPDATED_AT_ATTRIBUTE: updated_at,
        },
        extra_conditions=((":releasedCondition", "#status = :releasedCondition", ALLOCATION_RELEASED),),
    )


def event_release_movement_action(
    *,
    event: Mapping[str, Any],
    allocation: Mapping[str, Any],
    released_qty: int,
    actor_account_id: str,
    occurred_at: str,
    idempotency_key: str,
) -> Tuple[str, Dict[str, Any]]:
    item = inventory_models.build_inventory_movement_item(
        movement_id=inventory_models.new_inventory_movement_id(),
        unit_campaign_id=str(event[UNIT_CAMPAIGN_ID_ATTRIBUTE]),
        product_id=str(allocation[PRODUCT_ID_ATTRIBUTE]),
        movement_type=inventory_models.EVENT_RELEASE,
        actor_account_id=actor_account_id,
        occurred_at=occurred_at,
        idempotency_key=idempotency_key,
        assigned_delta=-abs(released_qty),
        show_and_sell_id=str(event[SHOW_AND_SELL_ID_ATTRIBUTE]),
    )
    return inventory_models.put_inventory_movement_action(item)


def put_allocation_action(allocation: Mapping[str, Any]) -> Tuple[str, Dict[str, Any]]:
    return put_new_item_action(tables.inventory.table_name, allocation, encoder=wire_item)


def assignment_allocation_action(
    *,
    allocation: Mapping[str, Any],
    allocated_qty: int,
    remaining_qty: int,
    updated_at: str,
) -> Tuple[str, Dict[str, Any]]:
    current_version = normalize_required_version(allocation.get(VERSION_ATTRIBUTE, 1))
    return versioned_update_action(
        tables.inventory.table_name,
        {"pk": str(allocation["pk"]), "sk": str(allocation["sk"])},
        expected_version=current_version,
        sets={
            ALLOCATED_QTY: allocated_qty,
            REMAINING_QTY: remaining_qty,
            VERSION_ATTRIBUTE: current_version + 1,
            UPDATED_AT_ATTRIBUTE: updated_at,
        },
        extra_conditions=((":guardTarget", "soldQty <= :guardTarget", allocated_qty),),
    )


def event_assignment_movement_action(
    *,
    event: Mapping[str, Any],
    product_id: str,
    movement_type: str,
    assigned_delta: int,
    inventory_version: Optional[int] = None,
    actor_account_id: str,
    occurred_at: str,
    idempotency_key: str,
) -> Tuple[str, Dict[str, Any]]:
    item = inventory_models.build_inventory_movement_item(
        movement_id=inventory_models.new_inventory_movement_id(),
        unit_campaign_id=str(event[UNIT_CAMPAIGN_ID_ATTRIBUTE]),
        product_id=product_id,
        movement_type=movement_type,
        actor_account_id=actor_account_id,
        occurred_at=occurred_at,
        idempotency_key=idempotency_key,
        assigned_delta=assigned_delta,
        show_and_sell_id=str(event[SHOW_AND_SELL_ID_ATTRIBUTE]),
        inventory_version=inventory_version,
    )
    return inventory_models.put_inventory_movement_action(item)


def assignment_event_action(
    *,
    show_and_sell_id: str,
    expected_version: int,
    product_ids: Sequence[str],
    updated_by_account_id: str,
    updated_at: str,
) -> Tuple[str, Dict[str, Any]]:
    return versioned_update_action(
        tables.show_and_sells.table_name,
        event_metadata_key(show_and_sell_id),
        expected_version=expected_version,
        sets={
            PRODUCT_IDS_ATTRIBUTE: list(product_ids),
            VERSION_ATTRIBUTE: expected_version + 1,
            UPDATED_BY_ATTRIBUTE: updated_by_account_id,
            UPDATED_AT_ATTRIBUTE: updated_at,
        },
    )


def assignment_draft_action(
    *,
    show_and_sell_id: str,
    expected_version: int,
    product_ids: Sequence[str],
    draft: Mapping[str, int],
    updated_by_account_id: str,
    updated_at: str,
) -> Tuple[str, Dict[str, Any]]:
    return versioned_update_action(
        tables.show_and_sells.table_name,
        event_metadata_key(show_and_sell_id),
        expected_version=expected_version,
        sets={
            PRODUCT_IDS_ATTRIBUTE: list(product_ids),
            ALLOCATION_DRAFT_ATTRIBUTE: dict(draft),
            VERSION_ATTRIBUTE: expected_version + 1,
            UPDATED_BY_ATTRIBUTE: updated_by_account_id,
            UPDATED_AT_ATTRIBUTE: updated_at,
        },
    )


def put_signup_action(*, item: Mapping[str, Any]) -> Tuple[str, Dict[str, Any]]:
    return put_new_item_action(tables.show_and_sells.table_name, item, encoder=wire_item)


def zero_slot_counter_action(
    *,
    show_and_sell_id: str,
    slot_id: str,
    expected_version: int,
    updated_at: str,
) -> Tuple[str, Dict[str, Any]]:
    return versioned_update_action(
        tables.show_and_sells.table_name,
        slot_key(show_and_sell_id, slot_id),
        expected_version=expected_version,
        sets={
            ACTIVE_SIGNUP_COUNT_ATTRIBUTE: 0,
            VERSION_ATTRIBUTE: expected_version + 1,
            UPDATED_AT_ATTRIBUTE: updated_at,
        },
    )


def cancel_signup_action(
    *,
    show_and_sell_id: str,
    slot_id: str,
    profile_id: str,
    expected_version: int,
    new_version: int,
    updated_at: str,
) -> Tuple[str, Dict[str, Any]]:
    return versioned_update_action(
        tables.show_and_sells.table_name,
        {"pk": show_and_sell_pk(show_and_sell_id), "sk": signup_sk(slot_id, profile_id)},
        expected_version=expected_version,
        sets={
            STATUS_ATTRIBUTE: SIGNUP_CANCELLED,
            VERSION_ATTRIBUTE: new_version,
            UPDATED_AT_ATTRIBUTE: updated_at,
        },
        extra_conditions=((":cancelledCondition", "#status <> :cancelledCondition", SIGNUP_CANCELLED),),
    )


def require_signup_transition(current: Any, target: Any) -> None:
    from_status = str(current or "")
    to_status = str(target or "")
    if from_status not in SIGNUP_TRANSITIONS or to_status not in SIGNUP_TRANSITIONS[from_status]:
        raise invalid_input(STATUS_ATTRIBUTE, f"cannot move a signup or commitment from {from_status} to {to_status}")


def commitment_pk(profile_id: str) -> str:
    return str(ensure_profile_id(profile_id))


def commitment_sk(start_at: str, unit_campaign_id: str, slot_id: str) -> str:
    return f"{COMMITMENT_SK_PREFIX}#{start_at}#{unit_campaign_id}#{slot_id}"


def commitment_key(profile_id: str, start_at: str, unit_campaign_id: str, slot_id: str) -> Dict[str, str]:
    return {"pk": commitment_pk(profile_id), "sk": commitment_sk(start_at, unit_campaign_id, slot_id)}


def commitment_guard_key(profile_id: str) -> Dict[str, str]:
    return {"pk": commitment_pk(profile_id), "sk": COMMITMENT_GUARD_SK}


def cancel_commitment_action(
    *,
    commitment: Mapping[str, Any],
    new_version: int,
    updated_at: str,
) -> Tuple[str, Dict[str, Any]]:
    require_signup_transition(commitment.get(STATUS_ATTRIBUTE), SIGNUP_CANCELLED)
    return versioned_update_action(
        tables.unit_campaigns.table_name,
        {"pk": str(commitment["pk"]), "sk": str(commitment["sk"])},
        expected_version=normalize_required_version(commitment.get(VERSION_ATTRIBUTE, 1)),
        sets={
            STATUS_ATTRIBUTE: SIGNUP_CANCELLED,
            VERSION_ATTRIBUTE: new_version,
            UPDATED_AT_ATTRIBUTE: updated_at,
        },
        extra_conditions=((":cancelledCondition", "#status <> :cancelledCondition", SIGNUP_CANCELLED),),
    )


def move_commitment_action(
    *,
    commitment: Mapping[str, Any],
) -> Tuple[str, Dict[str, Any]]:
    return (
        "Delete",
        {
            "TableName": tables.unit_campaigns.table_name,
            "Key": wire_key({"pk": str(commitment["pk"]), "sk": str(commitment["sk"])}),
            "ConditionExpression": "attribute_exists(#pk) AND #version = :expectedVersion",
            "ExpressionAttributeNames": {"#pk": "pk", "#version": VERSION_ATTRIBUTE},
            "ExpressionAttributeValues": wire_item(
                {":expectedVersion": normalize_required_version(commitment.get(VERSION_ATTRIBUTE, 1))}
            ),
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def put_commitment_action(*, item: Mapping[str, Any]) -> Tuple[str, Dict[str, Any]]:
    return put_new_item_action(tables.unit_campaigns.table_name, item, encoder=wire_item)


def bump_commitment_guard_action(
    *,
    profile_id: str,
    updated_at: str,
    expected_commitment_version: Optional[int] = None,
) -> Tuple[str, Dict[str, Any]]:
    if expected_commitment_version is None:
        condition = "attribute_exists(#pk) AND attribute_exists(#commitmentVersion)"
        values: Dict[str, Any] = {":one": 1, ":updatedAt": updated_at}
    else:
        condition = "attribute_exists(#pk) AND #commitmentVersion = :expectedCommitmentVersion"
        values = {
            ":one": 1,
            ":updatedAt": updated_at,
            ":expectedCommitmentVersion": normalize_required_version(expected_commitment_version),
        }
    return (
        "Update",
        {
            "TableName": tables.unit_campaigns.table_name,
            "Key": wire_key(commitment_guard_key(profile_id)),
            "UpdateExpression": "SET #commitmentVersion = #commitmentVersion + :one, #updatedAt = :updatedAt",
            "ConditionExpression": condition,
            "ExpressionAttributeNames": {
                "#commitmentVersion": "commitmentVersion",
                "#updatedAt": UPDATED_AT_ATTRIBUTE,
                "#pk": "pk",
            },
            "ExpressionAttributeValues": wire_item(values),
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def slot_bounds_violations(event: Mapping[str, Any], start_at: str, end_at: str) -> List[str]:
    problems: List[str] = []
    event_start = str(event.get(START_AT_ATTRIBUTE) or "")
    event_end = str(event.get(END_AT_ATTRIBUTE) or "")
    if event_start and start_at < event_start:
        problems.append("the slot starts before the event starts")
    if event_end and end_at > event_end:
        problems.append("the slot ends after the event ends")
    return problems


def build_show_and_sell_slot_item(
    *,
    event: Mapping[str, Any],
    slot_id: Any,
    start_at: Any,
    end_at: Any,
    capacity: Any,
    now_iso: Any,
    label: Any = None,
    active_signup_count: Any = 0,
    version: Any = 1,
) -> Dict[str, Any]:
    event_id = normalize_event_id(event.get(SHOW_AND_SELL_ID_ATTRIBUTE))
    sid = normalize_slot_id(slot_id)
    start, end = normalize_interval(start_at, end_at)
    stamp = normalize_moment(now_iso, UPDATED_AT_ATTRIBUTE)
    item: Dict[str, Any] = {
        "pk": show_and_sell_pk(event_id),
        "sk": slot_sk(sid),
        "entityType": ENTITY_TYPE_SLOT,
        SHOW_AND_SELL_ID_ATTRIBUTE: event_id,
        SLOT_ID_ATTRIBUTE: sid,
        LABEL_ATTRIBUTE: normalize_label(label),
        START_AT_ATTRIBUTE: start,
        END_AT_ATTRIBUTE: end,
        CAPACITY_ATTRIBUTE: normalize_capacity(capacity),
        ACTIVE_SIGNUP_COUNT_ATTRIBUTE: normalize_active_count(active_signup_count),
        VERSION_ATTRIBUTE: normalize_required_version(version),
        CREATED_AT_ATTRIBUTE: stamp,
        UPDATED_AT_ATTRIBUTE: stamp,
    }
    violations = slot_invariant_violations(item, event)
    if violations:
        raise invalid_input(SLOT_ID_ATTRIBUTE, f"would break the slot invariants: {'; '.join(violations)}")
    return item


def _entity_row_shape_violations(item: Mapping[str, Any], entity_type: str, declared: AbstractSet[str]) -> List[str]:
    problems: List[str] = []
    if str(item.get("entityType") or "") != entity_type:
        problems.append(f"entityType is not {entity_type}")
    extra = set(item) - declared
    if extra:
        problems.append(f"attributes the model leaves out: {', '.join(sorted(extra))}")
    missing = declared - set(item)
    if missing:
        problems.append(f"missing attributes: {', '.join(sorted(missing))}")
    return problems


def _is_count(value: Any) -> TypeGuard[int | Decimal]:
    return not isinstance(value, bool) and isinstance(value, (int, Decimal))


def _counter_violations(item: Mapping[str, Any], attribute: str) -> List[str]:
    value = item.get(attribute)
    if not _is_count(value):
        return [f"{attribute} must be an integer"]
    if int(value) < 0:
        return [f"{attribute} must not be negative"]
    return []


def _capacity_violations(item: Mapping[str, Any]) -> List[str]:
    capacity = item.get(CAPACITY_ATTRIBUTE)
    if not _is_count(capacity):
        return ["capacity must be an integer"]
    if not MIN_SLOT_CAPACITY <= int(capacity) <= MAX_SLOT_CAPACITY:
        return [f"capacity must be between {MIN_SLOT_CAPACITY} and {MAX_SLOT_CAPACITY}"]
    return []


def _counter_within_capacity_violations(item: Mapping[str, Any]) -> List[str]:
    count = item.get(ACTIVE_SIGNUP_COUNT_ATTRIBUTE)
    capacity = item.get(CAPACITY_ATTRIBUTE)
    if _is_count(count) and _is_count(capacity) and int(count) > int(capacity):
        return ["activeSignupCount exceeds capacity"]
    return []


def slot_invariant_violations(item: Mapping[str, Any], event: Optional[Mapping[str, Any]] = None) -> List[str]:
    problems = _entity_row_shape_violations(item, ENTITY_TYPE_SLOT, SLOT_ROW_ATTRIBUTES)
    problems += _interval_violations(item) + _capacity_violations(item)
    problems += _counter_violations(item, ACTIVE_SIGNUP_COUNT_ATTRIBUTE)
    problems += _counter_within_capacity_violations(item)
    if event is None:
        return problems
    start = str(item.get(START_AT_ATTRIBUTE) or "")
    end = str(item.get(END_AT_ATTRIBUTE) or "")
    if start and end:
        problems += slot_bounds_violations(event, start, end)
    return problems


def normalize_signup_status(value: Any, field: str = STATUS_ATTRIBUTE) -> str:
    text = normalize_required_text(value, field, 32).upper()
    if text not in {SIGNUP_ACTIVE, SIGNUP_CANCELLED}:
        raise invalid_input(field, f"must be one of {SIGNUP_ACTIVE}, {SIGNUP_CANCELLED}")
    return text


def build_show_and_sell_signup_item(
    *,
    event: Mapping[str, Any],
    slot_id: Any,
    profile_id: Any,
    campaign_id: Any,
    signed_up_by_account_id: Any,
    now_iso: Any,
    status: Any = SIGNUP_ACTIVE,
    actual_minutes: Any = 0,
    confirmed_by_account_id: Any = None,
    confirmed_at: Any = None,
    version: Any = 1,
) -> Dict[str, Any]:
    event_id = normalize_event_id(event.get(SHOW_AND_SELL_ID_ATTRIBUTE))
    sid = normalize_slot_id(slot_id)
    profile = str(ensure_profile_id(normalize_event_id(profile_id, PROFILE_ID_ATTRIBUTE)))
    campaign = normalize_event_id(
        ensure_campaign_id(normalize_event_id(campaign_id, CAMPAIGN_ID_ATTRIBUTE, MAX_CAMPAIGN_ID_LENGTH)),
        CAMPAIGN_ID_ATTRIBUTE,
        MAX_CAMPAIGN_ID_LENGTH,
    )
    stamp = normalize_moment(now_iso, UPDATED_AT_ATTRIBUTE)
    item: Dict[str, Any] = {
        "pk": show_and_sell_pk(event_id),
        "sk": signup_sk(sid, profile),
        "entityType": ENTITY_TYPE_SIGNUP,
        SHOW_AND_SELL_ID_ATTRIBUTE: event_id,
        SLOT_ID_ATTRIBUTE: sid,
        PROFILE_ID_ATTRIBUTE: profile,
        UNIT_CAMPAIGN_ID_ATTRIBUTE: normalize_event_id(
            event.get(UNIT_CAMPAIGN_ID_ATTRIBUTE), UNIT_CAMPAIGN_ID_ATTRIBUTE
        ),
        CAMPAIGN_ID_ATTRIBUTE: campaign,
        STATUS_ATTRIBUTE: normalize_signup_status(status),
        ACTUAL_MINUTES_ATTRIBUTE: normalize_actual_minutes(actual_minutes),
        SIGNED_UP_BY_ATTRIBUTE: normalize_event_id(signed_up_by_account_id, SIGNED_UP_BY_ATTRIBUTE),
        CONFIRMED_BY_ATTRIBUTE: (
            None
            if confirmed_by_account_id is None
            else normalize_event_id(confirmed_by_account_id, CONFIRMED_BY_ATTRIBUTE)
        ),
        CONFIRMED_AT_ATTRIBUTE: None
        if confirmed_at is None
        else normalize_moment(confirmed_at, CONFIRMED_AT_ATTRIBUTE),
        VERSION_ATTRIBUTE: normalize_required_version(version),
        CREATED_AT_ATTRIBUTE: stamp,
        UPDATED_AT_ATTRIBUTE: stamp,
    }
    violations = signup_invariant_violations(item)
    if violations:
        raise invalid_input(SLOT_ID_ATTRIBUTE, f"would break the signup invariants: {'; '.join(violations)}")
    return item


def _signup_status_violations(item: Mapping[str, Any]) -> List[str]:
    if str(item.get(STATUS_ATTRIBUTE) or "") in {SIGNUP_ACTIVE, SIGNUP_CANCELLED}:
        return []
    return [f"status is not one of {SIGNUP_ACTIVE}, {SIGNUP_CANCELLED}"]


def signup_invariant_violations(item: Mapping[str, Any]) -> List[str]:
    problems = _entity_row_shape_violations(item, ENTITY_TYPE_SIGNUP, SIGNUP_ROW_ATTRIBUTES)
    problems += _signup_status_violations(item) + _counter_violations(item, ACTUAL_MINUTES_ATTRIBUTE)
    if item.get(CONFIRMED_AT_ATTRIBUTE) is not None and not item.get(CONFIRMED_BY_ATTRIBUTE):
        problems.append("confirmed work requires confirmedByAccountId")
    return problems


def build_scout_commitment_item(
    *,
    profile_id: Any,
    unit_campaign_id: Any,
    show_and_sell_id: Any,
    slot_id: Any,
    start_at: Any,
    end_at: Any,
    now_iso: Any,
    version: Any,
    status: Any = SIGNUP_ACTIVE,
) -> Dict[str, Any]:
    start, end = normalize_interval(start_at, end_at)
    stamp = normalize_moment(now_iso, UPDATED_AT_ATTRIBUTE)
    sid = normalize_slot_id(slot_id)
    profile = str(ensure_profile_id(normalize_event_id(profile_id, PROFILE_ID_ATTRIBUTE)))
    item: Dict[str, Any] = {
        "pk": commitment_pk(profile),
        "sk": commitment_sk(start, normalize_event_id(unit_campaign_id, UNIT_CAMPAIGN_ID_ATTRIBUTE), sid),
        "entityType": ENTITY_TYPE_COMMITMENT,
        PROFILE_ID_ATTRIBUTE: profile,
        UNIT_CAMPAIGN_ID_ATTRIBUTE: normalize_event_id(unit_campaign_id, UNIT_CAMPAIGN_ID_ATTRIBUTE),
        COMMITMENT_ID_ATTRIBUTE: signup_sk(sid, profile),
        SHOW_AND_SELL_ID_ATTRIBUTE: normalize_event_id(show_and_sell_id),
        SLOT_ID_ATTRIBUTE: sid,
        START_AT_ATTRIBUTE: start,
        END_AT_ATTRIBUTE: end,
        STATUS_ATTRIBUTE: normalize_signup_status(status),
        VERSION_ATTRIBUTE: normalize_required_version(version),
        CREATED_AT_ATTRIBUTE: stamp,
        UPDATED_AT_ATTRIBUTE: stamp,
    }
    return item


def commitment_invariant_violations(item: Mapping[str, Any]) -> List[str]:
    return (
        _entity_row_shape_violations(item, ENTITY_TYPE_COMMITMENT, COMMITMENT_ROW_ATTRIBUTES)
        + _interval_violations(item)
        + _signup_status_violations(item)
    )


def build_commitment_guard_item(*, profile_id: Any, commitment_version: Any, now_iso: Any) -> Dict[str, Any]:
    stamp = normalize_moment(now_iso, UPDATED_AT_ATTRIBUTE)
    profile = normalize_event_id(profile_id, PROFILE_ID_ATTRIBUTE)
    return {
        "pk": commitment_pk(profile),
        "sk": COMMITMENT_GUARD_SK,
        "entityType": ENTITY_TYPE_COMMITMENT_GUARD,
        PROFILE_ID_ATTRIBUTE: profile,
        COMMITMENT_VERSION_ATTRIBUTE: normalize_required_version(commitment_version, COMMITMENT_VERSION_ATTRIBUTE),
        UPDATED_AT_ATTRIBUTE: stamp,
    }


def put_slot_action(item: Mapping[str, Any]) -> Tuple[str, Dict[str, Any]]:
    return put_new_item_action(tables.show_and_sells.table_name, item, encoder=wire_item)


def update_slot_action(
    *,
    show_and_sell_id: str,
    slot_id: str,
    expected_version: int,
    label: Optional[str],
    start_at: str,
    end_at: str,
    capacity: int,
    updated_at: str,
) -> Tuple[str, Dict[str, Any]]:
    return versioned_update_action(
        tables.show_and_sells.table_name,
        slot_key(show_and_sell_id, slot_id),
        expected_version=expected_version,
        sets={
            LABEL_ATTRIBUTE: label,
            START_AT_ATTRIBUTE: start_at,
            END_AT_ATTRIBUTE: end_at,
            CAPACITY_ATTRIBUTE: capacity,
            VERSION_ATTRIBUTE: expected_version + 1,
            UPDATED_AT_ATTRIBUTE: updated_at,
        },
        extra_conditions=((":roomCondition", "#activeSignupCount <= :roomCondition", capacity),),
    )


def delete_slot_action(
    *,
    show_and_sell_id: str,
    slot_id: str,
    expected_version: int,
) -> Tuple[str, Dict[str, Any]]:
    return (
        "Delete",
        {
            "TableName": tables.show_and_sells.table_name,
            "Key": wire_key(slot_key(show_and_sell_id, slot_id)),
            "ConditionExpression": (
                "attribute_exists(#pk) AND #version = :expectedVersion AND #activeSignupCount = :zeroCondition"
            ),
            "ExpressionAttributeNames": {
                "#pk": "pk",
                "#version": VERSION_ATTRIBUTE,
                "#activeSignupCount": ACTIVE_SIGNUP_COUNT_ATTRIBUTE,
            },
            "ExpressionAttributeValues": wire_item({":expectedVersion": expected_version, ":zeroCondition": 0}),
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def bump_event_version_action(
    *,
    show_and_sell_id: str,
    expected_version: int,
    updated_by_account_id: str,
    updated_at: str,
    slot_count: Optional[int] = None,
) -> Tuple[str, Dict[str, Any]]:
    sets: Dict[str, Any] = {
        VERSION_ATTRIBUTE: expected_version + 1,
        UPDATED_BY_ATTRIBUTE: updated_by_account_id,
        UPDATED_AT_ATTRIBUTE: updated_at,
    }
    if slot_count is not None:
        sets[SLOT_COUNT_ATTRIBUTE] = max(0, int(slot_count))
    return versioned_update_action(
        tables.show_and_sells.table_name,
        event_metadata_key(show_and_sell_id),
        expected_version=expected_version,
        sets=sets,
        extra_conditions=((":stateCondition", "#status = :stateCondition", STATUS_SCHEDULED),),
    )


def active_slot_signups(signups: Sequence[Mapping[str, Any]], slot_id: str) -> List[Mapping[str, Any]]:
    return [
        signup
        for signup in signups
        if str(signup.get(SLOT_ID_ATTRIBUTE) or "") == slot_id
        and str(signup.get(STATUS_ATTRIBUTE) or "") == SIGNUP_ACTIVE
    ]


def active_signup_profiles(signups: Sequence[Mapping[str, Any]], slot_id: str) -> List[str]:
    return sorted({str(signup.get(PROFILE_ID_ATTRIBUTE) or "") for signup in active_slot_signups(signups, slot_id)})


def active_commitment_for(
    commitments: Sequence[Mapping[str, Any]], show_and_sell_id: str, slot_id: str
) -> Optional[Dict[str, Any]]:
    for row in commitments:
        if (
            str(row.get(STATUS_ATTRIBUTE) or "") == SIGNUP_ACTIVE
            and str(row.get(SHOW_AND_SELL_ID_ATTRIBUTE) or "") == show_and_sell_id
            and str(row.get(SLOT_ID_ATTRIBUTE) or "") == slot_id
        ):
            return dict(row)
    return None


def slot_commitment_state(
    *,
    show_and_sell_id: str,
    slot_id: str,
    signups: Sequence[Mapping[str, Any]],
    commitments_by_profile: Mapping[str, Sequence[Mapping[str, Any]]],
) -> Tuple[List[Tuple[str, Dict[str, Any]]], List[str]]:
    pairs: List[Tuple[str, Dict[str, Any]]] = []
    violations: List[str] = []
    for profile_id in active_signup_profiles(signups, slot_id):
        projection = active_commitment_for(commitments_by_profile.get(profile_id, ()), show_and_sell_id, slot_id)
        if projection is None:
            violations.append(f"Scout {profile_id} holds a signup on this slot with no ACTIVE commitment row")
        else:
            pairs.append((profile_id, projection))
    return pairs, violations


def _overlapped_sibling_slot(
    *,
    signups: Sequence[Mapping[str, Any]],
    slot_by_id: Mapping[str, Mapping[str, Any]],
    profile_id: str,
    slot_id: str,
    start_at: str,
    end_at: str,
) -> Optional[str]:
    for signup in signups:
        sibling_id = str(signup.get(SLOT_ID_ATTRIBUTE) or "")
        sibling = slot_by_id.get(sibling_id)
        if (
            sibling_id != slot_id
            and str(signup.get(PROFILE_ID_ATTRIBUTE) or "") == profile_id
            and str(signup.get(STATUS_ATTRIBUTE) or "") == SIGNUP_ACTIVE
            and sibling is not None
            and intervals_overlap(start_at, end_at, str(sibling[START_AT_ATTRIBUTE]), str(sibling[END_AT_ATTRIBUTE]))
        ):
            return sibling_id
    return None


def _overlapped_commitment(
    *,
    commitments: Sequence[Mapping[str, Any]],
    show_and_sell_id: str,
    slot_id: str,
    start_at: str,
    end_at: str,
) -> Optional[Mapping[str, Any]]:
    for commitment in commitments:
        if str(commitment.get(STATUS_ATTRIBUTE) or "") != SIGNUP_ACTIVE:
            continue
        same_slot = (
            str(commitment.get(SHOW_AND_SELL_ID_ATTRIBUTE) or "") == show_and_sell_id
            and str(commitment.get(SLOT_ID_ATTRIBUTE) or "") == slot_id
        )
        if not same_slot and intervals_overlap(
            start_at, end_at, str(commitment[START_AT_ATTRIBUTE]), str(commitment[END_AT_ATTRIBUTE])
        ):
            return commitment
    return None


def slot_revalidation_violations(
    *,
    show_and_sell_id: str,
    slot_id: str,
    start_at: str,
    end_at: str,
    capacity: int,
    slots: Sequence[Mapping[str, Any]],
    signups: Sequence[Mapping[str, Any]],
    commitments_by_profile: Mapping[str, Sequence[Mapping[str, Any]]],
) -> List[str]:
    problems: List[str] = []
    holding = active_slot_signups(signups, slot_id)
    if len(holding) > capacity:
        problems.append(f"the slot already holds {len(holding)} active signup(s); the capacity cannot drop below that")
    slot_by_id = {str(slot.get(SLOT_ID_ATTRIBUTE) or ""): slot for slot in slots}
    for profile_id in sorted({str(signup.get(PROFILE_ID_ATTRIBUTE) or "") for signup in holding}):
        sibling = _overlapped_sibling_slot(
            signups=signups,
            slot_by_id=slot_by_id,
            profile_id=profile_id,
            slot_id=slot_id,
            start_at=start_at,
            end_at=end_at,
        )
        if sibling is not None:
            problems.append(
                f"the new time would overlap slot {sibling}, which Scout {profile_id} is already signed up for"
            )
            continue
        other = _overlapped_commitment(
            commitments=commitments_by_profile.get(profile_id, ()),
            show_and_sell_id=show_and_sell_id,
            slot_id=slot_id,
            start_at=start_at,
            end_at=end_at,
        )
        if other is not None:
            problems.append(
                "the new time would overlap "
                f"Scout {profile_id}'s commitment at show & sell {other.get(SHOW_AND_SELL_ID_ATTRIBUTE)}"
            )
    return problems


def slot_counter_reconciliation(show_and_sell_id: str) -> List[Tuple[str, int, int]]:
    expected: Dict[str, int] = {}
    for signup in active_signups(show_and_sell_id):
        slot_id = str(signup.get(SLOT_ID_ATTRIBUTE) or "")
        expected[slot_id] = expected.get(slot_id, 0) + 1
    mismatches: List[Tuple[str, int, int]] = []
    for slot in event_slot_rows(show_and_sell_id):
        slot_id = str(slot.get(SLOT_ID_ATTRIBUTE) or "")
        stored = int(slot.get(ACTIVE_SIGNUP_COUNT_ATTRIBUTE) or 0)
        want = expected.get(slot_id, 0)
        if stored != want:
            mismatches.append((slot_id, stored, want))
    return mismatches


def event_admin_payload(item: Mapping[str, Any], now_iso: Optional[str] = None) -> Dict[str, Any]:
    return {
        SHOW_AND_SELL_ID_ATTRIBUTE: str(item[SHOW_AND_SELL_ID_ATTRIBUTE]),
        UNIT_ID_ATTRIBUTE: str(item[UNIT_ID_ATTRIBUTE]),
        UNIT_CAMPAIGN_ID_ATTRIBUTE: str(item[UNIT_CAMPAIGN_ID_ATTRIBUTE]),
        LOCATION_NAME_ATTRIBUTE: str(item[LOCATION_NAME_ATTRIBUTE]),
        ADDRESS_ATTRIBUTE: item.get(ADDRESS_ATTRIBUTE),
        START_AT_ATTRIBUTE: str(item[START_AT_ATTRIBUTE]),
        END_AT_ATTRIBUTE: str(item[END_AT_ATTRIBUTE]),
        STATUS_ATTRIBUTE: derive_event_status(item, now_iso),
        SPLIT_METHOD_ATTRIBUTE: str(item[SPLIT_METHOD_ATTRIBUTE]),
        WE_OWE_ENABLED_ATTRIBUTE: bool(item.get(WE_OWE_ENABLED_ATTRIBUTE) or False),
        PRODUCT_IDS_ATTRIBUTE: normalize_product_ids(item.get(PRODUCT_IDS_ATTRIBUTE)),
        APPROVED_FINALIZATION_ID_ATTRIBUTE: item.get(APPROVED_FINALIZATION_ID_ATTRIBUTE),
        LATEST_FINALIZATION_ID_ATTRIBUTE: item.get(LATEST_FINALIZATION_ID_ATTRIBUTE),
        VERSION_ATTRIBUTE: normalize_required_version(item.get(VERSION_ATTRIBUTE, 1)),
        CREATED_AT_ATTRIBUTE: item.get(CREATED_AT_ATTRIBUTE),
        UPDATED_AT_ATTRIBUTE: item.get(UPDATED_AT_ATTRIBUTE),
        CREATED_BY_ATTRIBUTE: item.get(CREATED_BY_ATTRIBUTE),
        UPDATED_BY_ATTRIBUTE: item.get(UPDATED_BY_ATTRIBUTE),
        CANCELLED_BY_ATTRIBUTE: item.get(CANCELLED_BY_ATTRIBUTE),
        CANCELLED_AT_ATTRIBUTE: item.get(CANCELLED_AT_ATTRIBUTE),
        CANCELLATION_REASON_ATTRIBUTE: item.get(CANCELLATION_REASON_ATTRIBUTE),
    }


def allocation_payload(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        UNIT_CAMPAIGN_ID_ATTRIBUTE: str(row[UNIT_CAMPAIGN_ID_ATTRIBUTE]),
        PRODUCT_ID_ATTRIBUTE: str(row[PRODUCT_ID_ATTRIBUTE]),
        SHOW_AND_SELL_ID_ATTRIBUTE: str(row[SHOW_AND_SELL_ID_ATTRIBUTE]),
        START_AT_ATTRIBUTE: str(row[START_AT_ATTRIBUTE]),
        END_AT_ATTRIBUTE: str(row[END_AT_ATTRIBUTE]),
        STATUS_ATTRIBUTE: str(row.get(STATUS_ATTRIBUTE) or ""),
        "allocatedQty": int(row.get(ALLOCATED_QTY) or 0),
        "soldQty": int(row.get(SOLD_QTY) or 0),
        "releasedQty": int(row.get(RELEASED_QTY) or 0),
        "remainingQty": int(row.get(REMAINING_QTY) or 0),
        VERSION_ATTRIBUTE: normalize_required_version(row.get(VERSION_ATTRIBUTE, 1)),
        CREATED_AT_ATTRIBUTE: row.get(CREATED_AT_ATTRIBUTE),
        UPDATED_AT_ATTRIBUTE: row.get(UPDATED_AT_ATTRIBUTE),
    }


def slot_admin_payload(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        SHOW_AND_SELL_ID_ATTRIBUTE: str(row[SHOW_AND_SELL_ID_ATTRIBUTE]),
        SLOT_ID_ATTRIBUTE: str(row[SLOT_ID_ATTRIBUTE]),
        LABEL_ATTRIBUTE: row.get(LABEL_ATTRIBUTE),
        START_AT_ATTRIBUTE: str(row[START_AT_ATTRIBUTE]),
        END_AT_ATTRIBUTE: str(row[END_AT_ATTRIBUTE]),
        CAPACITY_ATTRIBUTE: int(row.get(CAPACITY_ATTRIBUTE) or 0),
        ACTIVE_SIGNUP_COUNT_ATTRIBUTE: int(row.get(ACTIVE_SIGNUP_COUNT_ATTRIBUTE) or 0),
        VERSION_ATTRIBUTE: normalize_required_version(row.get(VERSION_ATTRIBUTE, 1)),
        CREATED_AT_ATTRIBUTE: row.get(CREATED_AT_ATTRIBUTE),
        UPDATED_AT_ATTRIBUTE: row.get(UPDATED_AT_ATTRIBUTE),
    }


def signup_admin_payload(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        SHOW_AND_SELL_ID_ATTRIBUTE: str(row[SHOW_AND_SELL_ID_ATTRIBUTE]),
        SLOT_ID_ATTRIBUTE: str(row[SLOT_ID_ATTRIBUTE]),
        PROFILE_ID_ATTRIBUTE: str(row[PROFILE_ID_ATTRIBUTE]),
        UNIT_CAMPAIGN_ID_ATTRIBUTE: str(row.get(UNIT_CAMPAIGN_ID_ATTRIBUTE) or ""),
        CAMPAIGN_ID_ATTRIBUTE: str(row.get(CAMPAIGN_ID_ATTRIBUTE) or ""),
        STATUS_ATTRIBUTE: str(row.get(STATUS_ATTRIBUTE) or ""),
        "actualMinutes": int(row.get(ACTUAL_MINUTES_ATTRIBUTE) or 0),
        "signedUpByAccountId": row.get(SIGNED_UP_BY_ATTRIBUTE),
        "confirmedByAccountId": row.get(CONFIRMED_BY_ATTRIBUTE),
        "confirmedAt": row.get(CONFIRMED_AT_ATTRIBUTE),
        VERSION_ATTRIBUTE: normalize_required_version(row.get(VERSION_ATTRIBUTE, 1)),
        CREATED_AT_ATTRIBUTE: row.get(CREATED_AT_ATTRIBUTE),
        UPDATED_AT_ATTRIBUTE: row.get(UPDATED_AT_ATTRIBUTE),
    }


def slot_opportunity_payload(row: Mapping[str, Any]) -> Dict[str, Any]:
    capacity = int(row.get(CAPACITY_ATTRIBUTE) or 0)
    active = int(row.get(ACTIVE_SIGNUP_COUNT_ATTRIBUTE) or 0)
    return {
        SLOT_ID_ATTRIBUTE: str(row[SLOT_ID_ATTRIBUTE]),
        LABEL_ATTRIBUTE: row.get(LABEL_ATTRIBUTE),
        START_AT_ATTRIBUTE: str(row[START_AT_ATTRIBUTE]),
        END_AT_ATTRIBUTE: str(row[END_AT_ATTRIBUTE]),
        CAPACITY_ATTRIBUTE: capacity,
        "openCapacity": max(capacity - active, 0),
    }


def signup_summary_payload(row: Mapping[str, Any], slot: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        SLOT_ID_ATTRIBUTE: str(row[SLOT_ID_ATTRIBUTE]),
        SHOW_AND_SELL_ID_ATTRIBUTE: str(row[SHOW_AND_SELL_ID_ATTRIBUTE]),
        STATUS_ATTRIBUTE: str(row.get(STATUS_ATTRIBUTE) or ""),
        START_AT_ATTRIBUTE: str(slot[START_AT_ATTRIBUTE]),
        END_AT_ATTRIBUTE: str(slot[END_AT_ATTRIBUTE]),
        "actualMinutes": int(row.get(ACTUAL_MINUTES_ATTRIBUTE) or 0),
        "signupVersion": int(row.get(VERSION_ATTRIBUTE) or 1),
    }


def opportunity_payload(
    event: Mapping[str, Any],
    *,
    timezone_name: str,
    slots: Sequence[Mapping[str, Any]],
    signups: Sequence[Mapping[str, Any]],
    now_iso: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        SHOW_AND_SELL_ID_ATTRIBUTE: str(event[SHOW_AND_SELL_ID_ATTRIBUTE]),
        LOCATION_NAME_ATTRIBUTE: str(event[LOCATION_NAME_ATTRIBUTE]),
        ADDRESS_ATTRIBUTE: event.get(ADDRESS_ATTRIBUTE),
        START_AT_ATTRIBUTE: str(event[START_AT_ATTRIBUTE]),
        END_AT_ATTRIBUTE: str(event[END_AT_ATTRIBUTE]),
        STATUS_ATTRIBUTE: derive_event_status(event, now_iso),
        SPLIT_METHOD_ATTRIBUTE: str(event[SPLIT_METHOD_ATTRIBUTE]),
        WE_OWE_ENABLED_ATTRIBUTE: bool(event.get(WE_OWE_ENABLED_ATTRIBUTE) or False),
        "timezone": timezone_name,
        "eventVersion": normalize_required_version(event.get(VERSION_ATTRIBUTE, 1)),
        "slots": [slot_opportunity_payload(slot) for slot in slots],
        "mySignups": [signup_summary_payload(signup, _slot_for(slots, signup)) for signup in signups],
    }


MIN_WORK_LINES = 1
MAX_WORK_LINES = 100

WORK_CONFIRMABLE_STATUSES: frozenset[str] = frozenset({STATUS_ACTIVE, STATUS_ENDED, STATUS_REOPENED})


def require_signup_cancellable(item: Mapping[str, Any], *, admin: bool, now_iso: Optional[str] = None) -> str:
    state = derive_event_status(item, now_iso)
    if state == STATUS_CANCELLED:
        raise AppError(
            ErrorCode.CONFLICT,
            "This event was cancelled, and that cancellation already released its signups.",
            details={"subcode": "EVENT_STATE", "status": state},
        )
    if state == STATUS_FINALIZED:
        raise AppError(
            ErrorCode.CONFLICT,
            "This event is finalized. Reopen it before correcting a signup.",
            details={"subcode": "EVENT_STATE", "status": state},
        )
    if not admin and state != STATUS_SCHEDULED:
        raise AppError(
            ErrorCode.CONFLICT,
            "This event has already started, so only a Unit Admin can correct a signup record.",
            details={"subcode": "SIGNUP_WINDOW_CLOSED", "status": state},
        )
    return state


def require_work_confirmable(item: Mapping[str, Any], *, now_iso: Optional[str] = None) -> str:
    state = derive_event_status(item, now_iso)
    if state not in WORK_CONFIRMABLE_STATUSES:
        raise AppError(
            ErrorCode.CONFLICT,
            f"Work can only be confirmed while the event is active, ended, or reopened. This event is {state}.",
            details={"subcode": "EVENT_STATE", "status": state},
        )
    return state


def overlapping_commitment(
    commitments: Sequence[Mapping[str, Any]], *, start_at: str, end_at: str
) -> Optional[Dict[str, Any]]:
    for commitment in commitments:
        if str(commitment.get(STATUS_ATTRIBUTE) or "") != SIGNUP_ACTIVE:
            continue
        if intervals_overlap(start_at, end_at, str(commitment[START_AT_ATTRIBUTE]), str(commitment[END_AT_ATTRIBUTE])):
            return dict(commitment)
    return None


def slot_signup_count_action(
    *,
    show_and_sell_id: str,
    slot_id: str,
    expected_version: int,
    expected_count: int,
    new_count: int,
    updated_at: str,
) -> Tuple[str, Dict[str, Any]]:
    if new_count < 0:
        raise invalid_input(ACTIVE_SIGNUP_COUNT_ATTRIBUTE, "cannot fall below zero")
    return versioned_update_action(
        tables.show_and_sells.table_name,
        slot_key(show_and_sell_id, slot_id),
        expected_version=expected_version,
        sets={
            ACTIVE_SIGNUP_COUNT_ATTRIBUTE: new_count,
            VERSION_ATTRIBUTE: expected_version + 1,
            UPDATED_AT_ATTRIBUTE: updated_at,
        },
        extra_conditions=((":countCondition", "#activeSignupCount = :countCondition", expected_count),),
    )


def put_commitment_guard_action(*, item: Mapping[str, Any]) -> Tuple[str, Dict[str, Any]]:
    return put_new_item_action(tables.unit_campaigns.table_name, item, encoder=wire_item)


def signup_event_version_action(
    *, show_and_sell_id: str, expected_version: int, updated_at: str
) -> Tuple[str, Dict[str, Any]]:
    return versioned_update_action(
        tables.show_and_sells.table_name,
        event_metadata_key(show_and_sell_id),
        expected_version=expected_version,
        sets={VERSION_ATTRIBUTE: expected_version + 1, UPDATED_AT_ATTRIBUTE: updated_at},
        extra_conditions=((":stateCondition", "#status = :stateCondition", STATUS_SCHEDULED),),
    )


def signup_correction_event_version_action(
    *, show_and_sell_id: str, expected_version: int, updated_at: str
) -> Tuple[str, Dict[str, Any]]:
    return versioned_update_action(
        tables.show_and_sells.table_name,
        event_metadata_key(show_and_sell_id),
        expected_version=expected_version,
        sets={VERSION_ATTRIBUTE: expected_version + 1, UPDATED_AT_ATTRIBUTE: updated_at},
        extra_conditions=(
            (":notCancelled", "#status <> :notCancelled", STATUS_CANCELLED),
            (":notFinalized", "#status <> :notFinalized", STATUS_FINALIZED),
        ),
    )


def confirm_signup_work_action(
    *,
    show_and_sell_id: str,
    slot_id: str,
    profile_id: str,
    expected_version: int,
    actual_minutes: int,
    confirmed_by_account_id: str,
    updated_at: str,
) -> Tuple[str, Dict[str, Any]]:
    sets: Dict[str, Any] = {
        ACTUAL_MINUTES_ATTRIBUTE: normalize_actual_minutes(actual_minutes),
        VERSION_ATTRIBUTE: expected_version + 1,
        UPDATED_AT_ATTRIBUTE: updated_at,
    }
    condition_parts: List[Tuple[str, str, Any]] = [(":notCancelled", "#status <> :notCancelled", SIGNUP_CANCELLED)]
    removes: List[str] = []
    if actual_minutes > 0:
        sets[CONFIRMED_BY_ATTRIBUTE] = normalize_event_id(confirmed_by_account_id, CONFIRMED_BY_ATTRIBUTE)
        sets[CONFIRMED_AT_ATTRIBUTE] = normalize_moment(updated_at, CONFIRMED_AT_ATTRIBUTE)
    else:
        removes = [CONFIRMED_BY_ATTRIBUTE, CONFIRMED_AT_ATTRIBUTE]
    return versioned_update_action(
        tables.show_and_sells.table_name,
        {"pk": show_and_sell_pk(show_and_sell_id), "sk": signup_sk(slot_id, profile_id)},
        expected_version=expected_version,
        sets=sets,
        extra_conditions=condition_parts,
        removes=removes,
    )


def participant_commitment_payload(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        SHOW_AND_SELL_ID_ATTRIBUTE: str(row[SHOW_AND_SELL_ID_ATTRIBUTE]),
        SLOT_ID_ATTRIBUTE: str(row[SLOT_ID_ATTRIBUTE]),
        START_AT_ATTRIBUTE: str(row[START_AT_ATTRIBUTE]),
        END_AT_ATTRIBUTE: str(row[END_AT_ATTRIBUTE]),
        STATUS_ATTRIBUTE: str(row.get(STATUS_ATTRIBUTE) or ""),
        "signupVersion": normalize_required_version(row.get(VERSION_ATTRIBUTE, 1)),
    }


def calendar_invite_payload(
    *,
    event_row: Mapping[str, Any],
    slot_row: Mapping[str, Any],
    signup_row: Mapping[str, Any],
    unit_row: Mapping[str, Any],
    unit_campaign_row: Mapping[str, Any],
) -> Dict[str, Any]:
    return {
        UNIT_ID_ATTRIBUTE: str(unit_row["unitId"]),
        "unitDisplayName": unit_row.get("displayName"),
        UNIT_CAMPAIGN_ID_ATTRIBUTE: str(event_row[UNIT_CAMPAIGN_ID_ATTRIBUTE]),
        "unitCampaignName": str(unit_campaign_row["campaignName"]),
        SHOW_AND_SELL_ID_ATTRIBUTE: str(event_row[SHOW_AND_SELL_ID_ATTRIBUTE]),
        SLOT_ID_ATTRIBUTE: str(slot_row[SLOT_ID_ATTRIBUTE]),
        PROFILE_ID_ATTRIBUTE: str(signup_row[PROFILE_ID_ATTRIBUTE]),
        "slotLabel": slot_row.get(LABEL_ATTRIBUTE),
        LOCATION_NAME_ATTRIBUTE: str(event_row[LOCATION_NAME_ATTRIBUTE]),
        ADDRESS_ATTRIBUTE: event_row.get(ADDRESS_ATTRIBUTE),
        "timezone": str(unit_row["timezone"]),
        "slotStartAt": str(slot_row[START_AT_ATTRIBUTE]),
        "slotEndAt": str(slot_row[END_AT_ATTRIBUTE]),
    }


def intervals_overlap(first_start: str, first_end: str, second_start: str, second_end: str) -> bool:
    return first_start < second_end and second_start < first_end
