"""
Account operations Lambda handlers.

Handles user account management including deleting user accounts.
"""

import os
from typing import TYPE_CHECKING, Any, Dict

from botocore.exceptions import BotoCoreError, ClientError

# Sibling handler modules use a same-package relative import, which resolves both
# in the Lambda zip (package `handlers`) and in unit tests (package `src.handlers`).
from .campaign_operations import (
    _assert_no_active_unit_membership,
    _assert_no_scout_custody,
    _query_order_keys_for_campaign,
    order_blocks_delete,
)
from .deletion_cascade import delete_all_user_data, get_user_profiles, run_deletion_steps

# Handle both Lambda (absolute) and unit test (relative) imports
try:  # pragma: no cover
    from utils.appsync_types import get_caller_id
    from utils.boto import get_cognito_client
    from utils.cognito import is_transient_cognito_error, retry_on_transient_errors
    from utils.cognito_filters import cognito_user_filter
    from utils.dynamodb import is_transient_client_error, tables
    from utils.errors import AppError, ErrorCode
    from utils.ids import ensure_account_id
    from utils.logging import get_logger
    from utils.pagination import query_all_items
    from utils.unit_auth import (
        assert_not_sole_unit_admin,
        has_active_unit_campaign_membership,
        preflight_and_revoke_unit_grants,
    )
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.appsync_types import get_caller_id
    from ..utils.boto import get_cognito_client
    from ..utils.cognito import is_transient_cognito_error, retry_on_transient_errors
    from ..utils.cognito_filters import cognito_user_filter
    from ..utils.dynamodb import is_transient_client_error, tables
    from ..utils.errors import AppError, ErrorCode
    from ..utils.ids import ensure_account_id
    from ..utils.logging import get_logger
    from ..utils.pagination import query_all_items
    from ..utils.unit_auth import (
        assert_not_sole_unit_admin,
        has_active_unit_campaign_membership,
        preflight_and_revoke_unit_grants,
    )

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

# The read-only deletion preflight refuses with these CONFLICT messages: each
# names the state the caller must clear before the account may leave. The
# RESOURCE_BUSY message is the retry prompt for a transient DynamoDB fault in
# any preflight read or in the grant sweep.
_ACTIVE_UNIT_MEMBERSHIP_MESSAGE = (
    "Cannot delete account while one of your profiles has an active Unit Campaign "
    "membership. Remove it from the Unit Campaign first."
)
_BLOCKING_ORDER_MESSAGE = (
    "Cannot delete account while one of your campaigns has orders linked to a "
    "Unit Campaign or with fulfillment history."
)
_BUSY_MESSAGE = "Account deletion temporarily busy; retry"


def _lookup_cognito_user_with_retry(cognito: Any, user_pool_id: str, account_id: str) -> str | None:
    """Look up Cognito username by sub with retry for transient errors."""
    # Building the filter validates and quotes the value in one step, so the value that
    # was checked is the value sent (#124, #441, #560). The transient-fault backoff stays
    # with the shared retry helper landed in #580.
    filter_expression = cognito_user_filter("sub", account_id)
    users_response = retry_on_transient_errors(
        cognito.list_users, UserPoolId=user_pool_id, Filter=filter_expression, Limit=1
    )
    users = users_response.get("Users", [])
    if users:
        return str(users[0]["Username"])
    return None


def _delete_user_from_cognito(
    cognito: Any, user_pool_id: str, account_id: str, username: str | None, logger: Any
) -> None:
    """Delete user from Cognito User Pool with retry for transient errors."""
    if not username:
        username = _lookup_cognito_user_with_retry(cognito, user_pool_id, account_id)
    if not username:
        logger.warning(f"User not found in Cognito with sub: {account_id}")
        return

    try:
        retry_on_transient_errors(cognito.admin_delete_user, UserPoolId=user_pool_id, Username=username)
    except ClientError as e:
        # A user that no longer exists is a successful deletion, not an error.
        if e.response.get("Error", {}).get("Code") == "UserNotFoundException":
            return
        raise
    logger.info(f"Deleted user from Cognito: {username}")


def _lookup_cognito_user_for_deletion(cognito: Any, user_pool_id: str, account_id: str, logger: Any) -> str | None:
    """Pre-check lookup for the self-service deletion, with the Cognito fault classification.

    Mirrors the admin purge's ``_find_cognito_user_by_sub``: a lookup failure
    aborts before any DynamoDB data is deleted, and a transient Cognito fault
    that survived the retry wrapper stays retryable (``RESOURCE_BUSY``, #291).
    """
    try:
        username = _lookup_cognito_user_with_retry(cognito, user_pool_id, account_id)
    except (ClientError, BotoCoreError) as error:
        # A retryable Cognito fault is a retryable outcome even when the retry
        # wrapper is already exhausted (#291): emit RESOURCE_BUSY, not a
        # permanent failure. BotoCoreError is a transport fault, so it lands
        # here too; nothing has been deleted yet, so the retry is safe.
        error_code = ErrorCode.RESOURCE_BUSY if is_transient_cognito_error(error) else ErrorCode.INTERNAL_ERROR
        message = (
            "Failed to delete account. Retry to complete the deletion."
            if error_code == ErrorCode.RESOURCE_BUSY
            else "Failed to delete account"
        )
        logger.error("Cognito lookup failed before deletion", account_id=account_id, error=str(error), exc_info=True)
        raise AppError(error_code, message) from error
    if not username:
        logger.warning(f"User not found in Cognito with sub: {account_id}")
    return username


