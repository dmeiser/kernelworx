"""
List catalogs in use Lambda handler.

Returns all catalog IDs used by campaigns for profiles the user owns or has access to via shares,
plus the catalogs referenced by the Unit Campaigns of the units the user holds grants on
(Show & Sell slice 2).

This Lambda is necessary because:
1. We need to query profiles owned by the account (1 query)
2. We need to query campaigns for each owned profile (N queries)
3. We need to query campaigns for shared profiles (1 shares query, N owner re-validation reads, N campaign queries)
4. We need the caller's unit grants (1 GSI query) and the Unit Campaign catalog rows of each granted unit (N queries)
5. A pipeline resolver can't dynamically query N profiles

Uses aioboto3 for async parallel queries:
- owned_profile_ids, shared_profile_ids, and granted_unit_ids run concurrently
- owned_catalog_ids, shared_catalog_ids, and unit_catalog_ids wait for their respective id lists, then run N queries in
  parallel, bounded to the concurrency and chunk caps batch_limits owns (#541)

GraphQL query: listCatalogsInUse
Returns: [ID!]! (list of catalog IDs)
"""

import asyncio
import os
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Dict, List, Set, Tuple, cast

import aioboto3

# Sibling handler modules use a same-package relative import, which resolves both
# in the Lambda zip (package `handlers`) and in unit tests (package `src.handlers`).
# admin_operations owns the transient/permanent lookup-error classification
# helpers (the set itself is `utils.dynamodb.TRANSIENT_ERROR_CODES`), so they are
# imported here rather than redeclared and the two copies cannot drift. One-way:
# admin_operations does not import this module.
from .admin_operations import _raise_gather_failures

# The query-bounding caps are owned by utils.batch_limits so the catalog
# fan-out cannot drift (#541): one concurrency cap and one chunk cap in the
# codebase, not two.
try:  # pragma: no cover
    from utils.batch_limits import ORDER_QUERY_CONCURRENCY, PROFILE_BATCH_LIMIT
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.batch_limits import ORDER_QUERY_CONCURRENCY, PROFILE_BATCH_LIMIT

_PROFILE_BATCH_LIMIT = PROFILE_BATCH_LIMIT
_ORDER_QUERY_CONCURRENCY = ORDER_QUERY_CONCURRENCY

# Handle both Lambda (absolute) and unit test (relative) imports
try:  # pragma: no cover
    from utils.appsync_types import get_caller_id
    from utils.dynamodb import get_required_env
    from utils.errors import AppError, ErrorCode
    from utils.ids import ensure_account_id
    from utils.logging import get_correlation_id, get_logger
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.appsync_types import get_caller_id
    from ..utils.dynamodb import get_required_env
    from ..utils.errors import AppError, ErrorCode
    from ..utils.ids import ensure_account_id
    from ..utils.logging import get_correlation_id, get_logger

# The decorator stays typed for mypy via the relative import below; at runtime
# the absolute import resolves in the Lambda zip (package `utils`) and the
# relative fallback resolves in unit tests (package `src.handlers`).
if TYPE_CHECKING:  # pragma: no cover
    from ..utils.handlers import lambda_handler as with_error_handling
else:  # pragma: no cover
    try:
        from utils.handlers import lambda_handler as with_error_handling
    except ModuleNotFoundError:
        from ..utils.handlers import lambda_handler as with_error_handling


logger = get_logger(__name__)

# The units table's sort-key vocabulary: a grant row sorts under GRANT#<accountId>
# and a unit's campaign rows under UC#<unitCampaignId> (the same rules
# utils.unit_auth and the units handlers apply).
_GRANT_SK_PREFIX = "GRANT#"
_UNIT_CAMPAIGN_SK_PREFIX = "UC#"


async def _extract_field_values(items: list[Dict[str, Any]], field_name: str) -> List[str]:
    """Extract field values from DynamoDB items."""
    return [item[field_name] for item in items if item.get(field_name)]


def _share_item_has_accessible_permissions(item: Dict[str, Any]) -> bool:
    """Check if a share item grants READ or WRITE access.

    Defensive filter for legacy shares that were created with an empty or
    unsupported permissions array (#242).
    """
    permissions = item.get("permissions", [])
    if not isinstance(permissions, (list, set)) or not permissions:
        return False
    for perm in permissions:
        if isinstance(perm, str) and perm.upper() in {"READ", "WRITE"}:
            return True
    return False


