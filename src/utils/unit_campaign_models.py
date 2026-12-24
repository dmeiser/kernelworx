from __future__ import annotations

import secrets
import time
import uuid
from decimal import Decimal
from string import ascii_uppercase, digits
from typing import Any, Dict, Iterable, List, Mapping, Optional

from boto3.dynamodb.conditions import Key

from .dynamodb import batch_get_chunked, tables
from .errors import AppError, ErrorCode
from .ids import ensure_account_id, ensure_campaign_id, ensure_catalog_id, ensure_profile_id
from .mutations import put_new_item_action, versioned_update_action, wire_key, wire_value
from .pagination import query_all_items, query_keyset_page
from .unit_models import (
    MAX_CAMPAIGN_ID_LENGTH,
    MAX_ID_LENGTH,
    METADATA_SK,
    invalid_input,
    normalize_required_text,
)

UNIT_CAMPAIGN_PK_PREFIX = "UNIT_CAMPAIGN"
MEMBERSHIP_SK_PREFIX = "MEMBERSHIP"
JOIN_CODE_PK_PREFIX = "JOIN_CODE"
JOIN_CODE_POINTER_SK = "POINTER"
SCOUT_CAMPAIGN_PK_PREFIX = "SCOUT_CAMPAIGN"
MEMBERSHIP_GUARD_SK = "MEMBERSHIP_GUARD"


MEMBERSHIP_STATUS_ACTIVE = "ACTIVE"
MEMBERSHIP_STATUS_REMOVED = "REMOVED"
MEMBERSHIP_STATUSES: frozenset[str] = frozenset({MEMBERSHIP_STATUS_ACTIVE, MEMBERSHIP_STATUS_REMOVED})


JOIN_CODE_LENGTH = 16
JOIN_CODE_ALPHABET = ascii_uppercase + digits

MIN_CAMPAIGN_YEAR = 1900
MAX_CAMPAIGN_YEAR = 2100

IMMUTABLE_CAMPAIGN_FIELDS: frozenset[str] = frozenset(
    {
        "pk",
        "sk",
        "unitCampaignId",
        "unitId",
        "catalogId",
        "joinCode",
        "createdAt",
        "createdByAccountId",
        "version",
    }
)


def unit_campaign_pk(unit_campaign_id: str) -> str:
    return f"{UNIT_CAMPAIGN_PK_PREFIX}#{unit_campaign_id}"


def unit_campaign_metadata_key(unit_campaign_id: str) -> Dict[str, str]:
    return {"pk": unit_campaign_pk(unit_campaign_id), "sk": METADATA_SK}


def membership_sk(profile_id: str) -> str:
    return f"{MEMBERSHIP_SK_PREFIX}#{ensure_profile_id(profile_id)}"


def membership_key(unit_campaign_id: str, profile_id: str) -> Dict[str, str]:
    return {"pk": unit_campaign_pk(unit_campaign_id), "sk": membership_sk(profile_id)}


def join_code_pk(join_code: str) -> str:
    return f"{JOIN_CODE_PK_PREFIX}#{join_code}"


def join_code_pointer_key(join_code: str) -> Dict[str, str]:
    return {"pk": join_code_pk(join_code), "sk": JOIN_CODE_POINTER_SK}


def guard_key(campaign_id: str) -> Dict[str, str]:
    return {"pk": f"{SCOUT_CAMPAIGN_PK_PREFIX}#{ensure_campaign_id(campaign_id)}", "sk": MEMBERSHIP_GUARD_SK}