def _owned_campaign_ids(profile_id: str) -> list[str]:
    """The campaign ids carried on one profile's campaigns-table rows.

    Rows without a usable ``campaignId`` are skipped: the campaigns table's
    sort key makes such a row unreachable in practice, and the deletion
    cascade's key builder filters the same way.
    """
    campaigns = query_all_items(
        tables.campaigns,
        {
            "KeyConditionExpression": "profileId = :pid",
            "ExpressionAttributeValues": {":pid": profile_id},
        },
    )
    return [str(campaign["campaignId"]) for campaign in campaigns if campaign.get("campaignId")]


def _assert_profile_can_leave(profile_id: str) -> None:
    """Refuse while the profile sits in an ACTIVE Unit Campaign membership.

    The profileId-unitCampaignId-index GSI lists the profile's unit campaigns;
    any row whose ``status`` is ``ACTIVE`` means the account may not leave
    until the membership is removed or completed.
    """
    if has_active_unit_campaign_membership(profile_id):
        raise AppError(ErrorCode.CONFLICT, _ACTIVE_UNIT_MEMBERSHIP_MESSAGE)


def _assert_campaign_can_leave(campaign_id: str, profile_id: str) -> None:
    """Refuse while the campaign holds a membership/custody guard or a blocking order.

    The Slice 3C guards (an ACTIVE Unit Campaign membership on the campaign,
    Scout custody of With Scout inventory for it) and the order block check --
    an order linked to a Unit Campaign or carrying fulfillment history -- each
    refuse with CONFLICT: destroying those records would orphan the Unit
    Campaign fulfillment flow's data.
    """
    _assert_no_active_unit_membership(campaign_id)
    _assert_no_scout_custody(profile_id, campaign_id)
    orders = _query_order_keys_for_campaign(campaign_id)
    if any(order_blocks_delete(order) for order in orders):
        raise AppError(ErrorCode.CONFLICT, _BLOCKING_ORDER_MESSAGE)


def _owned_profiles_for_preflight(account_id: str, profiles: list[Dict[str, Any]] | None) -> list[Dict[str, Any]]:
    """The caller-supplied profiles, or a fresh sweep of the account's owned rows."""
    if profiles is not None:
        return profiles
    return get_user_profiles(ensure_account_id(account_id))


def assert_account_deletion_preflight(account_id: str, profiles: list[Dict[str, Any]] | None = None) -> None:
    """Read-only gate on the account's exit: refuses while any owned state blocks it.

    Checks, in order and before anything is mutated: the caller is not a sole
    Unit Admin (``assert_not_sole_unit_admin``), no owned profile holds an
    ACTIVE Unit Campaign membership, and no owned campaign carries a Slice 3C
    membership/custody guard or a fulfillment-blocking order. ``profiles`` lets
    a caller hand in an already-swept profile list (the per-entity admin
    deletion handlers reuse those same rows for their cascades); when it is
    None the profiles table is swept here.

    A transient DynamoDB fault in any of these reads is retryable
    RESOURCE_BUSY; any other ClientError re-raises for the decorator's generic
    path; a typed AppError -- a CONFLICT refusal included -- passes through
    unchanged. The self-service path shares this gate and then sweeps the
    caller's Unit grants (``_unit_and_campaign_preflight``); the admin
    per-entity deletions stop here and mutate nothing on a refusal.
    """
    try:
        assert_not_sole_unit_admin(account_id)
        for profile in _owned_profiles_for_preflight(account_id, profiles):
            profile_id = str(profile["profileId"])
            _assert_profile_can_leave(profile_id)
            for campaign_id in _owned_campaign_ids(profile_id):
                _assert_campaign_can_leave(campaign_id, profile_id)
    except ClientError as error:
        if is_transient_client_error(error):
            raise AppError(ErrorCode.RESOURCE_BUSY, _BUSY_MESSAGE) from error
        raise


