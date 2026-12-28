"""Unit-campaign Lambda handlers (Show & Sell slice 2); rows and guards ride the units table."""

import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from botocore.exceptions import ClientError

try:  # pragma: no cover
    from domain.units import generate_join_code, validate_idempotency_key
    from handlers.unit_payment_ops import _clean_text, _db_caller
    from storage.uow import TransactUnitOfWork, check_idempotency_replay, compute_request_fingerprint, version_condition
    from utils.auth import require_profile_access
    from utils.dynamodb import tables
    from utils.errors import AppError, ErrorCode
    from utils.ids import ensure_campaign_id, ensure_catalog_id, ensure_profile_id
    from utils.unit_auth import assert_no_active_unit_campaign_signups, require_unit_admin
except ModuleNotFoundError:  # pragma: no cover
    from ..domain.units import generate_join_code, validate_idempotency_key
    from ..handlers.unit_payment_ops import _clean_text, _db_caller
    from ..storage.uow import TransactUnitOfWork, check_idempotency_replay  # isort: split
    from ..storage.uow import compute_request_fingerprint, version_condition
    from ..utils.auth import require_profile_access
    from ..utils.dynamodb import tables
    from ..utils.errors import AppError, ErrorCode
    from ..utils.ids import ensure_campaign_id, ensure_catalog_id, ensure_profile_id
    from ..utils.unit_auth import assert_no_active_unit_campaign_signups, require_unit_admin

_UC_ID_PREFIX, _JOIN_PK_PREFIX, _GUARD_PK_PREFIX = "UC#", "JOIN#", "CAMPAIGN_JOIN#"
_GUARD_SK, _POINTER_SK, _MEMBER_SK_SEPARATOR, _EMPTY_ACTIVE = "GUARD", "POINTER", "#MEMBER#", ""
_ACTIVE_STATUS, _REMOVED_STATUS, _CONDITION_FAILED = "ACTIVE", "REMOVED", "ConditionalCheckFailed"
_MAX_CAMPAIGN_NAME_LENGTH, _MIN_CAMPAIGN_YEAR, _MAX_CAMPAIGN_YEAR = 120, 2000, 2100

QueuedResult = Tuple[Optional[Dict[str, Any]], Optional[Callable[[List[Dict[str, Any]], ClientError], None]]]
WriteQueue = Callable[[TransactUnitOfWork], QueuedResult]


def _now_iso() -> str:
    """The current UTC time in ISO-8601 form, for record stamps."""
    return datetime.now(timezone.utc).isoformat()


def _require_version(arguments: Dict[str, Any]) -> int:
    """The caller-read record version guarding an optimistic-lock write."""
    value = arguments.get("expectedVersion")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise AppError(ErrorCode.INVALID_INPUT, "expectedVersion must be a non-negative integer")
    return value


def _require_campaign_name(arguments: Dict[str, Any]) -> str:
    """The campaign name argument: non-blank and bounded."""
    name: str = _clean_text(arguments, "campaignName")
    if len(name) > _MAX_CAMPAIGN_NAME_LENGTH:
        raise AppError(ErrorCode.INVALID_INPUT, f"campaignName must be at most {_MAX_CAMPAIGN_NAME_LENGTH} characters")
    return name


def _require_campaign_year(arguments: Dict[str, Any]) -> int:
    """The campaign year argument: a true int inside the supported range."""
    value = arguments.get("campaignYear")
    if isinstance(value, bool) or not isinstance(value, int) or not _MIN_CAMPAIGN_YEAR <= value <= _MAX_CAMPAIGN_YEAR:
        raise AppError(ErrorCode.INVALID_INPUT, f"campaignYear must be {_MIN_CAMPAIGN_YEAR}-{_MAX_CAMPAIGN_YEAR}")
    return value


def _get_item(table: Any, pk: str, sk: str) -> Optional[Dict[str, Any]]:
    """A strongly consistent base-table read; None when the row is missing."""
    item: Optional[Dict[str, Any]] = table.get_item(Key={"pk": pk, "sk": sk}, ConsistentRead=True).get("Item")
    return item


