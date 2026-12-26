from typing import TYPE_CHECKING, Any, Dict

from .deletion_cascade import (
    get_user_profiles,
)

try:  # pragma: no cover
    from utils.dynamodb import batch_get_chunked, get_required_env, tables
    from utils.ids import ensure_account_id
    from utils.logging import get_logger
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.dynamodb import batch_get_chunked, get_required_env, tables
    from ..utils.ids import ensure_account_id
    from ..utils.logging import get_logger

if TYPE_CHECKING:  # pragma: no cover
    from ..utils.handlers import lambda_handler as with_error_handling
else:  # pragma: no cover
    try:
        from utils.handlers import lambda_handler as with_error_handling
    except ModuleNotFoundError:
        from ..utils.handlers import lambda_handler as with_error_handling


if TYPE_CHECKING:  # pragma: no cover
    from ..utils.pagination import query_all_items
else:  # pragma: no cover
    try:
        from utils.pagination import query_all_items
    except ModuleNotFoundError:
        from ..utils.pagination import query_all_items


@with_error_handling(error_message="Failed to get user profiles")
def admin_get_user_profiles(event: Dict[str, Any], context: Any) -> list[Dict[str, Any]]:
    from .admin_operations import _require_admin_and_get_target_account_id

    logger = get_logger(__name__)

    account_id, actor_sub = _require_admin_and_get_target_account_id(event)
    db_account_id = ensure_account_id(account_id)

    profiles = query_all_items(
        tables.profiles,
        {
            "KeyConditionExpression": "ownerAccountId = :owner",
            "ExpressionAttributeValues": {":owner": db_account_id},
        },
    )

    logger.info("Retrieved user profiles", account_id=account_id, count=len(profiles), actor_sub=actor_sub)
    return profiles


@with_error_handling(error_message="Failed to get user catalogs")
def admin_get_user_catalogs(event: Dict[str, Any], context: Any) -> list[Dict[str, Any]]:
    from .admin_operations import _require_admin_and_get_target_account_id

    logger = get_logger(__name__)

    account_id, actor_sub = _require_admin_and_get_target_account_id(event)
    db_account_id = ensure_account_id(account_id)

    catalogs = query_all_items(
        tables.catalogs,
        {
            "IndexName": "ownerAccountId-index",
            "KeyConditionExpression": "ownerAccountId = :owner",
            "FilterExpression": "attribute_not_exists(isDeleted) OR isDeleted = :false",
            "ExpressionAttributeValues": {
                ":owner": db_account_id,
                ":false": False,
            },
        },
    )

    logger.info("Retrieved user catalogs", account_id=account_id, count=len(catalogs), actor_sub=actor_sub)
    return catalogs


def _extract_unique_catalog_ids(campaigns: list[Dict[str, Any]]) -> list[str]:
    catalog_ids: list[str] = []
    seen: set[str] = set()
    for campaign in campaigns:
        catalog_id = campaign.get("catalogId")
        if catalog_id and catalog_id not in seen:
            seen.add(catalog_id)
            catalog_ids.append(catalog_id)
    return catalog_ids


def _batch_get_catalog_items(
    catalog_ids: list[str], catalogs_table_name: str, logger: Any
) -> Dict[str, Dict[str, Any]]:
    catalog_map: Dict[str, Dict[str, Any]] = {}

    def _store_catalog(item: Dict[str, Any]) -> None:
        catalog_map[item["catalogId"]] = item

    batch_get_chunked(
        catalogs_table_name,
        [{"catalogId": catalog_id} for catalog_id in catalog_ids],
        _store_catalog,
        consistent_read=False,
        logger=logger,
    )
    return catalog_map


def _campaign_catalog_value(catalog: Dict[str, Any] | None, treat_deleted_as_null: bool) -> Dict[str, Any] | None:
    if catalog is not None and treat_deleted_as_null and catalog.get("isDeleted") is True:
        return None
    return catalog


def _attach_campaign_catalogs(
    campaigns: list[Dict[str, Any]], catalog_map: Dict[str, Dict[str, Any]], treat_deleted_as_null: bool
) -> None:
    for campaign in campaigns:
        catalog_id = campaign.get("catalogId")
        if not catalog_id:
            continue
        campaign["catalog"] = _campaign_catalog_value(catalog_map.get(catalog_id), treat_deleted_as_null)


def _batch_get_campaign_catalogs(campaigns: list[Dict[str, Any]], treat_deleted_as_null: bool, logger: Any) -> None:
    catalog_ids = _extract_unique_catalog_ids(campaigns)
    if not catalog_ids:
        return

    catalogs_table_name = get_required_env("CATALOGS_TABLE_NAME")
    catalog_map = _batch_get_catalog_items(catalog_ids, catalogs_table_name, logger)

    _attach_campaign_catalogs(campaigns, catalog_map, treat_deleted_as_null)


def _get_campaigns_for_profiles(profiles: list[Dict[str, Any]], logger: Any, actor_sub: str) -> list[Dict[str, Any]]:
    all_campaigns = []
    for profile in profiles:
        profile_id = profile.get("profileId")
        if profile_id:
            campaigns = query_all_items(
                tables.campaigns,
                {
                    "KeyConditionExpression": "profileId = :pid",
                    "ExpressionAttributeValues": {":pid": profile_id},
                },
            )
            all_campaigns.extend(campaigns)
            logger.info(
                "Retrieved campaigns for profile",
                profile_id=profile_id,
                count=len(campaigns),
                actor_sub=actor_sub,
            )
    return all_campaigns


@with_error_handling(error_message="Failed to get user campaigns")
def admin_get_user_campaigns(event: Dict[str, Any], context: Any) -> list[Dict[str, Any]]:
    from .admin_operations import _require_admin_and_get_target_account_id

    logger = get_logger(__name__)

    account_id, actor_sub = _require_admin_and_get_target_account_id(event)
    db_account_id = ensure_account_id(account_id)

    profiles = get_user_profiles(db_account_id)
    logger.info("Retrieved user profiles", account_id=account_id, count=len(profiles), actor_sub=actor_sub)

    all_campaigns = _get_campaigns_for_profiles(profiles, logger, actor_sub)
    _batch_get_campaign_catalogs(all_campaigns, treat_deleted_as_null=False, logger=logger)
    logger.info("Retrieved user campaigns", account_id=account_id, count=len(all_campaigns), actor_sub=actor_sub)
    return all_campaigns


@with_error_handling(error_message="Failed to get user shared campaigns")
def admin_get_user_shared_campaigns(event: Dict[str, Any], context: Any) -> list[Dict[str, Any]]:
    from .admin_operations import _require_admin_and_get_target_account_id

    logger = get_logger(__name__)

    account_id, actor_sub = _require_admin_and_get_target_account_id(event)
    db_account_id = ensure_account_id(account_id)

    campaigns = query_all_items(
        tables.shared_campaigns,
        {
            "IndexName": "GSI1",
            "KeyConditionExpression": "createdBy = :creator",
            "ExpressionAttributeValues": {
                ":creator": db_account_id,
            },
        },
    )

    _batch_get_campaign_catalogs(campaigns, treat_deleted_as_null=True, logger=logger)

    for campaign in campaigns:
        created_by = campaign.get("createdBy")
        if isinstance(created_by, str):
            campaign["createdBy"] = created_by.removeprefix("ACCOUNT#")

    logger.info(
        "Retrieved user shared campaigns",
        account_id=account_id,
        count=len(campaigns),
        actor_sub=actor_sub,
    )
    return campaigns
