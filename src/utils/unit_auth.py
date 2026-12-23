from __future__ import annotations

from typing import Any, Dict, List, Optional

from boto3.dynamodb.conditions import Key

from .dynamodb import batch_get_chunked, tables
from .errors import AppError, ErrorCode
from .logging import get_logger
from .pagination import query_all_items
from .unit_models import GRANT_SK_PREFIX, grant_key, read_unit, unit_pk

_NOT_FOUND = "Unit not found"
logger = get_logger(__name__)


def _as_item(value: Any) -> Optional[Dict[str, Any]]:
    return value if isinstance(value, dict) else None


def read_grant(unit_id: str, account_id: str) -> Optional[Dict[str, Any]]:
    response = tables.units.get_item(Key=grant_key(unit_id, account_id), ConsistentRead=True)
    return _as_item(response.get("Item"))


def is_unit_admin(account_id: str, unit_id: str) -> bool:
    return read_grant(unit_id, account_id) is not None


def require_unit_admin(account_id: Optional[str], unit_id: str) -> Dict[str, Any]:
    if not account_id:
        logger.warning("Unit authorization denied", reason="missing_account", unit_id=unit_id)
        raise AppError(ErrorCode.UNAUTHORIZED, "A signed-in account is required")
    if read_unit(unit_id) is None:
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
