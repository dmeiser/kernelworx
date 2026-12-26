from typing import TYPE_CHECKING, Any, Dict

from botocore.exceptions import BotoCoreError, ClientError

from .deletion_cascade import (
    delete_inbound_shares,
    delete_invites_for_owned_profiles,
    delete_user_s3_reports,
    run_deletion_steps,
)

try:  # pragma: no cover
    from utils.appsync_types import get_caller_id
    from utils.boto import get_cognito_client
    from utils.cognito import is_transient_cognito_error, retry_on_transient_errors
    from utils.cognito_filters import cognito_user_filter
    from utils.dynamodb import get_required_env, tables
    from utils.errors import AppError, ErrorCode
    from utils.ids import ensure_account_id, ensure_profile_id
    from utils.logging import get_logger, mask_email
    from utils.payment_methods import delete_all_user_qr_codes
    from utils.unit_deletion import assert_account_not_final_unit_admin, reconcile_account_unit_grants
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.appsync_types import get_caller_id
    from ..utils.boto import get_cognito_client
    from ..utils.cognito import is_transient_cognito_error, retry_on_transient_errors
    from ..utils.cognito_filters import cognito_user_filter
    from ..utils.dynamodb import get_required_env, tables
    from ..utils.errors import AppError, ErrorCode
    from ..utils.ids import ensure_account_id, ensure_profile_id
    from ..utils.logging import get_logger, mask_email
    from ..utils.payment_methods import delete_all_user_qr_codes
    from ..utils.unit_deletion import assert_account_not_final_unit_admin, reconcile_account_unit_grants

if TYPE_CHECKING:  # pragma: no cover
    from ..utils.handlers import lambda_handler as with_error_handling
else:  # pragma: no cover
    try:
        from utils.handlers import lambda_handler as with_error_handling
    except ModuleNotFoundError:
        from ..utils.handlers import lambda_handler as with_error_handling


def _find_cognito_user_by_sub(
    cognito: Any, user_pool_id: str, account_id: str, logger: Any
) -> tuple[str | None, str | None]:
    raw_sub = account_id[8:] if account_id.startswith("ACCOUNT#") else account_id
    try:
        users_response = retry_on_transient_errors(
            cognito.list_users,
            UserPoolId=user_pool_id,
            Filter=cognito_user_filter("sub", raw_sub),
            Limit=1,
        )
        users = users_response.get("Users", [])
        if users:
            username = users[0]["Username"]
            attributes = {attr["Name"]: attr["Value"] for attr in users[0].get("Attributes", [])}
            email = attributes.get("email", "")
            return username, email
    except (ClientError, BotoCoreError) as e:
        logger.error("Cognito lookup by sub failed", error=str(e), account_id=account_id)
        if is_transient_cognito_error(e):
            raise AppError(
                ErrorCode.RESOURCE_BUSY,
                "Failed to look up Cognito user. Retry the purge to complete the deletion.",
            ) from e
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to look up Cognito user") from e
    return None, None


def _delete_user_from_cognito(
    cognito: Any, user_pool_id: str, username: str, email: str, logger: Any, actor_sub: str = ""
) -> None:
    masked_email = mask_email(email)
    try:
        retry_on_transient_errors(cognito.admin_delete_user, UserPoolId=user_pool_id, Username=username)
        logger.info(
            "Deleted user from Cognito",
            username=mask_email(username),
            email=masked_email,
            actor_sub=actor_sub,
        )
    except ClientError as e:
        error_code = e.response.get("Error", {}).get("Code", "")
        if error_code == "UserNotFoundException":
            logger.info(
                "Cognito user already deleted",
                username=mask_email(username),
                email=masked_email,
                actor_sub=actor_sub,
            )
            return
        raise


def _delete_cognito_user_after_sweep(
    cognito: Any,
    user_pool_id: str,
    username: str | None,
    email: str,
    account_id: str,
    actor_sub: str,
    logger: Any,
) -> None:
    if username:
        _delete_user_from_cognito(cognito, user_pool_id, username, email, logger, actor_sub)
    else:
        logger.info("Cognito user already absent", account_id=account_id, actor_sub=actor_sub)


def _sweep_purge_residue(profiles_for_sweep: list[Dict[str, Any]], account_id: str, logger: Any) -> None:
    delete_invites_for_owned_profiles(profiles_for_sweep, logger)
    delete_inbound_shares(account_id, logger)
    delete_user_s3_reports(profiles_for_sweep, logger)
    delete_all_user_qr_codes(account_id, logger)


def _account_exists_in_dynamodb(account_id: str, logger: Any, actor_sub: str = "") -> bool:
    db_account_id = ensure_account_id(account_id)
    try:
        response = tables.accounts.get_item(Key={"accountId": db_account_id}, ProjectionExpression="accountId")
        exists = "Item" in response
        if not exists:
            logger.info("Account not found in DynamoDB", account_id=db_account_id, actor_sub=actor_sub)
        return exists
    except ClientError as e:
        logger.error("Failed to check account existence in DynamoDB", error=str(e), account_id=db_account_id)
        raise


def _check_not_self_deletion(caller_id: str, account_id: str) -> None:
    if ensure_account_id(account_id) == ensure_account_id(caller_id):
        raise AppError(ErrorCode.INVALID_INPUT, "Cannot delete your own account")


