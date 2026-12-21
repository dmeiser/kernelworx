from typing import TYPE_CHECKING, Any, Callable, Dict

from botocore.exceptions import ClientError

from .campaign_operations import (
    batch_delete_keys,
    delete_orders_for_campaign,
)
from .delete_profile_cascade import _delete_s3_reports

try:  # pragma: no cover
    from utils.cognito import is_transient_cognito_error
    from utils.dynamodb import is_transient_client_error, tables
    from utils.errors import AppError, ErrorCode
    from utils.ids import ensure_account_id
    from utils.logging import get_logger
    from utils.payment_methods import delete_all_user_qr_codes
    from utils.unit_deletion import (
        assert_account_not_final_unit_admin,
        assert_profile_deletable,
        claim_unjoined_campaign_rows,
        delete_unjoined_campaign_rows,
        reconcile_account_unit_grants,
        release_unjoined_campaign_rows,
    )
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.cognito import is_transient_cognito_error
    from ..utils.dynamodb import is_transient_client_error, tables
    from ..utils.errors import AppError, ErrorCode
    from ..utils.ids import ensure_account_id
    from ..utils.logging import get_logger
    from ..utils.payment_methods import delete_all_user_qr_codes
    from ..utils.unit_deletion import (
        assert_account_not_final_unit_admin,
        assert_profile_deletable,
        claim_unjoined_campaign_rows,
        delete_unjoined_campaign_rows,
        reconcile_account_unit_grants,
        release_unjoined_campaign_rows,
    )

if TYPE_CHECKING:  # pragma: no cover
    from ..utils.pagination import query_all_items
else:  # pragma: no cover
    try:
        from utils.pagination import query_all_items
    except ModuleNotFoundError:
        from ..utils.pagination import query_all_items

logger = get_logger(__name__)


def get_user_profiles(db_account_id: str) -> list[Dict[str, Any]]:
    return query_all_items(
        tables.profiles,
        {
            "KeyConditionExpression": "ownerAccountId = :owner",
            "ExpressionAttributeValues": {":owner": db_account_id},
        },
    )


def _release_all_claims(claimed: list[tuple[str, list[Dict[str, Any]]]]) -> None:
    for profile_id, campaigns in claimed:
        release_unjoined_campaign_rows(profile_id, campaigns)


def delete_user_orders(profiles: list[Dict[str, Any]], logger: Any, *, already_checked: bool = False) -> int:
    # Standalone admin order deletion must refuse Unit-bound Profiles and claim
    # unjoined Campaigns before removing any Order or fulfillment history.
    loaded = [
        (profile["profileId"], _campaigns_for_profile(profile["profileId"]))
        for profile in profiles
        if profile.get("profileId")
    ]
    claimed: list[tuple[str, list[Dict[str, Any]]]] = []
    try:
        if not already_checked:
            for profile_id, campaigns in loaded:
                assert_profile_deletable(profile_id, campaigns)
                claim_unjoined_campaign_rows(profile_id, campaigns)
                claimed.append((profile_id, campaigns))

        deleted_count = 0
        for _profile_id, campaigns in loaded:
            for campaign in campaigns:
                deleted_count += delete_orders_for_campaign(campaign["campaignId"], logger=logger)
    except Exception:
        _release_all_claims(claimed)
        raise

    if claimed:
        _release_all_claims(claimed)

    logger.info("Deleted user orders", count=deleted_count)
    return deleted_count


def _campaigns_for_profile(profile_id: str) -> list[Dict[str, Any]]:
    """Query one Profile's Scout Campaigns."""
    return query_all_items(
        tables.campaigns,
        {
            "KeyConditionExpression": "profileId = :pid",
            "ExpressionAttributeValues": {":pid": profile_id},
        },
    )


def _verify_no_campaigns_remain(profile_id: str, logger: Any) -> None:
    remaining = query_all_items(
        tables.campaigns,
        {
            "KeyConditionExpression": "profileId = :pid",
            "ExpressionAttributeValues": {":pid": profile_id},
            "ConsistentRead": True,
        },
        max_items=1,
    )
    if remaining:
        logger.error(
            "Campaign still present after delete verification",
            profile_id=profile_id,
            campaign_id=remaining[0].get("campaignId"),
        )
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to delete campaign")


