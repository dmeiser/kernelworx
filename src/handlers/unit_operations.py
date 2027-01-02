"""Unit-operations Lambda router: dispatch the 20 unit fields, enforce the caller, and project stored rows."""

import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional, Tuple

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from domain import units as unit_rules
    from handlers import unit_campaign_ops as campaign
    from handlers import unit_payment_ops as payment
    from storage import uow
    from utils import appsync_types, dynamodb, errors, ids, pagination, unit_auth
    from utils.handlers import lambda_handler as with_error_handling
except ModuleNotFoundError:  # pragma: no cover
    from ..domain import units as unit_rules
    from ..handlers import unit_campaign_ops as campaign
    from ..handlers import unit_payment_ops as payment
    from ..storage import uow
    from ..utils import appsync_types, dynamodb, errors, ids, pagination, unit_auth
    from ..utils.handlers import lambda_handler as with_error_handling

get_caller_id, tables, ensure_account_id = appsync_types.get_caller_id, dynamodb.tables, ids.ensure_account_id
AppError, ErrorCode, require_unit_admin = errors.AppError, errors.ErrorCode, unit_auth.require_unit_admin

_UNIT_PK_PREFIX, _METADATA_SK, _POINTER_SK = "UNIT#", "METADATA", "POINTER"
_GRANT_PREFIX, _INVITE_PREFIX, _UC_PREFIX = "GRANT#", "INVITE#", "UC#"
_THROTTLE_TTL_SECONDS, _RATE_LIMIT_MESSAGE = 7200, "Too many redemption attempts; try again later"
_INVITE_SET = "SET activeInviteCount = :next, #v = #v + :one"
_INVITE_DROP_SET = "SET activeInviteCount = activeInviteCount - :one, #v = #v + :one"
_ADMIN_DROP_SET = "SET adminCount = adminCount - :one, #v = #v + :one"
_REDEEM_SET = "SET adminCount = adminCount + :one, activeInviteCount = activeInviteCount - :one, #v = #v + :one"


def _optional_text(item: Optional[Dict[str, Any]], attr: str) -> Optional[str]:
    """A stored text attribute as a string, or None when absent or non-text."""
    value = item.get(attr) if item is not None else None
    return str(value) if isinstance(value, str) else None


def _query_index(table: Any, index_name: str, condition: str, values: Dict[str, Any]) -> List[Dict[str, Any]]:
    """All rows of one GSI matching the key condition, paginated past the 1 MB page limit."""
    rows: List[Dict[str, Any]] = pagination.query_all_items(
        table, {"IndexName": index_name, "KeyConditionExpression": condition, "ExpressionAttributeValues": values}
    )
    return rows


def _row_view(row: Dict[str, Any], skip: Tuple[str, ...] = ("pk", "sk")) -> Dict[str, Any]:
    """A stored row's attributes minus its internal key columns; Decimals become ints."""
    return {key: int(value) if isinstance(value, Decimal) else value for key, value in row.items() if key not in skip}


def _grant_view(row: Dict[str, Any]) -> Dict[str, Any]:
    """The public UnitAccessGrant projection of one stored GRANT row."""
    account = tables.accounts.get_item(Key={"accountId": str(row.get("accountId", ""))}).get("Item")
    display = f"{account.get('givenName', '')} {account.get('familyName', '')}".strip() or None if account else None
    return {"email": _optional_text(account, "email"), "displayName": display, **_row_view(row, ("pk", "sk"))}


def _invite_view(row: Dict[str, Any]) -> Dict[str, Any]:
    """The public UnitInvite projection of one stored INVITE row."""
    expires = datetime.fromtimestamp(int(row.get("expiresAtEpoch", 0)), tz=timezone.utc).isoformat()
    return {"expiresAt": expires, **_row_view(row, ("pk", "sk", "expiresAtEpoch"))}


