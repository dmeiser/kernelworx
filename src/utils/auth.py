from typing import TYPE_CHECKING, Any, Dict, Optional, cast

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.service_resource import Table

from .dynamodb import batch_get_chunked, tables
from .errors import AppError, ErrorCode
from .ids import ensure_account_id, ensure_profile_id
from .logging import get_logger

logger = get_logger(__name__)


def _is_profile_owner(profiles_table: "Table", caller_account_id: str, db_profile_id: str) -> bool:
    db_caller_id = ensure_account_id(caller_account_id)
    assert db_caller_id is not None
    direct_response = profiles_table.get_item(
        Key={"ownerAccountId": db_caller_id, "profileId": db_profile_id},
        ConsistentRead=True,
    )
    return "Item" in direct_response


def _profile_exists(profiles_table: "Table", db_profile_id: str) -> bool:
    response = profiles_table.query(
        IndexName="profileId-index",
        KeyConditionExpression="profileId = :profileId",
        ExpressionAttributeValues={":profileId": db_profile_id},
        Limit=1,
    )
    return bool(response.get("Items", []))


def _convert_permission_to_string(perm: Any) -> str | None:
    if isinstance(perm, str):
        return str(perm.upper())
    if isinstance(perm, dict) and "S" in perm:
        return str(perm["S"].upper())
    return None


def _normalize_permissions(permissions: Any) -> list[str]:
    if not isinstance(permissions, (list, set)):
        return []
    result = []
    for perm in permissions:
        converted = _convert_permission_to_string(perm)
        if converted:
            result.append(converted)
    return result


def _has_required_permission(permissions: list[str], required_permission: str) -> bool:
    if required_permission == "READ":
        return "READ" in permissions or "WRITE" in permissions
    if required_permission == "WRITE":
        return "WRITE" in permissions
    return False


def _is_share_valid(share: Dict[str, Any], profiles_table: "Table", db_profile_id: str) -> bool:
    share_owner = share.get("ownerAccountId")
    if not share_owner:
        return _profile_exists(profiles_table, db_profile_id)
    profile_response = profiles_table.get_item(
        Key={"ownerAccountId": share_owner, "profileId": db_profile_id},
        ConsistentRead=True,
    )
    return "Item" in profile_response


def _check_share_permissions(
    profiles_table: "Table",
    shares_table: "Table",
    db_profile_id: str,
    db_caller_id: str,
    required_permission: str,
) -> bool:
    share_response = shares_table.get_item(
        Key={"profileId": db_profile_id, "targetAccountId": db_caller_id},
        ConsistentRead=True,
    )
    if "Item" not in share_response:
        return False
    share = share_response["Item"]
    if not _is_share_valid(share, profiles_table, db_profile_id):
        return False
    permissions = _normalize_permissions(share.get("permissions", []))
    return _has_required_permission(permissions, required_permission)


def check_profile_access(caller_account_id: str, profile_id: str, required_permission: str = "READ") -> bool:
    required_permission = required_permission.upper()
    db_profile_id = ensure_profile_id(profile_id)
    assert db_profile_id is not None
    db_caller_id = ensure_account_id(caller_account_id)
    assert db_caller_id is not None

    if _is_profile_owner(tables.profiles, db_caller_id, db_profile_id):
        return True

    if _check_share_permissions(tables.profiles, tables.shares, db_profile_id, db_caller_id, required_permission):
        return True

    if not _profile_exists(tables.profiles, db_profile_id):
        raise AppError(ErrorCode.NOT_FOUND, f"Profile {profile_id} not found")

    return False


def _build_profile_id_map(profile_ids: list[str]) -> dict[str, str]:
    profile_id_map: dict[str, str] = {}
    for pid in profile_ids:
        db_pid = ensure_profile_id(pid)
        if db_pid and db_pid not in profile_id_map:
            profile_id_map[db_pid] = pid
    return profile_id_map


def _batch_check_owned_profiles(db_profile_ids: list[str], db_caller_id: str) -> set[str]:
    owned_db_ids: set[str] = set()
    profile_keys = [{"ownerAccountId": db_caller_id, "profileId": pid} for pid in db_profile_ids]

    def _on_owned_item(item: Dict[str, Any]) -> None:
        db_pid = item.get("profileId")
        if db_pid:
            owned_db_ids.add(cast(str, db_pid))

    batch_get_chunked(tables.profiles.table_name, profile_keys, _on_owned_item)
    return owned_db_ids


