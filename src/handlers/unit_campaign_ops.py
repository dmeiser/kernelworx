from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NoReturn, cast

from boto3.dynamodb.conditions import Key

from .unit_qr_ops import (
    format_unit_payment_methods,
    get_unit_item,
    require_dict_body,
    require_positive_int,
    utc_now_iso,
)

if TYPE_CHECKING:  # pragma: no cover
    from src.domain import units as ud
    from src.storage import unit_ledger as ledger
    from src.storage.uow import IdempotencyGuard, TransactUnitOfWork, expected_version_condition
    from src.utils import auth, ids, unit_auth
    from src.utils.dynamodb import batch_get_chunked, tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, json_response
    from src.utils.logging import get_logger
    from src.utils.pagination import query_all_items
    from src.utils.ui_helpers import format_iso_date_in_tz
else:  # pragma: no cover
    try:
        from domain import units as ud
        from storage import unit_ledger as ledger
        from storage.uow import IdempotencyGuard, TransactUnitOfWork, expected_version_condition
        from utils import auth, ids, unit_auth
        from utils.dynamodb import batch_get_chunked, tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, json_response
        from utils.logging import get_logger
        from utils.pagination import query_all_items
        from utils.ui_helpers import format_iso_date_in_tz
    except ModuleNotFoundError:
        from ..domain import units as ud
        from ..storage import unit_ledger as ledger
        from ..storage.uow import IdempotencyGuard, TransactUnitOfWork, expected_version_condition
        from ..utils import auth, ids, unit_auth
        from ..utils.dynamodb import batch_get_chunked, tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, json_response
        from ..utils.logging import get_logger
        from ..utils.pagination import query_all_items
        from ..utils.ui_helpers import format_iso_date_in_tz

logger = get_logger(__name__)

_MAX_JOIN_CODE_ATTEMPTS = 5
_MAX_IDEMPOTENCY_KEY_LENGTH = 128
_JOIN_OP = "joinUnitCampaign"
_REMOVE_MEMBER_OP = "removeUnitCampaignMember"
_IMMUTABLE_CAMPAIGN_MSG = "Scout is already joined to this Unit Campaign with a different campaign"
_REACTIVATE_CAMPAIGN_MSG = "Re-joining must reactivate the original Scout Campaign"


@dataclass(frozen=True)
class _JoinIdem:
    guard: IdempotencyGuard
    fingerprint: str
    scope: str
    payload: Mapping[str, Any]


def _optional_idempotency_key(raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str) or ids.has_control_chars(raw):
        raise AppError(ErrorCode.INVALID_INPUT, "idempotencyKey must be a valid string")
    cleaned = raw.strip()
    if not 1 <= len(cleaned) <= _MAX_IDEMPOTENCY_KEY_LENGTH:
        raise AppError(ErrorCode.INVALID_INPUT, "idempotencyKey must be between 1 and 128 characters")
    return cleaned


def _norm_prefixed(raw: Any, normalizer: Callable[[str | None], str | None], err_code: str, msg: str) -> str:
    value = normalizer(raw.strip()) if isinstance(raw, str) else None
    if not value or not ids.strip_prefix(value):
        raise AppError(err_code, msg)
    return value


