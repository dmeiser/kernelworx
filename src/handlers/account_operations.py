"""
Account operations Lambda handlers.

Handles user account management including deleting user accounts.
"""

import os
from typing import TYPE_CHECKING, Any, Dict

from botocore.exceptions import BotoCoreError, ClientError

# Sibling handler modules use a same-package relative import, which resolves both
# in the Lambda zip (package `handlers`) and in unit tests (package `src.handlers`).
from .deletion_cascade import delete_all_user_data, run_deletion_steps

# Handle both Lambda (absolute) and unit test (relative) imports
try:  # pragma: no cover
    from utils.appsync_types import get_caller_id
    from utils.boto import get_cognito_client
    from utils.cognito import is_transient_cognito_error, retry_on_transient_errors
    from utils.cognito_filters import cognito_user_filter
    from utils.errors import AppError, ErrorCode
    from utils.logging import get_logger
    from utils.unit_auth import preflight_and_revoke_unit_grants
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.appsync_types import get_caller_id
    from ..utils.boto import get_cognito_client
    from ..utils.cognito import is_transient_cognito_error, retry_on_transient_errors
    from ..utils.cognito_filters import cognito_user_filter
    from ..utils.errors import AppError, ErrorCode
    from ..utils.logging import get_logger
    from ..utils.unit_auth import preflight_and_revoke_unit_grants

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


@with_error_handling(error_message="Failed to delete account")
def delete_my_account(event: Dict[str, Any], context: Any) -> bool:
    """
    Delete the authenticated user's account and all associated data.

    This is a self-service account deletion that:
    1. Verifies Cognito credentials and connectivity before deleting DynamoDB data
    2. Sweeps the caller's Unit grants (Show & Sell): a sole Unit Admin is
       refused with CONFLICT before anything is deleted; a co-admin's grants
       are revoked atomically so the account can leave
    3. Deletes all user data from DynamoDB (profiles, campaigns, orders, shares, invites; catalogs are preserved)
    4. Deletes the user from Cognito User Pool with retry on transient errors

    Args:
        event: AppSync event with identity
        context: Lambda context

    Returns:
        True if account was deleted successfully

    Raises:
        AppError: If deletion error occurs, or if the caller is the sole Unit
            Admin of a Unit (CONFLICT, raised before any mutation). When the
            data sweep succeeded but the Cognito delete failed, the error names
            the partial state so the caller knows the account needs a retry to
            complete.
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

    # Show & Sell slice 2: sweep the caller's Unit grants BEFORE any account
    # data or Cognito user is deleted. A sole Unit Admin (adminCount <= 1 on
    # any granted unit) is refused with CONFLICT before the first mutation --
    # zero records are deleted. A co-admin's grants are revoked atomically
    # (grant deletes plus adminCount decrements) and the deletion proceeds.
    # The sweep runs after the read-only Cognito pre-check so a lookup failure
    # leaves the grants intact; a retry after any failure converges.
    preflight_and_revoke_unit_grants(account_id)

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
