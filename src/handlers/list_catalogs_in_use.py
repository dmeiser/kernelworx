import asyncio
import os
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Dict, List, Set, Tuple, cast

import aioboto3

from .admin_operations import _raise_gather_failures

_PROFILE_BATCH_LIMIT = 100
_ORDER_QUERY_CONCURRENCY = 10

try:  # pragma: no cover
    from utils.appsync_types import get_caller_id
    from utils.dynamodb import get_required_env
    from utils.errors import AppError, ErrorCode
    from utils.ids import ensure_account_id, strip_prefix
    from utils.logging import get_correlation_id, get_logger
    from utils.unit_models import GRANT_SK_PREFIX, METADATA_SK, grant_key
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.appsync_types import get_caller_id
    from ..utils.dynamodb import get_required_env
    from ..utils.errors import AppError, ErrorCode
    from ..utils.ids import ensure_account_id, strip_prefix
    from ..utils.logging import get_correlation_id, get_logger
    from ..utils.unit_models import GRANT_SK_PREFIX, METADATA_SK, grant_key

if TYPE_CHECKING:  # pragma: no cover
    from ..utils.handlers import lambda_handler as with_error_handling
else:  # pragma: no cover
    try:
        from utils.handlers import lambda_handler as with_error_handling
    except ModuleNotFoundError:
        from ..utils.handlers import lambda_handler as with_error_handling


logger = get_logger(__name__)


async def _extract_field_values(items: list[Dict[str, Any]], field_name: str) -> List[str]:
    return [item[field_name] for item in items if item.get(field_name)]


def _share_item_has_accessible_permissions(item: Dict[str, Any]) -> bool:
    permissions = item.get("permissions", [])
    if not isinstance(permissions, (list, set)) or not permissions:
        return False
    for perm in permissions:
        if isinstance(perm, str) and perm.upper() in {"READ", "WRITE"}:
            return True
    return False


async def _handle_pagination(table: Any, query_params: Dict[str, Any], field_name: str) -> List[str]:
    params = dict(query_params)
    results: List[str] = []
    response = await table.query(**params)
    results.extend(await _extract_field_values(response.get("Items", []), field_name))

    while response.get("LastEvaluatedKey"):
        params["ExclusiveStartKey"] = response["LastEvaluatedKey"]
        response = await table.query(**params)
        results.extend(await _extract_field_values(response.get("Items", []), field_name))

    return results


async def _async_get_owned_profile_ids(dynamodb: Any, profiles_table_name: str, owner_account_id: str) -> List[str]:
    table = await dynamodb.Table(profiles_table_name)
    query_params = {
        "KeyConditionExpression": "ownerAccountId = :ownerAccountId",
        "ExpressionAttributeValues": {":ownerAccountId": owner_account_id},
        "ProjectionExpression": "profileId",
    }
    return await _handle_pagination(table, query_params, "profileId")


async def _async_get_campaigns_for_profile(dynamodb: Any, campaigns_table_name: str, profile_id: str) -> Set[str]:
    table = await dynamodb.Table(campaigns_table_name)
    query_params = {
        "KeyConditionExpression": "profileId = :profileId",
        "ExpressionAttributeValues": {":profileId": profile_id},
        "ProjectionExpression": "catalogId",
    }
    catalog_list = await _handle_pagination(table, query_params, "catalogId")
    return set(catalog_list)


async def _async_profile_exists(profiles_table: Any, db_profile_id: str) -> bool:
    response = await profiles_table.query(
        IndexName="profileId-index",
        KeyConditionExpression="profileId = :profileId",
        ExpressionAttributeValues={":profileId": db_profile_id},
        Limit=1,
    )
    return bool(response.get("Items", []))


async def _async_share_is_valid(profiles_table: Any, share: Dict[str, Any], db_profile_id: str) -> bool:
    share_owner = share.get("ownerAccountId")
    if not share_owner:
        return await _async_profile_exists(profiles_table, db_profile_id)
    profile_response = await profiles_table.get_item(
        Key={"ownerAccountId": share_owner, "profileId": db_profile_id}, ConsistentRead=True
    )
    return "Item" in profile_response


async def _async_validate_shared_profiles(
    dynamodb: Any, profiles_table_name: str, candidate_shares: List[Tuple[str, Dict[str, Any]]]
) -> List[str]:
    if not candidate_shares:
        return []
    profiles_table = await dynamodb.Table(profiles_table_name)
    valid = await asyncio.gather(
        *[_async_share_is_valid(profiles_table, share, pid) for pid, share in candidate_shares]
    )
    return [pid for (pid, _share), valid_share in zip(candidate_shares, valid) if valid_share]


