from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timedelta, timezone
from string import ascii_uppercase, digits
from typing import Any, Dict, Iterable, List, Optional, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from boto3.dynamodb.conditions import Key

from .dynamodb import batch_get_chunked, tables
from .errors import AppError, ErrorCode
from .pagination import query_all_items, query_keyset_page
from .validation import validate_unit_number

UNIT_PK_PREFIX = "UNIT"
METADATA_SK = "METADATA"
GRANT_SK_PREFIX = "GRANT"
INVITE_PK_PREFIX = "INVITE"
INVITE_SLOT_SK_PREFIX = "INVITE-SLOT"

UNIT_ROLE_ADMIN = "UNIT_ADMIN"


SPLIT_METHODS: frozenset[str] = frozenset({"EQUAL", "TIME_WORKED"})
COUNCIL_NEED_BASES: frozenset[str] = frozenset({"PHYSICAL_STOCK", "AFTER_ASSIGNMENTS"})
DEFAULT_SPLIT_METHOD = "EQUAL"
DEFAULT_COUNCIL_NEED_BASIS = "PHYSICAL_STOCK"


INVITE_CODE_LENGTH = 16
INVITE_CODE_ALPHABET = "".join(c for c in ascii_uppercase + digits if c not in "IO01")
INVITE_TTL_DAYS = 14
MAX_ACTIVE_UNIT_INVITES = 20


MAX_NAME_LENGTH = 100
MAX_ID_LENGTH = 100
# AppSync JS resolvers mint orderId/campaignId from a profile UUID plus a 1-128-char
# safe idempotency key, so they run longer than the other IDs (up to 213/179 chars);
# the order-fulfillment validators pass these bounds so campaigns created via
# "Create & join campaign" do not fail ID-length validation.
MAX_ORDER_ID_LENGTH = 220
MAX_CAMPAIGN_ID_LENGTH = 180
MAX_TIMEZONE_LENGTH = 64


def unit_pk(unit_id: str) -> str:
    return f"{UNIT_PK_PREFIX}#{unit_id}"


def unit_metadata_key(unit_id: str) -> Dict[str, str]:
    return {"pk": unit_pk(unit_id), "sk": METADATA_SK}


def grant_sk(account_id: str) -> str:
    return f"{GRANT_SK_PREFIX}#{account_id.removeprefix('ACCOUNT#')}"


def grant_key(unit_id: str, account_id: str) -> Dict[str, str]:
    return {"pk": unit_pk(unit_id), "sk": grant_sk(account_id)}


def invite_pk(invite_code: str) -> str:
    return f"{INVITE_PK_PREFIX}#{invite_code}"


def invite_slot_sk(slot_index: int) -> str:
    return f"{INVITE_SLOT_SK_PREFIX}#{slot_index:02d}"


def invite_slot_key(unit_id: str, slot_index: int) -> Dict[str, str]:
    return {"pk": unit_pk(unit_id), "sk": invite_slot_sk(slot_index)}


def invalid_input(field: str, rule: str) -> AppError:
    return AppError(ErrorCode.INVALID_INPUT, f"{field} {rule}")


def normalize_required_text(value: Any, field: str, max_length: int = MAX_NAME_LENGTH) -> str:
    if not isinstance(value, str) or not value.strip():
        raise invalid_input(field, "is required")
    text = value.strip()
    if len(text) > max_length:
        raise invalid_input(field, f"must be at most {max_length} characters")
    return text


def normalize_optional_text(value: Any, field: str, max_length: int = MAX_NAME_LENGTH) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise invalid_input(field, "must be a string")
    text = value.strip()
    if not text:
        return None
    if len(text) > max_length:
        raise invalid_input(field, f"must be at most {max_length} characters")
    return text


def normalize_key_id(value: Any, field: str, max_length: int = MAX_ID_LENGTH) -> str:
    text = normalize_required_text(value, field, max_length)
    if "#" in text and (text.startswith("#") or text.endswith("#") or "##" in text):
        raise invalid_input(field, "must not contain an empty # segment")
    return text


def normalize_unit_number(value: Any) -> int:
    return cast(int, validate_unit_number(value, required=True))


def normalize_timezone(value: Any) -> str:
    text = normalize_required_text(value, "timezone", MAX_TIMEZONE_LENGTH)
    try:
        ZoneInfo(text)
    except ValueError, ZoneInfoNotFoundError:
        raise invalid_input("timezone", "must be an IANA timezone name such as America/Denver") from None
    return text


