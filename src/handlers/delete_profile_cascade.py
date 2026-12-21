import os
import time
from typing import TYPE_CHECKING, Any, Dict, List

from .campaign_operations import (
    _verify_campaign_deleted,
    _verify_order_keys_deleted,
    batch_delete_keys,
    delete_order_and_fulfillments,
)

try:  # pragma: no cover
    from utils.appsync_types import get_caller_id
    from utils.boto import get_s3_client
    from utils.dynamodb import tables
    from utils.errors import AppError, ErrorCode
    from utils.ids import ensure_account_id, ensure_profile_id
    from utils.logging import get_logger
    from utils.s3 import purge_s3_prefix
    from utils.unit_deletion import (
        assert_profile_deletable,
        claim_unjoined_campaign_rows,
        delete_unjoined_campaign_rows,
        new_deletion_claim_token,
        release_unjoined_campaign_rows,
    )
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.appsync_types import get_caller_id
    from ..utils.boto import get_s3_client
    from ..utils.dynamodb import tables
    from ..utils.errors import AppError, ErrorCode
    from ..utils.ids import ensure_account_id, ensure_profile_id
    from ..utils.logging import get_logger
    from ..utils.s3 import purge_s3_prefix
    from ..utils.unit_deletion import (
        assert_profile_deletable,
        claim_unjoined_campaign_rows,
        delete_unjoined_campaign_rows,
        new_deletion_claim_token,
        release_unjoined_campaign_rows,
    )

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


logger = get_logger(__name__)

_PROFILE_LOOKUP_RETRIES = 3
_PROFILE_LOOKUP_BASE_DELAY_SECONDS = 0.2

s3_client: Any = None


def _get_profile_owner_id(profile_id: str, owner_account_id: str) -> str:
    for attempt in range(1, _PROFILE_LOOKUP_RETRIES + 1):
        response = tables.profiles.get_item(
            Key={"ownerAccountId": owner_account_id, "profileId": profile_id},
            ConsistentRead=True,
        )
        if "Item" in response:
            return owner_account_id
        if attempt < _PROFILE_LOOKUP_RETRIES:
            time.sleep(_PROFILE_LOOKUP_BASE_DELAY_SECONDS * (2 ** (attempt - 1)))

    raise AppError(ErrorCode.NOT_FOUND, f"Profile {profile_id} not found")


