import os
import time
from typing import TYPE_CHECKING, Any, Dict, List

# Sibling handler modules use a same-package relative import, which resolves both
# in the Lambda zip (package `handlers`) and in unit tests (package `src.handlers`).
from .campaign_operations import (
    _verify_campaign_deleted,
    _verify_order_keys_deleted,
    batch_delete_keys,
    order_blocks_delete,
)

# Handle both Lambda (absolute) and unit test (relative) imports
try:  # pragma: no cover
    from utils.appsync_types import get_caller_id
    from utils.boto import get_s3_client
    from utils.dynamodb import tables
    from utils.errors import AppError, ErrorCode
    from utils.ids import ensure_account_id, ensure_profile_id
    from utils.logging import get_logger
    from utils.s3 import purge_s3_prefix
    from utils.unit_auth import has_active_unit_campaign_membership
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.appsync_types import get_caller_id
    from ..utils.boto import get_s3_client
    from ..utils.dynamodb import tables
    from ..utils.errors import AppError, ErrorCode
    from ..utils.ids import ensure_account_id, ensure_profile_id
    from ..utils.logging import get_logger
    from ..utils.s3 import purge_s3_prefix
    from ..utils.unit_auth import has_active_unit_campaign_membership

if TYPE_CHECKING:  # pragma: no cover
    from ..utils.pagination import query_all_items
else:  # pragma: no cover
    try:
        from utils.pagination import query_all_items
    except ModuleNotFoundError:
        from ..utils.pagination import query_all_items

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

_PROFILE_LOOKUP_RETRIES = 3
_PROFILE_LOOKUP_BASE_DELAY_SECONDS = 0.2

_UNIT_CAMPAIGN_MEMBERSHIP_MESSAGE = (
    "Cannot delete SellerProfile while it has an active Unit Campaign membership. "
    "Remove it from the Unit Campaign first."
)

# Slice 3C guards: each message names the state that must be cleared before
# the cascade may delete any profile record.
_SCOUT_CUSTODY_MESSAGE = "Cannot delete SellerProfile while the Scout holds With Scout inventory custody."
_ORDER_BLOCKS_DELETE_MESSAGE = (
    "Cannot delete SellerProfile with orders linked to a Unit Campaign or with fulfillment history."
)

s3_client: Any = None


def _assert_no_active_unit_membership(profile_id: str) -> None:
    """Refuse the cascade while the profile holds an ACTIVE Unit Campaign membership.

    Show & Sell slice 2: the membership check runs before any profile, campaign,
    or order row is deleted, so a refusal leaves every record intact and the
    caller must remove the profile from the Unit Campaign first. The units
    table is read through this module's ``tables`` binding -- the same accessor
    every other read in this handler uses -- so an injected/patched accessor
    governs the check like the rest of the cascade does.
    """
    if has_active_unit_campaign_membership(profile_id, units_table=tables.units):
        raise AppError(ErrorCode.CONFLICT, _UNIT_CAMPAIGN_MEMBERSHIP_MESSAGE)


def _assert_no_scout_custody(db_profile_id: str) -> None:
    """Refuse the cascade while the Scout holds With Scout inventory custody.

    Slice 3C: the unit-campaign ledger's ``profileId-sk-index`` GSI carries
    the custody rows for a profile; any ``CUSTODY#`` row with a positive
    ``withScoutQty`` means the Scout still holds With Scout inventory, so
    the cascade must not run until that custody is cleared. Runs right after
    the Unit Campaign membership guard, before any record is deleted.
    """
    rows = query_all_items(
        tables.unit_campaign_ledger,
        {
            "IndexName": "profileId-sk-index",
            "KeyConditionExpression": "profileId = :pid AND begins_with(sk, :prefix)",
            "ExpressionAttributeValues": {":pid": db_profile_id, ":prefix": "CUSTODY#"},
        },
    )
    for row in rows:
        if int(row.get("withScoutQty", 0)) > 0:
            raise AppError(ErrorCode.CONFLICT, _SCOUT_CUSTODY_MESSAGE)


def _get_profile_owner_id(profile_id: str, owner_account_id: str) -> str:
    """Verify the expected owner owns the profile via a strongly consistent base-table read.

    Reads the base table (keyed by ownerAccountId + profileId) with
    ConsistentRead=True — the same pattern the account-deletion cascade uses
    (PR #272) — instead of the eventually consistent ``profileId-index`` GSI.
    A profile whose ownership was just transferred is therefore found
    immediately, rather than failing with a spurious NOT_FOUND until the GSI
    propagates. Raises NOT_FOUND when the profile is absent, which also covers
    non-owner callers without revealing the profile's existence.
    """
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
    """Collect all order keys for all campaigns.

    Orders linked to a Unit Campaign or carrying fulfillment history block
    the whole cascade: the shared ``order_blocks_delete`` check runs while
    the keys are collected, so the CONFLICT is raised before the handler
    deletes any order, campaign, share, invite, S3 report, or profile row.
    """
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
                "ProjectionExpression": "campaignId, orderId, unitCampaignId, lineItems, fulfillments",
            },
        )
        for order in orders:
            if order_blocks_delete(order):
                raise AppError(ErrorCode.CONFLICT, _ORDER_BLOCKS_DELETE_MESSAGE)
            order_keys.append(
                {
                    "campaignId": str(order["campaignId"]),
                    "orderId": str(order["orderId"]),
                }
            )
    return order_keys