def _validate_share_candidates(candidates: list[tuple[str, Optional[str]]]) -> set[str]:
    profile_keys: list[Dict[str, str]] = []
    backward_compat_ids: list[str] = []
    for db_pid, share_owner in candidates:
        if not share_owner:
            backward_compat_ids.append(db_pid)
        else:
            profile_keys.append({"ownerAccountId": share_owner, "profileId": db_pid})

    valid_db_ids: set[str] = set()

    def _on_profile_item(item: Dict[str, Any]) -> None:
        db_pid = item.get("profileId")
        if db_pid:
            valid_db_ids.add(cast(str, db_pid))

    if profile_keys:
        batch_get_chunked(tables.profiles.table_name, profile_keys, _on_profile_item)

    for db_pid in backward_compat_ids:
        if _profile_exists(tables.profiles, db_pid):
            valid_db_ids.add(db_pid)

    return valid_db_ids


def _batch_check_shared_profiles(remaining_ids: list[str], db_caller_id: str, required_permission: str) -> set[str]:
    granted_shares: list[tuple[str, Optional[str]]] = []
    insufficient_shares: list[tuple[str, Optional[str]]] = []
    share_keys = [{"profileId": pid, "targetAccountId": db_caller_id} for pid in remaining_ids]

    def _on_share_item(share: Dict[str, Any]) -> None:
        db_pid = share.get("profileId")
        if not db_pid:
            return
        candidate = (cast(str, db_pid), share.get("ownerAccountId"))
        permissions = _normalize_permissions(share.get("permissions", []))
        if _has_required_permission(permissions, required_permission):
            granted_shares.append(candidate)
        else:
            insufficient_shares.append(candidate)

    batch_get_chunked(tables.shares.table_name, share_keys, _on_share_item)

    if not granted_shares and not insufficient_shares:
        return set()

    valid_db_ids = _validate_share_candidates(granted_shares + insufficient_shares)

    denied_db_ids = valid_db_ids.intersection(db_pid for db_pid, _ in insufficient_shares)
    if denied_db_ids:
        raise AppError(
            ErrorCode.FORBIDDEN,
            f"You do not have {required_permission} access to {', '.join(sorted(denied_db_ids))}",
        )

    return valid_db_ids.intersection(db_pid for db_pid, _ in granted_shares)


def batch_check_profile_access(
    caller_account_id: str, profile_ids: list[str], required_permission: str = "READ"
) -> set[str]:
    required_permission = required_permission.upper()
    db_caller_id = ensure_account_id(caller_account_id)
    assert db_caller_id is not None

    profile_id_map = _build_profile_id_map(profile_ids)
    if not profile_id_map:
        return set()

    db_profile_ids = list(profile_id_map.keys())
    accessible_db_ids = _batch_check_owned_profiles(db_profile_ids, db_caller_id)

    remaining_ids = list(profile_id_map.keys() - accessible_db_ids)
    if remaining_ids:
        accessible_db_ids.update(_batch_check_shared_profiles(remaining_ids, db_caller_id, required_permission))

    return {profile_id_map[db_pid] for db_pid in (accessible_db_ids & profile_id_map.keys())}


def require_profile_access(caller_account_id: str, profile_id: str, required_permission: str = "READ") -> None:
    if not check_profile_access(caller_account_id, profile_id, required_permission):
        raise AppError(
            ErrorCode.FORBIDDEN,
            f"You do not have {required_permission} access to this profile",
        )


def _get_claims(event: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(event, dict):
        return None
    identity = event.get("identity")
    if not isinstance(identity, dict):
        return None
    claims = identity.get("claims")
    if not isinstance(claims, dict):
        return None
    return claims


def is_admin(event: Dict[str, Any]) -> bool:
    claims = _get_claims(event)
    if claims is None:
        return False
    groups = claims.get("cognito:groups", [])
    if isinstance(groups, str):
        groups = [groups]
    elif not isinstance(groups, list):
        return False
    return "ADMIN" in groups


def has_mfa(event: Dict[str, Any]) -> bool:
    claims = _get_claims(event)
    if claims is None:
        return False
    return claims.get("mfa") is True


def require_admin_mfa(event: Dict[str, Any]) -> None:
    if not is_admin(event):
        raise AppError(ErrorCode.FORBIDDEN, "Admin access required")
    if not has_mfa(event):
        raise AppError(ErrorCode.MFA_REQUIRED, "MFA required")