def _split_unit_campaign_id(unit_campaign_id: str) -> Tuple[str, str]:
    """The (unitId, UC row sort key) encoded inside a campaign id."""
    parts = unit_campaign_id.split("#")
    if len(parts) != 3 or parts[0] != "UC":
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid unit campaign id")
    return parts[1], f"{_UC_ID_PREFIX}{parts[2]}"


def _load_unit_campaign(unit_id: str, uc_sk: str) -> Dict[str, Any]:
    """The stored campaign row under its unit's partition; missing is NOT_FOUND."""
    item = _get_item(tables.units, f"UNIT#{unit_id}", uc_sk)
    if item is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit campaign not found")
    return item


def _load_join_target(join_code: str) -> Tuple[str, Dict[str, Any]]:
    """The (unitId, campaign row) a join code points at."""
    pointer = _get_item(tables.units, f"{_JOIN_PK_PREFIX}{join_code}", _POINTER_SK)
    if pointer is None:
        raise AppError(ErrorCode.NOT_FOUND, "Join code not found")
    unit_id, uc_sk = _split_unit_campaign_id(str(pointer.get("unitCampaignId", "")))
    return unit_id, _load_unit_campaign(unit_id, uc_sk)


def _assert_catalog_match(row: Dict[str, Any], camp: Dict[str, Any]) -> None:
    camp_cat = ensure_catalog_id(str(camp.get("catalogId") or "").strip())
    uc_cat = ensure_catalog_id(str(row.get("catalogId") or "").strip())
    if not camp_cat or camp_cat != uc_cat:
        raise AppError(ErrorCode.CONFLICT, "Seller campaign catalog must match the unit campaign catalog")


def _assert_membership_binding(existing: Optional[Dict[str, Any]], db_campaign_id: str) -> None:
    if existing is not None and existing.get("campaignId") != db_campaign_id:
        raise AppError(ErrorCode.CONFLICT, "Scout membership is already bound to a different seller campaign")


def _catalog_row(catalog_id: str) -> Optional[Dict[str, Any]]:
    """The catalog row for one id, or None when missing."""
    item: Optional[Dict[str, Any]] = tables.catalogs.get_item(Key={"catalogId": catalog_id}).get("Item")
    return item


def _catalog_is_shared(catalog: Dict[str, Any], db_caller: str) -> bool:
    """True when the catalog is public, admin-managed, or owned by the caller."""
    return (
        bool(catalog.get("isPublic"))
        or catalog.get("ownerAccountId") == db_caller
        or catalog.get("catalogType") == "ADMIN_MANAGED"
    )


def _assert_catalog_usable(arguments: Dict[str, Any], db_caller: str) -> str:
    """Validate the catalogId argument and the caller's right to sell from it."""
    catalog_id: Optional[str] = ensure_catalog_id(_clean_text(arguments, "catalogId"))
    assert catalog_id is not None
    catalog = _catalog_row(catalog_id)
    if catalog is None or catalog.get("isDeleted") is True:
        raise AppError(ErrorCode.NOT_FOUND, "Catalog not found")
    if not _catalog_is_shared(catalog, db_caller):
        raise AppError(ErrorCode.FORBIDDEN, "You do not have access to this catalog")
    return catalog_id


def _catalog_name(catalog_id: str) -> Optional[str]:
    """The catalog's display name, best-effort; a missing catalog yields None."""
    row = _catalog_row(catalog_id)
    return str(row["catalogName"]) if row is not None and isinstance(row.get("catalogName"), str) else None


def _is_condition_failed(reasons: List[Dict[str, Any]], idx: int) -> bool:
    """True when the cancellation reason at ``idx`` is a conditional-check failure."""
    return len(reasons) > idx and str(reasons[idx].get("Code", "")) == _CONDITION_FAILED


def _join_cancellation(reasons: List[Dict[str, Any]], error: ClientError) -> None:
    """Map a cancelled join transaction to the membership conflict it hit."""
    if _is_condition_failed(reasons, 0):
        raise AppError(
            ErrorCode.CONFLICT, "This seller campaign already has an active unit campaign membership"
        ) from error
    if _is_condition_failed(reasons, 1):
        raise AppError(ErrorCode.CONFLICT, "This profile is already a member of this unit campaign") from error


