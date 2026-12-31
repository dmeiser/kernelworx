from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

from boto3.dynamodb.conditions import Key

if TYPE_CHECKING:  # pragma: no cover
    from src.utils.auth import check_profile_access_level, normalize_permissions
    from src.utils.dynamodb import batch_get_chunked, tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.ids import (
        MAX_SAFE_ID_LENGTH,
        ensure_account_id,
        ensure_profile_id,
        ensure_show_and_sell_id,
        ensure_slot_id,
        ensure_unit_campaign_id,
        ensure_unit_id,
        has_control_chars,
        is_safe_id_part,
        strip_prefix,
        unit_grant_sk,
    )
    from src.utils.pagination import query_all_items
else:  # pragma: no cover
    try:
        from utils.auth import check_profile_access_level, normalize_permissions
        from utils.dynamodb import batch_get_chunked, tables
        from utils.errors import AppError, ErrorCode
        from utils.ids import (
            MAX_SAFE_ID_LENGTH,
            ensure_account_id,
            ensure_profile_id,
            ensure_show_and_sell_id,
            ensure_slot_id,
            ensure_unit_campaign_id,
            ensure_unit_id,
            has_control_chars,
            is_safe_id_part,
            strip_prefix,
            unit_grant_sk,
        )
        from utils.pagination import query_all_items
    except ModuleNotFoundError:
        from .auth import check_profile_access_level, normalize_permissions
        from .dynamodb import batch_get_chunked, tables
        from .errors import AppError, ErrorCode
        from .ids import (
            MAX_SAFE_ID_LENGTH,
            ensure_account_id,
            ensure_profile_id,
            ensure_show_and_sell_id,
            ensure_slot_id,
            ensure_unit_campaign_id,
            ensure_unit_id,
            has_control_chars,
            is_safe_id_part,
            strip_prefix,
            unit_grant_sk,
        )
        from .pagination import query_all_items

UNIT_ADMIN_ROLE = "UNIT_ADMIN"
_PROFILE_ID_GSI = "profileId-index"
_PROFILE_UC_INDEX = "profileId-unitCampaignId-index"
_MAX_CURSOR_TOKEN_LENGTH = MAX_SAFE_ID_LENGTH * 16


def _normalize_non_empty_unit_pk(unit_id: Any) -> str | None:
    if not isinstance(unit_id, str):
        return None
    unit_pk = ensure_unit_id(unit_id.strip())
    if not unit_pk or not strip_prefix(unit_pk):
        return None
    return unit_pk


def _normalize_non_empty_account_and_grant(caller_account_id: Any) -> tuple[str, str] | None:
    if not isinstance(caller_account_id, str):
        return None
    cleaned = caller_account_id.strip()
    db_account_id = ensure_account_id(cleaned)
    grant_sk = unit_grant_sk(cleaned)
    if not db_account_id or not strip_prefix(db_account_id) or not grant_sk:
        return None
    return db_account_id, grant_sk