@with_error_handling(error_message="Failed to purge user account")
def admin_purge_user_account(event: Dict[str, Any], context: Any) -> bool:
    from .admin_operations import _require_admin_and_get_target_account_id

    logger = get_logger(__name__)

    account_id, actor_sub = _require_admin_and_get_target_account_id(event)
    profile_ids = _validate_profile_ids_argument(event.get("arguments", {}).get("profileIds"))

    caller_id = get_caller_id(event)
    _check_not_self_deletion(str(caller_id), account_id)

    user_pool_id = get_required_env("USER_POOL_ID")
    cognito = get_cognito_client()

    username, email = _find_cognito_user_by_sub(cognito, user_pool_id, account_id, logger)
    account_exists = _account_exists_in_dynamodb(account_id, logger, actor_sub)

    if not username and not account_exists:
        raise AppError(ErrorCode.NOT_FOUND, f"User not found: {account_id}")

    # The purge runs after the client's per-entity deletes (#521). It verifies
    # rather than trusts: check both the client-supplied list and the account's
    # authoritative profile query so an omitted or newly created profile cannot
    # be orphaned under a deleted account.
    _assert_profiles_deleted(account_id, profile_ids, logger, actor_sub)

    # Final-admin preflight, then revoke co-admin grants immediately: a
    # CONFLICT aborts before any residue is swept, and a retry after a later
    # transient sweep failure resumes cleanly (reconcile is then a no-op).
    assert_account_not_final_unit_admin(account_id)
    reconcile_account_unit_grants(account_id, logger)

    profiles_for_sweep = [{"profileId": profile_id} for profile_id in profile_ids]
    run_deletion_steps(
        sweep=lambda: _sweep_purge_residue(profiles_for_sweep, account_id, logger),
        delete_cognito=lambda: _delete_cognito_user_after_sweep(
            cognito, user_pool_id, username, email or "", account_id, actor_sub, logger
        ),
        logger=logger,
        log_context={"account_id": account_id, "actor_sub": actor_sub},
        sweep_log_message=(
            "Data sweep failed before the Cognito delete; the Cognito user and the accounts record are untouched"
        ),
        sweep_retry_message=(
            "Data sweep failed before the Cognito delete; the Cognito user and the "
            "accounts record are untouched. Retry the purge to complete the deletion."
        ),
        sweep_fatal_message=(
            "Data sweep failed before the Cognito delete; the Cognito user and the accounts record are untouched."
        ),
        partial_retry_message=(
            "Account data was swept but the Cognito user could not be confirmed deleted; "
            "the accounts record still exists. Retry the purge to complete the deletion."
        ),
        partial_fatal_message=(
            "Account data was swept but the Cognito user could not be confirmed deleted; "
            "the accounts record still exists and the Cognito user may also survive — "
            "complete the deletion manually."
        ),
    )

    if account_exists:
        db_account_id = ensure_account_id(account_id)
        try:
            tables.accounts.delete_item(Key={"accountId": db_account_id})
            logger.info("Deleted account record", account_id=db_account_id, actor_sub=actor_sub)
        except ClientError as e:
            logger.error("Failed to delete account record", error=str(e), account_id=db_account_id)
            raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to delete account record") from e
    else:
        logger.info("Account record already absent", account_id=account_id, actor_sub=actor_sub)

    logger.info("User account purged", account_id=account_id, email=mask_email(email), actor_sub=actor_sub)
    return True


def _validate_profile_ids_argument(profile_ids: Any) -> list[str]:
    if not isinstance(profile_ids, list) or not all(
        isinstance(profile_id, str) and profile_id.strip() for profile_id in profile_ids
    ):
        raise AppError(ErrorCode.INVALID_INPUT, "profileIds must be a list of profile IDs")
    return [ensure_profile_id(profile_id.strip()) for profile_id in profile_ids]


def _assert_profiles_deleted(account_id: str, profile_ids: list[str], logger: Any, actor_sub: str = "") -> None:
    from .admin_operations import _raise_batch_lookup_error
    from .deletion_cascade import get_user_profiles

    db_account_id = ensure_account_id(account_id)
    for raw_profile_id in profile_ids:
        profile_id = ensure_profile_id(raw_profile_id.strip() if isinstance(raw_profile_id, str) else raw_profile_id)
        try:
            response = tables.profiles.get_item(
                Key={"ownerAccountId": db_account_id, "profileId": profile_id},
                ConsistentRead=True,
            )
        except ClientError as e:
            _raise_batch_lookup_error("verify profile deletion", logger, e, profile_id=profile_id)
        if "Item" in response:
            logger.warning("Purge refused: profile still present", profile_id=profile_id, actor_sub=actor_sub)
            raise AppError(
                ErrorCode.CONFLICT,
                "The account's profiles must be deleted before the account can be purged",
            )

    try:
        remaining = get_user_profiles(db_account_id, consistent_read=True)
    except ClientError as e:
        _raise_batch_lookup_error("verify account has no remaining profiles", logger, e, account_id=db_account_id)
    if remaining:
        logger.warning(
            "Purge refused: account still has remaining profiles",
            account_id=db_account_id,
            remaining_count=len(remaining),
            actor_sub=actor_sub,
        )
        raise AppError(
            ErrorCode.CONFLICT,
            "The account's profiles must be deleted before the account can be purged",
        )