def _redeem_cancellation(reasons: List[Dict[str, Any]], error: ClientError) -> None:
    """Map a cancelled redeem transaction to the invite conflict it hit."""
    if _is_condition_failed(reasons, 0) or _is_condition_failed(reasons, 1):
        raise AppError(ErrorCode.INVITE_ALREADY_USED, "This invite has already been redeemed") from error
    if _is_condition_failed(reasons, 2):
        raise AppError(ErrorCode.ALREADY_EXISTS, "This account already has access to this unit") from error


def _commit_unit_write(args: Dict[str, Any], caller_id: str, operation: str, result_id: str, queue: WriteQueue) -> Any:
    """Replay-guarded write skeleton: queue, mark, and commit the writes."""
    db_caller = _db_caller(caller_id)
    idem_key = validate_idempotency_key(args.get("idempotencyKey"))
    fingerprint = compute_request_fingerprint(args)
    replay: Optional[Dict[str, Any]] = check_idempotency_replay(
        tables.units, actor_id=db_caller, operation=operation, scope=idem_key, request_fingerprint=fingerprint
    )
    if replay is not None:
        return replay
    unit = TransactUnitOfWork()
    view, hook = queue(unit)
    unit.add_idempotency_marker(
        tables.units.table_name,
        actor_id=db_caller,
        operation=operation,
        scope=idem_key,
        request_fingerprint=fingerprint,
        result_id=result_id,
        result_payload=view,
    )
    unit.commit(on_cancellation=hook)
    return view