def _collect_order_keys(campaigns: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    order_keys: List[Dict[str, str]] = []
    for campaign in campaigns:
        campaign_id = campaign.get("campaignId")
        if not campaign_id:
            logger.warning("Campaign missing campaignId, skipping order query")
            continue
        orders = query_all_items(
            tables.orders,
            {
                "KeyConditionExpression": "campaignId = :cid",
                "ExpressionAttributeValues": {":cid": campaign_id},
                "ProjectionExpression": "campaignId, orderId",
            },
        )
        for order in orders:
            order_keys.append(
                {
                    "campaignId": str(order["campaignId"]),
                    "orderId": str(order["orderId"]),
                }
            )
    return order_keys


def _delete_campaigns(profile_id: str, campaigns: List[Dict[str, Any]]) -> int:
    """Delete all campaigns for a profile, conditioned on no concurrent Unit join."""
    return int(delete_unjoined_campaign_rows(profile_id, campaigns))


def _delete_shares(profile_id: str, shares: List[Dict[str, Any]]) -> int:
    keys = [
        {"profileId": profile_id, "targetAccountId": str(share["targetAccountId"])}
        for share in shares
        if share.get("targetAccountId")
    ]
    return batch_delete_keys(tables.shares, keys, ["profileId", "targetAccountId"], logger=logger)


def _delete_invites(invites: List[Dict[str, Any]]) -> int:
    keys = [{"inviteCode": str(invite["inviteCode"])} for invite in invites if invite.get("inviteCode")]
    return batch_delete_keys(tables.invites, keys, ["inviteCode"], logger=logger)


def _delete_s3_reports(profile_id: str) -> int:
    bucket_name = os.environ.get("EXPORTS_BUCKET")
    if not bucket_name:
        return 0

    s3 = get_s3_client(s3_client)
    deleted_count = 0
    prefixes = [f"reports/{profile_id}/"]
    clean_id = profile_id.replace("PROFILE#", "")
    if clean_id != profile_id:
        prefixes.append(f"reports/{clean_id}/")

    for prefix in set(prefixes):
        try:
            deleted_count += purge_s3_prefix(s3, bucket_name, prefix)
        except Exception as e:
            logger.error(f"Error cleaning up S3 reports under {prefix}: {str(e)}")
            raise AppError(ErrorCode.INTERNAL_ERROR, f"Failed to delete S3 reports under {prefix}") from e

    return deleted_count


def _assert_no_new_campaigns(profile_id: str, campaigns: List[Dict[str, Any]]) -> None:
    """Refuse when a Campaign appeared after the cascade snapshot was taken.

    Snapshot campaigns are already deleted at this point, so any row still
    present for the Profile was created after the snapshot (and carries no
    deletion claim): deleting the Profile would orphan it and any ACTIVE
    membership guard pointing at it.
    """
    remaining = query_all_items(
        tables.campaigns,
        {
            "KeyConditionExpression": "profileId = :pid",
            "ExpressionAttributeValues": {":pid": profile_id},
            "ConsistentRead": True,
        },
    )
    snapshot_ids = {str(campaign.get("campaignId")) for campaign in campaigns if campaign.get("campaignId")}
    new_ids = [
        str(row["campaignId"])
        for row in remaining
        if row.get("campaignId") and str(row["campaignId"]) not in snapshot_ids
    ]
    if new_ids:
        raise AppError(
            ErrorCode.CONFLICT,
            f"Cannot delete this profile: Scout Campaign {new_ids[0]} was created "
            "while deletion was in progress. Retry deletion.",
        )


def _delete_profile(owner_account_id: str, profile_id: str) -> None:
    try:
        tables.profiles.delete_item(Key={"ownerAccountId": owner_account_id, "profileId": profile_id})
    except Exception as e:
        logger.error(f"Error deleting profile metadata: {str(e)}")
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to delete profile metadata")


def _run_profile_cascade_body(
    owner_account_id: str,
    db_profile_id: str,
    campaigns: List[Dict[str, Any]],
    shares: List[Dict[str, Any]],
    invites: List[Dict[str, Any]],
) -> None:
    _assert_no_new_campaigns(db_profile_id, campaigns)
    order_keys = _collect_order_keys(campaigns)

    fulfillments_deleted = 0
    orders_deleted = 0
    for key in order_keys:
        order_deleted, fulfillment_records = delete_order_and_fulfillments(
            str(key["campaignId"]), str(key["orderId"]), logger=logger
        )
        fulfillments_deleted += fulfillment_records
        if order_deleted:
            orders_deleted += 1
    if order_keys:
        _verify_order_keys_deleted(order_keys)

    reports_deleted = _delete_s3_reports(db_profile_id)
    campaigns_deleted = _delete_campaigns(db_profile_id, campaigns)
    for campaign in campaigns:
        campaign_id = campaign.get("campaignId")
        if campaign_id:
            _verify_campaign_deleted(db_profile_id, str(campaign_id))

    shares_deleted = _delete_shares(db_profile_id, shares)
    invites_deleted = _delete_invites(invites)
    _assert_no_new_campaigns(db_profile_id, campaigns)
    _delete_profile(owner_account_id, db_profile_id)

    logger.info(
        f"Cascade delete complete for profile {db_profile_id}: "
        f"fulfillments={fulfillments_deleted}, orders={orders_deleted}, campaigns={campaigns_deleted}, "
        f"shares={shares_deleted}, invites={invites_deleted}, "
        f"reports={reports_deleted}"
    )


@with_error_handling(error_message="Failed to delete profile")
def lambda_handler(event: Dict[str, Any], context: Any) -> bool:
    profile_id = event.get("arguments", {}).get("profileId")
    if not profile_id:
        raise AppError(ErrorCode.INVALID_INPUT, "profileId is required")

    db_profile_id = ensure_profile_id(profile_id)
    assert db_profile_id is not None

    caller_account_id = get_caller_id(event)
    if not caller_account_id:
        raise AppError(ErrorCode.UNAUTHORIZED, "Authentication required")

    db_caller_id = ensure_account_id(caller_account_id)
    assert db_caller_id is not None
    owner_account_id = _get_profile_owner_id(db_profile_id, db_caller_id)

    logger.info(f"Starting cascade delete for profile {db_profile_id}")

    shares = query_all_items(
        tables.shares,
        {
            "KeyConditionExpression": "profileId = :pid",
            "ExpressionAttributeValues": {":pid": db_profile_id},
        },
    )
    invites = query_all_items(
        tables.invites,
        {
            "IndexName": "profileId-index",
            "KeyConditionExpression": "profileId = :pid",
            "ExpressionAttributeValues": {":pid": db_profile_id},
        },
    )
    campaigns = query_all_items(
        tables.campaigns,
        {
            "KeyConditionExpression": "profileId = :pid",
            "ExpressionAttributeValues": {":pid": db_profile_id},
        },
    )

    # Refuse hard deletion while Unit-domain dependencies (ACTIVE roster
    # membership/guard, commitments, custody, or credit) still name this
    # Profile, then claim unjoined Campaigns against a concurrent Unit join
    # before any Order, S3 report, Campaign, or Profile row is removed.
    assert_profile_deletable(db_profile_id, campaigns)
    claim_token = new_deletion_claim_token()
    claim_unjoined_campaign_rows(db_profile_id, campaigns, claim_token=claim_token)

    try:
        _run_profile_cascade_body(owner_account_id, db_profile_id, campaigns, shares, invites)
    except Exception:
        release_unjoined_campaign_rows(db_profile_id, campaigns, claim_token=claim_token)
        raise
    return True
