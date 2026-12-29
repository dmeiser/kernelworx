"""Unit-campaign Lambda handlers (Show & Sell slice 2); rows and guards ride the units table."""

import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from botocore.exceptions import ClientError

try:  # pragma: no cover
    from domain.inventory import canonical_utc_iso
    from domain.units import generate_join_code, validate_idempotency_key
    from handlers.unit_payment_ops import _clean_text, _db_caller
    from storage.uow import TransactUnitOfWork, check_idempotency_replay, compute_request_fingerprint, version_condition
    from utils.auth import require_profile_access
    from utils.dynamodb import tables
    from utils.errors import AppError, ErrorCode
    from utils.ids import ensure_campaign_id, ensure_catalog_id, ensure_profile_id
    from utils.pagination import query_all_items
    from utils.unit_auth import assert_no_active_unit_campaign_signups, require_unit_admin
except ModuleNotFoundError:  # pragma: no cover
    from ..domain.inventory import canonical_utc_iso
    from ..domain.units import generate_join_code, validate_idempotency_key
    from ..handlers.unit_payment_ops import _clean_text, _db_caller
    from ..storage.uow import TransactUnitOfWork, check_idempotency_replay  # isort: split
    from ..storage.uow import compute_request_fingerprint, version_condition
    from ..utils.auth import require_profile_access
    from ..utils.dynamodb import tables
    from ..utils.errors import AppError, ErrorCode
    from ..utils.ids import ensure_campaign_id, ensure_catalog_id, ensure_profile_id
    from ..utils.pagination import query_all_items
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


def _catalogs_match(camp: Dict[str, Any], row: Dict[str, Any]) -> bool:
    """True when the campaign sells from the same catalog as the unit campaign row."""
    camp_cat = ensure_catalog_id(str(camp.get("catalogId") or "").strip())
    uc_cat = ensure_catalog_id(str(row.get("catalogId") or "").strip())
    return bool(camp_cat) and camp_cat == uc_cat


def _assert_catalog_match(row: Dict[str, Any], camp: Dict[str, Any]) -> None:
    if not _catalogs_match(camp, row):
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
    """Map a cancelled join transaction to the membership conflict it hit.

    The join's transaction queues [0] the campaign guard put, [1] the
    membership put, [2] the unit campaign's isActive check, and — when the
    membership binds an EXISTING campaign — [3] that campaign's own
    existence/isActive check (the provision path spends slot [3] on the
    campaign put, which a fresh uuid-based id cannot fail).
    """
    if _is_condition_failed(reasons, 0):
        raise AppError(
            ErrorCode.CONFLICT, "This seller campaign already has an active unit campaign membership"
        ) from error
    if _is_condition_failed(reasons, 1):
        raise AppError(ErrorCode.CONFLICT, "This profile is already a member of this unit campaign") from error
    if _is_condition_failed(reasons, 3):
        raise AppError(
            ErrorCode.CONFLICT, "This seller campaign is no longer available for this unit campaign"
        ) from error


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
    """Link one of the caller's profiles to a unit campaign via its join code.

    The explicit-campaign path (``campaignId`` supplied) keeps its existing
    checks plus the in-transaction refusal of a campaign that vanished or
    deactivated since it was read. Without a ``campaignId`` the join provisions
    or selects the profile's seller campaign server-side — the one-click flow —
    so the seller-campaign requirement stays an internal detail the joiner never
    manages (see :func:`_resolve_or_provision_join_campaign`).
    """
    db_profile_id = ensure_profile_id(_clean_text(arguments, "profileId"))
    assert db_profile_id is not None
    require_profile_access(caller_id, db_profile_id, "WRITE")
    db_caller = _db_caller(caller_id)
    return _commit_unit_write(
        arguments, caller_id, "joinUnitCampaign", db_profile_id, lambda u: _queue_join(u, arguments, db_caller)
    )


def _assert_not_active_member(existing: Optional[Dict[str, Any]]) -> None:
    """Refuse a join while the profile already holds an active membership.

    The duplicate-join answer for both paths: the same CONFLICT the
    membership put's condition would surface, raised before any campaign
    resolution so a repeat join never re-provisions or re-binds a campaign.
    """
    if existing is not None and existing.get("status") == _ACTIVE_STATUS:
        raise AppError(ErrorCode.CONFLICT, "This profile is already a member of this unit campaign")


