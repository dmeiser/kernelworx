# cspell:ignore altchars
from __future__ import annotations

import base64
import json
import secrets
import time
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

from .campaign_operations import _verify_campaign_deleted, _verify_order_keys_deleted
from .delete_profile_cascade import (
    _collect_order_keys,
    _delete_campaigns,
    _delete_invites,
    _delete_orders,
    _delete_profile,
    _delete_s3_reports,
    _delete_shares,
)
from .deletion_cascade import check_profile_deletion_guards
from .transfer_profile_ownership import (
    _get_and_verify_profile,
    _remove_new_owner_share_after_commit,
    _repair_shares,
    _transfer_ownership,
    _transfer_without_commit_confirmed,
    _undo_share_repair,
    _verify_new_owner_has_share,
)
from .ui_profiles import register_ui_routes

if TYPE_CHECKING:  # pragma: no cover
    from src.domain.units import UNIT_TYPES
    from src.storage.uow import TransactUnitOfWork
    from src.utils.auth import normalize_permissions
    from src.utils.dynamodb import batch_get_chunked, tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router, json_response
    from src.utils.ids import ensure_account_id, ensure_profile_id, strip_prefix
    from src.utils.logging import get_logger
    from src.utils.pagination import query_all_items, query_all_items_iter
    from src.utils.validation import validate_unit_number
else:  # pragma: no cover
    try:
        from domain.units import UNIT_TYPES
        from storage.uow import TransactUnitOfWork
        from utils.auth import normalize_permissions
        from utils.dynamodb import batch_get_chunked, tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from utils.ids import ensure_account_id, ensure_profile_id, strip_prefix
        from utils.logging import get_logger
        from utils.pagination import query_all_items, query_all_items_iter
        from utils.validation import validate_unit_number
    except ModuleNotFoundError:
        from ..domain.units import UNIT_TYPES
        from ..storage.uow import TransactUnitOfWork
        from ..utils.auth import normalize_permissions
        from ..utils.dynamodb import batch_get_chunked, tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from ..utils.ids import ensure_account_id, ensure_profile_id, strip_prefix
        from ..utils.logging import get_logger
        from ..utils.pagination import query_all_items, query_all_items_iter
        from ..utils.validation import validate_unit_number

router = Router()