def _load_verified_unit_pair(unit_pk: str, grant_sk: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    # Always verify against the base table so revoked grants cannot pass via GSI lag.
    grant = tables.units.get_item(Key={"pk": unit_pk, "sk": grant_sk}, ConsistentRead=True).get("Item")
    if not isinstance(grant, dict) or grant.get("role") != UNIT_ADMIN_ROLE:
        return None
    metadata = tables.units.get_item(Key={"pk": unit_pk, "sk": "METADATA"}, ConsistentRead=True).get("Item")
    if not isinstance(metadata, dict):
        return None
    return dict(metadata), dict(grant)


def verify_unit_admin(caller_account_id: str, unit_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    unit_pk = _normalize_non_empty_unit_pk(unit_id)
    account_pair = _normalize_non_empty_account_and_grant(caller_account_id)
    if unit_pk is None or account_pair is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit not found")
    _, grant_sk = account_pair
    pair = _load_verified_unit_pair(unit_pk, grant_sk)
    if pair is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit not found")
    return pair


def _extract_candidate_unit_pks(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    seen: set[str] = set()
    candidates: list[str] = []
    for row in rows:
        unit_pk = _normalize_non_empty_unit_pk(row.get("unitId"))
        if unit_pk is not None and unit_pk not in seen:
            seen.add(unit_pk)
            candidates.append(unit_pk)
    return candidates


def _batch_load_verified_units(
    candidate_pks: Sequence[str],
    grant_sk: str,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    keys = [key for pk in candidate_pks for key in ({"pk": pk, "sk": grant_sk}, {"pk": pk, "sk": "METADATA"})]
    grants: dict[str, dict[str, Any]] = {}
    metas: dict[str, dict[str, Any]] = {}

    def _on_item(item: dict[str, Any]) -> None:
        pk = str(item.get("pk", ""))
        sk = item.get("sk")
        if sk == grant_sk and item.get("role") == UNIT_ADMIN_ROLE:
            grants[pk] = dict(item)
        elif sk == "METADATA":
            metas[pk] = dict(item)

    batch_get_chunked(tables.units.table_name, keys, _on_item, consistent_read=True)
    return [(metas[pk], grants[pk]) for pk in candidate_pks if pk in grants and pk in metas]


def list_caller_unit_grants(caller_account_id: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    account_pair = _normalize_non_empty_account_and_grant(caller_account_id)
    if account_pair is None:
        return []
    db_account_id, grant_sk = account_pair
    rows = query_all_items(
        tables.units,
        {
            "IndexName": "accountId-unitId-index",
            "KeyConditionExpression": Key("accountId").eq(db_account_id),
        },
    )
    candidate_pks = _extract_candidate_unit_pks(rows)
    if not candidate_pks:
        return []
    verified = _batch_load_verified_units(candidate_pks, grant_sk)
    verified.sort(key=lambda item: (str(item[0].get("displayName", "")).casefold(), str(item[0].get("unitId", ""))))
    return verified


def _get_unit_item(pk: str, sk: str) -> dict[str, Any] | None:
    item = tables.units.get_item(Key={"pk": pk, "sk": sk}, ConsistentRead=True).get("Item")
    return dict(item) if isinstance(item, Mapping) else None


def _get_campaign_join_guard(db_campaign_id: str) -> dict[str, Any] | None:
    return _get_unit_item(f"CAMPAIGN_JOIN#{db_campaign_id}", "GUARD")


def has_active_campaign_join_guard(db_campaign_id: str) -> bool:
    guard = _get_campaign_join_guard(db_campaign_id)
    return bool(guard and guard.get("activeUnitCampaignId"))


def _guard_with_uc_id(db_campaign_id: str) -> tuple[dict[str, Any], str] | None:
    guard = _get_campaign_join_guard(db_campaign_id)
    if not guard or not guard.get("activeUnitCampaignId"):
        return None
    uc_id = cast(str, ensure_unit_campaign_id(str(guard["activeUnitCampaignId"])))
    return guard, uc_id


def _normalize_non_empty_uc_pk(unit_campaign_id: Any) -> str | None:
    if not isinstance(unit_campaign_id, str):
        return None
    uc_pk = ensure_unit_campaign_id(unit_campaign_id.strip())
    if not uc_pk or not strip_prefix(uc_pk):
        return None
    return uc_pk


def _load_uc_unit_id(uc_pk: str) -> tuple[dict[str, Any], str]:
    unit_campaign = _get_unit_item(uc_pk, "METADATA")
    unit_id = unit_campaign.get("unitId") if unit_campaign is not None else None
    if unit_campaign is None or not unit_id:
        raise AppError(ErrorCode.NOT_FOUND, "Unit Campaign not found")
    return unit_campaign, str(unit_id)


def verify_unit_campaign_admin(caller_id: str, unit_campaign_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    uc_pk = _normalize_non_empty_uc_pk(unit_campaign_id)
    if uc_pk is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit Campaign not found")
    unit_campaign, unit_id = _load_uc_unit_id(uc_pk)
    try:
        unit_meta, _ = verify_unit_admin(caller_id, unit_id)
    except AppError as exc:
        if exc.error_code == ErrorCode.NOT_FOUND:
            raise AppError(ErrorCode.NOT_FOUND, "Unit Campaign not found") from None
        raise
    return unit_meta, unit_campaign


def _load_origin_pair_batch(uc_id: str, member_sk: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    metadata: dict[str, Any] | None = None
    member: dict[str, Any] | None = None

    def _on_item(item: dict[str, Any]) -> None:
        nonlocal metadata, member
        if item.get("sk") == "METADATA":
            metadata = dict(item)
        else:
            member = dict(item)

    batch_get_chunked(
        tables.units.table_name,
        [{"pk": uc_id, "sk": "METADATA"}, {"pk": uc_id, "sk": member_sk}],
        _on_item,
        consistent_read=True,
    )
    return metadata, member


def _load_origin_pair_get(uc_id: str, member_sk: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    member = _get_unit_item(uc_id, member_sk)
    if member is None:
        return None, None
    return _get_unit_item(uc_id, "METADATA"), member


def _fetch_origin_pair(
    uc_id: str,
    member_sk: str,
    *,
    use_batch_get: bool,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    if use_batch_get:
        return _load_origin_pair_batch(uc_id, member_sk)
    return _load_origin_pair_get(uc_id, member_sk)


def _is_active_member_for_campaign(member: Mapping[str, Any] | None, db_campaign_id: str) -> bool:
    if member is None:
        return False
    return bool(member.get("status") == "ACTIVE" and member.get("campaignId") == db_campaign_id)


def _evaluate_origin_pair(
    metadata: Mapping[str, Any] | None,
    member: Mapping[str, Any] | None,
    db_campaign_id: str,
) -> str | None:
    if not _is_active_member_for_campaign(member, db_campaign_id) or metadata is None:
        return "NOT_JOINED_TO_UNIT_CAMPAIGN"
    if metadata.get("isActive", True) is False:
        return "UNIT_CAMPAIGN_INACTIVE"
    return None


def _resolve_guard_profile_id(guard: Mapping[str, Any], campaign: Mapping[str, Any]) -> str | None:
    return ensure_profile_id(str(guard.get("profileId") or campaign.get("profileId") or ""))


def _resolve_origin_unit_id(
    guard: Mapping[str, Any],
    metadata: Mapping[str, Any],
    campaign: Mapping[str, Any],
) -> str | None:
    raw_unit_id = guard.get("unitId") or metadata.get("unitId") or campaign.get("unitId")
    return ensure_unit_id(str(raw_unit_id)) if raw_unit_id else None


def _origin_result(
    guard: Mapping[str, Any],
    metadata: Mapping[str, Any] | None,
    campaign: Mapping[str, Any],
    uc_id: str,
    error: str | None,
) -> tuple[dict[str, Any], str | None]:
    if error is not None or metadata is None:
        return {}, error
    return {"unitId": _resolve_origin_unit_id(guard, metadata, campaign), "unitCampaignId": uc_id}, None


def resolve_active_unit_origin_status(
    db_campaign_id: str,
    campaign: Mapping[str, Any],
    *,
    use_batch_get: bool = True,
) -> tuple[dict[str, Any], str | None]:
    guard_pair = _guard_with_uc_id(db_campaign_id)
    if guard_pair is None:
        return {}, "NOT_JOINED_TO_UNIT_CAMPAIGN"
    guard, uc_id = guard_pair
    profile_id = _resolve_guard_profile_id(guard, campaign)
    if not profile_id:
        return {}, "NOT_JOINED_TO_UNIT_CAMPAIGN"
    metadata, member = _fetch_origin_pair(uc_id, f"MEMBER#{profile_id}", use_batch_get=use_batch_get)
    error = _evaluate_origin_pair(metadata, member, db_campaign_id)
    return _origin_result(guard, metadata, campaign, uc_id, error)


def resolve_active_unit_origin(db_campaign_id: str, campaign: Mapping[str, Any]) -> dict[str, Any]:
    return resolve_active_unit_origin_status(db_campaign_id, campaign, use_batch_get=False)[0]


def _non_empty_profile_ids(raw_ids: Collection[str]) -> set[str]:
    return {str(pid) for pid in raw_ids if pid}


def _target_profile_ids(members: Sequence[Mapping[str, Any]], profile_ids: Collection[str] | None) -> set[str]:
    if profile_ids is not None:
        return _non_empty_profile_ids(profile_ids)
    return {str(member["profileId"]) for member in members if member.get("profileId")}


def _profile_batch_keys(
    members: Sequence[Mapping[str, Any]],
    target_ids: set[str],
) -> tuple[list[dict[str, str]], set[str]]:
    keys: list[dict[str, str]] = []
    checked_ids: set[str] = set()
    for member in members:
        pid = str(member.get("profileId", ""))
        owner_id = str(member.get("profileOwnerAccountId", ""))
        if pid in target_ids and owner_id and pid not in checked_ids:
            checked_ids.add(pid)
            keys.append({"ownerAccountId": owner_id, "profileId": pid})
    return keys, checked_ids


def _query_profile_seller_name(profile_id: str) -> str:
    items = (
        tables.profiles.query(
            IndexName=_PROFILE_ID_GSI,
            KeyConditionExpression=Key("profileId").eq(profile_id),
            Limit=1,
        ).get("Items")
        or []
    )
    return str(items[0]["sellerName"]) if items and items[0].get("sellerName") else ""


def hydrate_live_seller_names(
    members: Sequence[Mapping[str, Any]],
    *,
    profile_ids: Collection[str] | None = None,
) -> dict[str, str]:
    target_ids = _target_profile_ids(members, profile_ids)
    if not target_ids:
        return {}
    keys, checked_via_batch = _profile_batch_keys(members, target_ids)
    hydrated: dict[str, str] = {}

    def _on_profile(item: dict[str, Any]) -> None:
        if item.get("profileId") and item.get("sellerName"):
            hydrated[str(item["profileId"])] = str(item["sellerName"])

    if keys:
        batch_get_chunked(tables.profiles.table_name, keys, _on_profile, consistent_read=True)
    for pid in sorted(target_ids - checked_via_batch):
        name = _query_profile_seller_name(pid)
        if name:
            hydrated[pid] = name
    return hydrated


def _opt_uc_pk(raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    norm = ensure_unit_campaign_id(raw.strip())
    if not norm or not is_safe_id_part(strip_prefix(norm)):
        return None
    return norm


def _is_campaign_member_row(row: Mapping[str, Any], cid: str) -> bool:
    return (
        str(row.get("sk", "")).startswith("MEMBER#")
        and row.get("campaignId") == cid
        and bool(row.get("unitCampaignId"))
    )


def _first_member_uc(matches: Sequence[Mapping[str, Any]]) -> str:
    for member in matches:
        if member.get("status") == "ACTIVE":
            return str(member["unitCampaignId"])
    return str(matches[0]["unitCampaignId"])


def _member_uc_from_rows(rows: Sequence[Mapping[str, Any]], cid: str) -> str | None:
    matches = [row for row in rows if _is_campaign_member_row(row, cid)]
    return _first_member_uc(matches) if matches else None


def resolve_campaign_uc_pk(cid: str, campaign: Mapping[str, Any], pid: str) -> str | None:
    direct = _opt_uc_pk(campaign.get("unitCampaignId"))
    if direct is not None:
        return direct
    guard = _get_campaign_join_guard(cid)
    guarded = _opt_uc_pk(guard.get("activeUnitCampaignId") if guard is not None else None)
    if guarded is not None:
        return guarded
    rows = query_all_items(
        tables.units,
        {
            "IndexName": _PROFILE_UC_INDEX,
            "KeyConditionExpression": Key("profileId").eq(pid),
        },
    )
    return _member_uc_from_rows(rows, cid)


def _member_campaign_matches(member: Mapping[str, Any] | None, cid: str) -> bool:
    return member is not None and member.get("status") == "ACTIVE" and member.get("campaignId") == cid


def _is_unit_admin_for_member(caller_id: str, unit_id: str, member: Mapping[str, Any] | None, cid: str) -> bool:
    if not unit_id or not _member_campaign_matches(member, cid):
        return False
    try:
        verify_unit_admin(caller_id, unit_id)
    except AppError as exc:
        if exc.error_code == ErrorCode.NOT_FOUND:
            return False
        raise
    return True


def _member_for_uc(uc_pk: str | None, pid: str) -> dict[str, Any] | None:
    return _get_unit_item(uc_pk, f"MEMBER#{pid}") if uc_pk else None


def require_campaign_calendar_access(
    caller_id: str, level: str, unit_id: str, member: Mapping[str, Any] | None, cid: str
) -> None:
    if level in ("OWNER", "WRITE") or _is_unit_admin_for_member(caller_id, unit_id, member, cid):
        return
    if level == "READ":
        raise AppError(ErrorCode.FORBIDDEN, "Calendar access requires Owner, WRITE share, or Unit Admin")
    raise AppError(ErrorCode.NOT_FOUND, "Campaign not found")


def _non_empty_str(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _calendar_ids(campaign: Mapping[str, Any]) -> tuple[str, str] | None:
    cid = _non_empty_str(campaign.get("campaignId"))
    pid = _non_empty_str(campaign.get("profileId"))
    return (cid, pid) if (cid and pid) else None


def _resolve_unit_id_for_member(member: Mapping[str, Any] | None, campaign: Mapping[str, Any]) -> str:
    member_unit = member.get("unitId") if member else None
    return _non_empty_str(member_unit or campaign.get("unitId"))


def _calendar_access_level(caller_id: str, pid: str, access_level: str | None) -> str:
    return access_level if access_level is not None else check_profile_access_level(caller_id, pid)


def _calendar_uc_pk(cid: str, campaign: Mapping[str, Any], pid: str, unit_campaign_id: str | None) -> str | None:
    return unit_campaign_id if unit_campaign_id is not None else resolve_campaign_uc_pk(cid, campaign, pid)


def can_view_campaign_calendar(
    caller_id: str,
    campaign: Mapping[str, Any],
    *,
    access_level: str | None = None,
    unit_campaign_id: str | None = None,
) -> bool:
    ids = _calendar_ids(campaign)
    if ids is None:
        return False
    cid, pid = ids
    if _calendar_access_level(caller_id, pid, access_level) in ("OWNER", "WRITE"):
        return True
    member = _member_for_uc(_calendar_uc_pk(cid, campaign, pid, unit_campaign_id), pid)
    return _is_unit_admin_for_member(caller_id, _resolve_unit_id_for_member(member, campaign), member, cid)


def encode_cursor(key: Mapping[str, Any] | None) -> str | None:
    if not key:
        return None
    return base64.urlsafe_b64encode(json.dumps(dict(key)).encode("utf-8")).decode("ascii")


def _parse_cursor_json(token: str) -> Any:
    if len(token) > _MAX_CURSOR_TOKEN_LENGTH:
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid nextToken")
    try:
        return json.loads(base64.urlsafe_b64decode(token.encode("utf-8")).decode("utf-8"))
    except ValueError, binascii.Error, UnicodeDecodeError:
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid nextToken") from None


def _is_valid_cursor_value(value: Any, max_value_length: int) -> bool:
    return isinstance(value, str) and 1 <= len(value) <= max_value_length and not has_control_chars(value)


def _validate_cursor_mapping(decoded: Any, wanted: set[str], max_value_length: int) -> dict[str, str]:
    if not isinstance(decoded, dict) or set(decoded.keys()) != wanted:
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid nextToken")
    result: dict[str, str] = {}
    for key in wanted:
        value = decoded[key]
        if not _is_valid_cursor_value(value, max_value_length):
            raise AppError(ErrorCode.INVALID_INPUT, "Invalid nextToken")
        result[key] = str(value)
    return result


def decode_cursor_dict(
    token: str | None,
    expected_keys: Collection[str],
    *,
    max_value_length: int = MAX_SAFE_ID_LENGTH,
) -> dict[str, str] | None:
    if not token:
        return None
    return _validate_cursor_mapping(_parse_cursor_json(token), set(expected_keys), max_value_length)


def _now_utc(now: datetime | None) -> datetime:
    current = now if now is not None else datetime.now(UTC)
    return current.replace(tzinfo=UTC) if current.tzinfo is None else current.astimezone(UTC)


def _parse_utc_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or "T" not in value:
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _future_uc_commit(commit: Mapping[str, Any], uc_pk: str, now_utc: datetime) -> bool:
    if commit.get("unitCampaignId") != uc_pk:
        return False
    end_dt = _parse_utc_timestamp(commit.get("endAt"))
    return end_dt is not None and end_dt > now_utc


def _commit_event_slot_ids(commit: Mapping[str, Any]) -> tuple[str, str] | None:
    eid, sid = commit.get("showAndSellId"), commit.get("slotId")
    if not eid or not sid:
        return None
    return str(eid), str(sid)


def _upcoming_signup_pairs(
    commits: Sequence[Mapping[str, Any]], uc_pk: str, now_utc: datetime
) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for commit in commits:
        if not _future_uc_commit(commit, uc_pk, now_utc):
            continue
        pair = _commit_event_slot_ids(commit)
        if pair is not None:
            pairs.append(pair)
    return pairs


def _has_active_shift_signup(uc_pk: str, db_pid: str, eid: str, sid: str) -> bool:
    norm_eid = ensure_show_and_sell_id(eid)
    event = tables.unit_campaign_ledger.get_item(Key={"pk": uc_pk, "sk": str(norm_eid)}, ConsistentRead=True).get(
        "Item"
    )
    if not isinstance(event, Mapping) or event.get("status") in {"CANCELLED", "FINALIZED"}:
        return False
    norm_sid = ensure_slot_id(sid)
    signup = tables.unit_campaign_ledger.get_item(
        Key={"pk": uc_pk, "sk": f"SIGNUP#{norm_eid}#{norm_sid}#{db_pid}"}, ConsistentRead=True
    ).get("Item")
    return isinstance(signup, Mapping) and signup.get("status") == "ACTIVE"


def assert_no_active_unit_campaign_signups(
    unit_campaign_id: str, profile_id: str, *, now: datetime | None = None
) -> None:
    uc_pk = ensure_unit_campaign_id(unit_campaign_id)
    db_pid = ensure_profile_id(profile_id)
    if not uc_pk or not db_pid:
        return
    now_utc = _now_utc(now)
    commits = query_all_items(
        tables.unit_campaign_ledger,
        {
            "KeyConditionExpression": Key("pk").eq(f"SCOUT_COMMIT#{db_pid}") & Key("sk").begins_with("COMMIT#"),
            "ConsistentRead": True,
        },
    )
    for eid, sid in _upcoming_signup_pairs(commits, uc_pk, now_utc):
        if _has_active_shift_signup(uc_pk, db_pid, eid, sid):
            raise AppError(
                ErrorCode.CONFLICT,
                "Cannot remove membership while this Scout has active Show & Sell shift signups in this Unit Campaign. "
                "Cancel their upcoming shifts first.",
                details={"subcode": "ACTIVE_SHOW_AND_SELL_SIGNUPS"},
            )


_ACCESS_PRECEDENCE = {"OWNER": 3, "WRITE": 2, "READ": 1}


def _normalize_db_profile_id(raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    pid = ensure_profile_id(raw.strip())
    return pid if pid and strip_prefix(pid) else None


def _share_access_level(share: Mapping[str, Any]) -> str | None:
    perms = normalize_permissions(share.get("permissions"))
    if "WRITE" in perms:
        return "WRITE"
    if "READ" in perms:
        return "READ"
    return None


def _is_stronger_level(level: str, prev: str | None) -> bool:
    return prev is None or _ACCESS_PRECEDENCE[level] > _ACCESS_PRECEDENCE[prev]


def _merge_accessible_profile(
    best: dict[str, tuple[dict[str, Any], str]],
    profile: Mapping[str, Any],
    level: str,
) -> None:
    if not profile.get("profileId"):
        return
    key = str(profile["profileId"])
    prev = best.get(key)
    if _is_stronger_level(level, prev[1] if prev else None):
        best[key] = (dict(profile), level)


def _record_shared_profile_level(
    share: Mapping[str, Any],
    levels: dict[tuple[str, str], str],
) -> None:
    level = _share_access_level(share)
    pid = _normalize_db_profile_id(share.get("profileId"))
    owner = share.get("ownerAccountId")
    if level is None or pid is None or not owner:
        return
    pair = (str(owner), pid)
    prev = levels.get(pair)
    if _is_stronger_level(level, prev):
        levels[pair] = level


def _list_shared_profile_levels(db_caller_id: str) -> dict[tuple[str, str], str]:
    rows = query_all_items(
        tables.shares,
        {
            "IndexName": "targetAccountId-index",
            "KeyConditionExpression": Key("targetAccountId").eq(db_caller_id),
        },
    )
    levels: dict[tuple[str, str], str] = {}
    for row in rows:
        _record_shared_profile_level(row, levels)
    return levels


def _merge_batched_shared_item(
    item: Mapping[str, Any],
    levels: Mapping[tuple[str, str], str],
    best: dict[str, tuple[dict[str, Any], str]],
) -> None:
    pair = (str(item.get("ownerAccountId") or ""), str(item.get("profileId") or ""))
    level = levels.get(pair)
    if level is not None:
        _merge_accessible_profile(best, item, level)


def _merge_shared_accessible_profiles(
    levels: Mapping[tuple[str, str], str],
    best: dict[str, tuple[dict[str, Any], str]],
) -> None:
    keys = [{"ownerAccountId": owner, "profileId": pid} for owner, pid in sorted(levels)]

    def _on_item(item: dict[str, Any]) -> None:
        _merge_batched_shared_item(item, levels, best)

    batch_get_chunked(tables.profiles.table_name, keys, _on_item, consistent_read=True)


def list_caller_accessible_profiles(caller_account_id: str) -> list[tuple[dict[str, Any], str]]:
    account_pair = _normalize_non_empty_account_and_grant(caller_account_id)
    if account_pair is None:
        return []
    db_caller_id = account_pair[0]
    best: dict[str, tuple[dict[str, Any], str]] = {}
    owned = query_all_items(
        tables.profiles,
        {
            "KeyConditionExpression": Key("ownerAccountId").eq(db_caller_id),
            "ConsistentRead": True,
        },
    )
    for profile in owned:
        _merge_accessible_profile(best, profile, "OWNER")
    shared_levels = _list_shared_profile_levels(db_caller_id)
    if shared_levels:
        _merge_shared_accessible_profiles(shared_levels, best)
    return sorted(
        best.values(),
        key=lambda entry: (str(entry[0].get("sellerName", "")).casefold(), str(entry[0]["profileId"])),
    )


def _normalize_membership_profile_ids(profile_ids: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in profile_ids:
        pid = _normalize_db_profile_id(raw)
        if pid is not None and pid not in seen:
            seen.add(pid)
            out.append(pid)
    return out


def _collect_profile_uc_memberships(
    rows: Sequence[Mapping[str, Any]],
    seen_keys: set[tuple[str, str]],
    out: list[dict[str, Any]],
) -> None:
    for row in rows:
        key = (str(row.get("pk", "")), str(row.get("sk", "")))
        if str(row.get("sk", "")).startswith("MEMBER#") and row.get("status") == "ACTIVE" and key not in seen_keys:
            seen_keys.add(key)
            out.append(dict(row))


def list_profile_uc_memberships(profile_ids: Sequence[str]) -> list[dict[str, Any]]:
    memberships: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()
    for pid in _normalize_membership_profile_ids(profile_ids):
        rows = query_all_items(
            tables.units,
            {
                "IndexName": _PROFILE_UC_INDEX,
                "KeyConditionExpression": Key("profileId").eq(pid),
            },
        )
        _collect_profile_uc_memberships(rows, seen_keys, memberships)
    return memberships
