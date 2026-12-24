from typing import TYPE_CHECKING, Any, Dict

from .deletion_cascade import (
    delete_user_campaigns,
    delete_user_orders,
    delete_user_profiles,
    delete_user_shares,
    get_user_profiles,
)

try:  # pragma: no cover
    from utils.ids import ensure_account_id
    from utils.logging import get_logger
    from utils.unit_deletion import assert_account_not_final_unit_admin
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.ids import ensure_account_id
    from ..utils.logging import get_logger
    from ..utils.unit_deletion import assert_account_not_final_unit_admin

if TYPE_CHECKING:  # pragma: no cover
    from ..utils.handlers import lambda_handler as with_error_handling
else:  # pragma: no cover
    try:
        from utils.handlers import lambda_handler as with_error_handling
    except ModuleNotFoundError:
        from ..utils.handlers import lambda_handler as with_error_handling


def _user_profiles_for(account_id: str) -> list[Dict[str, Any]]:
    return get_user_profiles(ensure_account_id(account_id))


@with_error_handling(error_message="Failed to delete user orders")
def admin_delete_user_orders(event: Dict[str, Any], context: Any) -> int:
    from .admin_operations import _require_admin_and_get_target_account_id

    logger = get_logger(__name__)

    account_id, actor_sub = _require_admin_and_get_target_account_id(event)
    assert_account_not_final_unit_admin(account_id)
    deleted_count = delete_user_orders(_user_profiles_for(account_id), logger)
    logger.info("Admin deleted user orders", account_id=account_id, count=deleted_count, actor_sub=actor_sub)
    return deleted_count


@with_error_handling(error_message="Failed to delete user campaigns")
def admin_delete_user_campaigns(event: Dict[str, Any], context: Any) -> int:
    from .admin_operations import _require_admin_and_get_target_account_id

    logger = get_logger(__name__)

    account_id, actor_sub = _require_admin_and_get_target_account_id(event)
    assert_account_not_final_unit_admin(account_id)
    deleted_count = delete_user_campaigns(_user_profiles_for(account_id), logger)
    logger.info("Admin deleted user campaigns", account_id=account_id, count=deleted_count, actor_sub=actor_sub)
    return deleted_count


@with_error_handling(error_message="Failed to delete user shares")
def admin_delete_user_shares(event: Dict[str, Any], context: Any) -> int:
    from .admin_operations import _require_admin_and_get_target_account_id

    logger = get_logger(__name__)

    account_id, actor_sub = _require_admin_and_get_target_account_id(event)
    assert_account_not_final_unit_admin(account_id)
    deleted_count = delete_user_shares(_user_profiles_for(account_id), logger)
    logger.info("Admin deleted user shares", account_id=account_id, count=deleted_count, actor_sub=actor_sub)
    return deleted_count


@with_error_handling(error_message="Failed to delete user profiles")
def admin_delete_user_profiles(event: Dict[str, Any], context: Any) -> int:
    from .admin_operations import _require_admin_and_get_target_account_id

    logger = get_logger(__name__)

    account_id, actor_sub = _require_admin_and_get_target_account_id(event)
    assert_account_not_final_unit_admin(account_id)
    deleted_count = delete_user_profiles(account_id, _user_profiles_for(account_id), logger)
    logger.info("Admin deleted user profiles", account_id=account_id, count=deleted_count, actor_sub=actor_sub)
    return deleted_count
