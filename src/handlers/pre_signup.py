from typing import Any, Dict, NoReturn

from botocore.exceptions import ClientError

try:  # pragma: no cover
    from utils.boto import get_cognito_client
    from utils.cognito_filters import cognito_user_filter
    from utils.errors import AppError, ErrorCode
    from utils.logging import get_logger, mask_email
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.boto import get_cognito_client
    from ..utils.cognito_filters import cognito_user_filter
    from ..utils.errors import AppError, ErrorCode
    from ..utils.logging import get_logger, mask_email

logger = get_logger(__name__)


class FederatedIdentityLinkedException(Exception):
    pass


def _auto_confirm_event(event: Dict[str, Any], verify_email: bool = True) -> Dict[str, Any]:
    event["response"]["autoConfirmUser"] = True
    event["response"]["autoVerifyEmail"] = verify_email
    return event


def _is_email_verified(user_attributes: Dict[str, Any]) -> bool:
    email_verified = user_attributes.get("email_verified")
    return email_verified is True or str(email_verified).lower() == "true"


def _provider_email_filter(email: object) -> str:
    if not isinstance(email, str):
        raise AppError(ErrorCode.INVALID_INPUT, "Email is required")
    filter_expression: str = cognito_user_filter("email", email.strip(), email_shape="strict")
    return filter_expression


def _link_federated_identity(cognito: Any, user_pool_id: str, existing_username: str, username: str) -> NoReturn:
    if "_" not in username:
        logger.error("Unexpected federated username format", username=username)
        raise FederatedIdentityLinkedException("Cannot link federated identity: invalid username format")
    provider_name, provider_user_id = username.split("_", 1)
    cognito.admin_link_provider_for_user(
        UserPoolId=user_pool_id,
        DestinationUser={"ProviderName": "Cognito", "ProviderAttributeValue": existing_username},
        SourceUser={
            "ProviderName": provider_name,
            "ProviderAttributeName": "Cognito_Subject",
            "ProviderAttributeValue": provider_user_id,
        },
    )
    logger.info(
        "Successfully linked identity to existing user",
        provider_name=provider_name,
        username=mask_email(existing_username),
    )
    raise FederatedIdentityLinkedException(
        f"Account with email already exists. Your {provider_name} account has been linked. Please sign in again."
    )


def _existing_user_email_verified(existing_user: Dict[str, Any]) -> bool:
    for attr in existing_user.get("Attributes", []):
        if attr.get("Name") == "email_verified":
            return str(attr.get("Value", "")).lower() == "true"
    return False


def _refuse_linking(existing_username: str, reason: str, user_message: str) -> NoReturn:
    logger.warning(
        "pre-signup: refusing to link federated identity (fail closed)",
        reason=reason,
        username=mask_email(existing_username),
    )
    raise FederatedIdentityLinkedException(user_message)


def _handle_existing_user(
    cognito: Any, user_pool_id: str, email: str, username: str, existing_user: Dict[str, Any]
) -> NoReturn:
    existing_username = existing_user["Username"]

    if existing_user.get("UserStatus") != "CONFIRMED":
        _refuse_linking(
            existing_username,
            reason="existing_user_not_confirmed",
            user_message=(
                "An account with this email already exists but is not fully set up. "
                "Please resolve the existing account before signing in."
            ),
        )

    if not _existing_user_email_verified(existing_user):
        _refuse_linking(
            existing_username,
            reason="existing_user_email_unverified",
            user_message=(
                "An account with this email already exists but its email is not verified. "
                "Please resolve the existing account before signing in."
            ),
        )

    logger.info("Found existing user for linking", username=mask_email(existing_username), email=mask_email(email))
    _link_federated_identity(cognito, user_pool_id, existing_username, username)


def _handle_signup_exception(e: Exception, email: str) -> Dict[str, Any]:
    if isinstance(e, FederatedIdentityLinkedException):
        raise e
    if isinstance(e, ClientError) and e.response.get("Error", {}).get("Code") == "InvalidParameterException":
        logger.warning("Link may already exist", error=str(e))
        raise FederatedIdentityLinkedException(
            f"Account with email {mask_email(email)} already exists. Please sign in again."
        )
    logger.error("Error in pre-signup trigger", error=str(e), exc_info=True)
    raise e


def lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    trigger_source = event.get("triggerSource", "")
    user_pool_id = event.get("userPoolId", "")
    username = event.get("userName", "")
    user_attributes = event.get("request", {}).get("userAttributes", {})
    email = user_attributes.get("email", "")

    logger.info(
        "Pre-signup trigger invoked",
        trigger_source=trigger_source,
        username=mask_email(username),
        email=mask_email(email),
    )

    if trigger_source != "PreSignUp_ExternalProvider":
        return event

    if not email:
        logger.warning("No email in federated sign-up, cannot check for duplicates")
        return _auto_confirm_event(event, verify_email=False)

    if not _is_email_verified(user_attributes):
        logger.warning("Federated provider did not verify email, skipping auto-link")
        return _auto_confirm_event(event, verify_email=False)

    try:
        filter_expression = _provider_email_filter(email)
    except AppError:
        logger.warning("Invalid or unsafe email from federated provider, skipping auto-link")
        return _auto_confirm_event(event, verify_email=False)

    return _process_federated_signup(event, user_pool_id, username, email, filter_expression)


def _process_federated_signup(
    event: Dict[str, Any], user_pool_id: str, username: str, email: object, email_filter: str
) -> Dict[str, Any]:
    try:
        cognito = get_cognito_client()
        response = cognito.list_users(UserPoolId=user_pool_id, Filter=email_filter, Limit=1)
        existing_users = response.get("Users", [])

        if not existing_users:
            logger.info("No existing user, allowing federated sign-up", email=mask_email(email))
            return _auto_confirm_event(event)

        _handle_existing_user(cognito, user_pool_id, str(email), username, existing_users[0])

    except Exception as e:
        return _handle_signup_exception(e, str(email))