_DEFAULT_PAGE_LIMIT = 50
_MAX_PAGE_LIMIT = 100
_VALID_UNIT_TYPES = frozenset(UNIT_TYPES)
_VALID_PERMISSIONS = frozenset({"READ", "WRITE"})
_MAX_SELLER_NAME_LENGTH = 100
_DEFAULT_INVITE_DAYS = 14
_MAX_INVITE_DAYS = 14
_INVITE_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
_INVITE_CODE_LENGTH = 16
_PUBLIC_ACCOUNT_FIELDS = (
    "accountId",
    "email",
    "givenName",
    "familyName",
    "city",
    "state",
    "unitType",
    "unitNumber",
    "createdAt",
    "updatedAt",
)


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _epoch_to_iso(epoch_seconds: int) -> str:
    return datetime.fromtimestamp(epoch_seconds, tz=UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _require_dict_body(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Request body must be a JSON object")
    return body


def _validate_seller_name(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise AppError(ErrorCode.INVALID_INPUT, "sellerName is required")
    trimmed = raw.strip()
    if len(trimmed) > _MAX_SELLER_NAME_LENGTH:
        raise AppError(ErrorCode.INVALID_INPUT, "sellerName cannot exceed 100 characters")
    return trimmed


def _extract_unit_fields(body: Mapping[str, Any]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    if body.get("unitType") is not None:
        unit_type = body["unitType"]
        if not isinstance(unit_type, str) or unit_type not in _VALID_UNIT_TYPES:
            raise AppError(
                ErrorCode.INVALID_INPUT,
                f"unitType must be one of: {', '.join(sorted(_VALID_UNIT_TYPES))}",
            )
        fields["unitType"] = unit_type
    if body.get("unitNumber") is not None:
        validated = validate_unit_number(body["unitNumber"], required=False)
        if validated is not None:
            fields["unitNumber"] = validated
    return fields


def _validate_permissions(raw: Any) -> list[str]:
    if not isinstance(raw, list) or not raw:
        raise AppError(ErrorCode.INVALID_INPUT, "permissions must contain only READ or WRITE")
    normalized: list[str] = []
    for entry in raw:
        if not isinstance(entry, str) or entry.upper() not in _VALID_PERMISSIONS:
            raise AppError(ErrorCode.INVALID_INPUT, "permissions must contain only READ or WRITE")
        upper = entry.upper()
        if upper not in normalized:
            normalized.append(upper)
    return normalized


def _resolve_expiry_days(raw: Any) -> int:
    if raw is None:
        return _DEFAULT_INVITE_DAYS
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1 or raw > _MAX_INVITE_DAYS:
        raise AppError(ErrorCode.INVALID_INPUT, f"expiresInDays must be an integer between 1 and {_MAX_INVITE_DAYS}")
    return raw


def _parse_page_limit(raw: str | None) -> int:
    if raw is None or raw == "":
        return _DEFAULT_PAGE_LIMIT
    try:
        limit = int(raw)
    except ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, "limit must be an integer between 1 and 100") from None
    if limit < 1 or limit > _MAX_PAGE_LIMIT:
        raise AppError(ErrorCode.INVALID_INPUT, "limit must be an integer between 1 and 100")
    return limit


def _encode_cursor(last_key: Mapping[str, Any]) -> str:
    payload = json.dumps(dict(last_key), separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii")


def _decode_cursor(token: str, caller_account_id: str) -> dict[str, str]:
    try:
        decoded = json.loads(base64.b64decode(token.encode("utf-8"), altchars=b"-_", validate=True).decode("utf-8"))
    except ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid nextToken") from None
    profile_id = decoded.get("profileId") if isinstance(decoded, dict) else None
    if (
        not isinstance(decoded, dict)
        or decoded.get("ownerAccountId") != caller_account_id
        or not isinstance(profile_id, str)
        or not profile_id
    ):
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid nextToken")
    return {"ownerAccountId": caller_account_id, "profileId": profile_id}


def _get_owned_profile(caller_account_id: str, db_profile_id: str) -> dict[str, Any] | None:
    item = tables.profiles.get_item(
        Key={"ownerAccountId": caller_account_id, "profileId": db_profile_id},
        ConsistentRead=True,
    ).get("Item")
    return dict(item) if isinstance(item, Mapping) else None


def _has_accessible_permission(share: Mapping[str, Any]) -> bool:
    permissions = normalize_permissions(share.get("permissions", []))
    return "READ" in permissions or "WRITE" in permissions


def _get_valid_share(caller_account_id: str, db_profile_id: str) -> dict[str, Any] | None:
    share = tables.shares.get_item(
        Key={"profileId": db_profile_id, "targetAccountId": caller_account_id},
        ConsistentRead=True,
    ).get("Item")
    if not isinstance(share, Mapping) or not _has_accessible_permission(share):
        return None
    owner_id = share.get("ownerAccountId")
    if not isinstance(owner_id, str) or not owner_id:
        return None
    owner_profile = tables.profiles.get_item(
        Key={"ownerAccountId": owner_id, "profileId": db_profile_id},
        ConsistentRead=True,
    ).get("Item")
    if not isinstance(owner_profile, Mapping):
        return None
    return {"share": dict(share), "profile": dict(owner_profile)}


def _require_owner_or_split(caller_account_id: str, db_profile_id: str) -> dict[str, Any]:
    owned = _get_owned_profile(caller_account_id, db_profile_id)
    if owned is not None:
        return owned
    if _get_valid_share(caller_account_id, db_profile_id) is not None:
        raise AppError(ErrorCode.FORBIDDEN, "Only the profile owner can perform this action")
    raise AppError(ErrorCode.NOT_FOUND, f"Profile {db_profile_id} not found")


def _project_latest_campaign(item: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in item.items() if k not in ("publicOrders", "publicOrderCount")}


def _batch_load_pinned_campaigns(profiles: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    keys: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for profile in profiles:
        pid = profile.get("profileId")
        cid = profile.get("latestCampaignId")
        if isinstance(pid, str) and isinstance(cid, str) and cid and (pid, cid) not in seen:
            seen.add((pid, cid))
            keys.append({"profileId": pid, "campaignId": cid})
    loaded: dict[str, dict[str, Any]] = {}

    def _on_item(item: dict[str, Any]) -> None:
        if item.get("isActive") is not False:
            loaded[str(item["profileId"])] = _project_latest_campaign(item)

    batch_get_chunked(tables.campaigns.table_name, keys, _on_item)
    return loaded


def _query_newest_active_campaign(profile_id: str) -> dict[str, Any] | None:
    for row in query_all_items_iter(
        tables.campaigns,
        {
            "IndexName": "profileId-createdAt-index",
            "KeyConditionExpression": Key("profileId").eq(profile_id),
            "FilterExpression": Attr("isActive").not_exists() | Attr("isActive").ne(False),
            "ScanIndexForward": False,
            "Limit": 5,
        },
    ):
        return _project_latest_campaign(row)
    return None


def _campaign_created_at(campaign: Mapping[str, Any]) -> str:
    raw = campaign.get("createdAt")
    return str(raw) if raw is not None else ""


def _pick_newer_campaign(pinned: dict[str, Any] | None, newest: dict[str, Any] | None) -> dict[str, Any] | None:
    if newest is None:
        return pinned
    if pinned is None:
        return newest
    if _campaign_created_at(newest) > _campaign_created_at(pinned):
        return newest
    return pinned


def _load_latest_campaigns(profiles: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    loaded = _batch_load_pinned_campaigns(profiles)
    for pid in dict.fromkeys(str(p["profileId"]) for p in profiles if p.get("profileId")):
        chosen = _pick_newer_campaign(loaded.get(pid), _query_newest_active_campaign(pid))
        if chosen is not None:
            loaded[pid] = chosen
    return loaded


def _format_profile(
    profile: Mapping[str, Any],
    *,
    is_owner: bool,
    permissions: list[str],
    campaigns: Mapping[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    pid = str(profile["profileId"])
    latest = campaigns.get(pid) if campaigns is not None else None
    return {
        **dict(profile),
        "isOwner": is_owner,
        "permissions": permissions,
        "latestCampaign": latest,
    }


def _cascade_delete_profile(owner_account_id: str, db_profile_id: str, campaigns: list[dict[str, Any]]) -> None:
    shares = query_all_items(
        tables.shares,
        {"KeyConditionExpression": Key("profileId").eq(db_profile_id)},
    )
    invites = query_all_items(
        tables.invites,
        {
            "IndexName": "profileId-index",
            "KeyConditionExpression": Key("profileId").eq(db_profile_id),
        },
    )
    order_keys = _collect_order_keys(campaigns)
    _delete_orders(order_keys)
    if order_keys:
        _verify_order_keys_deleted(order_keys)
    _delete_s3_reports(db_profile_id)
    _delete_campaigns(db_profile_id, campaigns)
    for campaign in campaigns:
        if campaign.get("campaignId"):
            _verify_campaign_deleted(db_profile_id, str(campaign["campaignId"]))
    _delete_shares(db_profile_id, shares)
    _delete_invites(invites)
    _delete_profile(owner_account_id, db_profile_id)


def _public_account(item: Mapping[str, Any]) -> dict[str, Any]:
    return {field: item[field] for field in _PUBLIC_ACCOUNT_FIELDS if field in item}


def _format_invite(item: Mapping[str, Any]) -> dict[str, Any]:
    expires_raw = int(item.get("expiresAt", 0))
    created_by = item.get("createdByAccountId") or item.get("createdBy") or ""
    normalized_creator = ensure_account_id(str(created_by)) if created_by else ""
    formatted: dict[str, Any] = {
        "inviteCode": str(item["inviteCode"]),
        "profileId": str(item["profileId"]),
        "permissions": list(item.get("permissions", [])),
        "expiresAt": _epoch_to_iso(expires_raw),
        "createdByAccountId": normalized_creator or "",
        "createdAt": str(item.get("createdAt", "")),
    }
    return formatted


def _is_invite_active(item: Mapping[str, Any], now_epoch: int) -> bool:
    if item.get("used") is True or item.get("usedAt"):
        return False
    return int(item.get("expiresAt", 0)) > now_epoch


@router.route("GET", "/api/v1/profiles", auth="cognito", require_mfa=False, cache_control="no-store")
def list_my_profiles(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    limit = _parse_page_limit(req.query_params.get("limit"))
    query_kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("ownerAccountId").eq(req.caller_account_id),
        "Limit": limit,
    }
    raw_token = req.query_params.get("nextToken")
    if raw_token:
        query_kwargs["ExclusiveStartKey"] = _decode_cursor(raw_token, req.caller_account_id)

    response = tables.profiles.query(**query_kwargs)
    items = [dict(item) for item in response.get("Items", [])]
    campaigns = _load_latest_campaigns(items)
    last_key = response.get("LastEvaluatedKey")
    return json_response(
        {
            "profiles": [
                _format_profile(item, is_owner=True, permissions=["READ", "WRITE"], campaigns=campaigns)
                for item in items
            ],
            "nextToken": _encode_cursor(last_key) if last_key else None,
        }
    )


@router.route("GET", "/api/v1/profiles/shared", auth="cognito", require_mfa=False, cache_control="no-store")
def list_shared_profiles(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    shares = query_all_items(
        tables.shares,
        {
            "IndexName": "targetAccountId-index",
            "KeyConditionExpression": Key("targetAccountId").eq(req.caller_account_id),
        },
    )
    share_by_profile: dict[str, dict[str, Any]] = {}
    profile_keys: list[dict[str, Any]] = []
    for share in shares:
        owner_id = share.get("ownerAccountId")
        pid = share.get("profileId")
        if (
            isinstance(owner_id, str)
            and isinstance(pid, str)
            and pid not in share_by_profile
            and _has_accessible_permission(share)
        ):
            share_by_profile[pid] = dict(share)
            profile_keys.append({"ownerAccountId": owner_id, "profileId": pid})

    profiles_by_id: dict[str, dict[str, Any]] = {}

    def _on_profile(item: dict[str, Any]) -> None:
        profiles_by_id[str(item["profileId"])] = dict(item)

    batch_get_chunked(tables.profiles.table_name, profile_keys, _on_profile, consistent_read=True)
    campaigns = _load_latest_campaigns(list(profiles_by_id.values()))
    result = [
        _format_profile(
            profiles_by_id[pid],
            is_owner=False,
            permissions=normalize_permissions(share.get("permissions", [])),
            campaigns=campaigns,
        )
        for pid, share in share_by_profile.items()
        if pid in profiles_by_id
    ]
    return json_response(result)


@router.route("POST", "/api/v1/profiles", auth="cognito", require_mfa=False, cache_control="no-store")
def create_profile(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    body = _require_dict_body(req.json_body)
    seller_name = _validate_seller_name(body.get("sellerName"))
    unit_fields = _extract_unit_fields(body)
    now = _utc_now_iso()
    item: dict[str, Any] = {
        "ownerAccountId": req.caller_account_id,
        "profileId": f"PROFILE#{uuid.uuid4()}",
        "sellerName": seller_name,
        "createdAt": now,
        "updatedAt": now,
        **unit_fields,
    }
    tables.profiles.put_item(Item=item)
    return json_response(_format_profile(item, is_owner=True, permissions=["READ", "WRITE"]), status_code=201)


def _extract_invite_ids(invite: Mapping[str, Any], caller_account_id: str) -> tuple[str, str, str]:
    raw_owner = invite.get("ownerAccountId") or invite.get("createdByAccountId") or invite.get("createdBy")
    raw_creator = invite.get("createdByAccountId") or invite.get("createdBy")
    owner_id = ensure_account_id(str(raw_owner) if raw_owner else None)
    created_by_id = ensure_account_id(str(raw_creator) if raw_creator else None)
    db_profile_id = str(invite.get("profileId", ""))
    if created_by_id == caller_account_id or owner_id == caller_account_id:
        raise AppError(ErrorCode.INVALID_INPUT, "Cannot redeem your own invite")
    if not owner_id or not db_profile_id:
        raise AppError(ErrorCode.NOT_FOUND, "Invite not found or expired")
    return owner_id, str(created_by_id), db_profile_id


def _resolve_redeemable_invite(invite_code: str, caller_account_id: str) -> tuple[str, str, str, list[str]]:
    invite = tables.invites.get_item(Key={"inviteCode": invite_code}, ConsistentRead=True).get("Item")
    if not isinstance(invite, Mapping) or not _is_invite_active(invite, int(time.time())):
        raise AppError(ErrorCode.NOT_FOUND, "Invite not found or expired")
    owner_id, created_by_id, db_profile_id = _extract_invite_ids(invite, caller_account_id)
    profile = tables.profiles.get_item(
        Key={"ownerAccountId": owner_id, "profileId": db_profile_id},
        ConsistentRead=True,
    ).get("Item")
    if profile is None:
        raise AppError(ErrorCode.NOT_FOUND, "Invite not found or expired")
    return owner_id, created_by_id, db_profile_id, normalize_permissions(invite.get("permissions", []))


def _commit_invite_redemption(
    invite_code: str,
    owner_id: str,
    db_profile_id: str,
    caller_account_id: str,
    share_item: dict[str, Any],
) -> None:
    uow = TransactUnitOfWork()
    uow.delete(
        tables.invites.table_name,
        {"inviteCode": invite_code},
        condition_expression="attribute_exists(inviteCode)",
    )
    uow.put(
        tables.shares.table_name,
        share_item,
        condition_expression="attribute_not_exists(targetAccountId)",
    )
    uow.condition_check(
        tables.profiles.table_name,
        {"ownerAccountId": owner_id, "profileId": db_profile_id},
        "attribute_exists(profileId)",
    )
    try:
        uow.commit(conflict_subcode="INVITE_REDEEM_CONFLICT")
    except AppError as exc:
        if exc.error_code != ErrorCode.CONFLICT:
            raise
        existing_share = tables.shares.get_item(
            Key={"profileId": db_profile_id, "targetAccountId": caller_account_id},
            ConsistentRead=True,
        ).get("Item")
        if existing_share is not None:
            raise AppError(ErrorCode.CONFLICT, "This profile is already shared with this user") from exc
        raise AppError(ErrorCode.NOT_FOUND, "Invite not found or expired") from exc


@router.route("POST", "/api/v1/profiles/invites/redeem", auth="cognito", require_mfa=False, cache_control="no-store")
def redeem_invite(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    body = _require_dict_body(req.json_body)
    raw_code = body.get("inviteCode")
    if not isinstance(raw_code, str) or not raw_code.strip():
        raise AppError(ErrorCode.INVALID_INPUT, "inviteCode is required")
    invite_code = raw_code.strip().upper()

    owner_id, created_by_id, db_profile_id, permissions = _resolve_redeemable_invite(
        invite_code,
        req.caller_account_id,
    )
    share_item: dict[str, Any] = {
        "profileId": db_profile_id,
        "targetAccountId": req.caller_account_id,
        "shareId": f"SHARE#{req.caller_account_id}",
        "ownerAccountId": owner_id,
        "permissions": permissions,
        "createdByAccountId": created_by_id,
        "createdAt": _utc_now_iso(),
    }
    _commit_invite_redemption(invite_code, owner_id, db_profile_id, req.caller_account_id, share_item)
    return json_response(
        {**share_item, "targetAccountId": strip_prefix(req.caller_account_id)},
        status_code=201,
    )


@router.route("GET", "/api/v1/profiles/{profileId}", auth="cognito", require_mfa=False, cache_control="no-store")
def get_profile(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    db_profile_id = ensure_profile_id(req.path_params["profileId"]) or ""
    owned = _get_owned_profile(req.caller_account_id, db_profile_id)
    if owned is not None:
        campaigns = _load_latest_campaigns([owned])
        return json_response(_format_profile(owned, is_owner=True, permissions=["READ", "WRITE"], campaigns=campaigns))

    shared = _get_valid_share(req.caller_account_id, db_profile_id)
    if shared is None:
        raise AppError(ErrorCode.NOT_FOUND, f"Profile {req.path_params['profileId']} not found")
    campaigns = _load_latest_campaigns([shared["profile"]])
    return json_response(
        _format_profile(
            shared["profile"],
            is_owner=False,
            permissions=normalize_permissions(shared["share"].get("permissions", [])),
            campaigns=campaigns,
        )
    )


@router.route("PATCH", "/api/v1/profiles/{profileId}", auth="cognito", require_mfa=False, cache_control="no-store")
def update_profile(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    db_profile_id = ensure_profile_id(req.path_params["profileId"]) or ""
    _require_owner_or_split(req.caller_account_id, db_profile_id)
    body = _require_dict_body(req.json_body)

    updates: dict[str, Any] = {}
    if "sellerName" in body and body["sellerName"] is not None:
        updates["sellerName"] = _validate_seller_name(body["sellerName"])
    updates.update(_extract_unit_fields(body))
    if not updates:
        raise AppError(ErrorCode.INVALID_INPUT, "At least one field must be provided")

    names = {"#updatedAt": "updatedAt"}
    values: dict[str, Any] = {":updatedAt": _utc_now_iso()}
    clauses = ["#updatedAt = :updatedAt"]
    for field, value in updates.items():
        names[f"#{field}"] = field
        values[f":{field}"] = value
        clauses.append(f"#{field} = :{field}")

    try:
        response = tables.profiles.update_item(
            Key={"ownerAccountId": req.caller_account_id, "profileId": db_profile_id},
            UpdateExpression=f"SET {', '.join(clauses)}",
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=values,
            ConditionExpression="attribute_exists(profileId)",
            ReturnValues="ALL_NEW",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise AppError(ErrorCode.NOT_FOUND, "Profile not found") from exc
        raise
    updated = dict(response["Attributes"])
    campaigns = _load_latest_campaigns([updated])
    return json_response(_format_profile(updated, is_owner=True, permissions=["READ", "WRITE"], campaigns=campaigns))


@router.route("DELETE", "/api/v1/profiles/{profileId}", auth="cognito", require_mfa=False, cache_control="no-store")
def delete_profile(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    db_profile_id = ensure_profile_id(req.path_params["profileId"]) or ""
    _require_owner_or_split(req.caller_account_id, db_profile_id)

    campaigns = query_all_items(
        tables.campaigns,
        {"KeyConditionExpression": Key("profileId").eq(db_profile_id), "ConsistentRead": True},
    )
    check_profile_deletion_guards(db_profile_id, campaigns)
    _cascade_delete_profile(req.caller_account_id, db_profile_id, campaigns)
    return json_response({"deleted": True})


@router.route("GET", "/api/v1/profiles/{profileId}/shares", auth="cognito", require_mfa=False, cache_control="no-store")
def list_shares(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    db_profile_id = ensure_profile_id(req.path_params["profileId"]) or ""
    if _get_owned_profile(req.caller_account_id, db_profile_id) is None:
        shared = _get_valid_share(req.caller_account_id, db_profile_id)
        if shared is None:
            raise AppError(ErrorCode.NOT_FOUND, f"Profile {req.path_params['profileId']} not found")
        if "WRITE" not in normalize_permissions(shared["share"].get("permissions", [])):
            raise AppError(ErrorCode.FORBIDDEN, "WRITE access required to list shares")

    shares = query_all_items(
        tables.shares,
        {"KeyConditionExpression": Key("profileId").eq(db_profile_id)},
    )
    account_keys = [{"accountId": str(share["targetAccountId"])} for share in shares if share.get("targetAccountId")]
    accounts_by_id: dict[str, dict[str, Any]] = {}

    def _on_account(item: dict[str, Any]) -> None:
        accounts_by_id[str(item["accountId"])] = _public_account(item)

    batch_get_chunked(tables.accounts.table_name, account_keys, _on_account, consistent_read=True)
    result = [
        {
            **share,
            "targetAccountId": strip_prefix(str(share["targetAccountId"])),
            "targetAccount": accounts_by_id.get(str(share["targetAccountId"])),
        }
        for share in shares
    ]
    return json_response(result)


def _find_account_id_by_email(trimmed_email: str) -> str:
    for candidate_email in dict.fromkeys((trimmed_email, trimmed_email.lower())):
        matches = tables.accounts.query(
            IndexName="email-index",
            KeyConditionExpression=Key("email").eq(candidate_email),
        ).get("Items", [])
        if matches:
            return str(matches[0]["accountId"])
    raise AppError(ErrorCode.NOT_FOUND, "Target account not found")


@router.route(
    "POST", "/api/v1/profiles/{profileId}/shares", auth="cognito", require_mfa=False, cache_control="no-store"
)
def create_share(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    db_profile_id = ensure_profile_id(req.path_params["profileId"]) or ""
    _require_owner_or_split(req.caller_account_id, db_profile_id)
    body = _require_dict_body(req.json_body)

    raw_email = body.get("targetAccountEmail")
    if not isinstance(raw_email, str) or not raw_email.strip():
        raise AppError(ErrorCode.INVALID_INPUT, "targetAccountEmail is required")
    permissions = _validate_permissions(body.get("permissions"))

    target_account_id = _find_account_id_by_email(raw_email.strip())
    if target_account_id == req.caller_account_id:
        raise AppError(ErrorCode.INVALID_INPUT, "Cannot share a profile with yourself")

    share_item: dict[str, Any] = {
        "profileId": db_profile_id,
        "targetAccountId": target_account_id,
        "shareId": f"SHARE#{target_account_id}",
        "ownerAccountId": req.caller_account_id,
        "permissions": permissions,
        "createdByAccountId": req.caller_account_id,
        "createdAt": _utc_now_iso(),
    }
    try:
        tables.shares.put_item(
            Item=share_item,
            ConditionExpression="attribute_not_exists(profileId) AND attribute_not_exists(targetAccountId)",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise AppError(ErrorCode.CONFLICT, "This profile is already shared with this user") from exc
        raise
    return json_response(
        {**share_item, "targetAccountId": strip_prefix(target_account_id)},
        status_code=201,
    )


@router.route(
    "DELETE",
    "/api/v1/profiles/{profileId}/shares/{targetAccountId}",
    auth="cognito",
    require_mfa=False,
    cache_control="no-store",
)
def delete_share(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    db_profile_id = ensure_profile_id(req.path_params["profileId"]) or ""
    _require_owner_or_split(req.caller_account_id, db_profile_id)
    db_target_id = ensure_account_id(req.path_params["targetAccountId"]) or ""
    tables.shares.delete_item(Key={"profileId": db_profile_id, "targetAccountId": db_target_id})
    return json_response({"deleted": True})


def _query_active_invites(req: HttpRequest) -> list[dict[str, Any]]:
    assert req.caller_account_id is not None
    db_profile_id = ensure_profile_id(req.path_params["profileId"]) or ""
    _require_owner_or_split(req.caller_account_id, db_profile_id)
    invites = query_all_items(
        tables.invites,
        {
            "IndexName": "profileId-index",
            "KeyConditionExpression": Key("profileId").eq(db_profile_id),
        },
    )
    now_epoch = int(time.time())
    return [dict(item) for item in invites if _is_invite_active(item, now_epoch)]


@router.route(
    "GET", "/api/v1/profiles/{profileId}/invites", auth="cognito", require_mfa=False, cache_control="no-store"
)
def list_invites(req: HttpRequest) -> HttpResponse:
    return json_response([_format_invite(item) for item in _query_active_invites(req)])


@router.route(
    "POST", "/api/v1/profiles/{profileId}/invites", auth="cognito", require_mfa=False, cache_control="no-store"
)
def create_invite(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    assert req.caller_sub is not None
    db_profile_id = ensure_profile_id(req.path_params["profileId"]) or ""
    _require_owner_or_split(req.caller_account_id, db_profile_id)
    body = _require_dict_body(req.json_body)
    permissions = _validate_permissions(body.get("permissions"))
    days = _resolve_expiry_days(body.get("expiresInDays"))

    invite_code = "".join(secrets.choice(_INVITE_ALPHABET) for _ in range(_INVITE_CODE_LENGTH))
    expires_at_epoch = int(time.time()) + days * 86400
    invite_item: dict[str, Any] = {
        "inviteCode": invite_code,
        "profileId": db_profile_id,
        "ownerAccountId": req.caller_account_id,
        "permissions": permissions,
        "createdBy": req.caller_sub,
        "createdByAccountId": req.caller_account_id,
        "createdAt": _utc_now_iso(),
        "expiresAt": expires_at_epoch,
        "used": False,
    }
    tables.invites.put_item(Item=invite_item, ConditionExpression="attribute_not_exists(inviteCode)")
    return json_response(_format_invite(invite_item), status_code=201)


@router.route(
    "DELETE",
    "/api/v1/profiles/{profileId}/invites/{inviteCode}",
    auth="cognito",
    require_mfa=False,
    cache_control="no-store",
)
def delete_invite(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    db_profile_id = ensure_profile_id(req.path_params["profileId"]) or ""
    _require_owner_or_split(req.caller_account_id, db_profile_id)
    invite_code = req.path_params["inviteCode"]
    invite = tables.invites.get_item(Key={"inviteCode": invite_code}, ConsistentRead=True).get("Item")
    if not isinstance(invite, Mapping) or invite.get("profileId") != db_profile_id:
        raise AppError(ErrorCode.NOT_FOUND, "Invite not found")
    tables.invites.delete_item(Key={"inviteCode": invite_code})
    return json_response({"deleted": True})


def _execute_ownership_transfer(
    profile: dict[str, Any],
    db_profile_id: str,
    db_new_owner_id: str,
) -> None:
    repair, failures = _repair_shares(db_profile_id, db_new_owner_id, profile["ownerAccountId"])
    if failures.transient or failures.permanent:
        _undo_share_repair(db_profile_id, repair)
        if failures.transient:
            raise AppError(ErrorCode.RESOURCE_BUSY, "Temporarily unable to update profile shares. Please retry.")
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to update profile shares. Please contact support.")

    try:
        _transfer_ownership(profile, db_profile_id, db_new_owner_id)
    except AppError:
        if _transfer_without_commit_confirmed(db_profile_id, profile["ownerAccountId"]):
            _undo_share_repair(db_profile_id, repair)
        raise
    except Exception as exc:
        if _transfer_without_commit_confirmed(db_profile_id, profile["ownerAccountId"]):
            _undo_share_repair(db_profile_id, repair)
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to transfer profile ownership") from exc

    _remove_new_owner_share_after_commit(db_profile_id, db_new_owner_id)


def _resolve_transfer_profile(
    req: HttpRequest,
    db_profile_id: str,
    *,
    is_mfa_admin: bool,
) -> dict[str, Any]:
    if is_mfa_admin:
        auth_event = {"identity": {"sub": req.caller_sub, "claims": req.claims}}
        return _get_and_verify_profile(db_profile_id, req.caller_account_id or "", auth_event)
    return _require_owner_or_split(req.caller_account_id or "", db_profile_id)


def _log_admin_transfer(
    req: HttpRequest,
    previous_owner: str,
    db_profile_id: str,
    db_new_owner_id: str,
) -> None:
    if previous_owner != req.caller_account_id:
        get_logger(__name__).info(
            "Admin transferred profile ownership",
            profile_id=db_profile_id,
            previous_owner=previous_owner,
            new_owner=db_new_owner_id,
            actor_sub=req.caller_sub,
        )


def _parse_new_owner_id(body: Mapping[str, Any]) -> str:
    raw_new_owner = body.get("newOwnerAccountId")
    if not isinstance(raw_new_owner, str) or not raw_new_owner.strip():
        raise AppError(ErrorCode.INVALID_INPUT, "newOwnerAccountId is required")
    return ensure_account_id(raw_new_owner.strip()) or ""


@router.route(
    "POST",
    "/api/v1/profiles/{profileId}/transfer",
    auth="cognito",
    require_mfa=False,
    cache_control="no-store",
)
def transfer_ownership(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    assert req.caller_sub is not None
    db_profile_id = ensure_profile_id(req.path_params["profileId"]) or ""
    db_new_owner_id = _parse_new_owner_id(_require_dict_body(req.json_body))

    is_mfa_admin = req.is_admin and req.has_mfa
    profile = _resolve_transfer_profile(req, db_profile_id, is_mfa_admin=is_mfa_admin)
    previous_owner = str(profile["ownerAccountId"])
    _verify_new_owner_has_share(db_profile_id, db_new_owner_id, is_mfa_admin)
    _execute_ownership_transfer(profile, db_profile_id, db_new_owner_id)
    if is_mfa_admin:
        _log_admin_transfer(req, previous_owner, db_profile_id, db_new_owner_id)
    updated_profile = {**profile, "ownerAccountId": db_new_owner_id}
    is_owner = db_new_owner_id == req.caller_account_id
    return json_response(
        _format_profile(
            updated_profile,
            is_owner=is_owner,
            permissions=["READ", "WRITE"] if is_owner else [],
            campaigns=_load_latest_campaigns([updated_profile]),
        )
    )


register_ui_routes(router)

lambda_handler = router.as_lambda_handler()