def delete_user_campaigns(profiles: list[Dict[str, Any]], logger: Any, *, already_checked: bool = False) -> int:
    deleted_count = 0
    loaded = [(profile["profileId"], _campaigns_for_profile(profile["profileId"])) for profile in profiles]
    claimed: list[tuple[str, list[Dict[str, Any]]]] = []
    try:
        if not already_checked:
            for profile_id, campaigns in loaded:
                assert_profile_deletable(profile_id, campaigns)
                claim_unjoined_campaign_rows(profile_id, campaigns)
                claimed.append((profile_id, campaigns))

        for profile_id, campaigns in loaded:
            deleted_count += delete_unjoined_campaign_rows(profile_id, campaigns)
            _verify_no_campaigns_remain(profile_id, logger=logger)
    except Exception:
        _release_all_claims(claimed)
        raise

    logger.info("Deleted user campaigns", count=deleted_count)
    return deleted_count


def _preflight_and_claim_profiles(
    loaded: list[tuple[str, list[Dict[str, Any]]]],
) -> list[tuple[str, list[Dict[str, Any]]]]:
    claimed: list[tuple[str, list[Dict[str, Any]]]] = []
    try:
        for profile_id, campaigns in loaded:
            assert_profile_deletable(profile_id, campaigns)
            claim_unjoined_campaign_rows(profile_id, campaigns)
            claimed.append((profile_id, campaigns))
    except Exception:
        _release_all_claims(claimed)
        raise
    return claimed


def _delete_outbound_shares(profile_ids: list[str], logger: Any) -> int:
    deleted_count = 0
    for profile_id in profile_ids:
        shares = query_all_items(
            tables.shares,
            {
                "KeyConditionExpression": "profileId = :pid",
                "ExpressionAttributeValues": {":pid": profile_id},
            },
        )
        share_keys = [
            {"profileId": profile_id, "targetAccountId": share["targetAccountId"]}
            for share in shares
            if share.get("targetAccountId")
        ]
        if share_keys:
            deleted_count += batch_delete_keys(
                tables.shares, share_keys, ["profileId", "targetAccountId"], logger=logger
            )
    return deleted_count


def delete_user_shares(profiles: list[Dict[str, Any]], logger: Any, *, already_checked: bool = False) -> int:
    profile_ids = [profile["profileId"] for profile in profiles if profile.get("profileId")]
    loaded = (
        [(profile_id, _campaigns_for_profile(profile_id)) for profile_id in profile_ids] if not already_checked else []
    )
    claimed = _preflight_and_claim_profiles(loaded) if not already_checked else []
    try:
        deleted_count = _delete_outbound_shares(profile_ids, logger)
    finally:
        _release_all_claims(claimed)

    logger.info("Deleted user shares", count=deleted_count)
    return deleted_count


def delete_user_profiles(
    account_id: str, profiles: list[Dict[str, Any]], logger: Any, *, already_checked: bool = False
) -> int:
    db_account_id = ensure_account_id(account_id)
    if not already_checked:
        for profile in profiles:
            if profile.get("profileId"):
                assert_profile_deletable(profile["profileId"], _campaigns_for_profile(profile["profileId"]))

    profile_keys = [
        {"ownerAccountId": db_account_id, "profileId": profile["profileId"]}
        for profile in profiles
        if profile.get("profileId")
    ]
    deleted_count = (
        batch_delete_keys(tables.profiles, profile_keys, ["ownerAccountId", "profileId"], logger=logger)
        if profile_keys
        else 0
    )

    logger.info("Deleted user profiles", account_id=account_id, count=deleted_count)
    return deleted_count


def delete_invites_for_owned_profiles(profiles: list[Dict[str, Any]], logger: Any) -> int:
    deleted_count = 0

    for profile in profiles:
        profile_id = profile["profileId"]
        invites = query_all_items(
            tables.invites,
            {
                "KeyConditionExpression": "profileId = :pid",
                "ExpressionAttributeValues": {":pid": profile_id},
                "IndexName": "profileId-index",
            },
        )
        invite_keys = [{"inviteCode": invite["inviteCode"]} for invite in invites if invite.get("inviteCode")]
        if invite_keys:
            deleted_count += batch_delete_keys(tables.invites, invite_keys, ["inviteCode"], logger=logger)

    logger.info("Deleted invites for owned profiles", count=deleted_count)
    return deleted_count


