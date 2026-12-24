from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from boto3.dynamodb.conditions import Key

from .dynamodb import batch_get_chunked, tables
from .errors import AppError, ErrorCode
from .logging import get_logger
from .pagination import _call_with_retry, query_all_items, query_keyset_page
from .unit_models import GRANT_SK_PREFIX, grant_key, grant_sk, read_unit, unit_pk

_NOT_FOUND = "Unit not found"
logger = get_logger(__name__)


def _as_item(value: Any) -> Optional[Dict[str, Any]]:
    return value if isinstance(value, dict) else None


def read_grant(unit_id: str, account_id: str) -> Optional[Dict[str, Any]]:
    response = tables.units.get_item(Key=grant_key(unit_id, account_id), ConsistentRead=True)
    return _as_item(response.get("Item"))


def is_unit_admin(account_id: str, unit_id: str) -> bool:
    return read_grant(unit_id, account_id) is not None


def require_unit_admin_with_unit(account_id: Optional[str], unit_id: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    if not account_id:
        logger.warning("Unit authorization denied", reason="missing_account", unit_id=unit_id)
        raise AppError(ErrorCode.UNAUTHORIZED, "A signed-in account is required")
    unit = read_unit(unit_id)
    if unit is None:
        logger.warning(
            "Unit authorization denied",
            reason="unit_not_found",
            account_id=account_id,
            unit_id=unit_id,
        )
        raise AppError(ErrorCode.NOT_FOUND, _NOT_FOUND)
    grant = read_grant(unit_id, account_id)
    if grant is None:
        logger.warning(
            "Unit authorization denied",
            reason="missing_grant",
            account_id=account_id,
            unit_id=unit_id,
        )
        raise AppError(ErrorCode.NOT_FOUND, _NOT_FOUND)
    return unit, grant


def require_unit_admin(account_id: Optional[str], unit_id: str) -> Dict[str, Any]:
    _, grant = require_unit_admin_with_unit(account_id, unit_id)
    return grant


def list_unit_grants(unit_id: str) -> List[Dict[str, Any]]:
    items = query_all_items(
        tables.units,
        {
            "KeyConditionExpression": Key("pk").eq(unit_pk(unit_id)) & Key("sk").begins_with(GRANT_SK_PREFIX),
            "ConsistentRead": True,
        },
    )
    return [item for item in items if _as_item(item) is not None]


def list_unit_grants_page(
    unit_id: str,
    *,
    limit: int,
    start_sk: Optional[str] = None,
) -> tuple[List[Dict[str, Any]], bool]:
    pk = unit_pk(unit_id)
    start_key: Optional[Dict[str, str]] = None
    if start_sk is not None:
        if not start_sk.startswith(f"{GRANT_SK_PREFIX}#"):
            raise AppError(ErrorCode.INVALID_INPUT, "page.cursor is not a valid cursor")
        start_key = {"pk": pk, "sk": start_sk}
    return query_keyset_page(
        tables.units,
        {
            "KeyConditionExpression": Key("pk").eq(pk) & Key("sk").begins_with(GRANT_SK_PREFIX),
            "ConsistentRead": True,
        },
        limit=limit,
        start_key=start_key,
    )


def list_unit_ids_for_account(account_id: str) -> List[str]:
    account_id = account_id.removeprefix("ACCOUNT#")
    items = query_all_items(
        tables.units,
        {
            "IndexName": "accountId-unitId-index",
            "KeyConditionExpression": Key("accountId").eq(account_id),
            "FilterExpression": "begins_with(#sk, :grant_prefix)",
            "ExpressionAttributeNames": {"#sk": "sk"},
            "ExpressionAttributeValues": {":grant_prefix": GRANT_SK_PREFIX},
        },
    )
    unit_ids = sorted({str(item["unitId"]) for item in items if item.get("unitId")})
    if not unit_ids:
        return []
    keys = [grant_key(unit_id, account_id) for unit_id in unit_ids]
    verified: set[str] = set()

    def _remember_grant(item: Dict[str, Any]) -> None:
        verified.add(str(item["unitId"]))

    batch_get_chunked(tables.units.table_name, keys, _remember_grant, consistent_read=True)
    return sorted(verified)


def _verify_grants_in_order(account_id: str, unit_ids: List[str]) -> List[str]:
    if not unit_ids:
        return []
    verified: set[str] = set()
    batch_get_chunked(
        tables.units.table_name,
        [grant_key(unit_id, account_id) for unit_id in unit_ids],
        lambda item: verified.add(str(item["unitId"])),
        consistent_read=True,
    )
    return [unit_id for unit_id in unit_ids if unit_id in verified]


def _collect_unit_id_chunk(
    account_id: str,
    items: List[Dict[str, Any]],
    seen: set[str],
    matched: List[str],
    limit: int,
) -> bool:
    candidates = []
    for item in items:
        unit_id = str(item.get("unitId") or "")
        if unit_id and unit_id not in seen:
            seen.add(unit_id)
            candidates.append(unit_id)
    offset = 0
    while offset < len(candidates):
        batch_size = max(1, limit + 1 - len(matched))
        batch = candidates[offset : offset + batch_size]
        offset += batch_size
        for verified_id in _verify_grants_in_order(account_id, batch):
            matched.append(verified_id)
            if len(matched) > limit:
                return True
    return False


def list_unit_ids_for_account_page(
    account_id: str,
    *,
    limit: int,
    start_unit_id: Optional[str] = None,
) -> tuple[List[str], bool]:
    account_id = account_id.removeprefix("ACCOUNT#")
    kwargs: Dict[str, Any] = {
        "IndexName": "accountId-unitId-index",
        "KeyConditionExpression": Key("accountId").eq(account_id),
        "FilterExpression": "begins_with(#sk, :grant_prefix)",
        "ExpressionAttributeNames": {"#sk": "sk"},
        "ExpressionAttributeValues": {":grant_prefix": GRANT_SK_PREFIX},
    }
    if start_unit_id is not None:
        kwargs["ExclusiveStartKey"] = {
            "accountId": account_id,
            "unitId": start_unit_id,
            "pk": unit_pk(start_unit_id),
            "sk": grant_sk(account_id),
        }
    matched: List[str] = []
    seen: set[str] = set()
    method = getattr(tables.units, "query")
    while True:
        remaining = limit + 1 - len(matched)
        kwargs["Limit"] = max(remaining * 4, remaining)
        response = _call_with_retry(method, kwargs, "query")
        if _collect_unit_id_chunk(account_id, response.get("Items", []), seen, matched, limit):
            return matched[:limit], True
        last_evaluated_key = response.get("LastEvaluatedKey")
        if last_evaluated_key is None:
            return matched, False
        kwargs["ExclusiveStartKey"] = last_evaluated_key