def create_unit_campaign(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Create a unit campaign selling from the caller-usable catalog."""
    unit_id = _clean_text(arguments, "unitId")
    require_unit_admin(unit_id, caller_id)
    name, year = _require_campaign_name(arguments), _require_campaign_year(arguments)
    catalog_id = _assert_catalog_usable(arguments, _db_caller(caller_id))
    return _commit_unit_write(
        arguments, caller_id, "createUnitCampaign", unit_id, lambda u: _queue_create(u, unit_id, name, year, catalog_id)
    )


def _queue_create(unit: TransactUnitOfWork, unit_id: str, name: str, year: int, catalog_id: str) -> QueuedResult:
    """Queue the campaign row and its join-code pointer; return the view."""
    uc_uuid = str(uuid.uuid4())
    unit_campaign_id = f"{_UC_ID_PREFIX}{unit_id}#{uc_uuid}"
    uc_sk = f"{_UC_ID_PREFIX}{uc_uuid}"
    join_code, now_iso = generate_join_code(), _now_iso()
    row: Dict[str, Any] = {
        "pk": f"UNIT#{unit_id}",
        "sk": uc_sk,
        "unitCampaignId": unit_campaign_id,
        "unitId": unit_id,
        "campaignName": name,
        "campaignYear": year,
        "catalogId": catalog_id,
        "joinCode": join_code,
        "isActive": True,
        "version": 1,
        "createdAt": now_iso,
        "updatedAt": now_iso,
    }
    unit.put(tables.units.table_name, row)
    unit.put(
        tables.units.table_name,
        {"pk": f"{_JOIN_PK_PREFIX}{join_code}", "sk": _POINTER_SK, "unitCampaignId": unit_campaign_id},
        condition="attribute_not_exists(pk)",
    )
    return row, None


def update_unit_campaign(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Apply the provided fields to one unit campaign under a version guard."""
    unit_campaign_id = _clean_text(arguments, "unitCampaignId")
    unit_id, uc_sk = _split_unit_campaign_id(unit_campaign_id)
    require_unit_admin(unit_id, caller_id)
    return _commit_unit_write(
        arguments, caller_id, "updateUnitCampaign", unit_campaign_id, lambda u: _queue_update(u, arguments)
    )


def _queue_update(unit: TransactUnitOfWork, arguments: Dict[str, Any]) -> QueuedResult:
    """Queue the version-guarded field update; return the updated view."""
    unit_id, uc_sk = _split_unit_campaign_id(_clean_text(arguments, "unitCampaignId"))
    row = _load_unit_campaign(unit_id, uc_sk)
    expected_version = _require_version(arguments)
    given_name = arguments.get("campaignName")
    name = _require_campaign_name(arguments) if given_name is not None else str(row.get("campaignName", ""))
    given_year = arguments.get("campaignYear")
    year = int(row.get("campaignYear", _MIN_CAMPAIGN_YEAR)) if given_year is None else _require_campaign_year(arguments)
    active = arguments.get("isActive")
    resolved_active = bool(row.get("isActive", True)) if active is None else bool(active)
    now_iso = _now_iso()
    condition, names, values = version_condition(expected_version)
    values.update({":name": name, ":year": year, ":active": resolved_active, ":updated": now_iso, ":one": 1})
    unit.update(
        tables.units.table_name,
        {"pk": f"UNIT#{unit_id}", "sk": uc_sk},
        "SET campaignName = :name, campaignYear = :year, isActive = :active, #v = #v + :one, updatedAt = :updated",
        condition=condition,
        expr_names=names,
        expr_values=values,
    )
    updated: Dict[str, Any] = {**row, "version": expected_version + 1}
    updated.update(campaignName=name, campaignYear=year, isActive=resolved_active, updatedAt=now_iso)
    return updated, None


def unit_campaign_join_info(arguments: Dict[str, Any]) -> Dict[str, Any]:
    """The join page's data for one join code; a deactivated campaign discloses nothing."""
    join_code = _clean_text(arguments, "joinCode").upper()
    unit_id, row = _load_join_target(join_code)
    if not bool(row.get("isActive", True)):
        raise AppError(ErrorCode.NOT_FOUND, "Unit campaign not found")
    unit_metadata = _get_item(tables.units, f"UNIT#{unit_id}", "METADATA")
    if unit_metadata is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit not found")
    return {
        "unitCampaignId": row.get("unitCampaignId"),
        "unitId": unit_id,
        "unitDisplayName": str(unit_metadata.get("displayName", "")),
        "unitType": unit_metadata.get("unitType"),
        "unitNumber": int(unit_metadata["unitNumber"]) if unit_metadata.get("unitNumber") is not None else None,
        "city": unit_metadata.get("city"),
        "state": unit_metadata.get("state"),
        "campaignName": row.get("campaignName"),
        "campaignYear": int(row["campaignYear"]) if row.get("campaignYear") is not None else None,
        "catalogId": row.get("catalogId"),
        "catalogName": _catalog_name(str(row.get("catalogId", ""))),
        "isActive": row.get("isActive", True),
    }


def join_unit_campaign(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Link one of the caller's profiles to a unit campaign via its join code."""
    db_profile_id = ensure_profile_id(_clean_text(arguments, "profileId"))
    assert db_profile_id is not None
    require_profile_access(caller_id, db_profile_id, "WRITE")
    db_caller = _db_caller(caller_id)
    return _commit_unit_write(
        arguments, caller_id, "joinUnitCampaign", db_profile_id, lambda u: _queue_join(u, arguments, db_caller)
    )


def _queue_join(unit: TransactUnitOfWork, arguments: Dict[str, Any], db_caller: str) -> QueuedResult:
    """Queue the seller-campaign guard and the membership row; return the view."""
    join_code = _clean_text(arguments, "joinCode").upper()
    db_profile_id = ensure_profile_id(_clean_text(arguments, "profileId"))
    db_campaign_id = ensure_campaign_id(_clean_text(arguments, "campaignId"))
    unit_id, row = _load_join_target(join_code)
    if not row.get("isActive"):
        raise AppError(ErrorCode.NOT_FOUND, "This unit campaign is not accepting new sellers")
    camp_key = {"profileId": db_profile_id, "campaignId": db_campaign_id}
    camp = tables.campaigns.get_item(Key=camp_key, ConsistentRead=True).get("Item")
    if camp is None:
        raise AppError(ErrorCode.NOT_FOUND, "Campaign not found")
    _assert_catalog_match(row, camp)
    unit_pk = f"UNIT#{unit_id}"
    existing = _get_item(tables.units, unit_pk, f"{row['sk']}{_MEMBER_SK_SEPARATOR}{db_profile_id}")
    _assert_membership_binding(existing, db_campaign_id)
    member: Dict[str, Any] = {
        "pk": unit_pk,
        "sk": f"{row['sk']}{_MEMBER_SK_SEPARATOR}{db_profile_id}",
        "profileId": db_profile_id,
        "unitCampaignId": row["unitCampaignId"],
        "unitId": unit_id,
        "campaignId": db_campaign_id,
        "status": _ACTIVE_STATUS,
        "joinedByAccountId": db_caller,
        "joinedAt": _now_iso(),
        "version": int(existing.get("version", 0)) + 1 if existing else 1,
    }
    unit.put(
        tables.units.table_name,
        {"pk": f"{_GUARD_PK_PREFIX}{db_campaign_id}", "sk": _GUARD_SK, "activeUnitCampaignId": row["unitCampaignId"]},
        condition="attribute_not_exists(pk) OR activeUnitCampaignId = :empty",
        expr_values={":empty": _EMPTY_ACTIVE},
    )
    unit.put(
        tables.units.table_name,
        member,
        condition="attribute_not_exists(pk) OR #status = :removed",
        expr_names={"#status": "status"},
        expr_values={":removed": _REMOVED_STATUS},
    )
    unit.condition_check(
        tables.units.table_name, {"pk": unit_pk, "sk": row["sk"]}, "isActive = :true", expr_values={":true": True}
    )
    return member, _join_cancellation


def remove_unit_campaign_membership(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Remove one seller's membership, releasing the seller campaign's guard."""
    unit_campaign_id = _clean_text(arguments, "unitCampaignId")
    unit_id, uc_sk = _split_unit_campaign_id(unit_campaign_id)
    require_unit_admin(unit_id, caller_id)
    db_profile_id = ensure_profile_id(_clean_text(arguments, "profileId"))
    db_caller = _db_caller(caller_id)
    member_sk = f"{uc_sk}{_MEMBER_SK_SEPARATOR}{db_profile_id}"
    result_id = f"{unit_campaign_id}#{db_profile_id}"

    def queue(unit: TransactUnitOfWork) -> QueuedResult:
        member = _get_item(tables.units, f"UNIT#{unit_id}", member_sk)
        if member is None:
            raise AppError(ErrorCode.NOT_FOUND, "Membership not found")
        assert_no_active_unit_campaign_signups(unit_campaign_id, db_profile_id)
        expected_version, now_iso = _require_version(arguments), _now_iso()
        condition, names, values = version_condition(expected_version)
        names["#status"] = "status"
        values |= {":active": _ACTIVE_STATUS, ":removed": _REMOVED_STATUS, ":by": db_caller, ":at": now_iso, ":one": 1}
        unit.update(
            tables.units.table_name,
            {"pk": f"UNIT#{unit_id}", "sk": member_sk},
            "SET #status = :removed, removedByAccountId = :by, removedAt = :at, #v = #v + :one",
            condition=f"{condition} AND #status = :active",
            expr_names=names,
            expr_values=values,
        )
        unit.update(
            tables.units.table_name,
            {"pk": f"{_GUARD_PK_PREFIX}{str(member.get('campaignId', ''))}", "sk": _GUARD_SK},
            "SET activeUnitCampaignId = :empty",
            condition="activeUnitCampaignId = :ucId",
            expr_values={":empty": _EMPTY_ACTIVE, ":ucId": str(member.get("unitCampaignId", ""))},
        )
        removed: Dict[str, Any] = {**member, "version": expected_version + 1}
        removed.update(status=_REMOVED_STATUS, removedByAccountId=db_caller, removedAt=now_iso)
        return removed, None

    return _commit_unit_write(arguments, caller_id, "removeUnitCampaignMembership", result_id, queue)


CAMPAIGN_FIELD_HANDLERS: Dict[str, Callable[[Dict[str, Any], str], Any]] = {
    "createUnitCampaign": create_unit_campaign,
    "updateUnitCampaign": update_unit_campaign,
    "unitCampaignJoinInfo": lambda arguments, _caller: unit_campaign_join_info(arguments),
    "joinUnitCampaign": join_unit_campaign,
    "removeUnitCampaignMembership": remove_unit_campaign_membership,
}