def _require_positive_counter(value: Any, field: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise invalid_input(field, "must be at least 1")
    return value


def normalize_enum(value: Any, field: str, allowed: frozenset[str], default: Optional[str] = None) -> str:
    if value is None and default is not None:
        return default
    if not isinstance(value, str) or value not in allowed:
        raise invalid_input(field, f"must be one of {', '.join(sorted(allowed))}")
    return value


def normalize_split_default(value: Any) -> str:
    return normalize_enum(value, "splitDefault", SPLIT_METHODS, DEFAULT_SPLIT_METHOD)


def normalize_council_need_basis(value: Any) -> str:
    return normalize_enum(value, "councilNeedBasis", COUNCIL_NEED_BASES, DEFAULT_COUNCIL_NEED_BASIS)


def normalized_metadata_key(unit_type: str, unit_number: int, city: str, state: str) -> str:
    return f"{unit_type}#{unit_number}#{city}#{state}".lower()


def generated_display_name(unit_type: str, unit_number: int, city: str, state: str) -> str:
    return f"{unit_type} {unit_number} - {city}, {state}"


def new_unit_id() -> str:
    return str(uuid.uuid4())


def new_invite_code() -> str:
    return "".join(secrets.choice(INVITE_CODE_ALPHABET) for _ in range(INVITE_CODE_LENGTH))


def is_valid_invite_code(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == INVITE_CODE_LENGTH
        and all(character in INVITE_CODE_ALPHABET for character in value)
    )


def build_unit_item(
    *,
    unit_id: Any,
    unit_type: Any,
    unit_number: Any,
    city: Any,
    state: Any,
    timezone_name: Any,
    created_by_account_id: Any,
    now_iso: str,
    split_default: Any = None,
    council_need_basis: Any = None,
    display_name: Any = None,
    admin_count: int = 1,
    version: int = 1,
) -> Dict[str, Any]:
    identity = normalize_required_text(unit_id, "unitId", MAX_ID_LENGTH)
    unit_type_text = normalize_required_text(unit_type, "unitType")
    number = normalize_unit_number(unit_number)
    city_text = normalize_required_text(city, "city")
    state_text = normalize_required_text(state, "state")
    _require_positive_counter(admin_count, "adminCount")
    _require_positive_counter(version, "version")
    return {
        "pk": unit_pk(identity),
        "sk": METADATA_SK,
        "unitId": identity,
        "unitType": unit_type_text,
        "unitNumber": number,
        "city": city_text,
        "state": state_text,
        "displayName": normalize_optional_text(display_name, "displayName")
        or generated_display_name(unit_type_text, number, city_text, state_text),
        "metadataKey": normalized_metadata_key(unit_type_text, number, city_text, state_text),
        "timezone": normalize_timezone(timezone_name),
        "splitDefault": normalize_split_default(split_default),
        "councilNeedBasis": normalize_council_need_basis(council_need_basis),
        "adminCount": admin_count,
        "version": version,
        "createdAt": normalize_required_text(now_iso, "nowIso", 40),
        "updatedAt": now_iso,
        "createdByAccountId": normalize_required_text(created_by_account_id, "createdByAccountId", MAX_ID_LENGTH),
    }


def build_grant_item(*, unit_id: Any, account_id: Any, created_by_account_id: Any, now_iso: Any) -> Dict[str, Any]:
    identity = normalize_required_text(unit_id, "unitId", MAX_ID_LENGTH)
    holder = normalize_required_text(account_id, "accountId", MAX_ID_LENGTH).removeprefix("ACCOUNT#").strip()
    if not holder:
        raise invalid_input("accountId", "is required")
    return {
        "pk": unit_pk(identity),
        "sk": grant_sk(holder),
        "unitId": identity,
        "accountId": holder,
        "role": UNIT_ROLE_ADMIN,
        "createdByAccountId": normalize_required_text(created_by_account_id, "createdByAccountId", MAX_ID_LENGTH),
        "createdAt": normalize_required_text(now_iso, "nowIso", 40),
    }


def _validate_invite_slot_index(slot_index: int) -> int:
    if isinstance(slot_index, bool) or not isinstance(slot_index, int) or not 0 <= slot_index < MAX_ACTIVE_UNIT_INVITES:
        raise invalid_input("slotIndex", f"must be between 0 and {MAX_ACTIVE_UNIT_INVITES - 1}")
    return slot_index


def build_invite_item(
    *,
    invite_code: str,
    unit_id: str,
    created_by_account_id: str,
    created_at: datetime,
    ttl_days: int = INVITE_TTL_DAYS,
    slot_index: Optional[int] = None,
) -> Dict[str, Any]:
    if not is_valid_invite_code(invite_code):
        raise invalid_input("inviteCode", f"must be {INVITE_CODE_LENGTH} characters from the invite alphabet")
    identity = normalize_required_text(unit_id, "unitId", MAX_ID_LENGTH)
    expires_at = created_at + timedelta(days=ttl_days)
    item: Dict[str, Any] = {
        "pk": invite_pk(invite_code),
        "sk": unit_pk(identity),
        "inviteCode": invite_code,
        "unitId": identity,
        "createdByAccountId": normalize_required_text(created_by_account_id, "createdByAccountId", MAX_ID_LENGTH),
        "createdAt": created_at.isoformat(),
        "expiresAt": expires_at.isoformat(),
        "expiresAtEpoch": int(expires_at.timestamp()),
    }
    if slot_index is not None:
        item["slotIndex"] = _validate_invite_slot_index(slot_index)
    return item


def build_invite_slot_item(
    *,
    unit_id: str,
    slot_index: int,
    invite_code: str,
    expires_at: str,
    expires_at_epoch: int,
) -> Dict[str, Any]:
    return {
        **invite_slot_key(unit_id, _validate_invite_slot_index(slot_index)),
        "inviteCode": invite_code,
        "expiresAt": expires_at,
        "expiresAtEpoch": expires_at_epoch,
    }


def read_unit(unit_id: str) -> Optional[Dict[str, Any]]:
    response = tables.units.get_item(Key=unit_metadata_key(unit_id), ConsistentRead=True)
    item = response.get("Item")
    return cast(Optional[Dict[str, Any]], item) if isinstance(item, dict) else None


def read_units(unit_ids: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    keys = [unit_metadata_key(unit_id) for unit_id in dict.fromkeys(unit_ids)]
    units: Dict[str, Dict[str, Any]] = {}

    def _remember_unit(item: Dict[str, Any]) -> None:
        units[str(item["unitId"])] = item

    batch_get_chunked(tables.units.table_name, keys, _remember_unit, consistent_read=True)
    return units


def load_unit_or_not_found(unit_id: str) -> Dict[str, Any]:
    unit = read_unit(unit_id)
    if unit is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit not found")
    return unit


def find_units_with_metadata(metadata_key: str) -> List[Dict[str, Any]]:
    return list(
        query_all_items(
            tables.units,
            {
                "IndexName": "metadataKey-createdAt-index",
                "KeyConditionExpression": "metadataKey = :metadata_key",
                "ExpressionAttributeValues": {":metadata_key": metadata_key},
            },
        )
    )


def parse_timestamp(value: Any) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def invite_is_active(invite: Dict[str, Any], *, now: Optional[datetime] = None) -> bool:
    expires_at = parse_timestamp(invite.get("expiresAt"))
    if expires_at is None:
        return False
    reference = now if now is not None else datetime.now(timezone.utc)
    return expires_at > reference


def read_invite(invite_code: str) -> Optional[Dict[str, Any]]:
    if not is_valid_invite_code(invite_code):
        return None
    response = tables.units.query(
        KeyConditionExpression=Key("pk").eq(invite_pk(invite_code)),
        ConsistentRead=True,
        Limit=1,
    )
    items = response.get("Items", [])
    item = items[0] if items else None
    if not isinstance(item, dict) or not invite_is_active(item):
        return None
    return cast(Dict[str, Any], item)


def list_invite_slots(unit_id: str) -> List[Dict[str, Any]]:
    return list(
        query_all_items(
            tables.units,
            {
                "KeyConditionExpression": Key("pk").eq(unit_pk(unit_id))
                & Key("sk").begins_with(f"{INVITE_SLOT_SK_PREFIX}#"),
                "ConsistentRead": True,
            },
        )
    )


def list_active_invites(unit_id: str, *, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    items = query_all_items(
        tables.units,
        {
            "IndexName": "unitId-createdAt-index",
            "KeyConditionExpression": "unitId = :unit_id",
            "FilterExpression": "begins_with(#pk, :invite_prefix)",
            "ExpressionAttributeNames": {"#pk": "pk"},
            "ExpressionAttributeValues": {":unit_id": unit_id, ":invite_prefix": INVITE_PK_PREFIX},
            "ScanIndexForward": False,
        },
    )
    return [item for item in items if invite_is_active(item, now=now)]


def list_active_invites_page(
    unit_id: str,
    *,
    limit: int,
    start_created_at: Optional[str] = None,
    start_pk: Optional[str] = None,
    now: Optional[datetime] = None,
) -> tuple[List[Dict[str, Any]], bool]:
    start_key: Optional[Dict[str, str]] = None
    if start_created_at is not None and start_pk is not None:
        if not start_pk.startswith(f"{INVITE_PK_PREFIX}#"):
            raise AppError(ErrorCode.INVALID_INPUT, "page.cursor is not a valid cursor")
        start_key = {
            "unitId": unit_id,
            "createdAt": start_created_at,
            "pk": start_pk,
            "sk": unit_pk(unit_id),
        }
    return query_keyset_page(
        tables.units,
        {
            "IndexName": "unitId-createdAt-index",
            "KeyConditionExpression": "unitId = :unit_id",
            "FilterExpression": "begins_with(#pk, :invite_prefix)",
            "ExpressionAttributeNames": {"#pk": "pk"},
            "ExpressionAttributeValues": {":unit_id": unit_id, ":invite_prefix": INVITE_PK_PREFIX},
            "ScanIndexForward": False,
        },
        limit=limit,
        start_key=start_key,
        row_filter=lambda item: invite_is_active(item, now=now),
    )