async def _handle_pagination(table: Any, query_params: Dict[str, Any], field_name: str) -> List[str]:
    """Handle DynamoDB pagination for query operations."""
    results: List[str] = []
    response = await table.query(**query_params)
    results.extend(await _extract_field_values(response.get("Items", []), field_name))

    while response.get("LastEvaluatedKey"):
        query_params["ExclusiveStartKey"] = response["LastEvaluatedKey"]
        response = await table.query(**query_params)
        results.extend(await _extract_field_values(response.get("Items", []), field_name))

    return results


async def _async_get_owned_profile_ids(dynamodb: Any, profiles_table_name: str, owner_account_id: str) -> List[str]:
    """Async: Query profiles owned by this account."""
    table = await dynamodb.Table(profiles_table_name)
    query_params = {
        "KeyConditionExpression": "ownerAccountId = :ownerAccountId",
        "ExpressionAttributeValues": {":ownerAccountId": owner_account_id},
        "ProjectionExpression": "profileId",
    }
    return await _handle_pagination(table, query_params, "profileId")


async def _async_get_campaigns_for_profile(dynamodb: Any, campaigns_table_name: str, profile_id: str) -> Set[str]:
    """Async: Query campaigns for a specific profile and return catalog IDs."""
    table = await dynamodb.Table(campaigns_table_name)
    query_params = {
        "KeyConditionExpression": "profileId = :profileId",
        "ExpressionAttributeValues": {":profileId": profile_id},
        "ProjectionExpression": "catalogId",
    }
    catalog_list = await _handle_pagination(table, query_params, "catalogId")
    return set(catalog_list)


async def _async_profile_exists(profiles_table: Any, db_profile_id: str) -> bool:
    """Async: Check if a profile exists via the (eventually consistent) GSI."""
    response = await profiles_table.query(
        IndexName="profileId-index",
        KeyConditionExpression="profileId = :profileId",
        ExpressionAttributeValues={":profileId": db_profile_id},
        Limit=1,
    )
    return bool(response.get("Items", []))


async def _async_share_is_valid(profiles_table: Any, share: Dict[str, Any], db_profile_id: str) -> bool:
    """Verify a share record still reflects the profile's current owner (#432).

    Mirrors ``utils.auth._is_share_valid``: the transfer handler rewrites
    third-party shares best-effort, so a stale share survives an ownership
    transfer and keeps its old ``ownerAccountId``. A strongly consistent
    base-table read under the share's recorded owner only succeeds while the
    share is still valid. Shares missing ``ownerAccountId`` are accepted only
    when the profile still exists (verified via the GSI).
    """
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
    """Async: Drop stale shares whose recorded owner no longer owns the profile."""
    if not candidate_shares:
        return []
    profiles_table = await dynamodb.Table(profiles_table_name)
    # One consistent read per candidate share, run in parallel so the
    # re-validation does not serialize the share fan-out.
    valid = await asyncio.gather(
        *[_async_share_is_valid(profiles_table, share, pid) for pid, share in candidate_shares]
    )
    return [pid for (pid, _share), valid_share in zip(candidate_shares, valid) if valid_share]


async def _async_get_shared_profile_ids(
    dynamodb: Any, shares_table_name: str, target_account_id: str, profiles_table_name: str
) -> List[str]:
    """Async: Get profile IDs that are shared with this account.

    After the ``targetAccountId-index`` GSI query, each share with READ/WRITE
    is re-validated against the profile's current owner with a strongly
    consistent base-table read (the #432 stale-share check the other share
    consumers run, e.g. ``utils.auth._is_share_valid``).
    """
    table = await dynamodb.Table(shares_table_name)
    # No ProjectionExpression: the GSI projection is ALL and the items are
    # read whole (ownerAccountId is needed for the #432 stale-share check).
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


