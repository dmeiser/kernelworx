import os
from typing import TYPE_CHECKING, Any, Dict

from botocore.exceptions import BotoCoreError, ClientError

from .deletion_cascade import delete_all_user_data, run_deletion_steps

try:  # pragma: no cover
    from utils.appsync_types import get_caller_id
    from utils.boto import get_cognito_client
    from utils.cognito import is_transient_cognito_error, retry_on_transient_errors
    from utils.cognito_filters import cognito_user_filter
    from utils.errors import AppError, ErrorCode
    from utils.logging import get_logger
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.appsync_types import get_caller_id
    from ..utils.boto import get_cognito_client
    from ..utils.cognito import is_transient_cognito_error, retry_on_transient_errors
    from ..utils.cognito_filters import cognito_user_filter
    from ..utils.errors import AppError, ErrorCode
    from ..utils.logging import get_logger

if TYPE_CHECKING:  # pragma: no cover
    from ..utils.handlers import lambda_handler as with_error_handling
else:  # pragma: no cover
    try:
        from utils.handlers import lambda_handler as with_error_handling
    except ModuleNotFoundError:
        from ..utils.handlers import lambda_handler as with_error_handling


logger = get_logger(__name__)


def _lookup_cognito_user_with_retry(cognito: Any, user_pool_id: str, account_id: str) -> str | None:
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
    if not username:
        username = _lookup_cognito_user_with_retry(cognito, user_pool_id, account_id)
    if not username:
        logger.warning(f"User not found in Cognito with sub: {account_id}")
        return

    try:
        retry_on_transient_errors(cognito.admin_delete_user, UserPoolId=user_pool_id, Username=username)
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "UserNotFoundException":
            return
        raise
    logger.info(f"Deleted user from Cognito: {username}")


def _lookup_cognito_user_for_deletion(cognito: Any, user_pool_id: str, account_id: str, logger: Any) -> str | None:
    try:
        username = _lookup_cognito_user_with_retry(cognito, user_pool_id, account_id)
    except (ClientError, BotoCoreError) as error:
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
    logger.info("delete_my_account handler invoked")

    account_id = get_caller_id(event)
    if not account_id:
        raise AppError(ErrorCode.UNAUTHORIZED, "Caller identity is required")
    logger.info(f"Deleting account for: {account_id}")

    user_pool_id = os.environ.get("USER_POOL_ID")
    if not user_pool_id:
        raise AppError(ErrorCode.INTERNAL_ERROR, "USER_POOL_ID not configured")

    cognito = get_cognito_client()

    username = _lookup_cognito_user_for_deletion(cognito, user_pool_id, account_id, logger)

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