def delete_inbound_shares(account_id: str, logger: Any) -> int:
    db_account_id = ensure_account_id(account_id)

    shares = query_all_items(
        tables.shares,
        {
            "KeyConditionExpression": "targetAccountId = :tid",
            "ExpressionAttributeValues": {":tid": db_account_id},
            "IndexName": "targetAccountId-index",
        },
    )
    share_keys = [
        {"profileId": share["profileId"], "targetAccountId": share["targetAccountId"]}
        for share in shares
        if share.get("profileId") and share.get("targetAccountId")
    ]
    deleted_count = (
        batch_delete_keys(tables.shares, share_keys, ["profileId", "targetAccountId"], logger=logger)
        if share_keys
        else 0
    )

    logger.info("Deleted inbound shares", account_id=account_id, count=deleted_count)
    return deleted_count


def delete_user_s3_reports(profiles: list[Dict[str, Any]], logger: Any) -> int:
    total_deleted = 0
    for profile in profiles:
        profile_id = profile.get("profileId")
        if profile_id:
            total_deleted += _delete_s3_reports(str(profile_id))

    logger.info("Deleted user S3 reports", count=total_deleted)
    return total_deleted


def delete_all_user_data(account_id: str, logger: Any = None) -> None:
    log = logger or get_logger(__name__)

    # Preflight final-admin status and claim unjoined Campaigns once before any
    # destructive step so a concurrent Unit join or a Unit-bound Profile is
    # refused before Orders, S3 reports, or Unit grants are touched (ARCH-4).
    profiles = get_user_profiles(ensure_account_id(account_id))
    assert_account_not_final_unit_admin(account_id)
    claimed: list[tuple[str, list[Dict[str, Any]]]] = []
    try:
        for profile in profiles:
            if profile.get("profileId"):
                profile_id = profile["profileId"]
                campaigns = _campaigns_for_profile(profile_id)
                assert_profile_deletable(profile_id, campaigns)
                claim_unjoined_campaign_rows(profile_id, campaigns)
                claimed.append((profile_id, campaigns))

        delete_user_orders(profiles, log, already_checked=True)
        delete_user_campaigns(profiles, log, already_checked=True)
        delete_user_shares(profiles, log, already_checked=True)
        delete_invites_for_owned_profiles(profiles, log)
        delete_inbound_shares(account_id, log)
        delete_user_s3_reports(profiles, log)
        delete_user_profiles(account_id, profiles, log, already_checked=True)
        delete_all_user_qr_codes(account_id, log)
        # Co-admin Unit grants are revoked only after the Unit-bound data is gone,
        # with a post-revocation re-scan for grants committed mid-sweep.
        reconcile_account_unit_grants(account_id, log)
    except Exception:
        _release_all_claims(claimed)
        raise

    account_id_key = ensure_account_id(account_id)
    try:
        tables.accounts.delete_item(Key={"accountId": account_id_key})
        log.info("Deleted account from DynamoDB", account_id=account_id_key)
    except ClientError as e:
        log.error("Failed to delete account from DynamoDB", error=str(e), account_id=account_id_key)
        raise
    log.info("Deleted all user data from DynamoDB")


PARTIAL_STATE_LOG_MESSAGE = (
    "Account data swept but the Cognito delete did not report success; "
    "the account's Cognito state is unknown and needs a retry or manual completion"
)


def run_deletion_steps(
    sweep: Callable[[], None],
    delete_cognito: Callable[[], None],
    *,
    logger: Any,
    log_context: Dict[str, Any],
    sweep_log_message: str,
    sweep_retry_message: str,
    sweep_fatal_message: str,
    partial_retry_message: str,
    partial_fatal_message: str,
) -> None:
    try:
        sweep()
    except AppError as error:
        logger.error(
            sweep_log_message,
            **log_context,
            error=str(error),
            error_code=error.error_code,
            exc_info=True,
        )
        raise
    except ClientError as error:
        logger.error(
            sweep_log_message,
            **log_context,
            error=str(error),
            aws_error_code=error.response.get("Error", {}).get("Code", ""),
            exc_info=True,
        )
        if is_transient_client_error(error):
            raise AppError(ErrorCode.RESOURCE_BUSY, sweep_retry_message) from error
        raise AppError(ErrorCode.INTERNAL_ERROR, sweep_fatal_message) from error

    try:
        delete_cognito()
    except Exception as error:
        logger.error(
            PARTIAL_STATE_LOG_MESSAGE,
            **log_context,
            error=str(error),
            aws_error_code=error.response.get("Error", {}).get("Code", "") if isinstance(error, ClientError) else "",
            exc_info=True,
        )
        if isinstance(error, ClientError) and is_transient_cognito_error(error):
            raise AppError(ErrorCode.RESOURCE_BUSY, partial_retry_message) from error
        raise AppError(ErrorCode.INTERNAL_ERROR, partial_fatal_message) from error