async def _async_bounded_catalog_query(
    ids: List[str],
    query_catalog_ids: Callable[[str], Awaitable[Set[str]]],
    request_logger: Any = logger,
) -> Set[str]:
    """Fan out one catalog query per id with bounded concurrency; any failure fails the request.

    Ids are processed in chunks no larger than
    ``utils.batch_limits.PROFILE_BATCH_LIMIT`` and each per-id query (its
    pagination loop included) holds one of
    ``utils.batch_limits.ORDER_QUERY_CONCURRENCY`` semaphore slots, so at
    most that many DynamoDB queries are ever in flight at once (#541).

    A per-id query failure is raised (see
    `admin_operations._raise_gather_failures`) instead of being logged and
    discarded, so the caller never treats a silently truncated set as the
    authoritative "in use" answer (#556). The profile-campaign and
    unit-campaign paths share this single fan-out so their caps and failure
    classification cannot drift.
    """
    if not ids:
        return set()

    semaphore = asyncio.Semaphore(_ORDER_QUERY_CONCURRENCY)

    async def _bounded_query(item_id: str) -> Set[str]:
        async with semaphore:
            return await query_catalog_ids(item_id)

    catalog_ids: Set[str] = set()
    # Chunk the id list so no more than _PROFILE_BATCH_LIMIT tasks exist
    # per gather wave; a failing chunk still raises via _raise_gather_failures
    # before the next chunk starts, never returning a truncated set.
    for start in range(0, len(ids), _PROFILE_BATCH_LIMIT):
        chunk = ids[start : start + _PROFILE_BATCH_LIMIT]
        results = await asyncio.gather(*(_bounded_query(item_id) for item_id in chunk), return_exceptions=True)

        # If any query failed we cannot answer authoritatively; fail the
        # whole request instead of returning a truncated set (#556).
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
    """Async: Query campaigns for all profiles with bounded concurrency.

    Delegates to the shared bounded fan-out (_async_bounded_catalog_query) so
    this path and the unit-campaign path share one implementation of the
    #541 caps and the #556 fail-loud classification.
    """

    async def _query_profile(profile_id: str) -> Set[str]:
        return await _async_get_campaigns_for_profile(dynamodb, campaigns_table_name, profile_id)

    return await _async_bounded_catalog_query(profile_ids, _query_profile, request_logger)


def _granted_unit_ids(items: List[Dict[str, Any]]) -> List[str]:
    """The unit ids of the GSI rows that are grants (sk starts with GRANT#).

    The ``accountId-unitId-index`` projection is ALL, so the account's
    METADATA rows appear alongside its grants; only ``GRANT#``-sorted rows
    are grants -- the same rule ``utils.unit_auth._granted_unit_ids`` applies.
    """
    return [str(item["unitId"]) for item in items if str(item.get("sk", "")).startswith(_GRANT_SK_PREFIX)]


async def _async_get_granted_unit_ids(dynamodb: Any, units_table_name: str, account_id: str) -> List[str]:
    """Async: Query the caller's unit grants on the accountId-unitId-index GSI.

    No ProjectionExpression: the GSI projection is ALL and the items carry
    the ``sk`` the grant filter needs, exactly like the shares query above.
    """
    table = await dynamodb.Table(units_table_name)
    query_params = {
        "IndexName": "accountId-unitId-index",
        "KeyConditionExpression": "accountId = :accountId",
        "ExpressionAttributeValues": {":accountId": account_id},
    }
    unit_ids: List[str] = []
    response = await table.query(**query_params)
    unit_ids.extend(_granted_unit_ids(response.get("Items", [])))

    while response.get("LastEvaluatedKey"):
        query_params["ExclusiveStartKey"] = response["LastEvaluatedKey"]
        response = await table.query(**query_params)
        unit_ids.extend(_granted_unit_ids(response.get("Items", [])))

    return unit_ids


async def _async_get_unit_campaign_catalog_ids(
    dynamodb: Any, units_table_name: str, unit_ids: List[str], request_logger: Any = logger
) -> Set[str]:
    """Async: Collect the catalogIds referenced by each granted unit's campaigns.

    A unit's campaign rows live on its base-table partition
    (``pk = UNIT#<unitId>``, ``sk`` beginning with ``UC#<unitCampaignId>``) and
    carry their ``catalogId``; the fan-out shares the bounded, fail-loud query
    strategy with the profile-campaign paths.
    """

    async def _query_unit(unit_id: str) -> Set[str]:
        table = await dynamodb.Table(units_table_name)
        query_params = {
            "KeyConditionExpression": "pk = :pk AND begins_with(sk, :campaign_prefix)",
            "ExpressionAttributeValues": {
                ":pk": f"UNIT#{unit_id}",
                ":campaign_prefix": _UNIT_CAMPAIGN_SK_PREFIX,
            },
            "ProjectionExpression": "catalogId",
        }
        catalog_list = await _handle_pagination(table, query_params, "catalogId")
        return set(catalog_list)

    return await _async_bounded_catalog_query(unit_ids, _query_unit, request_logger)