def normalize_campaign_year(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise invalid_input("campaignYear", "must be an integer year")
    year = int(value)
    if year < MIN_CAMPAIGN_YEAR or year > MAX_CAMPAIGN_YEAR:
        raise invalid_input("campaignYear", f"must be between {MIN_CAMPAIGN_YEAR} and {MAX_CAMPAIGN_YEAR}")
    return year


def new_join_code() -> str:
    return "".join(secrets.choice(JOIN_CODE_ALPHABET) for _ in range(JOIN_CODE_LENGTH))


def new_unit_campaign_id() -> str:
    return str(uuid.uuid4())


def is_valid_join_code(value: Any) -> bool:
    return isinstance(value, str) and len(value) == JOIN_CODE_LENGTH and set(value) <= set(JOIN_CODE_ALPHABET)


def normalize_join_code(value: Any) -> str:
    if not is_valid_join_code(value):
        raise invalid_input("joinCode", f"must be {JOIN_CODE_LENGTH} characters from A-Z and 0-9")
    return str(value)


def normalize_membership_status(value: Any) -> str:
    if not isinstance(value, str) or value not in MEMBERSHIP_STATUSES:
        raise invalid_input("status", "must be ACTIVE or REMOVED")
    return value


def normalize_campaign_id(value: Any, field: str, max_length: int = MAX_ID_LENGTH) -> str:
    return normalize_required_text(value, field, max_length)


def build_unit_campaign_item(
    *,
    unit_campaign_id: Any,
    unit_id: Any,
    campaign_name: Any,
    campaign_year: Any,
    catalog_id: Any,
    join_code: Any,
    created_by_account_id: Any,
    now_iso: Any,
    is_active: Any = True,
) -> Dict[str, Any]:
    return {
        "pk": unit_campaign_pk(normalize_campaign_id(unit_campaign_id, "unitCampaignId")),
        "sk": METADATA_SK,
        "unitCampaignId": normalize_campaign_id(unit_campaign_id, "unitCampaignId"),
        "unitId": normalize_campaign_id(unit_id, "unitId"),
        "campaignName": normalize_required_text(campaign_name, "campaignName"),
        "campaignYear": normalize_campaign_year(campaign_year),
        "catalogId": str(ensure_catalog_id(normalize_campaign_id(catalog_id, "catalogId"))),
        "joinCode": normalize_join_code(join_code),
        "isActive": bool(is_active),
        "version": 1,
        "createdAt": normalize_required_text(now_iso, "nowIso", 40),
        "updatedAt": normalize_required_text(now_iso, "nowIso", 40),
        "createdByAccountId": normalize_campaign_id(created_by_account_id, "createdByAccountId"),
        "updatedByAccountId": normalize_campaign_id(created_by_account_id, "createdByAccountId"),
    }


def build_join_code_pointer_item(*, join_code: Any, unit_campaign_id: Any, now_iso: Any) -> Dict[str, Any]:
    code = normalize_join_code(join_code)
    campaign_id = normalize_campaign_id(unit_campaign_id, "unitCampaignId")
    return {
        **join_code_pointer_key(code),
        "unitCampaignId": campaign_id,
        "createdAt": normalize_required_text(now_iso, "nowIso", 40),
    }


def build_membership_item(
    *,
    unit_campaign_id: Any,
    unit_id: Any,
    campaign_id: Any,
    profile_id: Any,
    joined_by_account_id: Any,
    now_iso: Any,
    status: Any = MEMBERSHIP_STATUS_ACTIVE,
) -> Dict[str, Any]:
    unit_campaign = normalize_campaign_id(unit_campaign_id, "unitCampaignId")
    profile = str(ensure_profile_id(normalize_campaign_id(profile_id, "profileId")))
    campaign = normalize_campaign_id(
        ensure_campaign_id(normalize_campaign_id(campaign_id, "campaignId", MAX_CAMPAIGN_ID_LENGTH)),
        "campaignId",
        MAX_CAMPAIGN_ID_LENGTH,
    )
    return {
        "pk": unit_campaign_pk(unit_campaign),
        "sk": membership_sk(profile),
        "unitCampaignId": unit_campaign,
        "unitId": normalize_campaign_id(unit_id, "unitId"),
        "campaignId": campaign,
        "profileId": profile,
        "status": normalize_membership_status(status),
        "joinedByAccountId": normalize_campaign_id(joined_by_account_id, "joinedByAccountId"),
        "joinedAt": normalize_required_text(now_iso, "nowIso", 40),
        "version": 1,
    }


def build_membership_guard_item(
    *,
    campaign_id: Any,
    profile_id: Any,
    active_unit_campaign_id: Optional[str],
    unit_id: Optional[str] = None,
    membership_version: Any,
    now_iso: Any,
) -> Dict[str, Any]:
    version = (
        membership_version if isinstance(membership_version, int) and not isinstance(membership_version, bool) else 0
    )
    if version < 1:
        raise invalid_input("membershipVersion", "must be a positive integer")
    campaign = normalize_campaign_id(
        ensure_campaign_id(normalize_campaign_id(campaign_id, "campaignId", MAX_CAMPAIGN_ID_LENGTH)),
        "campaignId",
        MAX_CAMPAIGN_ID_LENGTH,
    )
    profile = str(ensure_profile_id(normalize_campaign_id(profile_id, "profileId")))
    item: Dict[str, Any] = {
        "pk": guard_key(campaign)["pk"],
        "sk": MEMBERSHIP_GUARD_SK,
        "campaignId": campaign,
        "profileId": profile,
        "membershipVersion": version,
        "updatedAt": normalize_required_text(now_iso, "nowIso", 40),
    }
    if active_unit_campaign_id is not None:
        item["activeUnitCampaignId"] = normalize_campaign_id(active_unit_campaign_id, "activeUnitCampaignId")
    if unit_id is not None:
        item["unitId"] = normalize_campaign_id(unit_id, "unitId")
    return item


def read_unit_campaign(unit_campaign_id: str) -> Optional[Dict[str, Any]]:
    response = tables.unit_campaigns.get_item(Key=unit_campaign_metadata_key(unit_campaign_id), ConsistentRead=True)
    item = response.get("Item")
    return dict(item) if isinstance(item, dict) else None


def load_unit_campaign_or_not_found(unit_campaign_id: str) -> Dict[str, Any]:
    campaign = read_unit_campaign(unit_campaign_id)
    if campaign is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit Campaign not found")
    return campaign


def list_unit_campaigns(unit_id: str) -> List[Dict[str, Any]]:
    return list(
        query_all_items(
            tables.unit_campaigns,
            {
                "IndexName": "unitId-createdAt-index",
                "KeyConditionExpression": "unitId = :unit_id",
                "FilterExpression": "#sk = :metadata",
                "ExpressionAttributeNames": {"#sk": "sk"},
                "ExpressionAttributeValues": {":unit_id": unit_id, ":metadata": METADATA_SK},
                "ScanIndexForward": False,
            },
        )
    )


def list_unit_campaigns_page(
    unit_id: str,
    *,
    is_active: Optional[bool] = None,
    limit: int,
    start_created_at: Optional[str] = None,
    start_pk: Optional[str] = None,
) -> tuple[List[Dict[str, Any]], bool]:
    start_key: Optional[Dict[str, str]] = None
    if start_created_at is not None and start_pk is not None:
        if not start_pk.startswith(f"{UNIT_CAMPAIGN_PK_PREFIX}#"):
            raise AppError(ErrorCode.INVALID_INPUT, "page.cursor is not a valid cursor")
        start_key = {
            "unitId": unit_id,
            "createdAt": start_created_at,
            "pk": start_pk,
            "sk": METADATA_SK,
        }
    row_filter = None if is_active is None else (lambda item: bool(item.get("isActive")) == is_active)
    return query_keyset_page(
        tables.unit_campaigns,
        {
            "IndexName": "unitId-createdAt-index",
            "KeyConditionExpression": "unitId = :unit_id",
            "FilterExpression": "#sk = :metadata",
            "ExpressionAttributeNames": {"#sk": "sk"},
            "ExpressionAttributeValues": {":unit_id": unit_id, ":metadata": METADATA_SK},
            "ScanIndexForward": False,
        },
        limit=limit,
        start_key=start_key,
        row_filter=row_filter,
    )


def find_unit_campaigns_using_catalog(catalog_id: str) -> List[Dict[str, Any]]:
    return list(
        query_all_items(
            tables.unit_campaigns,
            {
                "IndexName": "catalogId-index",
                "KeyConditionExpression": "catalogId = :catalog_id",
                "FilterExpression": "#sk = :metadata",
                "ExpressionAttributeNames": {"#sk": "sk"},
                "ExpressionAttributeValues": {":catalog_id": catalog_id, ":metadata": METADATA_SK},
            },
        )
    )


def find_join_code_pointers(join_code: str) -> List[Dict[str, Any]]:
    if not is_valid_join_code(join_code):
        return []
    response = tables.unit_campaigns.query(
        KeyConditionExpression=Key("pk").eq(join_code_pk(join_code)),
        ConsistentRead=True,
    )
    return [dict(item) for item in response.get("Items", [])]


def join_code_taken(join_code: str, *, except_unit_campaign_id: Optional[str] = None) -> bool:
    return any(
        str(pointer.get("unitCampaignId")) != except_unit_campaign_id for pointer in find_join_code_pointers(join_code)
    )


def resolve_join_code(join_code: str, *, require_active: bool = True) -> Optional[Dict[str, Any]]:
    pointers = find_join_code_pointers(join_code)
    if not pointers:
        return None
    campaign = read_unit_campaign(str(pointers[0]["unitCampaignId"]))
    if campaign is None:
        return None
    if require_active and not campaign.get("isActive", False):
        return None
    return campaign


def read_membership(unit_campaign_id: str, profile_id: str) -> Optional[Dict[str, Any]]:
    response = tables.unit_campaigns.get_item(Key=membership_key(unit_campaign_id, profile_id), ConsistentRead=True)
    item = response.get("Item")
    return dict(item) if isinstance(item, dict) else None


def _membership_query_kwargs(
    unit_campaign_id: str, *, status: Optional[str] = None, consistent_read: bool = False
) -> Dict[str, Any]:
    query_kwargs: Dict[str, Any] = {
        "KeyConditionExpression": "pk = :pk AND begins_with(sk, :prefix)",
        "ExpressionAttributeValues": {":pk": unit_campaign_pk(unit_campaign_id), ":prefix": f"{MEMBERSHIP_SK_PREFIX}#"},
        "ConsistentRead": consistent_read,
    }
    if status is not None:
        query_kwargs["FilterExpression"] = "#status = :status"
        query_kwargs["ExpressionAttributeNames"] = {"#status": "status"}
        query_kwargs["ExpressionAttributeValues"][":status"] = normalize_membership_status(status)
    return query_kwargs


def list_memberships(
    unit_campaign_id: str, *, status: Optional[str] = None, consistent_read: bool = False
) -> List[Dict[str, Any]]:
    return list(
        query_all_items(
            tables.unit_campaigns,
            _membership_query_kwargs(unit_campaign_id, status=status, consistent_read=consistent_read),
        )
    )


def list_memberships_page(
    unit_campaign_id: str,
    *,
    status: Optional[str] = None,
    consistent_read: bool = False,
    limit: int,
    start_sk: Optional[str] = None,
) -> tuple[List[Dict[str, Any]], bool]:
    start_key: Optional[Dict[str, str]] = None
    if start_sk is not None:
        if not start_sk.startswith(f"{MEMBERSHIP_SK_PREFIX}#"):
            raise AppError(ErrorCode.INVALID_INPUT, "page.cursor is not a valid cursor")
        start_key = {"pk": unit_campaign_pk(unit_campaign_id), "sk": start_sk}
    return query_keyset_page(
        tables.unit_campaigns,
        _membership_query_kwargs(unit_campaign_id, status=status, consistent_read=consistent_read),
        limit=limit,
        start_key=start_key,
    )


def list_memberships_for_campaign(campaign_id: str) -> List[Dict[str, Any]]:
    canonical_campaign_id = str(ensure_campaign_id(campaign_id))
    rows = query_all_items(
        tables.unit_campaigns,
        {
            "IndexName": "campaignId-index",
            "KeyConditionExpression": "campaignId = :campaign_id",
            "ExpressionAttributeValues": {":campaign_id": canonical_campaign_id},
        },
    )
    return [dict(row) for row in rows if row.get("unitCampaignId") is not None]


def read_scout_campaign(campaign_id: str) -> Optional[Dict[str, Any]]:
    canonical_campaign_id = str(ensure_campaign_id(campaign_id))
    rows = list(
        query_all_items(
            tables.campaigns,
            {
                "IndexName": "campaignId-index",
                "KeyConditionExpression": "campaignId = :campaign_id",
                "ExpressionAttributeValues": {":campaign_id": canonical_campaign_id},
            },
        )
    )
    return dict(rows[0]) if rows else None


def seller_display_name(profile_id: str) -> str:
    rows = list(
        query_all_items(
            tables.profiles,
            {
                "IndexName": "profileId-index",
                "KeyConditionExpression": "profileId = :profile_id",
                "ExpressionAttributeValues": {":profile_id": profile_id},
                "Limit": 1,
            },
            max_items=1,
        )
    )
    return str(rows[0].get("sellerName", "")) if rows else ""


def roster_display(rows: Iterable[Mapping[str, Any]]) -> Dict[str, Dict[str, Any]]:
    pairs = [{"profileId": str(row["profileId"]), "campaignId": str(row["campaignId"])} for row in rows]
    campaign_keys = list({(pair["profileId"], pair["campaignId"]): pair for pair in pairs}.values())
    campaigns: Dict[str, Mapping[str, Any]] = {}

    def _remember_campaign(item: Dict[str, Any]) -> None:
        campaigns[str(item["profileId"])] = item

    if campaign_keys:
        batch_get_chunked(tables.campaigns.table_name, campaign_keys, _remember_campaign)
    seller_names = {
        profile_id: seller_display_name(profile_id) for profile_id in dict.fromkeys(pair["profileId"] for pair in pairs)
    }
    displays: Dict[str, Dict[str, Any]] = {}
    for pair in pairs:
        profile_id = pair["profileId"]
        campaign = campaigns.get(profile_id, {})
        catalog_id = campaign.get("catalogId")
        displays[profile_id] = {
            "scoutName": seller_names[profile_id],
            "campaignName": str(campaign.get("campaignName", "")),
            "scoutCampaignCatalogId": None if catalog_id is None else str(catalog_id),
        }
    return displays


def membership_display(profile_id: Any, campaign_id: Any) -> Dict[str, Any]:
    return roster_display([{"profileId": profile_id, "campaignId": campaign_id}]).get(str(profile_id), {})


def read_catalog(catalog_id: str) -> Optional[Dict[str, Any]]:
    response = tables.catalogs.get_item(Key={"catalogId": str(ensure_catalog_id(catalog_id))}, ConsistentRead=True)
    item = response.get("Item")
    return dict(item) if isinstance(item, dict) else None


def catalog_visible_to(catalog: Optional[Dict[str, Any]], account_id: str) -> bool:
    if catalog is None:
        return False
    return bool(
        catalog.get("isPublic") is True
        or catalog.get("catalogType") == "ADMIN_MANAGED"
        or ensure_account_id(catalog.get("ownerAccountId")) == ensure_account_id(account_id)
    )


def catalog_is_usable(catalog: Optional[Dict[str, Any]]) -> bool:
    return catalog is not None and not catalog.get("isDeleted")


def read_membership_guard(campaign_id: str) -> Optional[Dict[str, Any]]:
    response = tables.unit_campaigns.get_item(Key=guard_key(campaign_id), ConsistentRead=True)
    item = response.get("Item")
    return dict(item) if isinstance(item, dict) else None


def read_membership_guards(campaign_ids: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    """Strongly consistent batch read of active-join locks, keyed by ``campaignId``."""
    keys = [guard_key(campaign_id) for campaign_id in dict.fromkeys(campaign_ids)]
    guards: Dict[str, Dict[str, Any]] = {}

    def _remember_guard(item: Dict[str, Any]) -> None:
        guards[str(item["campaignId"])] = item

    batch_get_chunked(tables.unit_campaigns.table_name, keys, _remember_guard, consistent_read=True)
    return guards


def guard_active_unit_campaign_id(guard: Optional[Dict[str, Any]]) -> Optional[str]:
    if guard is None:
        return None
    active = guard.get("activeUnitCampaignId")
    return str(active) if active else None


def reject_immutable_campaign_changes(changes: Any) -> None:
    if not isinstance(changes, dict):
        raise invalid_input("changes", "must be an object of field names to values")
    offenders = sorted(IMMUTABLE_CAMPAIGN_FIELDS.intersection(changes))
    if offenders:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "These Unit Campaign fields cannot be changed: " + ", ".join(offenders),
        )


Action = tuple[str, Dict[str, Any]]

_PRESENT = "attribute_exists(#pk) AND attribute_exists(#sk)"


def _delete(
    key: Dict[str, str],
    *,
    condition: str,
    extra_names: Optional[Dict[str, str]] = None,
    extra_values: Optional[Dict[str, Any]] = None,
) -> Action:
    body: Dict[str, Any] = {
        "TableName": tables.unit_campaigns.table_name,
        "Key": wire_key(key),
        "ConditionExpression": condition,
        "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk", **(extra_names or {})},
        "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
    }
    if extra_values:
        body["ExpressionAttributeValues"] = {name: wire_value(value) for name, value in extra_values.items()}
    return ("Delete", body)


