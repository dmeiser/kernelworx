from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Dict, Optional, cast

try:  # pragma: no cover
    from utils.auth import require_admin_mfa
    from utils.dynamodb import tables
    from utils.errors import AppError, ErrorCode
    from utils.ids import ensure_account_id, ensure_campaign_id, ensure_profile_id
    from utils.logging import get_logger
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.auth import require_admin_mfa
    from ..utils.dynamodb import tables
    from ..utils.errors import AppError, ErrorCode
    from ..utils.ids import ensure_account_id, ensure_campaign_id, ensure_profile_id
    from ..utils.logging import get_logger

if TYPE_CHECKING:  # pragma: no cover
    from ..utils.pagination import query_all_items
else:  # pragma: no cover
    try:
        from utils.pagination import query_all_items
    except ModuleNotFoundError:
        from ..utils.pagination import query_all_items

if TYPE_CHECKING:  # pragma: no cover
    from ..utils.handlers import lambda_handler as with_error_handling
else:  # pragma: no cover
    try:
        from utils.handlers import lambda_handler as with_error_handling
    except ModuleNotFoundError:
        from ..utils.handlers import lambda_handler as with_error_handling


def _convert_permissions_to_lists(shares: list[Dict[str, Any]]) -> None:
    for share in shares:
        if "permissions" in share and isinstance(share["permissions"], set):
            share["permissions"] = list(share["permissions"])


def _query_profile_shares(db_profile_id: str) -> list[Dict[str, Any]]:
    return query_all_items(
        tables.shares,
        {
            "KeyConditionExpression": "profileId = :pid",
            "ExpressionAttributeValues": {":pid": db_profile_id},
        },
    )


def _require_admin_and_get_target_profile_id(event: Dict[str, Any]) -> tuple[str, str]:
    from .admin_operations import _actor_sub

    require_admin_mfa(event)
    actor_sub = _actor_sub(event)

    arguments = event.get("arguments", {})
    profile_id = arguments.get("profileId", "").strip()

    if not profile_id:
        raise AppError(ErrorCode.INVALID_INPUT, "Profile ID is required")

    db_profile_id = ensure_profile_id(profile_id)
    return db_profile_id, actor_sub


@with_error_handling(error_message="Failed to get profile shares")
def admin_get_profile_shares(event: Dict[str, Any], context: Any) -> list[Dict[str, Any]]:
    logger = get_logger(__name__)

    db_profile_id, actor_sub = _require_admin_and_get_target_profile_id(event)

    shares = _query_profile_shares(db_profile_id)
    _convert_permissions_to_lists(shares)

    logger.info("Retrieved profile shares", profile_id=db_profile_id, count=len(shares), actor_sub=actor_sub)
    return shares


def _normalize_profile_and_account_ids(profile_id: str, target_account_id: str) -> tuple[str, str]:
    db_profile_id = ensure_profile_id(profile_id)
    db_target_id = ensure_account_id(target_account_id)
    return db_profile_id, db_target_id


def _require_admin_and_get_share_ids(event: Dict[str, Any]) -> tuple[str, str, str]:
    from .admin_operations import _actor_sub

    require_admin_mfa(event)
    actor_sub = _actor_sub(event)

    arguments = event.get("arguments", {})
    profile_id = arguments.get("profileId", "").strip()
    target_account_id = arguments.get("targetAccountId", "").strip()

    if not profile_id or not target_account_id:
        raise AppError(ErrorCode.INVALID_INPUT, "Profile ID and target account ID are required")

    return profile_id, target_account_id, actor_sub


@with_error_handling(error_message="Failed to delete share")
def admin_delete_share(event: Dict[str, Any], context: Any) -> bool:
    logger = get_logger(__name__)

    profile_id, target_account_id, actor_sub = _require_admin_and_get_share_ids(event)
    db_profile_id, db_target_id = _normalize_profile_and_account_ids(profile_id, target_account_id)

    tables.shares.delete_item(Key={"profileId": db_profile_id, "targetAccountId": db_target_id})

    logger.info(
        "Deleted share",
        profile_id=profile_id,
        target_account_id=target_account_id,
        actor_sub=actor_sub,
    )
    return True


def _get_campaign_profile_id(db_campaign_id: str, campaign_id: str) -> str:
    response = tables.campaigns.query(
        IndexName="campaignId-index",
        KeyConditionExpression="campaignId = :cid",
        ExpressionAttributeValues={":cid": db_campaign_id},
    )

    items = response.get("Items", [])
    if not items:
        raise AppError(ErrorCode.NOT_FOUND, f"Campaign not found: {campaign_id}")

    return str(items[0]["profileId"])


def _update_campaign_shared_code(
    profile_id: str, db_campaign_id: str, shared_campaign_code: Optional[str]
) -> Dict[str, Any]:
    updated_at = datetime.now(timezone.utc).isoformat()

    if shared_campaign_code is None:
        update_expr = "REMOVE sharedCampaignCode SET updatedAt = :updated"
        expr_vals = {":updated": updated_at}
    else:
        update_expr = "SET sharedCampaignCode = :code, updatedAt = :updated"
        expr_vals = {":code": shared_campaign_code, ":updated": updated_at}

    response = tables.campaigns.update_item(
        Key={"profileId": profile_id, "campaignId": db_campaign_id},
        UpdateExpression=update_expr,
        ExpressionAttributeValues=expr_vals,
        ReturnValues="ALL_NEW",
    )

    return cast(Dict[str, Any], response.get("Attributes", {}))


def _require_admin_and_get_target_campaign_id(event: Dict[str, Any]) -> tuple[str, Optional[str], str]:
    from .admin_operations import _actor_sub

    require_admin_mfa(event)
    actor_sub = _actor_sub(event)

    arguments = event.get("arguments", {})
    campaign_id = arguments.get("campaignId", "").strip()
    shared_campaign_code = arguments.get("sharedCampaignCode")

    if not campaign_id:
        raise AppError(ErrorCode.INVALID_INPUT, "Campaign ID is required")

    return campaign_id, shared_campaign_code, actor_sub


@with_error_handling(error_message="Failed to update campaign shared code")
def admin_update_campaign_shared_code(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    logger = get_logger(__name__)

    campaign_id, shared_campaign_code, actor_sub = _require_admin_and_get_target_campaign_id(event)

    db_campaign_id = ensure_campaign_id(campaign_id)

    profile_id = _get_campaign_profile_id(db_campaign_id, campaign_id)
    updated_campaign = _update_campaign_shared_code(profile_id, db_campaign_id, shared_campaign_code)

    logger.info(
        "Updated campaign shared code",
        campaign_id=campaign_id,
        has_shared_campaign_code=shared_campaign_code is not None,
        actor_sub=actor_sub,
    )
    return updated_campaign