def _resolve_explicit_join_campaign(arguments: Dict[str, Any], row: Dict[str, Any], db_profile_id: str) -> str:
    """The explicitly named campaign: it must exist on the profile and match catalogs."""
    # The Optional annotation keeps mypy's view concrete: the dual absolute/
    # relative import above resolves to Any for it (same pattern as
    # order_operations._create_order), and the narrowed value is returned.
    db_campaign_id: Optional[str] = ensure_campaign_id(_clean_text(arguments, "campaignId"))
    assert db_campaign_id is not None  # _clean_text rejected the blank
    camp = tables.campaigns.get_item(
        Key={"profileId": db_profile_id, "campaignId": db_campaign_id}, ConsistentRead=True
    ).get("Item")
    if camp is None:
        raise AppError(ErrorCode.NOT_FOUND, "Campaign not found")
    _assert_catalog_match(row, camp)
    return db_campaign_id


def _is_candidate(camp: Dict[str, Any], row: Dict[str, Any]) -> bool:
    """True when a stored campaign passes the pre-guard screen for this unit campaign.

    An omitted ``isActive`` reads as active — the same default the AppSync
    campaign resolvers and this module's join-info path apply — and the
    campaign must sell from the unit campaign's catalog.
    """
    return camp.get("isActive") is not False and _catalogs_match(camp, row)


def _guard_is_reusable(camp: Dict[str, Any], unit_campaign_id: str) -> bool:
    """True when the campaign's single-membership guard is absent, empty, or bound here.

    A guard bound to another unit campaign means the campaign is already
    committed to it and must never be reused.
    """
    guard = _get_item(tables.units, f"{_GUARD_PK_PREFIX}{camp['campaignId']}", _GUARD_SK)
    active_uc = str((guard or {}).get("activeUnitCampaignId", _EMPTY_ACTIVE))
    return active_uc in (_EMPTY_ACTIVE, unit_campaign_id)


def _campaign_is_joinable(camp: Dict[str, Any], row: Dict[str, Any], unit_campaign_id: str) -> bool:
    """True when a stored campaign row can carry a membership on this unit campaign."""
    return _is_candidate(camp, row) and _guard_is_reusable(camp, unit_campaign_id)


def _first_joinable_campaign(
    db_profile_id: str, row: Dict[str, Any], unit_campaign_id: str
) -> Optional[Dict[str, Any]]:
    """The first of the profile's campaigns that can carry a membership on this unit campaign.

    Active, catalog-matched campaigns are ordered deterministically — oldest
    first by ``createdAt``, ``campaignId`` as the tie-break — so a retry or a
    second joiner lands on the same choice. The base-table query is strongly
    consistent (a campaign written moments before the join must be a
    candidate), and the CAMPAIGN_JOIN# guard is read only until the first free
    candidate is found: one GetItem in the common case instead of one per
    campaign.
    """
    # The dual absolute/relative import above resolves query_all_items to Any
    # for mypy (same pattern as _resolve_explicit_join_campaign's annotation),
    # so the annotated local keeps the sorted items concrete.
    campaigns: List[Dict[str, Any]] = query_all_items(
        tables.campaigns,
        {
            "KeyConditionExpression": "profileId = :profileId",
            "ExpressionAttributeValues": {":profileId": db_profile_id},
            "ConsistentRead": True,
        },
    )
    candidates = sorted(
        (camp for camp in campaigns if _is_candidate(camp, row)),
        key=lambda camp: (str(camp.get("createdAt", "")), str(camp.get("campaignId", ""))),
    )
    for camp in candidates:
        if _guard_is_reusable(camp, unit_campaign_id):
            return camp
    return None