def _guard_catalog(catalog_id: Any) -> Action:
    return (
        "Update",
        {
            "TableName": tables.catalogs.table_name,
            "Key": wire_key({"catalogId": str(catalog_id)}),
            "UpdateExpression": "SET unitCampaignCount = if_not_exists(unitCampaignCount, :zero) + :one",
            "ConditionExpression": "attribute_exists(catalogId) AND (attribute_not_exists(isDeleted) OR isDeleted = :notDeleted)",
            "ExpressionAttributeValues": {
                ":zero": {"N": "0"},
                ":one": {"N": "1"},
                ":notDeleted": {"BOOL": False},
            },
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def _release_catalog(catalog_id: Any) -> Action:
    return (
        "Update",
        {
            "TableName": tables.catalogs.table_name,
            "Key": wire_key({"catalogId": str(catalog_id)}),
            "UpdateExpression": "SET unitCampaignCount = unitCampaignCount - :one",
            "ConditionExpression": "attribute_exists(catalogId) AND unitCampaignCount > :zero",
            "ExpressionAttributeValues": {
                ":zero": {"N": "0"},
                ":one": {"N": "1"},
            },
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def create_campaign_actions(campaign: Dict[str, Any], pointer: Dict[str, Any]) -> List[Action]:
    claimed_campaign = {**campaign, "catalogClaimed": True}
    return [
        put_new_item_action(tables.unit_campaigns.table_name, claimed_campaign),
        put_new_item_action(tables.unit_campaigns.table_name, pointer),
        _guard_catalog(campaign["catalogId"]),
    ]


def delete_campaign_actions(campaign: Dict[str, Any]) -> List[Action]:
    metadata_key = unit_campaign_metadata_key(str(campaign["unitCampaignId"]))
    pointer_delete = _delete(join_code_pointer_key(str(campaign["joinCode"])), condition=_PRESENT)
    if campaign.get("catalogClaimed") is True:
        catalog_id = str(campaign["catalogId"])
        metadata_delete = _delete(
            metadata_key,
            condition=f"{_PRESENT} AND #catalogClaimed = :claimed AND #catalogId = :catalogId",
            extra_names={"#catalogClaimed": "catalogClaimed", "#catalogId": "catalogId"},
            extra_values={":claimed": True, ":catalogId": catalog_id},
        )
        return [metadata_delete, pointer_delete, _release_catalog(catalog_id)]
    metadata_delete = _delete(
        metadata_key,
        condition=f"{_PRESENT} AND (attribute_not_exists(#catalogClaimed) OR #catalogClaimed = :claimed)",
        extra_names={"#catalogClaimed": "catalogClaimed"},
        extra_values={":claimed": False},
    )
    return [metadata_delete, pointer_delete]


def put_membership_action(membership: Dict[str, Any]) -> Action:
    return put_new_item_action(tables.unit_campaigns.table_name, membership)


def reactivate_membership_action(membership: Dict[str, Any], *, expected_version: int) -> Action:
    return versioned_update_action(
        tables.unit_campaigns.table_name,
        membership_key(str(membership["unitCampaignId"]), str(membership["profileId"])),
        expected_version=expected_version,
        sets={
            "status": MEMBERSHIP_STATUS_ACTIVE,
            "joinedAt": membership["joinedAt"],
            "joinedByAccountId": membership["joinedByAccountId"],
        },
        removes=("removedAt", "removedByAccountId"),
        extra_conditions=((":removed", "#status = :removed", MEMBERSHIP_STATUS_REMOVED),),
        increment_version=True,
    )


def remove_membership_action(
    *, unit_campaign_id: str, profile_id: str, expected_version: int, removed_by_account_id: str, now_iso: str
) -> Action:
    return versioned_update_action(
        tables.unit_campaigns.table_name,
        membership_key(unit_campaign_id, profile_id),
        expected_version=expected_version,
        sets={
            "status": MEMBERSHIP_STATUS_REMOVED,
            "removedAt": now_iso,
            "removedByAccountId": removed_by_account_id,
        },
        extra_conditions=((":active", "#status = :active", MEMBERSHIP_STATUS_ACTIVE),),
        increment_version=True,
    )


def active_unit_campaign_check_action(*, unit_campaign_id: str, expected_version: int) -> Action:
    return (
        "ConditionCheck",
        {
            "TableName": tables.unit_campaigns.table_name,
            "Key": wire_key(unit_campaign_metadata_key(unit_campaign_id)),
            "ConditionExpression": "#version = :version AND #isActive = :active",
            "ExpressionAttributeNames": {"#version": "version", "#isActive": "isActive"},
            "ExpressionAttributeValues": {
                ":version": wire_value(expected_version),
                ":active": wire_value(True),
            },
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def active_membership_check_action(*, unit_campaign_id: str, profile_id: str, expected_version: int) -> Action:
    return (
        "ConditionCheck",
        {
            "TableName": tables.unit_campaigns.table_name,
            "Key": wire_key(membership_key(unit_campaign_id, profile_id)),
            "ConditionExpression": "#version = :version AND #status = :active",
            "ExpressionAttributeNames": {"#version": "version", "#status": "status"},
            "ExpressionAttributeValues": {
                ":version": wire_value(expected_version),
                ":active": wire_value(MEMBERSHIP_STATUS_ACTIVE),
            },
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def guard_claim_action(
    *,
    campaign_id: str,
    profile_id: str,
    active_unit_campaign_id: str,
    unit_id: str,
    expected_membership_version: Optional[int],
    now_iso: str,
) -> Action:
    if expected_membership_version is None:
        item = build_membership_guard_item(
            campaign_id=campaign_id,
            profile_id=profile_id,
            active_unit_campaign_id=active_unit_campaign_id,
            unit_id=unit_id,
            membership_version=1,
            now_iso=now_iso,
        )
        return put_new_item_action(tables.unit_campaigns.table_name, item)
    return (
        "Update",
        {
            "TableName": tables.unit_campaigns.table_name,
            "Key": wire_key(guard_key(campaign_id)),
            "UpdateExpression": (
                "SET #active = :active, #unit = :unit, #membershipVersion = #membershipVersion + :one, #updatedAt = :updatedAt"
            ),
            "ExpressionAttributeNames": {
                "#pk": "pk",
                "#active": "activeUnitCampaignId",
                "#unit": "unitId",
                "#membershipVersion": "membershipVersion",
                "#updatedAt": "updatedAt",
            },
            "ExpressionAttributeValues": {
                ":active": wire_value(active_unit_campaign_id),
                ":unit": wire_value(unit_id),
                ":one": wire_value(1),
                ":updatedAt": wire_value(now_iso),
                ":version": wire_value(expected_membership_version),
            },
            "ConditionExpression": (
                "attribute_exists(#pk) AND #membershipVersion = :version "
                "AND (attribute_not_exists(#active) OR #active = :active)"
            ),
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def guard_release_action(
    *, campaign_id: str, expected_membership_version: int, expected_unit_campaign_id: str, now_iso: str
) -> Action:
    return (
        "Update",
        {
            "TableName": tables.unit_campaigns.table_name,
            "Key": wire_key(guard_key(campaign_id)),
            "UpdateExpression": (
                "SET #membershipVersion = #membershipVersion + :one, #updatedAt = :updatedAt REMOVE #active, #unit"
            ),
            "ExpressionAttributeNames": {
                "#pk": "pk",
                "#active": "activeUnitCampaignId",
                "#unit": "unitId",
                "#membershipVersion": "membershipVersion",
                "#updatedAt": "updatedAt",
            },
            "ExpressionAttributeValues": {
                ":one": wire_value(1),
                ":updatedAt": wire_value(now_iso),
                ":version": wire_value(expected_membership_version),
                ":target": wire_value(expected_unit_campaign_id),
            },
            "ConditionExpression": "attribute_exists(#pk) AND #membershipVersion = :version AND #active = :target",
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def campaign_latest_link_action(
    *, profile_id: str, campaign_id: str, unit_id: str, unit_campaign_id: str, expected_catalog_id: str
) -> Action:
    return (
        "Update",
        {
            "TableName": tables.campaigns.table_name,
            "Key": wire_key({"profileId": profile_id, "campaignId": campaign_id}),
            "UpdateExpression": (
                "SET #unitId = :unitId, #unitCampaignId = :unitCampaignId "
                "REMOVE #deletionPending, #deletionPendingExpiresAt"
            ),
            "ExpressionAttributeNames": {
                "#unitId": "unitId",
                "#unitCampaignId": "unitCampaignId",
                "#campaignId": "campaignId",
                "#catalogId": "catalogId",
                "#deletionPending": "deletionPending",
                "#deletionPendingExpiresAt": "deletionPendingExpiresAt",
            },
            "ExpressionAttributeValues": {
                ":unitId": wire_value(unit_id),
                ":unitCampaignId": wire_value(unit_campaign_id),
                ":expectedCatalogId": wire_value(expected_catalog_id),
                ":nowEpoch": wire_value(int(time.time())),
            },
            "ConditionExpression": (
                "attribute_exists(#campaignId) AND #catalogId = :expectedCatalogId "
                "AND (attribute_not_exists(#deletionPending) "
                "OR attribute_not_exists(#deletionPendingExpiresAt) "
                "OR #deletionPendingExpiresAt < :nowEpoch)"
            ),
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )
