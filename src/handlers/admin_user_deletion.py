"""
Admin per-entity user deletion handlers (extracted from admin_operations, #773).

Provides:
- adminDeleteUserOrders: Delete all orders for a user's campaigns
- adminDeleteUserCampaigns: Delete all campaigns for a user's profiles
- adminDeleteUserShares: Delete all shares for a user's profiles
- adminDeleteUserProfiles: Delete all profiles owned by a user

The handlers stay registered on the shared admin-operations Lambda:
``admin_operations`` imports them for its operation dispatcher map, so the
Lambda entry point (``handlers.admin_operations.lambda_handler``) and the
AppSync handler mapping are unchanged.

Every handler runs the shared read-only deletion preflight
(``account_operations.assert_account_deletion_preflight``) over the profiles
it is about to delete BEFORE mutating anything: a sole Unit Admin, an ACTIVE
Unit Campaign membership on an owned profile, a membership/custody guard, or
a fulfillment-blocking order each refuse with CONFLICT and leave every record
intact.
"""

from typing import TYPE_CHECKING, Any, Dict

# Sibling handler modules use a same-package relative import, which resolves both
# in the Lambda zip (package `handlers`) and in unit tests (package `src.handlers`).
from .account_operations import assert_account_deletion_preflight
from .deletion_cascade import (
    delete_user_campaigns,
    delete_user_orders,
    delete_user_profiles,
    delete_user_shares,
    get_user_profiles,
)

# Handle both Lambda (absolute) and unit test (relative) imports
try:  # pragma: no cover
    from utils.ids import ensure_account_id
    from utils.logging import get_logger
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.ids import ensure_account_id
    from ..utils.logging import get_logger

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


def _user_profiles_for(account_id: str) -> list[Dict[str, Any]]:
    """Sweep the profiles table once for a per-domain admin deletion."""
    return get_user_profiles(ensure_account_id(account_id))


@with_error_handling(error_message="Failed to delete user orders")
def admin_delete_user_orders(event: Dict[str, Any], context: Any) -> int:
    """
    Delete all orders for all campaigns of all profiles owned by a user (admin only).

    Runs the read-only deletion preflight over the profiles first: a sole Unit
    Admin, an active Unit Campaign membership, a membership/custody guard, or a
    fulfillment-blocking order refuses with CONFLICT before any order is
    deleted. Verifies with strongly consistent reads that each deleted order is
    gone from the orders table before returning success.

    Returns the count of deleted orders.
    """
    from .admin_operations import _require_admin_and_get_target_account_id

    logger = get_logger(__name__)

    account_id, actor_sub = _require_admin_and_get_target_account_id(event)
    profiles = _user_profiles_for(account_id)
    assert_account_deletion_preflight(account_id, profiles)
    deleted_count = delete_user_orders(profiles, logger)
    logger.info("Admin deleted user orders", account_id=account_id, count=deleted_count, actor_sub=actor_sub)
    return deleted_count


@with_error_handling(error_message="Failed to delete user campaigns")
def admin_delete_user_campaigns(event: Dict[str, Any], context: Any) -> int:
    """
    Delete all campaigns for all profiles owned by a user (admin only).

    Runs the read-only deletion preflight over the profiles first: a sole Unit
    Admin, an active Unit Campaign membership, a membership/custody guard, or a
    fulfillment-blocking order refuses with CONFLICT before any campaign is
    deleted. Verifies with strongly consistent reads that each deleted campaign
    is gone from the campaigns table before returning success.

    Returns the count of deleted campaigns.
    """
    from .admin_operations import _require_admin_and_get_target_account_id

    logger = get_logger(__name__)

    account_id, actor_sub = _require_admin_and_get_target_account_id(event)
    profiles = _user_profiles_for(account_id)
    assert_account_deletion_preflight(account_id, profiles)
    deleted_count = delete_user_campaigns(profiles, logger)
    logger.info("Admin deleted user campaigns", account_id=account_id, count=deleted_count, actor_sub=actor_sub)
    return deleted_count


@with_error_handling(error_message="Failed to delete user shares")
def admin_delete_user_shares(event: Dict[str, Any], context: Any) -> int:
    """
    Delete all shares for all profiles owned by a user (admin only).

    Runs the read-only deletion preflight over the profiles first: a sole Unit
    Admin, an active Unit Campaign membership, a membership/custody guard, or a
    fulfillment-blocking order refuses with CONFLICT before any share is
    deleted.

    Returns the count of deleted shares.
    """
    from .admin_operations import _require_admin_and_get_target_account_id

    logger = get_logger(__name__)

    account_id, actor_sub = _require_admin_and_get_target_account_id(event)
    profiles = _user_profiles_for(account_id)
    assert_account_deletion_preflight(account_id, profiles)
    deleted_count = delete_user_shares(profiles, logger)
    logger.info("Admin deleted user shares", account_id=account_id, count=deleted_count, actor_sub=actor_sub)
    return deleted_count


@with_error_handling(error_message="Failed to delete user profiles")
def admin_delete_user_profiles(event: Dict[str, Any], context: Any) -> int:
    """
    Delete all profiles owned by a user (admin only).

    Runs the read-only deletion preflight over the profiles first: a sole Unit
    Admin, an active Unit Campaign membership, a membership/custody guard, or a
    fulfillment-blocking order refuses with CONFLICT before any profile is
    deleted.

    Returns the count of deleted profiles.
    """
    from .admin_operations import _require_admin_and_get_target_account_id

    logger = get_logger(__name__)

    account_id, actor_sub = _require_admin_and_get_target_account_id(event)
    profiles = _user_profiles_for(account_id)
    assert_account_deletion_preflight(account_id, profiles)
    deleted_count = delete_user_profiles(account_id, profiles, logger)
    logger.info("Admin deleted user profiles", account_id=account_id, count=deleted_count, actor_sub=actor_sub)
    return deleted_count