def _delete_orders(order_keys: List[Dict[str, str]]) -> int:
    """Delete all orders for a profile."""
    return batch_delete_keys(tables.orders, order_keys, ["campaignId", "orderId"], logger=logger)


def _delete_campaigns(profile_id: str, campaigns: List[Dict[str, Any]]) -> int:
    """Delete all campaigns for a profile."""
    keys = [
        {"profileId": profile_id, "campaignId": str(campaign["campaignId"])}
        for campaign in campaigns
        if campaign.get("campaignId")
    ]
    return batch_delete_keys(tables.campaigns, keys, ["profileId", "campaignId"], logger=logger)


def _delete_shares(profile_id: str, shares: List[Dict[str, Any]]) -> int:
    """Delete all shares for a profile."""
    keys = [
        {"profileId": profile_id, "targetAccountId": str(share["targetAccountId"])}
        for share in shares
        if share.get("targetAccountId")
    ]
    return batch_delete_keys(tables.shares, keys, ["profileId", "targetAccountId"], logger=logger)


def _delete_invites(invites: List[Dict[str, Any]]) -> int:
    """Delete all invites for a profile."""
    keys = [{"inviteCode": str(invite["inviteCode"])} for invite in invites if invite.get("inviteCode")]
    return batch_delete_keys(tables.invites, keys, ["inviteCode"], logger=logger)


def _delete_s3_reports(profile_id: str) -> int:
    """Delete all S3 report objects and versions for this profile.

    Raises:
        AppError: If S3 report deletion fails (after bounded retries for transient errors).
    """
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


def _delete_profile(owner_account_id: str, profile_id: str) -> None:
    """Delete the profile metadata record."""
    try:
        tables.profiles.delete_item(Key={"ownerAccountId": owner_account_id, "profileId": profile_id})
    except Exception as e:
        logger.error(f"Error deleting profile metadata: {str(e)}")
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to delete profile metadata")


@with_error_handling(error_message="Failed to delete profile")
def lambda_handler(event: Dict[str, Any], context: Any) -> bool:
    """Cascade-delete a profile and all related data.

    Verifies with strongly consistent reads that deleted orders and campaigns
    are gone from their tables before returning.

    Args:
        event: Lambda event from AppSync. Contains:
            - arguments: { profileId: str }
        context: Lambda context

    Returns:
        True on success

    Raises:
        AppError: If profileId is missing, the profile is not found, the
            caller is not the owner, or deletion fails
    """
    profile_id = event.get("arguments", {}).get("profileId")
    if not profile_id:
        # INVALID_INPUT (an AppError) so the message propagates unchanged
        # through the with_error_handling decorator.
        raise AppError(ErrorCode.INVALID_INPUT, "profileId is required")

    db_profile_id = ensure_profile_id(profile_id)
    # ensure_profile_id only returns None for falsy input, which is guarded above
    assert db_profile_id is not None

    caller_account_id = get_caller_id(event)
    if not caller_account_id:
        raise AppError(ErrorCode.UNAUTHORIZED, "Authentication required")

    # Individual profile deletion is owner-only, so the caller's account ID is
    # the expected owner. Verifying ownership with a strongly consistent
    # base-table read keyed by that owner (PR #272 pattern) avoids the
    # eventually consistent profileId-index GSI race after ownership transfers.
    db_caller_id = ensure_account_id(caller_account_id)
    # ensure_account_id only returns None for falsy input, which is guarded above
    assert db_caller_id is not None
    owner_account_id = _get_profile_owner_id(db_profile_id, db_caller_id)

    # Show & Sell slice 2/3C: the Unit Campaign membership guard and the
    # Scout custody guard both block the cascade BEFORE any profile,
    # campaign, or order record is deleted. They run after ownership is
    # verified, so a non-owner caller is refused with NOT_FOUND (no
    # existence leak) and never learns the membership or custody state.
    _assert_no_active_unit_membership(db_profile_id)
    _assert_no_scout_custody(db_profile_id)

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

    order_keys = _collect_order_keys(campaigns)

    orders_deleted = _delete_orders(order_keys)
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

    _delete_profile(owner_account_id, db_profile_id)

    logger.info(
        f"Cascade delete complete for profile {db_profile_id}: "
        f"orders={orders_deleted}, campaigns={campaigns_deleted}, "
        f"shares={shares_deleted}, invites={invites_deleted}, "
        f"reports={reports_deleted}"
    )
    return True