async def _async_get_shared_profile_ids(
    dynamodb: Any, shares_table_name: str, target_account_id: str, profiles_table_name: str
) -> List[str]:
    table = await dynamodb.Table(shares_table_name)
    query_params = {
        "IndexName": "targetAccountId-index",
        "KeyConditionExpression": "targetAccountId = :targetAccountId",
        "ExpressionAttributeValues": {":targetAccountId": target_account_id},
    }
    candidate_shares: List[Tuple[str, Dict[str, Any]]] = []
    response = await table.query(**query_params)
    candidate_shares.extend(
        (item["profileId"], item)
        for item in response.get("Items", [])
        if item.get("profileId") and _share_item_has_accessible_permissions(item)
    )

    while response.get("LastEvaluatedKey"):
        query_params["ExclusiveStartKey"] = response["LastEvaluatedKey"]
        response = await table.query(**query_params)
        candidate_shares.extend(
            (item["profileId"], item)
            for item in response.get("Items", [])
            if item.get("profileId") and _share_item_has_accessible_permissions(item)
        )

    return await _async_validate_shared_profiles(dynamodb, profiles_table_name, candidate_shares)


async def _async_gather_catalog_ids(
    entity_ids: List[str],
    fetch_fn: Callable[[str], Awaitable[Set[str]]],
    request_logger: Any,
) -> Set[str]:
    if not entity_ids:
        return set()

    semaphore = asyncio.Semaphore(_ORDER_QUERY_CONCURRENCY)

    async def _bounded_query(entity_id: str) -> Set[str]:
        async with semaphore:
            return await fetch_fn(entity_id)

    catalog_ids: Set[str] = set()
    for start in range(0, len(entity_ids), _PROFILE_BATCH_LIMIT):
        chunk = entity_ids[start : start + _PROFILE_BATCH_LIMIT]
        results = await asyncio.gather(*(_bounded_query(entity_id) for entity_id in chunk), return_exceptions=True)

        failures = [result for result in results if isinstance(result, BaseException)]
        if failures:
            _raise_gather_failures(
                "list catalogs in use",
                request_logger,
                failures,
                busy_message="Temporarily unable to list catalogs in use. Please retry.",
                failed=len(failures),
                total=len(results),
            )

        for result in results:
            catalog_ids.update(cast(Set[str], result))

    return catalog_ids


async def _async_get_shared_campaign_catalog_ids(
    dynamodb: Any, campaigns_table_name: str, profile_ids: List[str], request_logger: Any = logger
) -> Set[str]:
    return await _async_gather_catalog_ids(
        profile_ids,
        lambda profile_id: _async_get_campaigns_for_profile(dynamodb, campaigns_table_name, profile_id),
        request_logger,
    )


def _has_unit_campaign_references(item: Dict[str, Any]) -> bool:
    count = item.get("unitCampaignCount")
    if isinstance(count, bool) or not isinstance(count, (int, Decimal)):
        return False
    return count > 0


async def _async_get_owned_unit_catalog_ids(dynamodb: Any, catalogs_table_name: str, owner_account_id: str) -> Set[str]:
    table = await dynamodb.Table(catalogs_table_name)
    query_params: Dict[str, Any] = {
        "IndexName": "ownerAccountId-index",
        "KeyConditionExpression": "ownerAccountId = :ownerAccountId",
        "FilterExpression": "unitCampaignCount > :zero",
        "ExpressionAttributeValues": {":ownerAccountId": owner_account_id, ":zero": 0},
        "ProjectionExpression": "catalogId, unitCampaignCount",
    }
    catalog_ids: Set[str] = set()
    response = await table.query(**query_params)
    catalog_ids.update(
        item["catalogId"]
        for item in response.get("Items", [])
        if item.get("catalogId") and _has_unit_campaign_references(item)
    )

    while response.get("LastEvaluatedKey"):
        query_params["ExclusiveStartKey"] = response["LastEvaluatedKey"]
        response = await table.query(**query_params)
        catalog_ids.update(
            item["catalogId"]
            for item in response.get("Items", [])
            if item.get("catalogId") and _has_unit_campaign_references(item)
        )

    return catalog_ids


async def _async_grant_is_valid(units_table: Any, unit_id: str, account_sub: str) -> bool:
    response = await units_table.get_item(Key=grant_key(unit_id, account_sub), ConsistentRead=True)
    return "Item" in response


async def _async_get_unit_ids_for_account(dynamodb: Any, units_table_name: str, account_id: str) -> List[str]:
    account_sub = strip_prefix(account_id)
    table = await dynamodb.Table(units_table_name)
    query_params: Dict[str, Any] = {
        "IndexName": "accountId-unitId-index",
        "KeyConditionExpression": "accountId = :accountId",
        "FilterExpression": "begins_with(#sk, :grant_prefix)",
        "ExpressionAttributeNames": {"#sk": "sk"},
        "ExpressionAttributeValues": {":accountId": account_sub, ":grant_prefix": f"{GRANT_SK_PREFIX}#"},
        "ProjectionExpression": "unitId",
    }
    candidate_unit_ids = sorted(set(await _handle_pagination(table, query_params, "unitId")))
    if not candidate_unit_ids:
        return []
    valid = await asyncio.gather(
        *(_async_grant_is_valid(table, unit_id, account_sub) for unit_id in candidate_unit_ids)
    )
    return [unit_id for unit_id, is_valid in zip(candidate_unit_ids, valid) if is_valid]