def _unit_and_campaign_preflight(account_id: str) -> None:
    """Gate the account deletion on read-only state, then sweep the caller's unit grants.

    The read-only checks (:func:`assert_account_deletion_preflight`) run first
    and refuse with CONFLICT while nothing has been mutated: a sole Unit Admin
    (``assert_not_sole_unit_admin``), an ACTIVE Unit Campaign membership on any
    owned profile, and -- per owned campaign -- the Slice 3C
    membership/custody guards plus the order block check. Only after all of
    them pass does the grant sweep revoke the caller's Unit grants; the data
    cascade and the Cognito delete run after this helper returns, so a refused
    deletion leaves every record intact.

    A transient DynamoDB fault in any of these reads or in the sweep is
    retryable RESOURCE_BUSY (the sweep is re-runnable, so a retry converges);
    any other ClientError re-raises for the decorator's generic path; a typed
    AppError -- a CONFLICT refusal included -- passes through unchanged.
    """
    assert_account_deletion_preflight(account_id)
    try:
        preflight_and_revoke_unit_grants(account_id)
    except ClientError as error:
        if is_transient_client_error(error):
            raise AppError(ErrorCode.RESOURCE_BUSY, _BUSY_MESSAGE) from error
        raise


@with_error_handling(error_message="Failed to delete account")
def delete_my_account(event: Dict[str, Any], context: Any) -> bool:
    """
    Delete the authenticated user's account and all associated data.

    This is a self-service account deletion that:
    1. Verifies Cognito credentials and connectivity before deleting DynamoDB data
    2. Runs the read-only deletion preflight across the caller's units, owned
       profiles, and owned campaigns -- a sole Unit Admin, an active Unit
       Campaign membership on a profile, a membership/custody guard, or a
       fulfillment-blocking order on a campaign each refuse with CONFLICT
       before anything is deleted -- then sweeps the caller's Unit grants
       (Show & Sell): a co-admin's grants are revoked atomically so the
       account can leave
    3. Deletes all user data from DynamoDB (profiles, campaigns, orders, shares, invites; catalogs are preserved)
    4. Deletes the user from Cognito User Pool with retry on transient errors

    Args:
        event: AppSync event with identity
        context: Lambda context

    Returns:
        True if account was deleted successfully

    Raises:
        AppError: If deletion error occurs. The preflight refuses with CONFLICT
            (sole Unit Admin, active Unit Campaign membership, membership/
            custody guard, or blocking order) before any mutation, and a
            transient DynamoDB fault in the preflight reads or the grant sweep
            surfaces as retryable RESOURCE_BUSY. When the data sweep succeeded
            but the Cognito delete failed, the error names the partial state so
            the caller knows the account needs a retry to complete.
    """
    logger.info("delete_my_account handler invoked")

    account_id = get_caller_id(event)
    if not account_id:
        raise AppError(ErrorCode.UNAUTHORIZED, "Caller identity is required")
    logger.info(f"Deleting account for: {account_id}")

    user_pool_id = os.environ.get("USER_POOL_ID")
    if not user_pool_id:
        raise AppError(ErrorCode.INTERNAL_ERROR, "USER_POOL_ID not configured")

    cognito = get_cognito_client()

    # Pre-check Cognito lookup to fail early on authorization/network/config issues.
    # Handler-specific Cognito error handling stays in this handler: the
    # decorator only covers the generic unexpected-exception path, not typed
    # ClientError mapping.
    username = _lookup_cognito_user_for_deletion(cognito, user_pool_id, account_id, logger)

    # Show & Sell slice 2 plus the read-only deletion preflight: every gate
    # runs BEFORE any account data or Cognito user is deleted. A sole Unit
    # Admin, an active Unit Campaign membership on an owned profile, a
    # membership/custody guard, or a fulfillment-blocking order on an owned
    # campaign each refuse with CONFLICT -- zero records are deleted. Only
    # once all read-only gates pass does the grant sweep revoke a co-admin's
    # grants atomically (grant deletes plus adminCount decrements) and the
    # deletion proceeds. The whole gate runs after the read-only Cognito
    # pre-check so a lookup failure leaves the grants intact; a retry after
    # any failure converges.
    _unit_and_campaign_preflight(account_id)

    # The data sweep runs before the Cognito delete and is safe to re-run, so a
    # retry after any failure below converges; a sweep failure leaves the
    # Cognito user untouched. Both phases and their failure classification live
    # in the shared helper so the two deletion paths report them identically.
    run_deletion_steps(
        sweep=lambda: delete_all_user_data(account_id, logger),
        delete_cognito=lambda: _delete_user_from_cognito(cognito, user_pool_id, account_id, username, logger),
        logger=logger,
        log_context={"account_id": account_id},
        sweep_log_message="Data sweep failed before the Cognito delete; the Cognito user is untouched",
        sweep_retry_message=(
            "Data sweep failed before the Cognito delete; the Cognito user is "
            "untouched. Retry to complete the deletion."
        ),
        sweep_fatal_message="Failed to delete account data",
        partial_retry_message=(
            "Account data was deleted but the Cognito user could not be confirmed deleted; "
            "retry to complete the deletion"
        ),
        partial_fatal_message=(
            "Account data was deleted but the Cognito user could not be confirmed deleted; "
            "complete the deletion manually in Cognito"
        ),
    )

    logger.info("Account deletion completed successfully")
    return True
