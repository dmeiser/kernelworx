from typing import TYPE_CHECKING, Any, Dict

from botocore.exceptions import ClientError

try:  # pragma: no cover
    from utils.auth import require_admin_mfa
    from utils.boto import get_cognito_client
    from utils.cognito import retry_on_transient_errors
    from utils.cognito_filters import cognito_user_filter
    from utils.dynamodb import TRANSIENT_ERROR_CODES, get_required_env
    from utils.errors import AppError, ErrorCode
    from utils.logging import get_logger, mask_email
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.auth import require_admin_mfa
    from ..utils.boto import get_cognito_client
    from ..utils.cognito import retry_on_transient_errors
    from ..utils.cognito_filters import cognito_user_filter
    from ..utils.dynamodb import TRANSIENT_ERROR_CODES, get_required_env
    from ..utils.errors import AppError, ErrorCode
    from ..utils.logging import get_logger, mask_email

if TYPE_CHECKING:  # pragma: no cover
    from ..utils.handlers import lambda_handler as with_error_handling
else:  # pragma: no cover
    try:
        from utils.handlers import lambda_handler as with_error_handling
    except ModuleNotFoundError:
        from ..utils.handlers import lambda_handler as with_error_handling


def _find_user_by_email(cognito: Any, user_pool_id: str, email: str, logger: Any) -> str:
    try:
        response = retry_on_transient_errors(
            cognito.list_users,
            UserPoolId=user_pool_id,
            Filter=cognito_user_filter("email", email),
            Limit=1,
        )
    except ClientError as e:
        if e.response.get("Error", {}).get("Code", "") in TRANSIENT_ERROR_CODES:
            logger.warning("Cognito list_users throttled", error=str(e))
            raise AppError(ErrorCode.RESOURCE_BUSY, "Temporarily unable to load data. Please retry.") from e
        logger.error("Cognito list_users failed", error=str(e))
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to search for user") from e

    users = response.get("Users", [])
    if not users:
        raise AppError(ErrorCode.NOT_FOUND, f"User with email '{mask_email(email)}' not found")

    return str(users[0]["Username"])


def _initiate_password_reset(cognito: Any, user_pool_id: str, username: str, email: str, logger: Any) -> None:
    try:
        retry_on_transient_errors(
            cognito.admin_reset_user_password,
            UserPoolId=user_pool_id,
            Username=username,
        )
    except ClientError as e:
        error_code = e.response.get("Error", {}).get("Code", "")
        if error_code == "UserNotFoundException":
            raise AppError(ErrorCode.NOT_FOUND, f"User with email '{mask_email(email)}' not found")
        if error_code == "InvalidParameterException":
            raise AppError(ErrorCode.INVALID_INPUT, "Cannot reset password for this user type")
        if error_code in TRANSIENT_ERROR_CODES:
            logger.warning("Cognito admin_reset_user_password throttled", error=str(e), error_code=error_code)
            raise AppError(ErrorCode.RESOURCE_BUSY, "Temporarily unable to load data. Please retry.") from e
        logger.error("Cognito admin_reset_user_password failed", error=str(e))
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to initiate password reset") from e


@with_error_handling(error_message="Failed to reset password")
def admin_reset_user_password(event: Dict[str, Any], context: Any) -> bool:
    from .admin_operations import _actor_sub

    logger = get_logger(__name__)

    require_admin_mfa(event)

    arguments = event.get("arguments", {})
    email = arguments.get("email", "").strip().lower()

    if not email:
        raise AppError(ErrorCode.INVALID_INPUT, "Email is required")

    user_pool_id = get_required_env("USER_POOL_ID")
    cognito = get_cognito_client()

    username = _find_user_by_email(cognito, user_pool_id, email, logger)
    _initiate_password_reset(cognito, user_pool_id, username, email, logger)

    actor_sub = _actor_sub(event)
    logger.info(
        "Password reset initiated",
        email=mask_email(email),
        username=mask_email(username),
        actor_sub=actor_sub,
    )
    return True