async def _async_get_unit_campaigns_for_unit(dynamodb: Any, unit_campaigns_table_name: str, unit_id: str) -> Set[str]:
    table = await dynamodb.Table(unit_campaigns_table_name)
    query_params: Dict[str, Any] = {
        "IndexName": "unitId-createdAt-index",
        "KeyConditionExpression": "unitId = :unitId",
        "FilterExpression": "#sk = :metadata",
        "ExpressionAttributeNames": {"#sk": "sk"},
        "ExpressionAttributeValues": {":unitId": unit_id, ":metadata": METADATA_SK},
        "ProjectionExpression": "catalogId",
    }
    return set(await _handle_pagination(table, query_params, "catalogId"))


async def _async_get_unit_campaign_catalog_ids(
    dynamodb: Any, unit_campaigns_table_name: str, unit_ids: List[str], request_logger: Any = logger
) -> Set[str]:
    return await _async_gather_catalog_ids(
        unit_ids,
        lambda unit_id: _async_get_unit_campaigns_for_unit(dynamodb, unit_campaigns_table_name, unit_id),
        request_logger,
    )


async def _async_get_all_catalog_ids(
    account_id: str, request_logger: Any = logger
) -> Tuple[Set[str], List[str], Set[str]]:
    campaigns_table_name = get_required_env("CAMPAIGNS_TABLE_NAME")
    profiles_table_name = get_required_env("PROFILES_TABLE_NAME")
    shares_table_name = get_required_env("SHARES_TABLE_NAME")
    catalogs_table_name = get_required_env("CATALOGS_TABLE_NAME")
    units_table_name = get_required_env("UNITS_TABLE_NAME")
    unit_campaigns_table_name = get_required_env("UNIT_CAMPAIGNS_TABLE_NAME")

    session = aioboto3.Session()
    async with session.resource("dynamodb", endpoint_url=os.getenv("DYNAMODB_ENDPOINT")) as dynamodb:
        owned_profiles_task = _async_get_owned_profile_ids(dynamodb, profiles_table_name, account_id)
        shared_profiles_task = _async_get_shared_profile_ids(
            dynamodb, shares_table_name, account_id, profiles_table_name
        )
        owned_unit_catalogs_task = _async_get_owned_unit_catalog_ids(dynamodb, catalogs_table_name, account_id)
        unit_ids_task = _async_get_unit_ids_for_account(dynamodb, units_table_name, account_id)

        owned_profile_ids, shared_profile_ids, owned_unit_catalog_ids, unit_ids = await asyncio.gather(
            owned_profiles_task, shared_profiles_task, owned_unit_catalogs_task, unit_ids_task
        )

        owned_catalogs_task = _async_get_shared_campaign_catalog_ids(
            dynamodb, campaigns_table_name, owned_profile_ids, request_logger
        )
        shared_catalogs_task = _async_get_shared_campaign_catalog_ids(
            dynamodb, campaigns_table_name, shared_profile_ids, request_logger
        )
        unit_campaign_catalogs_task = _async_get_unit_campaign_catalog_ids(
            dynamodb, unit_campaigns_table_name, unit_ids, request_logger
        )

        owned_catalog_ids, shared_catalog_ids, unit_campaign_catalog_ids = await asyncio.gather(
            owned_catalogs_task, shared_catalogs_task, unit_campaign_catalogs_task
        )

        return (
            owned_catalog_ids | owned_unit_catalog_ids | unit_campaign_catalog_ids,
            shared_profile_ids,
            shared_catalog_ids,
        )


@with_error_handling(error_message="Failed to list catalogs in use")
def handler(event: Dict[str, Any], context: Any) -> List[str]:
    request_logger = get_logger(__name__, get_correlation_id(event))
    caller_sub = get_caller_id(event)
    if not caller_sub:
        raise AppError(ErrorCode.UNAUTHORIZED, "Authentication required")

    account_id_with_prefix = ensure_account_id(caller_sub)

    request_logger.info("Listing catalogs in use", account_id=account_id_with_prefix)

    owned_catalog_ids, shared_profile_ids, shared_catalog_ids = asyncio.run(
        _async_get_all_catalog_ids(account_id_with_prefix, request_logger)
    )

    request_logger.info("Found owned and unit campaign catalogs", count=len(owned_catalog_ids))
    request_logger.info("Found shared profiles", count=len(shared_profile_ids))
    request_logger.info("Found shared campaign catalogs", count=len(shared_catalog_ids))

    all_catalog_ids = owned_catalog_ids | shared_catalog_ids
    request_logger.info("Total unique catalogs in use", count=len(all_catalog_ids))

    return sorted(all_catalog_ids)