def _profile_owner_id(db_profile_id: str, db_caller: str) -> str:
    """The profile's ownerAccountId — the profiles-table hash key the stamp needs.

    The caller's own partition is read first (strongly consistent: the common
    owner case, zero GSI lag). A WRITE-shared profile's owner is then read
    straight off the share row — also strongly consistent, and the share is
    what granted the access — and only a share carrying no ownerAccountId
    falls back to the eventually-consistent profileId-index GSI, the locator
    the access check itself falls back to.
    """
    item = tables.profiles.get_item(
        Key={"ownerAccountId": db_caller, "profileId": db_profile_id}, ConsistentRead=True
    ).get("Item")
    if item is not None:
        return db_caller
    share = tables.shares.get_item(
        Key={"profileId": db_profile_id, "targetAccountId": db_caller}, ConsistentRead=True
    ).get("Item")
    share_owner = str((share or {}).get("ownerAccountId", ""))
    if share_owner:
        return share_owner
    rows = query_all_items(
        tables.profiles,
        {
            "IndexName": "profileId-index",
            "KeyConditionExpression": "profileId = :profileId",
            "ExpressionAttributeValues": {":profileId": db_profile_id},
        },
        max_items=1,
    )
    owner_id = str(rows[0].get("ownerAccountId", "")) if rows else ""
    if not owner_id:
        # The profile vanished between the access check and this read (a GSI
        # race), or its row carries no ownerAccountId. Without the owner key
        # the latestCampaignId stamp cannot be written, so the join fails
        # loudly instead of provisioning against an unknown owner.
        raise AppError(ErrorCode.NOT_FOUND, f"Profile {db_profile_id} not found")  # pragma: no cover
    return owner_id


def _provision_join_campaign(
    row: Dict[str, Any], db_profile_id: str, db_caller: str
) -> Tuple[str, Dict[str, Any], Dict[str, Any]]:
    """Mint the fresh seller campaign a profile with no joinable campaign joins with.

    Name and year come from the unit campaign — the event's own identity — and
    the catalog is locked to the unit campaign's, the same defaults the retired
    create-for-join dialog used. Timestamps carry the campaigns table's
    canonical ``...Z`` form (matching createCampaign) and the #746 counters
    start at zero, so the Campaign field resolvers answer totalOrders and
    totalRevenue without a COUNT/SUM query. Returns (campaign_id, campaign
    row, profile key whose latestCampaignId to stamp).
    """
    campaign_id = f"CAMPAIGN#{uuid.uuid4()}"
    now_iso = canonical_utc_iso(datetime.now(timezone.utc))
    catalog_id = ensure_catalog_id(str(row.get("catalogId") or "").strip())
    assert catalog_id is not None  # _resolve_or_provision_join_campaign rejected the empty
    campaign_row: Dict[str, Any] = {
        "profileId": db_profile_id,
        "campaignId": campaign_id,
        "campaignName": str(row.get("campaignName", "")),
        "campaignYear": int(row.get("campaignYear", _MIN_CAMPAIGN_YEAR)),
        "catalogId": catalog_id,
        "isActive": True,
        "createdAt": now_iso,
        "updatedAt": now_iso,
        "totalOrders": 0,
        "totalRevenueCents": 0,
    }
    owner_id = _profile_owner_id(db_profile_id, db_caller)
    return campaign_id, campaign_row, {"ownerAccountId": owner_id, "profileId": db_profile_id}


def _rejoin_block_reason(camp: Optional[Dict[str, Any]], row: Dict[str, Any]) -> str:
    """Why a REMOVED membership's own seller campaign cannot carry the rejoin."""
    if camp is None:
        return "it no longer exists"
    if camp.get("isActive") is False:
        return "it is no longer active"
    if not _catalogs_match(camp, row):
        return "its catalog no longer matches the unit campaign's catalog"
    return "it is already bound to a different unit campaign"


def _resolve_removed_membership_campaign(
    existing: Dict[str, Any], row: Dict[str, Any], db_profile_id: str, unit_campaign_id: str
) -> str:
    """The campaign a REMOVED membership rejoins, or the conflict that explains why it cannot.

    The membership row stays bound to its campaign forever, so the stored
    campaign is reused while it is still joinable. When it is gone, deactivated,
    off-catalog, or bound to another unit campaign there is no rejoin to offer:
    the conflict names the reason instead of falling through to a different
    campaign that the membership-binding check would then refuse.
    """
    stored_id = str(existing.get("campaignId", ""))
    camp = tables.campaigns.get_item(
        Key={"profileId": db_profile_id, "campaignId": stored_id}, ConsistentRead=True
    ).get("Item")
    if camp is not None and _campaign_is_joinable(camp, row, unit_campaign_id):
        return stored_id
    raise AppError(
        ErrorCode.CONFLICT,
        f"This membership can only rejoin its original seller campaign, but {_rejoin_block_reason(camp, row)}",
    )