def _optional_campaign_pk(raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise AppError(ErrorCode.INVALID_INPUT, "campaignId must be a string")
    if not raw.strip():
        return None
    return _norm_prefixed(raw, ids.ensure_campaign_id, ErrorCode.INVALID_INPUT, "campaignId is invalid")


def _get_profile_item(owner_id: str, db_pid: str) -> dict[str, Any] | None:
    item = tables.profiles.get_item(Key={"ownerAccountId": owner_id, "profileId": db_pid}, ConsistentRead=True).get(
        "Item"
    )
    return cast(dict[str, Any], dict(item)) if isinstance(item, Mapping) else None


def _catalog_name(catalog_id: str) -> str:
    item = tables.catalogs.get_item(Key={"catalogId": catalog_id}, ConsistentRead=True).get("Item")
    return str(item.get("catalogName", "")) if isinstance(item, Mapping) else ""


def _require_accessible_catalog(catalog_id: str, caller_account_id: str) -> dict[str, Any]:
    item = tables.catalogs.get_item(Key={"catalogId": catalog_id}, ConsistentRead=True).get("Item")
    if not isinstance(item, Mapping) or item.get("isDeleted"):
        raise AppError(ErrorCode.NOT_FOUND, "Catalog not found")
    if (
        item.get("isPublic") is True
        or item.get("catalogType") == "ADMIN_MANAGED"
        or item.get("ownerAccountId") == caller_account_id
    ):
        return dict(item)
    raise AppError(ErrorCode.NOT_FOUND, "Catalog not found")


def _format_uc_summary(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "unitCampaignId": str(item["unitCampaignId"]),
        "unitId": str(item["unitId"]),
        "campaignName": str(item["campaignName"]),
        "campaignYear": int(item["campaignYear"]),
        "joinCode": str(item["joinCode"]),
        "isActive": item.get("isActive", True) is not False,
        "version": int(item.get("version", 1)),
        "createdAt": str(item.get("createdAt", "")),
        "updatedAt": str(item.get("updatedAt", "")),
    }


def _load_uc_for_unit(unit_pk: str, raw_uc_id: str) -> dict[str, Any]:
    uc_pk = _norm_prefixed(raw_uc_id, ids.ensure_unit_campaign_id, ErrorCode.NOT_FOUND, "Unit Campaign not found")
    uc = get_unit_item(uc_pk, "METADATA")
    if uc is None or uc.get("unitId") != unit_pk:
        raise AppError(ErrorCode.NOT_FOUND, "Unit Campaign not found")
    return uc


def _load_active_join_target(raw_join_code: Any) -> tuple[str, dict[str, Any], dict[str, Any]]:
    code = ud.validate_join_code(raw_join_code)
    pointer = get_unit_item(f"JOIN#{code}", "POINTER")
    if pointer is None or pointer.get("isActive") is not True:
        raise AppError(ErrorCode.NOT_FOUND, "Join code not found or inactive")
    uc = get_unit_item(str(pointer["unitCampaignId"]), "METADATA")
    unit_meta = get_unit_item(str(pointer["unitId"]), "METADATA")
    if uc is None or uc.get("isActive") is not True or unit_meta is None:
        raise AppError(ErrorCode.NOT_FOUND, "Join code not found or inactive")
    return code, uc, unit_meta


def _profile_seller_name(db_profile_id: str, fallback: str) -> str:
    items = tables.profiles.query(
        IndexName="profileId-index", KeyConditionExpression=Key("profileId").eq(db_profile_id), Limit=1
    ).get("Items", [])
    return str(items[0]["sellerName"]) if items and items[0].get("sellerName") else fallback


def _share_allows(share: Mapping[str, Any], *, write_only: bool) -> bool:
    perms = auth.normalize_permissions(share.get("permissions", []))
    return "WRITE" in perms if write_only else ("READ" in perms or "WRITE" in perms)


def _list_caller_profiles(caller_account_id: str, *, write_only: bool) -> list[dict[str, Any]]:
    owned = query_all_items(tables.profiles, {"KeyConditionExpression": Key("ownerAccountId").eq(caller_account_id)})
    by_pid = {str(item["profileId"]): dict(item) for item in owned}
    shares = query_all_items(
        tables.shares,
        {"IndexName": "targetAccountId-index", "KeyConditionExpression": Key("targetAccountId").eq(caller_account_id)},
    )
    for share in shares:
        pid, owner_id = str(share.get("profileId", "")), str(share.get("ownerAccountId", ""))
        if not pid or pid in by_pid or not owner_id or not _share_allows(share, write_only=write_only):
            continue
        profile = _get_profile_item(owner_id, pid)
        if profile is not None:
            by_pid[pid] = profile
    return sorted(by_pid.values(), key=lambda p: (str(p.get("sellerName", "")).casefold(), str(p["profileId"])))


def _require_profile_write_profile(caller_account_id: str, db_profile_id: str) -> dict[str, Any]:
    owned = _get_profile_item(caller_account_id, db_profile_id)
    if owned is not None:
        return owned
    share = tables.shares.get_item(
        Key={"profileId": db_profile_id, "targetAccountId": caller_account_id}, ConsistentRead=True
    ).get("Item")
    if isinstance(share, Mapping):
        owner_id = str(share.get("ownerAccountId", ""))
        profile = _get_profile_item(owner_id, db_profile_id) if owner_id else None
        if profile is not None:
            perms = auth.normalize_permissions(share.get("permissions", []))
            if "WRITE" in perms:
                return profile
            if "READ" in perms:
                raise AppError(ErrorCode.FORBIDDEN, "You do not have WRITE access to this profile")
    raise AppError(ErrorCode.NOT_FOUND, "Profile not found")


def _format_membership(
    member: Mapping[str, Any], unit_meta: Mapping[str, Any], uc: Mapping[str, Any]
) -> dict[str, Any]:
    return {
        "unitCampaignId": str(member["unitCampaignId"]),
        "unitId": str(member["unitId"]),
        "profileId": str(member["profileId"]),
        "campaignId": str(member["campaignId"]),
        "status": str(member["status"]),
        "version": int(member["version"]),
        "unitDisplayName": str(unit_meta.get("displayName", "")),
        "campaignName": str(uc.get("campaignName", "")),
        "campaignYear": int(uc["campaignYear"]),
    }


def _removed_payload(uc_pk: str, db_pid: str, cid: str, version: int) -> dict[str, Any]:
    return {"unitCampaignId": uc_pk, "profileId": db_pid, "campaignId": cid, "status": "REMOVED", "version": version}


def _guard_item(db_cid: str, db_pid: str, unit_pk: str, uc_pk: str, ver: int, now: str) -> dict[str, Any]:
    # Omit unitCampaignId so profileId-unitCampaignId-index stays strictly on MEMBER#* rows.
    return {
        "pk": f"CAMPAIGN_JOIN#{db_cid}",
        "sk": "GUARD",
        "campaignId": db_cid,
        "profileId": db_pid,
        "unitId": unit_pk,
        "activeUnitCampaignId": uc_pk,
        "membershipVersion": ver,
        "updatedAt": now,
    }


def _member_item(
    uc_pk: str,
    unit_pk: str,
    db_pid: str,
    db_cid: str,
    seller: str,
    caller: str,
    now: str,
    *,
    profile_owner_account_id: str = "",
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "pk": uc_pk,
        "sk": f"MEMBER#{db_pid}",
        "unitCampaignId": uc_pk,
        "unitId": unit_pk,
        "profileId": db_pid,
        "campaignId": db_cid,
        "sellerName": seller,
        "status": "ACTIVE",
        "joinedByAccountId": caller,
        "joinedAt": now,
        "version": 1,
    }
    if profile_owner_account_id:
        item["profileOwnerAccountId"] = profile_owner_account_id
    return item


def _raise_campaign_conflict(
    fresh_camp: Mapping[str, Any] | None,
    expected_catalog_id: str,
    *,
    is_reactivation: bool,
) -> None:
    if fresh_camp is None:
        raise AppError(
            ErrorCode.CONFLICT,
            "Original Scout Campaign no longer exists",
            details={"subcode": "MEMBERSHIP_CAMPAIGN_DELETED"},
        )
    if fresh_camp.get("catalogId") != expected_catalog_id:
        if is_reactivation:
            raise AppError(
                ErrorCode.CONFLICT,
                "Original Scout Campaign changed catalog and cannot rejoin this Unit Campaign",
                details={"subcode": "MEMBERSHIP_CATALOG_MISMATCH"},
            )
        raise AppError(ErrorCode.INVALID_INPUT, "Selected Scout Campaign does not match the Unit Campaign catalog")


def _disambiguate_join_conflict(
    exc: AppError,
    uc_pk: str,
    db_pid: str,
    checked_campaign_id: str | None,
    expected_catalog_id: str,
    *,
    is_reactivation: bool,
) -> NoReturn:
    if exc.error_code != ErrorCode.CONFLICT:
        raise exc
    fresh_uc = get_unit_item(uc_pk, "METADATA")
    if fresh_uc is None or fresh_uc.get("isActive") is not True:
        raise AppError(ErrorCode.NOT_FOUND, "Join code not found or inactive") from exc
    if checked_campaign_id is not None:
        fresh_camp = tables.campaigns.get_item(
            Key={"profileId": db_pid, "campaignId": checked_campaign_id},
            ConsistentRead=True,
        ).get("Item")
        _raise_campaign_conflict(fresh_camp, expected_catalog_id, is_reactivation=is_reactivation)
    raise exc


def _guard_free_for_reactivation(db_cid: str, uc_pk: str) -> bool:
    guard = get_unit_item(f"CAMPAIGN_JOIN#{db_cid}", "GUARD")
    active_uc = guard.get("activeUnitCampaignId") if guard else None
    return not active_uc or active_uc == uc_pk


def _check_reactivation_campaign(
    campaign: Mapping[str, Any] | None, expected_catalog_id: str, stored_cid: str, uc_pk: str
) -> None:
    if campaign is None:
        raise AppError(
            ErrorCode.CONFLICT,
            "Original Scout Campaign no longer exists",
            details={"subcode": "MEMBERSHIP_CAMPAIGN_DELETED"},
        )
    if campaign.get("isActive") is False:
        raise AppError(
            ErrorCode.CONFLICT,
            "Original Scout Campaign is inactive and cannot rejoin this Unit Campaign",
            details={"subcode": "MEMBERSHIP_CAMPAIGN_INACTIVE"},
        )
    if campaign.get("catalogId") != expected_catalog_id:
        raise AppError(
            ErrorCode.CONFLICT,
            "Original Scout Campaign changed catalog and cannot rejoin this Unit Campaign",
            details={"subcode": "MEMBERSHIP_CATALOG_MISMATCH"},
        )
    if not _guard_free_for_reactivation(stored_cid, uc_pk):
        raise AppError(
            ErrorCode.CONFLICT,
            "This Scout Campaign is already joined to another Unit Campaign",
            details={"subcode": "CAMPAIGN_ALREADY_JOINED"},
        )


def _commit_join_uow(
    uow: TransactUnitOfWork,
    *,
    caller: str,
    result: dict[str, Any],
    status_code: int,
    conflict_subcode: str,
    conflict_message: str,
    idem: _JoinIdem | None,
) -> HttpResponse:
    if idem is None:
        uow.commit(conflict_subcode=conflict_subcode, conflict_message=conflict_message)
        return json_response(result, status_code=status_code)
    saved, replayed = idem.guard.commit_idempotent_with_status(
        uow,
        actor_id=caller,
        op=_JOIN_OP,
        scope=idem.scope,
        payload=idem.payload,
        result_payload=result,
        conflict_subcode=conflict_subcode,
        conflict_message=conflict_message,
        checked_fingerprint=idem.fingerprint,
    )
    return json_response(saved, status_code=200 if replayed else status_code)


def _reactivate_removed_membership(
    existing: Mapping[str, Any],
    uc: Mapping[str, Any],
    unit_meta: Mapping[str, Any],
    seller: str,
    caller: str,
    *,
    profile_owner_account_id: str = "",
    idem: _JoinIdem | None = None,
) -> HttpResponse:
    uc_pk, unit_pk, db_pid = str(uc["unitCampaignId"]), str(unit_meta["unitId"]), str(existing["profileId"])
    stored_cid = str(existing["campaignId"])
    campaign = tables.campaigns.get_item(Key={"profileId": db_pid, "campaignId": stored_cid}, ConsistentRead=True).get(
        "Item"
    )
    _check_reactivation_campaign(campaign, str(uc["catalogId"]), stored_cid, uc_pk)
    expected_ver = int(existing["version"])
    next_ver, now = expected_ver + 1, utc_now_iso()
    update_expr = (
        "SET #status = :active, joinedByAccountId = :caller, joinedAt = :now, sellerName = :seller, version = :next_ver"
    )
    update_values: dict[str, Any] = {
        ":active": "ACTIVE",
        ":removed": "REMOVED",
        ":caller": caller,
        ":now": now,
        ":seller": seller,
        ":next_ver": next_ver,
        ":expected_ver": expected_ver,
    }
    if profile_owner_account_id:
        update_expr += ", profileOwnerAccountId = :owner_id"
        update_values[":owner_id"] = profile_owner_account_id
    update_expr += " REMOVE removedByAccountId, removedAt"
    uow = TransactUnitOfWork()
    uow.condition_check(
        tables.units.table_name,
        {"pk": uc_pk, "sk": "METADATA"},
        "attribute_exists(pk) AND isActive = :true",
        expression_attribute_values={":true": True},
    )
    uow.update(
        tables.units.table_name,
        {"pk": uc_pk, "sk": f"MEMBER#{db_pid}"},
        update_expr,
        condition_expression="#status = :removed AND version = :expected_ver",
        expression_attribute_names={"#status": "status"},
        expression_attribute_values=update_values,
    )
    uow.update(
        tables.campaigns.table_name,
        {"profileId": db_pid, "campaignId": stored_cid},
        "SET unitId = :uid, unitCampaignId = :uc_id, updatedAt = :now",
        condition_expression="attribute_exists(campaignId) AND catalogId = :cat_id",
        expression_attribute_values={":uid": unit_pk, ":uc_id": uc_pk, ":now": now, ":cat_id": str(uc["catalogId"])},
    )
    uow.put(
        tables.units.table_name,
        _guard_item(stored_cid, db_pid, unit_pk, uc_pk, next_ver, now),
        condition_expression="attribute_not_exists(pk) OR attribute_not_exists(activeUnitCampaignId) OR activeUnitCampaignId = :none OR activeUnitCampaignId = :uc_pk",
        expression_attribute_values={":none": None, ":uc_pk": uc_pk},
    )
    result = _format_membership(
        {**dict(existing), "status": "ACTIVE", "version": next_ver, "joinedAt": now}, unit_meta, uc
    )
    try:
        response = _commit_join_uow(
            uow,
            caller=caller,
            result=result,
            status_code=200,
            conflict_subcode="CAMPAIGN_ALREADY_JOINED",
            conflict_message="This Scout Campaign cannot be reactivated in this Unit Campaign",
            idem=idem,
        )
    except AppError as exc:
        _disambiguate_join_conflict(exc, uc_pk, db_pid, stored_cid, str(uc["catalogId"]), is_reactivation=True)
    logger.info(
        "UNIT_CAMPAIGN_JOINED",
        unit_id=unit_pk,
        unit_campaign_id=uc_pk,
        profile_id=db_pid,
        campaign_id=stored_cid,
        actor_account_id=caller,
        reactivated=True,
    )
    return response


def _handle_existing_membership(
    existing: Mapping[str, Any],
    db_cid: str | None,
    uc: Mapping[str, Any],
    unit_meta: Mapping[str, Any],
    seller: str,
    caller: str,
    *,
    profile_owner_account_id: str = "",
    idem: _JoinIdem | None = None,
) -> HttpResponse:
    stored_cid = str(existing["campaignId"])
    if existing["status"] == "ACTIVE":
        if db_cid is not None and db_cid != stored_cid:
            raise AppError(
                ErrorCode.CONFLICT, _IMMUTABLE_CAMPAIGN_MSG, details={"subcode": "MEMBERSHIP_CAMPAIGN_IMMUTABLE"}
            )
        return json_response(_format_membership(existing, unit_meta, uc))
    if db_cid is not None and db_cid != stored_cid:
        raise AppError(
            ErrorCode.CONFLICT, _REACTIVATE_CAMPAIGN_MSG, details={"subcode": "MEMBERSHIP_CAMPAIGN_IMMUTABLE"}
        )
    return _reactivate_removed_membership(
        existing,
        uc,
        unit_meta,
        seller,
        caller,
        profile_owner_account_id=profile_owner_account_id,
        idem=idem,
    )


def _append_existing_campaign_link(
    uow: TransactUnitOfWork, db_pid: str, db_cid: str, uc: Mapping[str, Any], unit_pk: str, now: str
) -> None:
    campaign = tables.campaigns.get_item(Key={"profileId": db_pid, "campaignId": db_cid}, ConsistentRead=True).get(
        "Item"
    )
    if not isinstance(campaign, Mapping):
        raise AppError(ErrorCode.NOT_FOUND, "Campaign not found")
    if campaign.get("catalogId") != uc["catalogId"]:
        raise AppError(ErrorCode.INVALID_INPUT, "Selected Scout Campaign does not match the Unit Campaign catalog")
    uow.put(
        tables.units.table_name,
        _guard_item(db_cid, db_pid, unit_pk, str(uc["unitCampaignId"]), 1, now),
        condition_expression="attribute_not_exists(pk) OR attribute_not_exists(activeUnitCampaignId) OR activeUnitCampaignId = :none",
        expression_attribute_values={":none": None},
    )
    uow.update(
        tables.campaigns.table_name,
        {"profileId": db_pid, "campaignId": db_cid},
        "SET unitId = :uid, unitCampaignId = :uc_id, updatedAt = :now",
        condition_expression="attribute_exists(campaignId) AND catalogId = :cat_id",
        expression_attribute_values={
            ":uid": unit_pk,
            ":uc_id": str(uc["unitCampaignId"]),
            ":now": now,
            ":cat_id": str(uc["catalogId"]),
        },
    )


def _append_new_campaign_provision(
    uow: TransactUnitOfWork, uc: Mapping[str, Any], unit_meta: Mapping[str, Any], db_pid: str, owner_id: str, now: str
) -> str:
    target_cid = str(ids.ensure_campaign_id(str(uuid.uuid4())))
    unit_pk, uc_pk = str(unit_meta["unitId"]), str(uc["unitCampaignId"])
    uow.put(
        tables.campaigns.table_name,
        {
            "profileId": db_pid,
            "campaignId": target_cid,
            "campaignName": str(uc["campaignName"]),
            "campaignYear": int(uc["campaignYear"]),
            "catalogId": str(uc["catalogId"]),
            "unitId": unit_pk,
            "unitCampaignId": uc_pk,
            "unitType": str(unit_meta["unitType"]),
            "unitNumber": int(unit_meta["unitNumber"]),
            "city": str(unit_meta["city"]),
            "state": str(unit_meta["state"]),
            "totalOrders": 0,
            "totalRevenueCents": 0,
            "isActive": True,
            "createdAt": now,
            "updatedAt": now,
        },
        condition_expression="attribute_not_exists(campaignId)",
    )
    uow.put(
        tables.units.table_name,
        _guard_item(target_cid, db_pid, unit_pk, uc_pk, 1, now),
        condition_expression="attribute_not_exists(pk)",
    )
    uow.update(
        tables.profiles.table_name,
        {"ownerAccountId": owner_id, "profileId": db_pid},
        "SET latestCampaignId = :cid, updatedAt = :now",
        condition_expression="attribute_exists(profileId)",
        expression_attribute_values={":cid": target_cid, ":now": now},
    )
    return target_cid


def _commit_new_membership(
    uc: Mapping[str, Any],
    unit_meta: Mapping[str, Any],
    db_pid: str,
    db_cid: str | None,
    seller: str,
    caller: str,
    *,
    profile_owner_account_id: str = "",
    idem: _JoinIdem | None = None,
) -> HttpResponse:
    uc_pk, unit_pk, now = str(uc["unitCampaignId"]), str(unit_meta["unitId"]), utc_now_iso()
    uow = TransactUnitOfWork()
    uow.condition_check(
        tables.units.table_name,
        {"pk": uc_pk, "sk": "METADATA"},
        "attribute_exists(pk) AND isActive = :true",
        expression_attribute_values={":true": True},
    )
    if db_cid is not None:
        _append_existing_campaign_link(uow, db_pid, db_cid, uc, unit_pk, now)
        target_cid = db_cid
    else:
        target_cid = _append_new_campaign_provision(uow, uc, unit_meta, db_pid, profile_owner_account_id, now)
    member = _member_item(
        uc_pk,
        unit_pk,
        db_pid,
        target_cid,
        seller,
        caller,
        now,
        profile_owner_account_id=profile_owner_account_id,
    )
    uow.put(tables.units.table_name, member, condition_expression="attribute_not_exists(pk)")
    try:
        response = _commit_join_uow(
            uow,
            caller=caller,
            result=_format_membership(member, unit_meta, uc),
            status_code=201,
            conflict_subcode="CAMPAIGN_ALREADY_JOINED",
            conflict_message="This Scout Campaign is already joined to a Unit Campaign",
            idem=idem,
        )
    except AppError as exc:
        _disambiguate_join_conflict(exc, uc_pk, db_pid, db_cid, str(uc["catalogId"]), is_reactivation=False)
    logger.info(
        "UNIT_CAMPAIGN_JOINED",
        unit_id=unit_pk,
        unit_campaign_id=uc_pk,
        profile_id=db_pid,
        campaign_id=target_cid,
        actor_account_id=caller,
        reactivated=False,
    )
    return response


def _batch_uc_catalog_ids(uc_pks: Sequence[str]) -> dict[str, str]:
    keys = [{"pk": pk, "sk": "METADATA"} for pk in uc_pks]
    by_uc: dict[str, str] = {}

    def _on_item(item: dict[str, Any]) -> None:
        if item.get("catalogId"):
            by_uc[str(item["pk"])] = str(item["catalogId"])

    batch_get_chunked(tables.units.table_name, keys, _on_item, consistent_read=True)
    return by_uc


def _batch_catalog_names(catalog_ids: Sequence[str]) -> dict[str, str]:
    keys = [{"catalogId": cid} for cid in dict.fromkeys(catalog_ids)]
    by_cid: dict[str, str] = {}

    def _on_item(item: dict[str, Any]) -> None:
        by_cid[str(item["catalogId"])] = str(item.get("catalogName", ""))

    batch_get_chunked(tables.catalogs.table_name, keys, _on_item, consistent_read=True)
    return by_cid


def _active_seller_count(uc_pk: str) -> int:
    members = query_all_items(
        tables.units,
        {
            "KeyConditionExpression": Key("pk").eq(uc_pk) & Key("sk").begins_with("MEMBER#"),
            "ConsistentRead": True,
        },
    )
    return sum(1 for m in members if m.get("status") == "ACTIVE")


def list_unit_campaigns(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    meta, _ = unit_auth.verify_unit_admin(req.caller_account_id, req.path_params["unitId"])
    rows = query_all_items(
        tables.units,
        {
            "KeyConditionExpression": Key("pk").eq(str(meta["unitId"])) & Key("sk").begins_with("CAMPAIGN#"),
            "ConsistentRead": True,
        },
    )
    rows.sort(key=lambda r: (str(r.get("createdAt", "")), str(r.get("unitCampaignId", ""))), reverse=True)
    uc_catalog_by_pk = _batch_uc_catalog_ids([str(r["unitCampaignId"]) for r in rows])
    catalog_names = _batch_catalog_names(list(uc_catalog_by_pk.values()))
    campaigns = [
        {
            **_format_uc_summary(row),
            "catalogId": uc_catalog_by_pk.get(str(row["unitCampaignId"]), ""),
            "catalogName": catalog_names.get(uc_catalog_by_pk.get(str(row["unitCampaignId"]), ""), ""),
            "activeSellerCount": _active_seller_count(str(row["unitCampaignId"])),
        }
        for row in rows
    ]
    return json_response({"campaigns": campaigns})


def create_unit_campaign(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    meta, _ = unit_auth.verify_unit_admin(req.caller_account_id, req.path_params["unitId"])
    unit_pk = str(meta["unitId"])
    uc_input = ud.validate_unit_campaign_input(require_dict_body(req.json_body))
    catalog = _require_accessible_catalog(uc_input.catalog_id, req.caller_account_id)
    uc_id, now = str(ids.ensure_unit_campaign_id(str(uuid.uuid4()))), utc_now_iso()
    for _ in range(_MAX_JOIN_CODE_ATTEMPTS):
        join_code = ud.generate_join_code()
        base = {
            "unitCampaignId": uc_id,
            "unitId": unit_pk,
            "campaignName": uc_input.campaign_name,
            "campaignYear": uc_input.campaign_year,
            "joinCode": join_code,
            "isActive": True,
            "version": 1,
            "createdAt": now,
            "updatedAt": now,
        }
        # Omit catalogId on the Unit mirror so catalogId-index stays 1-to-1 on UC#/METADATA.
        uc_item = {
            "pk": uc_id,
            "sk": "METADATA",
            **base,
            "catalogId": uc_input.catalog_id,
            "createdByAccountId": req.caller_account_id,
            "updatedByAccountId": req.caller_account_id,
        }
        uow = TransactUnitOfWork()
        uow.put(tables.units.table_name, uc_item, condition_expression="attribute_not_exists(pk)")
        uow.put(
            tables.units.table_name,
            {"pk": unit_pk, "sk": f"CAMPAIGN#{uc_id}", **base},
            condition_expression="attribute_not_exists(pk)",
        )
        uow.put(
            tables.units.table_name,
            {"pk": f"JOIN#{join_code}", "sk": "POINTER", "unitCampaignId": uc_id, "unitId": unit_pk, "isActive": True},
            condition_expression="attribute_not_exists(pk)",
        )
        try:
            uow.commit(conflict_subcode="JOIN_CODE_COLLISION")
            return json_response(
                {
                    **_format_uc_summary(uc_item),
                    "catalogId": uc_input.catalog_id,
                    "catalogName": str(catalog.get("catalogName", "")),
                },
                status_code=201,
            )
        except AppError as exc:
            if exc.error_code != ErrorCode.CONFLICT:
                raise
    raise AppError(ErrorCode.CONFLICT, "Unable to allocate unique join code")


def _hydrate_member_seller_names(raw_members: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    keys = [
        {"ownerAccountId": str(m["profileOwnerAccountId"]), "profileId": str(m["profileId"])}
        for m in raw_members
        if m.get("profileOwnerAccountId")
    ]
    hydrated: dict[str, str] = {}

    def _on_profile(item: dict[str, Any]) -> None:
        if item.get("sellerName"):
            hydrated[str(item["profileId"])] = str(item["sellerName"])

    batch_get_chunked(tables.profiles.table_name, keys, _on_profile, consistent_read=True)
    return hydrated


def _resolve_member_seller_name(member: Mapping[str, Any], hydrated: Mapping[str, str]) -> str:
    pid = str(member["profileId"])
    if pid in hydrated:
        return hydrated[pid]
    return _profile_seller_name(pid, str(member.get("sellerName", "")))


def get_unit_campaign(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    meta, _ = unit_auth.verify_unit_admin(req.caller_account_id, req.path_params["unitId"])
    unit_pk = str(meta["unitId"])
    uc = _load_uc_for_unit(unit_pk, req.path_params["unitCampaignId"])
    raw_members = query_all_items(
        tables.units,
        {
            "KeyConditionExpression": Key("pk").eq(str(uc["unitCampaignId"])) & Key("sk").begins_with("MEMBER#"),
            "ConsistentRead": True,
        },
    )
    hydrated = _hydrate_member_seller_names(raw_members)
    members = [
        {
            "profileId": str(m["profileId"]),
            "campaignId": str(m["campaignId"]),
            "sellerName": _resolve_member_seller_name(m, hydrated),
            "status": str(m.get("status", "ACTIVE")),
            "version": int(m.get("version", 1)),
            "joinedAt": str(m.get("joinedAt", "")),
            "removedAt": m.get("removedAt"),
        }
        for m in raw_members
    ]
    members.sort(
        key=lambda m: (0 if m["status"] == "ACTIVE" else 1, str(m["sellerName"]).casefold(), str(m["profileId"]))
    )
    return json_response(
        {
            **_format_uc_summary(uc),
            "catalogId": str(uc["catalogId"]),
            "catalogName": _catalog_name(str(uc["catalogId"])),
            "unit": {"unitId": unit_pk, "displayName": str(meta.get("displayName", ""))},
            "paymentMethods": format_unit_payment_methods(meta, sign_qr=True),
            "members": members,
        }
    )


def update_unit_campaign(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    meta, _ = unit_auth.verify_unit_admin(req.caller_account_id, req.path_params["unitId"])
    unit_pk, body = str(meta["unitId"]), require_dict_body(req.json_body)
    if "catalogId" in body:
        raise AppError(ErrorCode.INVALID_INPUT, "Catalog cannot be changed for a Unit Campaign")
    expected_version = require_positive_int(body.get("expectedVersion"), "expectedVersion")
    uc = _load_uc_for_unit(unit_pk, req.path_params["unitCampaignId"])
    if not any(field in body for field in ("campaignName", "campaignYear", "isActive")):
        raise AppError(ErrorCode.INVALID_INPUT, "At least one Unit Campaign field must be provided")
    merged = ud.validate_unit_campaign_input(
        {
            "campaignName": body.get("campaignName", uc["campaignName"]),
            "campaignYear": body.get("campaignYear", int(uc["campaignYear"])),
            "catalogId": uc["catalogId"],
        }
    )
    is_active = body.get("isActive", uc.get("isActive", True) is not False)
    if not isinstance(is_active, bool):
        raise AppError(ErrorCode.INVALID_INPUT, "isActive must be a boolean")
    now, next_version, uc_pk = utc_now_iso(), expected_version + 1, str(uc["unitCampaignId"])
    cond_expr, cond_vals = expected_version_condition(expected_version)
    vals = {
        ":name": merged.campaign_name,
        ":year": merged.campaign_year,
        ":active": is_active,
        ":next_ver": next_version,
        ":now": now,
    }
    uow = TransactUnitOfWork()
    uow.update(
        tables.units.table_name,
        {"pk": uc_pk, "sk": "METADATA"},
        "SET campaignName = :name, campaignYear = :year, isActive = :active, version = :next_ver, updatedAt = :now, updatedByAccountId = :caller",
        condition_expression=cond_expr,
        expression_attribute_values={**cond_vals, **vals, ":caller": req.caller_account_id},
    )
    uow.update(
        tables.units.table_name,
        {"pk": unit_pk, "sk": f"CAMPAIGN#{uc_pk}"},
        "SET campaignName = :name, campaignYear = :year, isActive = :active, version = :next_ver, updatedAt = :now",
        expression_attribute_values=vals,
    )
    uow.update(
        tables.units.table_name,
        {"pk": f"JOIN#{uc['joinCode']}", "sk": "POINTER"},
        "SET isActive = :active",
        expression_attribute_values={":active": is_active},
    )
    uow.commit(
        conflict_subcode="VERSION_MISMATCH",
        conflict_message="Unit Campaign was modified concurrently — please refresh and try again",
    )
    updated = {
        **uc,
        "campaignName": merged.campaign_name,
        "campaignYear": merged.campaign_year,
        "isActive": is_active,
        "version": next_version,
        "updatedAt": now,
    }
    return json_response({**_format_uc_summary(updated), "catalogId": str(uc["catalogId"])})


def _batch_load_memberships(uc_pk: str, profile_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    keys = [{"pk": uc_pk, "sk": f"MEMBER#{pid}"} for pid in profile_ids]
    by_pid: dict[str, dict[str, Any]] = {}
    batch_get_chunked(
        tables.units.table_name,
        keys,
        lambda item: by_pid.__setitem__(str(item["profileId"]), dict(item)),
        consistent_read=True,
    )
    return by_pid


def _batch_load_campaign_guards(campaign_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    keys = [{"pk": f"CAMPAIGN_JOIN#{cid}", "sk": "GUARD"} for cid in dict.fromkeys(campaign_ids)]
    by_cid: dict[str, dict[str, Any]] = {}
    batch_get_chunked(
        tables.units.table_name,
        keys,
        lambda item: by_cid.__setitem__(str(item["pk"]).removeprefix("CAMPAIGN_JOIN#"), dict(item)),
        consistent_read=True,
    )
    return by_cid


def _campaign_joined_elsewhere(cid: str, uc_pk: str, guards_by_cid: Mapping[str, Mapping[str, Any]]) -> bool:
    guard = guards_by_cid.get(cid)
    active_uc = guard.get("activeUnitCampaignId") if guard else None
    return bool(active_uc) and active_uc != uc_pk


def _build_eligible_profile_entry(
    profile: Mapping[str, Any],
    campaigns: Sequence[Mapping[str, Any]],
    existing: Mapping[str, Any] | None,
    uc_pk: str,
    catalog_id: str,
    guards_by_cid: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    matching = [
        {
            "campaignId": str(c["campaignId"]),
            "campaignName": str(c.get("campaignName", "")),
            "campaignYear": int(c.get("campaignYear", 0)),
        }
        for c in campaigns
        if c.get("catalogId") == catalog_id
        and not _campaign_joined_elsewhere(str(c["campaignId"]), uc_pk, guards_by_cid)
    ]
    existing_membership: dict[str, Any] | None = None
    if existing is not None:
        existing_cid = str(existing["campaignId"])
        existing_camp = next((c for c in campaigns if str(c.get("campaignId")) == existing_cid), None)
        existing_membership = {
            "campaignId": existing_cid,
            "status": str(existing["status"]),
            "version": int(existing["version"]),
            "campaignExists": existing_camp is not None,
            "catalogMatches": bool(existing_camp is not None and existing_camp.get("catalogId") == catalog_id),
            "campaignAvailable": not _campaign_joined_elsewhere(existing_cid, uc_pk, guards_by_cid),
        }
    return {
        "profileId": str(profile["profileId"]),
        "sellerName": str(profile.get("sellerName", "")),
        "matchingCampaigns": matching,
        "existingMembership": existing_membership,
    }


def get_join_preview(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    code, uc, unit_meta = _load_active_join_target(req.path_params["joinCode"])
    uc_pk, catalog_id = str(uc["unitCampaignId"]), str(uc["catalogId"])
    profiles = _list_caller_profiles(req.caller_account_id, write_only=True)
    profile_ids = [str(p["profileId"]) for p in profiles]
    memberships_by_pid = _batch_load_memberships(uc_pk, profile_ids)
    campaigns_by_pid = {
        pid: query_all_items(
            tables.campaigns,
            {
                "KeyConditionExpression": Key("profileId").eq(pid),
                "ProjectionExpression": "campaignId, campaignName, campaignYear, catalogId, isActive",
            },
        )
        for pid in profile_ids
    }
    matching_campaign_ids = [
        str(c["campaignId"]) for camps in campaigns_by_pid.values() for c in camps if c.get("catalogId") == catalog_id
    ]
    existing_campaign_ids = [str(m["campaignId"]) for m in memberships_by_pid.values() if m.get("campaignId")]
    guards_by_cid = _batch_load_campaign_guards(list(dict.fromkeys([*matching_campaign_ids, *existing_campaign_ids])))
    eligible = [
        {
            **_build_eligible_profile_entry(
                profile,
                campaigns_by_pid[str(profile["profileId"])],
                memberships_by_pid.get(str(profile["profileId"])),
                uc_pk,
                catalog_id,
                guards_by_cid,
            ),
            "isOwner": profile.get("ownerAccountId") == req.caller_account_id,
        }
        for profile in profiles
    ]
    return json_response(
        {
            "unitCampaignId": uc_pk,
            "unitId": str(unit_meta["unitId"]),
            "unitDisplayName": str(unit_meta.get("displayName", "")),
            "unitType": str(unit_meta.get("unitType", "")),
            "unitNumber": int(unit_meta["unitNumber"]),
            "city": str(unit_meta.get("city", "")),
            "state": str(unit_meta.get("state", "")),
            "campaignName": str(uc["campaignName"]),
            "campaignYear": int(uc["campaignYear"]),
            "catalogId": catalog_id,
            "catalogName": _catalog_name(catalog_id),
            "joinCode": code,
            "eligibleProfiles": eligible,
        }
    )


def _guard_has_no_active_uc(db_cid: str) -> bool:
    guard = get_unit_item(f"CAMPAIGN_JOIN#{db_cid}", "GUARD")
    return not (guard and guard.get("activeUnitCampaignId"))


def _is_auto_eligible_campaign(camp: Mapping[str, Any], catalog_id: str) -> bool:
    return camp.get("isActive") is not False and camp.get("catalogId") == catalog_id


def _select_auto_campaign_id(db_pid: str, catalog_id: str) -> str | None:
    camps = query_all_items(
        tables.campaigns,
        {"KeyConditionExpression": Key("profileId").eq(db_pid), "ConsistentRead": True},
    )
    eligible = [c for c in camps if _is_auto_eligible_campaign(c, catalog_id)]
    eligible.sort(key=lambda c: (str(c.get("createdAt", "")), str(c["campaignId"])))
    for camp in eligible:
        cid = str(camp["campaignId"])
        if _guard_has_no_active_uc(cid):
            return cid
    return None


def _join_idempotency_guard(
    req: HttpRequest, body: Mapping[str, Any], uc_pk: str, caller: str
) -> tuple[_JoinIdem | None, dict[str, Any] | None]:
    raw_key = body["idempotencyKey"] if "idempotencyKey" in body else req.headers.get("idempotency-key")
    idem_key = _optional_idempotency_key(raw_key)
    if idem_key is None:
        return None, None
    scope = f"{uc_pk}#{idem_key}"
    guard = IdempotencyGuard(tables.units.table_name)
    fp, replay = guard.check(actor_id=caller, op=_JOIN_OP, scope=scope, payload=body)
    return _JoinIdem(guard=guard, fingerprint=fp, scope=scope, payload=body), replay


def _join_existing_or_new(
    uc: Mapping[str, Any],
    unit_meta: Mapping[str, Any],
    db_pid: str,
    db_cid: str | None,
    existing: Mapping[str, Any] | None,
    seller: str,
    owner_id: str,
    caller: str,
    idem: _JoinIdem | None,
) -> HttpResponse:
    if existing is not None:
        if db_cid is None and existing.get("status") == "ACTIVE":
            raise AppError(
                ErrorCode.CONFLICT,
                "This profile is already a member of this unit campaign",
                details={"subcode": "ALREADY_MEMBER"},
            )
        return _handle_existing_membership(
            existing, db_cid, uc, unit_meta, seller, caller, profile_owner_account_id=owner_id, idem=idem
        )
    target_cid = db_cid if db_cid is not None else _select_auto_campaign_id(db_pid, str(uc["catalogId"]))
    return _commit_new_membership(
        uc, unit_meta, db_pid, target_cid, seller, caller, profile_owner_account_id=owner_id, idem=idem
    )


def join_unit_campaign(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    body = require_dict_body(req.json_body)
    caller = req.caller_account_id
    _, uc, unit_meta = _load_active_join_target(body.get("joinCode"))
    db_pid = _norm_prefixed(
        body.get("profileId"), ids.ensure_profile_id, ErrorCode.INVALID_INPUT, "profileId is required"
    )
    db_cid = _optional_campaign_pk(body.get("campaignId"))
    profile = _require_profile_write_profile(caller, db_pid)
    seller = str(profile.get("sellerName", ""))
    owner_id = str(profile.get("ownerAccountId", ""))
    existing = get_unit_item(str(uc["unitCampaignId"]), f"MEMBER#{db_pid}")
    idem, replay = _join_idempotency_guard(req, body, str(uc["unitCampaignId"]), caller)
    if replay is not None:
        return json_response(replay, status_code=200)
    return _join_existing_or_new(uc, unit_meta, db_pid, db_cid, existing, seller, owner_id, caller, idem)


def _coerce_expected_version_str(raw: Any) -> Any:
    if not isinstance(raw, str):
        return raw
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise AppError(ErrorCode.INVALID_INPUT, "expectedVersion must be a positive integer") from exc


def _is_blank_expected_version(raw: Any) -> bool:
    if raw is None:
        return True
    return isinstance(raw, str) and not raw.strip()


def _required_expected_version(req: HttpRequest) -> int:
    raw: Any = req.query_params.get("expectedVersion")
    if isinstance(req.json_body, Mapping):
        raw = req.json_body.get("expectedVersion")
    if _is_blank_expected_version(raw):
        raise AppError(ErrorCode.INVALID_INPUT, "expectedVersion is required")
    return require_positive_int(_coerce_expected_version_str(raw), "expectedVersion")


def _member_removal_replay(
    req: HttpRequest, uc_pk: str, db_pid: str, expected_version: int
) -> tuple[IdempotencyGuard | None, str, dict[str, Any], dict[str, Any] | None]:
    raw_key = req.json_body.get("idempotencyKey") if isinstance(req.json_body, Mapping) else None
    if raw_key is None:
        raw_key = req.headers.get("idempotency-key")
    idem_key = _optional_idempotency_key(raw_key)
    if idem_key is None:
        return None, "", {}, None
    scope = f"{uc_pk}#{db_pid}#{idem_key}"
    payload = {"expectedVersion": expected_version}
    guard = IdempotencyGuard(tables.units.table_name)
    _, replay = guard.check(actor_id=str(req.caller_account_id), op=_REMOVE_MEMBER_OP, scope=scope, payload=payload)
    return guard, scope, payload, replay


def _commit_member_removal(
    uow: TransactUnitOfWork,
    *,
    caller: str,
    idem: IdempotencyGuard | None,
    scope: str,
    idem_payload: dict[str, Any],
    result: dict[str, Any],
) -> dict[str, Any]:
    conflict_message = "Member was modified concurrently — please refresh and try again"
    if idem is None:
        uow.commit(conflict_subcode="VERSION_MISMATCH", conflict_message=conflict_message)
        return result
    return idem.commit_idempotent(
        uow,
        actor_id=caller,
        op=_REMOVE_MEMBER_OP,
        scope=scope,
        payload=idem_payload,
        result_payload=result,
        conflict_subcode="VERSION_MISMATCH",
        conflict_message=conflict_message,
    )


def _build_member_removal_uow(
    uc_pk: str, db_pid: str, cid: str, expected_ver: int, caller: str, now: str
) -> TransactUnitOfWork:
    next_ver = expected_ver + 1
    uow = TransactUnitOfWork()
    uow.update(
        tables.units.table_name,
        {"pk": uc_pk, "sk": f"MEMBER#{db_pid}"},
        "SET #status = :removed, removedByAccountId = :caller, removedAt = :now, version = :next_ver",
        condition_expression="#status = :active AND version = :expected_ver",
        expression_attribute_names={"#status": "status"},
        expression_attribute_values={
            ":removed": "REMOVED",
            ":active": "ACTIVE",
            ":caller": caller,
            ":now": now,
            ":next_ver": next_ver,
            ":expected_ver": expected_ver,
        },
    )
    uow.update(
        tables.units.table_name,
        {"pk": f"CAMPAIGN_JOIN#{cid}", "sk": "GUARD"},
        "SET activeUnitCampaignId = :none, membershipVersion = :next_ver, updatedAt = :now",
        expression_attribute_values={":none": None, ":next_ver": next_ver, ":now": now},
    )
    return uow


def _verify_member_removal_version(
    member: Mapping[str, Any], expected_version: int, uc_pk: str, db_pid: str
) -> HttpResponse | None:
    if int(member["version"]) != expected_version:
        raise AppError(
            ErrorCode.CONFLICT,
            "Member was modified concurrently — please refresh and try again",
            details={"subcode": "VERSION_MISMATCH"},
        )
    if member.get("status") == "REMOVED":
        return json_response(_removed_payload(uc_pk, db_pid, str(member["campaignId"]), expected_version))
    return None


def remove_unit_campaign_member(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    meta, _ = unit_auth.verify_unit_admin(req.caller_account_id, req.path_params["unitId"])
    uc = _load_uc_for_unit(str(meta["unitId"]), req.path_params["unitCampaignId"])
    uc_pk = str(uc["unitCampaignId"])
    db_pid = _norm_prefixed(
        req.path_params["profileId"], ids.ensure_profile_id, ErrorCode.NOT_FOUND, "Member not found"
    )
    expected_version = _required_expected_version(req)
    member = get_unit_item(uc_pk, f"MEMBER#{db_pid}")
    if member is None:
        raise AppError(ErrorCode.NOT_FOUND, "Member not found")
    idem, scope, idem_payload, replay = _member_removal_replay(req, uc_pk, db_pid, expected_version)
    if replay is not None:
        return json_response(replay)
    already_removed = _verify_member_removal_version(member, expected_version, uc_pk, db_pid)
    if already_removed is not None:
        return already_removed
    unit_auth.assert_no_active_unit_campaign_signups(uc_pk, db_pid)
    cid = str(member["campaignId"])
    uow = _build_member_removal_uow(uc_pk, db_pid, cid, expected_version, req.caller_account_id, utc_now_iso())
    result = _commit_member_removal(
        uow,
        caller=req.caller_account_id,
        idem=idem,
        scope=scope,
        idem_payload=idem_payload,
        result=_removed_payload(uc_pk, db_pid, cid, expected_version + 1),
    )
    logger.info(
        "UNIT_CAMPAIGN_MEMBER_REMOVED",
        unit_id=str(meta["unitId"]),
        unit_campaign_id=uc_pk,
        profile_id=db_pid,
        campaign_id=cid,
        actor_account_id=req.caller_account_id,
    )
    return json_response(result)


def list_my_unit_memberships(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    profiles = _list_caller_profiles(req.caller_account_id, write_only=False)
    seller_by_pid = {str(p["profileId"]): str(p.get("sellerName", "")) for p in profiles}
    rows: list[dict[str, Any]] = []
    for pid in seller_by_pid:
        rows.extend(
            query_all_items(
                tables.units,
                {"IndexName": "profileId-unitCampaignId-index", "KeyConditionExpression": Key("profileId").eq(pid)},
            )
        )
    keys = [{"pk": pk, "sk": "METADATA"} for pk in dict.fromkeys(str(r["unitCampaignId"]) for r in rows)] + [
        {"pk": pk, "sk": "METADATA"} for pk in dict.fromkeys(str(r["unitId"]) for r in rows)
    ]
    meta_by_pk: dict[str, dict[str, Any]] = {}
    batch_get_chunked(
        tables.units.table_name,
        keys,
        lambda item: meta_by_pk.__setitem__(str(item["pk"]), dict(item)),
        consistent_read=True,
    )
    memberships = [
        {
            "unitCampaignId": str(r["unitCampaignId"]),
            "unitId": str(r["unitId"]),
            "profileId": str(r["profileId"]),
            "campaignId": str(r["campaignId"]),
            "sellerName": seller_by_pid.get(str(r["profileId"]), str(r.get("sellerName", ""))),
            "unitDisplayName": str(meta_by_pk.get(str(r["unitId"]), {}).get("displayName", "")),
            "campaignName": str(meta_by_pk.get(str(r["unitCampaignId"]), {}).get("campaignName", "")),
            "campaignYear": int(meta_by_pk.get(str(r["unitCampaignId"]), {}).get("campaignYear", 0)),
            "status": str(r.get("status", "ACTIVE")),
            "version": int(r.get("version", 1)),
            "joinedAt": str(r.get("joinedAt", "")),
            "removedAt": r.get("removedAt"),
        }
        for r in rows
    ]
    memberships.sort(
        key=lambda m: (0 if m["status"] == "ACTIVE" else 1, str(m["sellerName"]).casefold(), str(m["unitCampaignId"]))
    )
    return json_response({"memberships": memberships})


def unit_campaign_has_we_owe(unit_campaign_pk: str) -> bool:
    pk_cond = Key("pk").eq(unit_campaign_pk)
    obligations = tables.unit_campaign_ledger.query(
        KeyConditionExpression=pk_cond & Key("sk").begins_with("WE_OWE#"),
        ConsistentRead=True,
        Limit=1,
        ProjectionExpression="sk",
    ).get("Items", [])
    if obligations:
        return True
    events = query_all_items(
        tables.unit_campaign_ledger,
        {
            "KeyConditionExpression": pk_cond & Key("sk").begins_with("EVENT#"),
            "ConsistentRead": True,
            "ProjectionExpression": "weOweEnabled",
        },
    )
    if any(item.get("weOweEnabled") is True for item in events):
        return True
    balances = query_all_items(
        tables.unit_campaign_ledger,
        {
            "KeyConditionExpression": pk_cond & Key("sk").begins_with("BAL#"),
            "ConsistentRead": True,
            "ProjectionExpression": "soldInPossessionQty",
        },
    )
    return any(ledger.as_int(item.get("soldInPossessionQty")) > 0 for item in balances)


def _credit_events_map(summary: Mapping[str, Any]) -> Mapping[str, Any]:
    raw = summary.get("byShowAndSellId")
    return raw if isinstance(raw, Mapping) else {}


def _credit_event_place_and_start(event: Mapping[str, Any] | None) -> tuple[str, str]:
    if event is None:
        return "Show & Sell Event", ""
    location = str(event.get("locationName") or "Show & Sell Event")
    return location, str(event.get("startAt") or "")


def _format_credit_event(
    show_and_sell_id: str,
    credit: Mapping[str, Any],
    event: Mapping[str, Any] | None,
    unit_tz: str,
) -> dict[str, Any]:
    location, start_at = _credit_event_place_and_start(event)
    return {
        "showAndSellId": show_and_sell_id,
        "locationName": location,
        "startAt": start_at,
        "eventDate": format_iso_date_in_tz(start_at, unit_tz),
        "actualMinutes": ledger.as_int(credit.get("actualMinutes")),
        "amountCents": ledger.as_int(credit.get("amountCents")),
    }


def _credit_seller_name(profile_id: str, live_names: Mapping[str, str], member_names: Mapping[str, str]) -> str:
    name = live_names.get(profile_id) or member_names.get(profile_id)
    return name if name else profile_id


def _format_scout_credit_entry(
    summary: Mapping[str, Any],
    events_by_id: Mapping[str, Mapping[str, Any]],
    live_names: Mapping[str, str],
    member_names: Mapping[str, str],
    unit_tz: str,
) -> dict[str, Any] | None:
    profile_id = str(summary.get("profileId", ""))
    by_event = _credit_events_map(summary)
    events = [
        _format_credit_event(str(eid), credit, events_by_id.get(str(eid)), unit_tz)
        for eid, credit in by_event.items()
        if isinstance(credit, Mapping)
    ]
    events.sort(key=lambda e: (str(e["startAt"]), str(e["showAndSellId"])))
    approved = ledger.as_int(summary.get("approvedAmountCents"))
    if approved <= 0 and not events:
        return None
    return {
        "profileId": profile_id,
        "campaignId": str(summary.get("campaignId", "")),
        "sellerName": _credit_seller_name(profile_id, live_names, member_names),
        "approvedAmountCents": approved,
        "eventCount": len(events),
        "events": events,
    }


def _credit_profile_ids(summaries: Sequence[Mapping[str, Any]], members: Sequence[Mapping[str, Any]]) -> set[str]:
    profile_ids = {str(s["profileId"]) for s in summaries if s.get("profileId")}
    profile_ids.update(str(m["profileId"]) for m in members if m.get("profileId"))
    return profile_ids


def _member_seller_names(members: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    return {str(m["profileId"]): str(m.get("sellerName") or "") for m in members if m.get("profileId")}


def _build_credits_payload(uc_pk: str, unit_tz: str) -> dict[str, Any]:
    summaries = ledger.query_ledger_prefix(uc_pk, "CREDIT_SUMMARY#")
    events_by_id = {
        str(row["showAndSellId"]): row
        for row in ledger.query_ledger_prefix(uc_pk, "EVENT#")
        if row.get("showAndSellId")
    }
    members = ledger.load_uc_members(uc_pk)
    live_names = unit_auth.hydrate_live_seller_names(members, profile_ids=_credit_profile_ids(summaries, members))
    member_names = _member_seller_names(members)
    scouts = [
        entry
        for summary in summaries
        if (entry := _format_scout_credit_entry(summary, events_by_id, live_names, member_names, unit_tz)) is not None
    ]
    scouts.sort(key=lambda item: (str(item["sellerName"]).casefold(), str(item["profileId"])))
    return {
        "unitCampaignId": uc_pk,
        "unitTimezone": unit_tz,
        "totalApprovedAmountCents": sum(ledger.as_int(s["approvedAmountCents"]) for s in scouts),
        "scouts": scouts,
    }


def get_unit_campaign_credits(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    meta, _ = unit_auth.verify_unit_admin(req.caller_account_id, req.path_params["unitId"])
    uc = _load_uc_for_unit(str(meta["unitId"]), req.path_params["unitCampaignId"])
    unit_tz = str(meta.get("timezone") or "UTC")
    return json_response(_build_credits_payload(str(uc["unitCampaignId"]), unit_tz))