def _membership_view(row: Dict[str, Any]) -> Dict[str, Any]:
    """The public UnitCampaignMembership projection of one stored MEMBER row."""
    profile_id, campaign_id = str(row.get("profileId", "")), str(row.get("campaignId", ""))
    rows = _query_index(tables.profiles, "profileId-index", "profileId = :profileId", {":profileId": profile_id})
    seller = _optional_text(rows[0] if rows else None, "sellerName")
    campaign_item = tables.campaigns.get_item(
        Key={"profileId": profile_id, "campaignId": campaign_id}, ConsistentRead=True
    ).get("Item")
    return {**_row_view(row), "sellerName": seller, "campaignName": _optional_text(campaign_item, "campaignName")}


def _unit_campaign_view(row: Dict[str, Any], memberships: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The public UnitCampaign projection of one stored campaign row."""
    name = campaign._catalog_name(str(row.get("catalogId", "")))
    return {**_row_view(row), "catalogName": name, "memberships": memberships}


def _prefix_rows(unit_id: str, prefix: str) -> List[Dict[str, Any]]:
    """The unit's rows whose sort key starts with ``prefix``, paginated past the 1 MB page limit."""
    values: Dict[str, Any] = {":pk": f"{_UNIT_PK_PREFIX}{unit_id}", ":prefix": prefix}
    rows: List[Dict[str, Any]] = pagination.query_all_items(
        tables.units,
        {"KeyConditionExpression": "pk = :pk AND begins_with(sk, :prefix)", "ExpressionAttributeValues": values},
    )
    return rows


def _campaign_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The campaign rows among a unit's UC rows; membership rows are excluded."""
    return [row for row in rows if campaign._MEMBER_SK_SEPARATOR not in str(row.get("sk", ""))]


def _live_invites(unit_id: str) -> List[Dict[str, Any]]:
    """The unit's unexpired invite rows; the cap check and the public view share this rule."""
    return [row for row in _prefix_rows(unit_id, _INVITE_PREFIX) if int(row.get("expiresAtEpoch", 0)) > time.time()]


def _members_of(campaign_row: Dict[str, Any], members: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The membership rows belonging to one campaign row."""
    prefix = f"{campaign_row['sk']}{campaign._MEMBER_SK_SEPARATOR}"
    return [_membership_view(row) for row in members if str(row.get("sk", "")).startswith(prefix)]


def _unit_view(unit_id: str, metadata: Dict[str, Any], duplicate_warning: bool) -> Dict[str, Any]:
    """The full public Unit projection: the unit's UC rows, campaigns, and unexpired invites."""
    rows = _prefix_rows(unit_id, _UC_PREFIX)
    campaigns, invites = _campaign_rows(rows), _live_invites(unit_id)
    methods: List[Any] = metadata.get("paymentMethods", [])
    stored = [{**method, "unitId": unit_id, "version": int(method.get("version", 0))} for method in methods]
    view: Dict[str, Any] = {"unitId": unit_id, **_row_view(metadata, ("pk", "sk", "metadataKey", "paymentMethods"))}
    view.update({"grants": [_grant_view(row) for row in _prefix_rows(unit_id, _GRANT_PREFIX)]})
    view.update({"invites": [_invite_view(row) for row in invites], "activeInviteCount": len(invites)})
    view.update({"paymentMethods": unit_rules.build_public_unit_payment_methods(stored, payment._presigned_get_url)})
    view.update({"campaigns": [_unit_campaign_view(row, _members_of(row, rows)) for row in campaigns]})
    return {**view, "duplicateMetadataWarning": duplicate_warning}


def _project_unit_row(row: Dict[str, Any]) -> Any:
    """A stored METADATA row (create/update result) as its public Unit view."""
    unit_id = str(row.get("pk", "")).removeprefix(_UNIT_PK_PREFIX)
    return _unit_view(unit_id, row, _duplicate_warning(unit_id, str(row.get("metadataKey", ""))))


def _project_unit_campaign_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """A stored campaign row (update result) projected with its existing memberships."""
    unit_id = str(row.get("unitId", "")) or str(row.get("pk", "")).removeprefix(_UNIT_PK_PREFIX)
    members = _prefix_rows(unit_id, f"{row.get('sk', '')}{campaign._MEMBER_SK_SEPARATOR}")
    return _unit_campaign_view(row, [_membership_view(m) for m in members])


def _duplicate_warning(unit_id: str, metadata_key: str) -> bool:
    """True when another unit already carries this unit's metadataKey."""
    rows = _query_index(tables.units, "metadataKey-createdAt-index", "metadataKey = :key", {":key": metadata_key})
    return any(row.get("pk") != f"{_UNIT_PK_PREFIX}{unit_id}" for row in rows)


def _grant_row(unit_id: str, db_caller: str, creator: str, now_iso: str) -> Dict[str, Any]:
    """The GRANT row giving ``db_caller`` the UNIT_ADMIN role on one unit."""
    grant: Dict[str, Any] = {"pk": f"{_UNIT_PK_PREFIX}{unit_id}", "sk": f"{_GRANT_PREFIX}{db_caller}"}
    grant.update({"accountId": db_caller, "unitId": unit_id, "role": unit_rules.UNIT_ROLE_ADMIN})
    grant.update({"createdByAccountId": creator, "createdAt": now_iso})
    return grant


def _record_failed_redemption(db_caller: str) -> None:
    """Count one failed redemption attempt in the caller's hourly window."""
    updated = tables.public_order_throttles.update_item(
        Key={"key": unit_rules.unit_invite_throttle_key(db_caller, datetime.now(timezone.utc))},
        UpdateExpression="ADD attempts :one SET expiresAt = :ttl",
        ExpressionAttributeValues={":one": 1, ":ttl": int(time.time()) + _THROTTLE_TTL_SECONDS},
        ReturnValues="ALL_NEW",
    )
    if int(updated.get("Attributes", {}).get("attempts", 0)) > unit_rules.MAX_UNIT_INVITE_FAILED_ATTEMPTS:
        raise AppError(ErrorCode.RATE_LIMIT_EXCEEDED, _RATE_LIMIT_MESSAGE)


def _load_redeemable_invite(code: str, db_caller: str) -> Tuple[str, Dict[str, Any]]:
    """The (unitId, invite row) a code points at; every miss counts as a failed attempt."""
    pointer = campaign._get_item(tables.units, f"{_INVITE_PREFIX}{code}", _POINTER_SK)
    if pointer is None:
        _record_failed_redemption(db_caller)
        raise AppError(ErrorCode.NOT_FOUND, "Invite not found")
    unit_id = str(pointer.get("unitId", ""))
    invite = campaign._get_item(tables.units, f"{_UNIT_PK_PREFIX}{unit_id}", f"{_INVITE_PREFIX}{code}")
    if invite is None:
        _record_failed_redemption(db_caller)
        if int(pointer.get("expiresAtEpoch", int(time.time()) + 1)) <= int(time.time()):  # no stamp yet: unexpired
            raise AppError(ErrorCode.INVITE_EXPIRED, "This invite has expired")
        raise AppError(ErrorCode.INVITE_ALREADY_USED, "This invite has already been redeemed")
    if int(invite.get("expiresAtEpoch", 0)) <= int(time.time()):
        _record_failed_redemption(db_caller)
        raise AppError(ErrorCode.INVITE_EXPIRED, "This invite has expired")
    return unit_id, invite


def _delete_row(unit: Any, pk: str, sk: str) -> None:
    """Queue an existence-conditioned delete of one units-table row."""
    unit.delete(tables.units.table_name, {"pk": pk, "sk": sk}, condition="attribute_exists(pk)")


def _update_metadata(
    unit: Any, unit_id: str, expression: str, condition: str | None, names: Dict[str, str], values: Dict[str, Any]
) -> None:
    """Queue the version-bumping METADATA update; callers alias reserved keywords themselves."""
    key: Dict[str, str] = {"pk": f"{_UNIT_PK_PREFIX}{unit_id}", "sk": _METADATA_SK}
    unit.update(tables.units.table_name, key, expression, condition=condition, expr_names=names, expr_values=values)


def _provided_fields(arguments: Dict[str, Any]) -> Dict[str, Any]:
    """The update arguments' explicit values; an explicit None omits the field, displayName excepted."""
    return {key: value for key, value in arguments.items() if value is not None or key == "displayName"}


def _merge_unit_update(metadata: Dict[str, Any], arguments: Dict[str, Any]) -> Dict[str, Any]:
    """Overlay the provided fields onto the stored metadata and validate the merged shape."""
    keys = ("unitType", "unitNumber", "city", "state", "timezone", "displayName", "splitDefault", "councilNeedBasis")
    source: Dict[str, Any] = {key: arguments.get(key, metadata.get(key)) for key in keys}
    if isinstance(source["unitNumber"], Decimal):  # DynamoDB Numbers read back as Decimal.
        source["unitNumber"] = int(source["unitNumber"])
    values: Dict[str, Any] = unit_rules.validate_unit_fields(*(source[key] for key in keys))
    values["timezone"] = values.pop("timezoneName")
    return values


def my_units(caller_id: str) -> Any:
    """Every unit the caller holds an access grant to."""
    db_caller: str = payment._db_caller(caller_id)
    rows = _query_index(tables.units, "accountId-unitId-index", "accountId = :accountId", {":accountId": db_caller})
    return [
        _unit_view(uid, m, _duplicate_warning(uid, str(m.get("metadataKey", ""))))
        for uid in (str(row["unitId"]) for row in rows if str(row.get("sk", "")).startswith(_GRANT_PREFIX))
        if (m := campaign._get_item(tables.units, f"{_UNIT_PK_PREFIX}{uid}", _METADATA_SK)) is not None
    ]


def _caller_is_unit_admin(db_caller: str) -> bool:
    """True when the caller's grant points at a unit that still exists.

    Every grant the eventually consistent accountId-unitId-index GSI projects is
    confirmed against strongly consistent base-table reads before it can claim
    admin: the GRANT row itself must still exist (a revoked grant whose GSI
    projection lags never claims admin), and the unit's METADATA row must still
    exist (the my_units dangling-grant rule). A non-GRANT index row never does.
    """
    rows = _query_index(tables.units, "accountId-unitId-index", "accountId = :accountId", {":accountId": db_caller})
    for row in rows:
        if not str(row.get("sk", "")).startswith(_GRANT_PREFIX):
            continue
        unit_id = str(row.get("unitId", ""))
        pk = f"{_UNIT_PK_PREFIX}{unit_id}"
        grant = campaign._get_item(tables.units, pk, f"{_GRANT_PREFIX}{db_caller}")
        metadata = campaign._get_item(tables.units, pk, _METADATA_SK)
        if grant is not None and metadata is not None:
            return True
    return False


def _share_has_valid_permissions(share: Dict[str, Any]) -> bool:
    """True when a share row carries at least one usable READ or WRITE permission.

    A share with no permissions attribute, a non-list/set value, or only
    unsupported entries (e.g. ``["NONE"]``) grants nothing and never claims a
    profile, mirroring the permission vocabulary ``utils.auth`` enforces.
    """
    permissions = share.get("permissions")
    return isinstance(permissions, (list, set)) and any(str(perm).upper() in ("READ", "WRITE") for perm in permissions)


def _is_valid_share(pid: str, db_caller: str) -> bool:
    """True when the caller's share of *pid* still grants a usable permission.

    The shares targetAccountId-index GSI is only a locator: the authoritative
    share row is re-read from the shares base table with a strongly consistent
    get, so a revoked permission whose GSI projection lags never claims the
    profile. The re-read row must carry at least one usable READ/WRITE
    permission, and its stored ``ownerAccountId`` is then validated against the
    profiles table exactly like ``utils.auth._is_share_valid`` (#432): a share
    that stores an owner is confirmed by a strongly consistent base-table get
    (a profile transfer deletes the old owner's row, so a share written before
    the transfer fails), while a legacy share without ``ownerAccountId`` is
    accepted only when the profile still exists in the profileId GSI.
    """
    if not pid:
        return False
    fresh = tables.shares.get_item(Key={"profileId": pid, "targetAccountId": db_caller}, ConsistentRead=True).get(
        "Item"
    )
    if fresh is None or not _share_has_valid_permissions(fresh):
        return False
    share_owner = fresh.get("ownerAccountId")
    if share_owner:
        response = tables.profiles.get_item(Key={"ownerAccountId": share_owner, "profileId": pid}, ConsistentRead=True)
        return response.get("Item") is not None
    return bool(_query_index(tables.profiles, "profileId-index", "profileId = :pid", {":pid": pid}))


def _accessible_profile_ids(db_caller: str) -> List[str]:
    """The caller's owned plus validly shared profile ids, deduplicated and sorted.

    Owned profiles resolve from the profiles base table (ownerAccountId key)
    with a strongly consistent read, so an immediate refetch after
    transferOwnership never reads stale ownership. Shared profiles resolve from
    the shares table's targetAccountId-index GSI — projecting ``profileId``
    alone is enough, because ``_is_valid_share`` re-reads the authoritative
    share row from the shares base table with a strongly consistent get — and
    must pass ``_is_valid_share``: a revoked permission or a profile
    transferred away since the share was written never claims a profile.
    """
    owned = pagination.query_all_items(
        tables.profiles,
        {
            "KeyConditionExpression": "ownerAccountId = :owner",
            "ExpressionAttributeValues": {":owner": db_caller},
            "ProjectionExpression": "profileId",
            "ConsistentRead": True,
        },
    )
    shared = pagination.query_all_items(
        tables.shares,
        {
            "IndexName": "targetAccountId-index",
            "KeyConditionExpression": "targetAccountId = :target",
            "ExpressionAttributeValues": {":target": db_caller},
            "ProjectionExpression": "profileId",
        },
    )
    shared_ids = [str(row.get("profileId", "")) for row in shared]
    valid_shared = [pid for pid in shared_ids if _is_valid_share(pid, db_caller)]
    owned_ids = [str(row.get("profileId", "")) for row in owned]
    return sorted({pid for pid in [*owned_ids, *valid_shared] if pid})


def _profile_has_active_membership(profile_id: str) -> bool:
    """True when the profile holds an ACTIVE unit-campaign membership row.

    Only rows inside the units table's ``#MEMBER#`` sort-key space carry a
    membership status, so a profileId-indexed row outside that space never
    claims a joined campaign. Each candidate row is confirmed against a
    strongly consistent base-table read: a membership removed or deleted since
    the GSI last projected it — even while that projection still reads ACTIVE —
    never claims a joined campaign.
    """
    rows = _query_index(
        tables.units, "profileId-unitCampaignId-index", "profileId = :profileId", {":profileId": profile_id}
    )
    for row in rows:
        if campaign._MEMBER_SK_SEPARATOR in str(row.get("sk", "")) and row.get("status") == "ACTIVE":
            fresh = campaign._get_item(tables.units, str(row.get("pk", "")), str(row.get("sk", "")))
            if fresh is not None and fresh.get("status") == "ACTIVE":
                return True
    return False


def my_show_and_sell_access(caller_id: str) -> Dict[str, bool]:
    """The caller's eligibility for the top-level Show & Sells hub.

    Both booleans are always computed: ``isUnitAdmin`` applies the my_units
    dangling-grant rule to the caller's grants, and ``hasJoinedScoutCampaign``
    checks every owned or shared profile for an ACTIVE unit-campaign
    membership.
    """
    db_caller = payment._db_caller(caller_id)
    return {
        "isUnitAdmin": _caller_is_unit_admin(db_caller),
        "hasJoinedScoutCampaign": any(
            _profile_has_active_membership(pid) for pid in _accessible_profile_ids(db_caller)
        ),
    }


def get_unit(arguments: Dict[str, Any], caller_id: str) -> Any:
    """One unit, or None when the caller holds no grant to it."""
    unit_id, db_caller = payment._clean_text(arguments, "unitId"), payment._db_caller(caller_id)
    pk = f"{_UNIT_PK_PREFIX}{unit_id}"
    grant = campaign._get_item(tables.units, pk, f"{_GRANT_PREFIX}{db_caller}")
    metadata = campaign._get_item(tables.units, pk, _METADATA_SK)
    if grant is None or metadata is None:
        return None
    return _unit_view(unit_id, metadata, _duplicate_warning(unit_id, str(metadata.get("metadataKey", ""))))


def create_unit(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Mint a new unit; the caller lands as its first admin."""
    db_caller = payment._db_caller(caller_id)
    values: Dict[str, Any] = _merge_unit_update({}, arguments)
    unit_id, now_iso = str(uuid.uuid4()), campaign._now_iso()
    metadata: Dict[str, Any] = {"pk": f"{_UNIT_PK_PREFIX}{unit_id}", "sk": _METADATA_SK, **values}
    metadata.update({"adminCount": 1, "activeInviteCount": 0, "version": 1})
    metadata.update({"createdAt": now_iso, "updatedAt": now_iso, "paymentMethods": []})

    def queue(unit: Any) -> Any:
        unit.put(tables.units.table_name, metadata)
        unit.put(tables.units.table_name, _grant_row(unit_id, db_caller, db_caller, now_iso))
        return metadata, None

    return campaign._commit_unit_write(arguments, caller_id, "createUnit", str(values["metadataKey"]), queue)


def update_unit(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Apply the provided fields to one unit under a version guard."""
    unit_id: str = payment._clean_text(arguments, "unitId")
    metadata = require_unit_admin(unit_id, caller_id)
    expected_version: int = campaign._require_version(arguments)
    values: Dict[str, Any] = _merge_unit_update(metadata, _provided_fields(arguments))
    now_iso: str = campaign._now_iso()
    condition, _, expr_values = uow.version_condition(expected_version)
    expr_values.update({f":{key}": values[key] for key in values} | {":updatedAt": now_iso, ":one": 1})
    # Alias every SET attribute: "state" is a DynamoDB reserved keyword.
    names: Dict[str, str] = {"#v": "version", "#updatedAt": "updatedAt", **{f"#{key}": key for key in values}}
    set_expr = f"SET {', '.join(f'#{key} = :{key}' for key in values)}, #updatedAt = :updatedAt, #v = #v + :one"

    def queue(unit: Any) -> Any:
        _update_metadata(unit, unit_id, set_expr, condition, names, expr_values)
        updated: Dict[str, Any] = {**metadata, **values, "version": expected_version + 1, "updatedAt": now_iso}
        return updated, None

    return campaign._commit_unit_write(arguments, caller_id, "updateUnit", unit_id, queue)


def create_unit_invite(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Mint a redeemable invite; the cap counts LIVE unexpired rows and the POINTER stamps the expiry."""
    unit_id: str = payment._clean_text(arguments, "unitId")
    metadata = require_unit_admin(unit_id, caller_id)
    db_caller = payment._db_caller(caller_id)
    days: int = unit_rules.validate_invite_expiry_days(arguments.get("expiresInDays"))
    code: str = unit_rules.generate_invite_code()

    def queue(unit: Any) -> Any:
        live_count = len(_live_invites(unit_id))
        if live_count >= unit_rules.MAX_ACTIVE_UNIT_INVITES:
            raise AppError(ErrorCode.CONFLICT, "This unit already holds the maximum number of active invites")
        expires_epoch, invite_sk = int(time.time()) + days * 86400, f"{_INVITE_PREFIX}{code}"
        invite: Dict[str, Any] = {"pk": f"{_UNIT_PK_PREFIX}{unit_id}", "sk": invite_sk}
        invite.update({"inviteCode": code, "unitId": unit_id, "createdByAccountId": db_caller})
        invite.update({"createdAt": campaign._now_iso(), "expiresAtEpoch": expires_epoch})
        unit.put(tables.units.table_name, invite)
        pointer = {"pk": invite_sk, "sk": _POINTER_SK, "unitId": unit_id, "expiresAtEpoch": expires_epoch}
        unit.put(tables.units.table_name, pointer, condition="attribute_not_exists(pk)")
        condition, names, counter = uow.version_condition(int(metadata.get("version", 0)))
        _update_metadata(unit, unit_id, _INVITE_SET, condition, names, {**counter, ":one": 1, ":next": live_count + 1})
        return invite, None

    return campaign._commit_unit_write(arguments, caller_id, "createUnitInvite", unit_id, queue)


def revoke_unit_invite(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Delete a pending invite and free its counter slot."""
    unit_id, code = payment._clean_text(arguments, "unitId"), payment._clean_text(arguments, "inviteCode").upper()
    require_unit_admin(unit_id, caller_id)

    def queue(unit: Any) -> Any:
        if campaign._get_item(tables.units, f"{_UNIT_PK_PREFIX}{unit_id}", f"{_INVITE_PREFIX}{code}") is None:
            raise AppError(ErrorCode.NOT_FOUND, "Invite not found")
        _delete_row(unit, f"{_UNIT_PK_PREFIX}{unit_id}", f"{_INVITE_PREFIX}{code}")
        _delete_row(unit, f"{_INVITE_PREFIX}{code}", _POINTER_SK)
        _update_metadata(unit, unit_id, _INVITE_DROP_SET, "activeInviteCount >= :one", {"#v": "version"}, {":one": 1})
        return None, None

    campaign._commit_unit_write(arguments, caller_id, "revokeUnitInvite", f"{unit_id}#{code}", queue)
    return True


def redeem_unit_invite(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Trade an invite code for the caller's UNIT_ADMIN grant on its unit."""
    code, db_caller = payment._clean_text(arguments, "inviteCode").upper(), payment._db_caller(caller_id)

    def queue(unit: Any) -> Any:
        key = unit_rules.unit_invite_throttle_key(db_caller, datetime.now(timezone.utc))
        response = tables.public_order_throttles.get_item(Key={"key": key}, ConsistentRead=True)
        if int(response.get("Item", {}).get("attempts", 0)) >= unit_rules.MAX_UNIT_INVITE_FAILED_ATTEMPTS:
            raise AppError(ErrorCode.RATE_LIMIT_EXCEEDED, _RATE_LIMIT_MESSAGE)
        unit_id, invite = _load_redeemable_invite(code, db_caller)
        grant = _grant_row(unit_id, db_caller, str(invite.get("createdByAccountId", db_caller)), campaign._now_iso())
        _delete_row(unit, f"{_INVITE_PREFIX}{code}", _POINTER_SK)
        _delete_row(unit, f"{_UNIT_PK_PREFIX}{unit_id}", f"{_INVITE_PREFIX}{code}")
        unit.put(tables.units.table_name, grant, condition="attribute_not_exists(pk)")
        _update_metadata(unit, unit_id, _REDEEM_SET, "activeInviteCount >= :one", {"#v": "version"}, {":one": 1})
        return grant, campaign._redeem_cancellation

    return campaign._commit_unit_write(arguments, caller_id, "redeemUnitInvite", code, queue)


def revoke_unit_access_grant(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Remove one account's grant; a unit's sole admin may not be revoked."""
    unit_id: str = payment._clean_text(arguments, "unitId")
    metadata = require_unit_admin(unit_id, caller_id)
    target: Optional[str] = ensure_account_id(payment._clean_text(arguments, "targetAccountId"))

    def queue(unit: Any) -> Any:
        if campaign._get_item(tables.units, f"{_UNIT_PK_PREFIX}{unit_id}", f"{_GRANT_PREFIX}{target}") is None:
            raise AppError(ErrorCode.NOT_FOUND, "Access grant not found")
        if int(metadata.get("adminCount", 0)) <= 1:
            raise AppError(ErrorCode.CONFLICT, "A unit must keep at least one Unit Admin")
        _delete_row(unit, f"{_UNIT_PK_PREFIX}{unit_id}", f"{_GRANT_PREFIX}{target}")
        _update_metadata(unit, unit_id, _ADMIN_DROP_SET, "adminCount > :one", {"#v": "version"}, {":one": 1})
        return None, None

    campaign._commit_unit_write(arguments, caller_id, "revokeUnitAccessGrant", f"{unit_id}#{target}", queue)
    return True


_FIELD_HANDLERS: Dict[str, Callable[[Dict[str, Any], str], Any]] = {
    "myUnits": lambda _args, caller_id: my_units(caller_id),
    "myShowAndSellAccess": lambda _args, caller_id: my_show_and_sell_access(caller_id),
    "unit": get_unit,
    "createUnit": create_unit,
    "updateUnit": update_unit,
    "createUnitInvite": create_unit_invite,
    "revokeUnitInvite": revoke_unit_invite,
    "redeemUnitInvite": redeem_unit_invite,
    "revokeUnitAccessGrant": revoke_unit_access_grant,
}
_FIELD_HANDLERS.update(payment.PAYMENT_FIELD_HANDLERS | campaign.CAMPAIGN_FIELD_HANDLERS)


def _resolve_arguments(field: str, event: Dict[str, Any]) -> Dict[str, Any]:
    """The mutation's unwrapped ``input``, or the query's direct top-level args."""
    raw: Dict[str, Any] = event.get("arguments") or {}
    if field in (
        "myUnits",
        "myShowAndSellAccess",
        "unit",
        "unitPaymentMethodQrDownloadUrl",
        "participantPaymentMethodQrDownloadUrl",
        "unitCampaignJoinInfo",
    ):
        return raw
    if not isinstance(wrapped := raw.get("input"), dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Missing input")
    return wrapped


_PROJECTIONS: Dict[str, Callable[[Any], Any]] = {
    "createUnit": _project_unit_row,
    "updateUnit": _project_unit_row,
    "createUnitInvite": _invite_view,
    "redeemUnitInvite": _grant_view,
    "createUnitCampaign": lambda row: _unit_campaign_view(row, []),
    "updateUnitCampaign": _project_unit_campaign_row,
    "joinUnitCampaign": _membership_view,
    "removeUnitCampaignMembership": _membership_view,
}


@with_error_handling  # type: ignore[untyped-decorator]
def lambda_handler(event: Dict[str, Any], context: Any) -> Any:
    """Route one unit-operations field, enforcing a signed-in caller."""
    caller_id = get_caller_id(event)
    if caller_id is None:
        raise AppError(ErrorCode.UNAUTHORIZED, "You must be signed in to use unit operations")
    field = str(event.get("info", {}).get("fieldName", ""))
    if (handler := _FIELD_HANDLERS.get(field)) is None:
        raise AppError(ErrorCode.INVALID_INPUT, f"Unsupported operation: {field}")
    result = handler(_resolve_arguments(field, event), caller_id)
    projection = _PROJECTIONS.get(field)
    return projection(result) if projection is not None else result
