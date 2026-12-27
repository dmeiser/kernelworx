"""
Account operations Lambda handlers.

Handles user account management including deleting user accounts.
"""

import os
from typing import TYPE_CHECKING, Any, Dict

from boto3.dynamodb.conditions import Key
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
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.appsync_types import get_caller_id
    from ..utils.boto import get_cognito_client
    from ..utils.cognito import is_transient_cognito_error, retry_on_transient_errors
    from ..utils.cognito_filters import cognito_user_filter
    from ..utils.errors import AppError, ErrorCode
    from ..utils.logging import get_logger

# The decorator stays typed for mypy via the relative import below; at runtime
# the absolute import resolves in the Lambda zip (package `utils`) and the
# relative fallback resolves in unit tests (package `src.handlers`).
if TYPE_CHECKING:  # pragma: no cover
    from ..storage.uow import MAX_TRANSACT_ITEMS, TransactUnitOfWork
    from ..utils.dynamodb import tables
    from ..utils.handlers import lambda_handler as with_error_handling
    from ..utils.http_router import HttpRequest, HttpResponse, Router, json_response
    from ..utils.ids import ensure_account_id, ensure_unit_id
    from ..utils.pagination import query_all_items
else:  # pragma: no cover
    try:
        from storage.uow import MAX_TRANSACT_ITEMS, TransactUnitOfWork
        from utils.dynamodb import tables
        from utils.handlers import lambda_handler as with_error_handling
        from utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from utils.ids import ensure_account_id, ensure_unit_id
        from utils.pagination import query_all_items
    except ModuleNotFoundError:
        from ..storage.uow import MAX_TRANSACT_ITEMS, TransactUnitOfWork
        from ..utils.dynamodb import tables
        from ..utils.handlers import lambda_handler as with_error_handling
        from ..utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from ..utils.ids import ensure_account_id, ensure_unit_id
        from ..utils.pagination import query_all_items


logger = get_logger(__name__)
router = Router()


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


def _unique_unit_ids(grants: list[dict[str, Any]]) -> list[tuple[str, str]]:
    seen_units: set[str] = set()
    unique: list[tuple[str, str]] = []
    for grant in grants:
        unit_id = grant.get("unitId")
        if not unit_id:
            continue
        unit_pk = ensure_unit_id(str(unit_id)) or ""
        if unit_pk not in seen_units:
            seen_units.add(unit_pk)
            unique.append((unit_pk, str(unit_id)))
    return unique


def _check_unit_revocation(unit_pk: str, unit_id: str, grant_sk: str) -> bool:
    # Confirm the canonical grant row consistently so stale GSI entries are skipped.
    canonical_grant = tables.units.get_item(Key={"pk": unit_pk, "sk": grant_sk}, ConsistentRead=True).get("Item")
    if canonical_grant is None:
        return False
    metadata = tables.units.get_item(Key={"pk": unit_pk, "sk": "METADATA"}, ConsistentRead=True).get("Item")
    if metadata is None:
        return False
    if int(str(metadata.get("adminCount", 1))) <= 1:
        raise AppError(
            ErrorCode.CONFLICT,
            "Cannot delete account while sole Unit Admin of a Unit",
            details={"subcode": "SOLE_UNIT_ADMIN", "unitId": unit_id},
        )
    return True


def _collect_unit_revocations(db_account_id: str) -> list[tuple[str, str]]:
    grants = query_all_items(
        tables.units,
        {
            "IndexName": "accountId-unitId-index",
            "KeyConditionExpression": Key("accountId").eq(db_account_id),
        },
    )
    grant_sk = f"GRANT#{db_account_id}"
    return [
        (unit_pk, grant_sk)
        for unit_pk, unit_id in _unique_unit_ids(grants)
        if _check_unit_revocation(unit_pk, unit_id, grant_sk)
    ]


def _preflight_and_revoke_unit_grants(account_id: str) -> None:
    db_account_id = ensure_account_id(account_id) or ""
    revocations = _collect_unit_revocations(db_account_id)
    if not revocations:
        return
    table_name = tables.units.table_name
    batch_size = MAX_TRANSACT_ITEMS // 2
    for start in range(0, len(revocations), batch_size):
        uow = TransactUnitOfWork()
        for unit_pk, grant_sk in revocations[start : start + batch_size]:
            uow.delete(table_name, {"pk": unit_pk, "sk": grant_sk}, condition_expression="attribute_exists(pk)")
            uow.update(
                table_name,
                {"pk": unit_pk, "sk": "METADATA"},
                "SET adminCount = adminCount - :one, #ver = if_not_exists(#ver, :zero) + :one",
                condition_expression="adminCount > :one",
                expression_attribute_names={"#ver": "version"},
                expression_attribute_values={":one": 1, ":zero": 0},
            )
        uow.commit(conflict_subcode="SOLE_UNIT_ADMIN")


def _delete_account_for_caller(account_id: str) -> bool:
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

    _preflight_and_revoke_unit_grants(account_id)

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


@with_error_handling(error_message="Failed to delete account")
def _appsync_delete_my_account(event: Dict[str, Any], context: Any) -> bool:
    logger.info("delete_my_account handler invoked")
    account_id = get_caller_id(event)
    if not account_id:
        raise AppError(ErrorCode.UNAUTHORIZED, "Caller identity is required")
    return _delete_account_for_caller(account_id)


@router.route("DELETE", "/api/v1/account/delete", auth="cognito", require_mfa=False, cache_control="no-store")
@router.route("DELETE", "/api/ui/account/delete", auth="cognito", require_mfa=False, cache_control="no-store")
def _rest_delete_account(req: HttpRequest) -> HttpResponse:
    assert req.caller_sub is not None
    _delete_account_for_caller(req.caller_sub)
    return json_response({"deleted": True})


def delete_my_account(event: Dict[str, Any], context: Any) -> Any:
    if isinstance(event, dict) and "httpMethod" in event:
        return router.dispatch(event, context)
    return _appsync_delete_my_account(event, context)