async def _async_get_all_catalog_ids(
    account_id: str, request_logger: Any = logger
) -> Tuple[Set[str], List[str], Set[str], Set[str]]:
    """
    Run all queries with optimal parallelism.

    Flow:
    - owned_profile_ids, shared_profile_ids, and granted_unit_ids run concurrently
    - owned_catalog_ids, shared_catalog_ids, and unit_catalog_ids wait for their
      respective id lists, then run their N queries in parallel
    """
    campaigns_table_name = get_required_env("CAMPAIGNS_TABLE_NAME")
    profiles_table_name = get_required_env("PROFILES_TABLE_NAME")
    shares_table_name = get_required_env("SHARES_TABLE_NAME")
    units_table_name = get_required_env("UNITS_TABLE_NAME")

    session = aioboto3.Session()
    async with session.resource("dynamodb", endpoint_url=os.getenv("DYNAMODB_ENDPOINT")) as dynamodb:
        # Step 1 & 2: Run owned profiles, shared profiles, and unit grants queries in parallel
        owned_profiles_task = _async_get_owned_profile_ids(dynamodb, profiles_table_name, account_id)
        shared_profiles_task = _async_get_shared_profile_ids(
            dynamodb, shares_table_name, account_id, profiles_table_name
        )
        granted_units_task = _async_get_granted_unit_ids(dynamodb, units_table_name, account_id)

        owned_profile_ids, shared_profile_ids, granted_unit_ids = await asyncio.gather(
            owned_profiles_task, shared_profiles_task, granted_units_task
        )

        # Step 3 & 4: Query campaigns for both profile sets and the granted
        # units' campaign rows in parallel
        owned_catalogs_task = _async_get_shared_campaign_catalog_ids(
            dynamodb, campaigns_table_name, owned_profile_ids, request_logger
        )
        shared_catalogs_task = _async_get_shared_campaign_catalog_ids(
            dynamodb, campaigns_table_name, shared_profile_ids, request_logger
        )
        unit_catalogs_task = _async_get_unit_campaign_catalog_ids(
            dynamodb, units_table_name, granted_unit_ids, request_logger
        )

        owned_catalog_ids, shared_catalog_ids, unit_catalog_ids = await asyncio.gather(
            owned_catalogs_task, shared_catalogs_task, unit_catalogs_task
        )

        return owned_catalog_ids, shared_profile_ids, shared_catalog_ids, unit_catalog_ids


@with_error_handling(error_message="Failed to list catalogs in use")
def handler(event: Dict[str, Any], context: Any) -> List[str]:
    """
    List all catalog IDs in use by campaigns the user has access to, including
    the Unit Campaigns of the units the user holds grants on.

    Args:
        event: AppSync event with identity.sub containing Cognito user ID

    Returns:
        List of catalog IDs (deduplicated)
    """
    request_logger = get_logger(__name__, get_correlation_id(event))
    caller_sub = get_caller_id(event)
    if not caller_sub:
        raise AppError(ErrorCode.UNAUTHORIZED, "Authentication required")

    # Add ACCOUNT# prefix for consistency with data model
    account_id_with_prefix = ensure_account_id(caller_sub)

    request_logger.info("Listing catalogs in use", account_id=account_id_with_prefix)

    # Run all queries with optimal parallelism:
    # - owned profiles, shared profiles, and granted units are located concurrently
    # - each catalog set waits for its id list, then runs its N queries in parallel
    owned_catalog_ids, shared_profile_ids, shared_catalog_ids, unit_catalog_ids = asyncio.run(
        _async_get_all_catalog_ids(account_id_with_prefix, request_logger)
    )

    request_logger.info("Found owned campaign catalogs", count=len(owned_catalog_ids))
    request_logger.info("Found shared profiles", count=len(shared_profile_ids))
    request_logger.info("Found shared campaign catalogs", count=len(shared_catalog_ids))
    request_logger.info("Found unit campaign catalogs", count=len(unit_catalog_ids))

    # Combine and deduplicate
    all_catalog_ids = owned_catalog_ids | shared_catalog_ids | unit_catalog_ids
    request_logger.info("Total unique catalogs in use", count=len(all_catalog_ids))

    return sorted(all_catalog_ids)