def _resolve_or_provision_join_campaign(
    row: Dict[str, Any], db_profile_id: str, existing: Optional[Dict[str, Any]], db_caller: str
) -> Tuple[str, Optional[Tuple[Dict[str, Any], Dict[str, Any]]]]:
    """Pick the campaign a one-click join uses, provisioning one when none fits.

    Deterministic, and the choice is hidden from the user entirely:

    1. A removed membership rejoins its own campaign while that campaign is
       still joinable; when it is not, the join refuses with the conflict that
       names why (the membership row stays bound to its campaign forever).
    2. Otherwise the OLDEST active campaign on the unit campaign's catalog
       whose guard is free or bound to this same unit campaign wins
       (``createdAt``, then ``campaignId``). A campaign ACTIVE-bound elsewhere
       or on a mismatched catalog is never reused.
    3. With no candidate, a fresh campaign is provisioned on the profile with
       the unit campaign's name/year/catalog, and the profile's
       latestCampaignId is stamped in the same transaction (#331).

    Returns (campaign_id, the provisioning (campaign row, profile key) pair or
    None); the provisioning writes queue behind the join's own writes.
    """
    unit_campaign_id = str(row.get("unitCampaignId", ""))
    if not ensure_catalog_id(str(row.get("catalogId") or "").strip()):
        raise AppError(ErrorCode.INTERNAL_ERROR, "Unit campaign has no catalog to sell from")
    if existing is not None:
        return _resolve_removed_membership_campaign(existing, row, db_profile_id, unit_campaign_id), None
    first = _first_joinable_campaign(db_profile_id, row, unit_campaign_id)
    if first is not None:
        return str(first["campaignId"]), None
    campaign_id, campaign_row, profile_key = _provision_join_campaign(row, db_profile_id, db_caller)
    return campaign_id, (campaign_row, profile_key)


def _queue_provisioning_writes(
    unit: TransactUnitOfWork, provisioning: Tuple[Dict[str, Any], Dict[str, Any]], db_campaign_id: str
) -> None:
    """Queue the provisioned campaign row and the latestCampaignId stamp.

    Both writes sit behind the join's guard/member/condition writes, so the
    cancellation-reason indices the join's conflict mapping reads stay stable.
    The campaign put is conditioned on its fresh id being new (mirroring
    createCampaign's own put) and the profile update on the profile row still
    existing, so a delete race cancels the transaction instead of writing a
    zombie profile row.
    """
    campaign_row, profile_key = provisioning
    unit.put(tables.campaigns.table_name, campaign_row, condition="attribute_not_exists(campaignId)")
    unit.update(
        tables.profiles.table_name,
        profile_key,
        "SET latestCampaignId = :campaignId",
        condition="attribute_exists(profileId)",
        expr_values={":campaignId": db_campaign_id},
    )


def _queue_join(unit: TransactUnitOfWork, arguments: Dict[str, Any], db_caller: str) -> QueuedResult:
    """Queue the seller-campaign guard and the membership row; return the view."""
    join_code = _clean_text(arguments, "joinCode").upper()
    db_profile_id = ensure_profile_id(_clean_text(arguments, "profileId"))
    unit_id, row = _load_join_target(join_code)
    if row.get("isActive") is False:
        raise AppError(ErrorCode.NOT_FOUND, "This unit campaign is not accepting new sellers")
    unit_pk = f"UNIT#{unit_id}"
    existing = _get_item(tables.units, unit_pk, f"{row['sk']}{_MEMBER_SK_SEPARATOR}{db_profile_id}")
    _assert_not_active_member(existing)
    provisioning: Optional[Tuple[Dict[str, Any], Dict[str, Any]]] = None
    if arguments.get("campaignId") is not None:
        db_campaign_id = _resolve_explicit_join_campaign(arguments, row, db_profile_id)
    else:
        db_campaign_id, provisioning = _resolve_or_provision_join_campaign(row, db_profile_id, existing, db_caller)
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
        tables.units.table_name,
        {"pk": unit_pk, "sk": row["sk"]},
        "attribute_not_exists(isActive) OR isActive = :true",
        expr_values={":true": True},
    )
    if provisioning is None:
        # Binding an EXISTING campaign: refuse the join in-transaction when the
        # campaign vanished or deactivated since it was read (an omitted
        # isActive reads as active, the same default the screen applies).
        unit.condition_check(
            tables.campaigns.table_name,
            {"profileId": db_profile_id, "campaignId": db_campaign_id},
            "attribute_exists(campaignId) AND (attribute_not_exists(isActive) OR isActive = :true)",
            expr_values={":true": True},
        )
    else:
        _queue_provisioning_writes(unit, provisioning, db_campaign_id)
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
