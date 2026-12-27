"""Lambda resolver for campaign order operations and deletion verification helpers."""

import time
from typing import TYPE_CHECKING, Any, Dict, List, NoReturn, Optional

# Handle both Lambda (absolute) and unit test (relative) imports
try:  # pragma: no cover
    from utils.appsync_types import get_caller_id
    from utils.auth import require_profile_access
    from utils.dynamodb import batch_get_chunked, get_required_env, tables
    from utils.errors import AppError, ErrorCode
    from utils.ids import ensure_campaign_id
    from utils.logging import get_logger
    from utils.pagination import query_all_items
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.appsync_types import get_caller_id
    from ..utils.auth import require_profile_access
    from ..utils.dynamodb import batch_get_chunked, get_required_env, tables
    from ..utils.errors import AppError, ErrorCode
    from ..utils.ids import ensure_campaign_id
    from ..utils.logging import get_logger
    from ..utils.pagination import query_all_items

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
_default_logger = logger

BATCH_SIZE = 25

# Slice 3C deletion guards: each message names the state that must be cleared
# before a campaign's orders may be deleted.
_ACTIVE_UNIT_MEMBERSHIP_MESSAGE = (
    "Cannot delete campaign while it has an active Unit Campaign membership. Remove it from the Unit Campaign first."
)
_SCOUT_CUSTODY_MESSAGE = "Cannot delete campaign while the Scout still holds With Scout inventory custody."
_ORDER_BLOCKS_DELETE_MESSAGE = (
    "Cannot delete campaign with orders linked to a Unit Campaign or with fulfillment history."
)

# DynamoDB signals BatchWriteItem throttling primarily as UnprocessedItems in an
# HTTP 200 response, not as an exception, so the retry has to be bounded here.
# boto3's BatchWriter.__exit__ is `while self._items_buffer: self._flush()` and
# _flush re-appends UnprocessedItems with no cap and no sleep, which turns a
# throttled delete into a Lambda timeout instead of a retryable error.
MAX_BATCH_WRITE_ATTEMPTS = 5
BATCH_WRITE_BACKOFF_SECONDS = 0.05


def _get_campaign_by_id(campaign_id: str) -> Optional[Dict[str, Any]]:
    """Retrieve a campaign by its campaignId via the campaignId-index GSI.

    Args:
        campaign_id: The campaign ID (with CAMPAIGN# prefix).

    Returns:
        The campaign item or None if not found.
    """
    response = tables.campaigns.query(
        IndexName="campaignId-index",
        KeyConditionExpression="campaignId = :campaignId",
        ExpressionAttributeValues={":campaignId": campaign_id},
        Limit=1,
    )
    items = response.get("Items", [])
    return items[0] if items else None


def _query_order_keys_for_campaign(campaign_id: str) -> List[Dict[str, Any]]:
    """Return the order rows (key plus fulfillment state) for a campaign.

    The projection carries the fields ``order_blocks_delete`` reads, so the
    block check runs off the same query that collects the delete keys.
    """
    orders: List[Dict[str, Any]] = query_all_items(
        tables.orders,
        {
            "KeyConditionExpression": "campaignId = :cid",
            "ExpressionAttributeValues": {":cid": campaign_id},
            "ProjectionExpression": "campaignId, orderId, unitCampaignId, lineItems, fulfillments",
        },
    )
    return orders


def order_blocks_delete(order: Dict[str, Any]) -> bool:
    """True when an order's fulfillment state blocks campaign/profile deletion.

    Deleting an order that is linked to a Unit Campaign (``unitCampaignId``),
    carries fulfillment history (``fulfillments``), or has any line item with
    a positive ``fulfilledQuantity`` would destroy records the Unit Campaign
    fulfillment flow depends on. Both deletion paths (this module's
    ``delete_orders_for_campaign`` and the profile cascade) share this one
    check so the rule cannot drift between them.
    """
    if order.get("unitCampaignId"):
        return True
    if order.get("fulfillments"):
        return True
    return any(int(item.get("fulfilledQuantity", 0)) > 0 for item in order.get("lineItems") or [])


def _raise_delete_error(table_name: str, exc: Exception, log: Any = None) -> NoReturn:
    """Translate a failed batch deletion into a typed AppError via the shared classifier.

    Reuses `admin_operations._raise_batch_lookup_error` (the single
    classify-and-raise helper) instead of re-implementing the transient/permanent
    split. The import is function-level: a top-level import would be circular
    (`admin_operations` -> `deletion_cascade` -> `campaign_operations`).
    """
    from .admin_operations import _raise_batch_lookup_error

    target_log = log if log is not None else _default_logger
    _raise_batch_lookup_error(
        f"delete batch from {table_name}",
        target_log,
        exc,
        busy_message="Temporarily unable to delete data. Please retry.",
    )


def _drop_duplicate_delete_keys(keys: List[Dict[str, Any]], primary_keys: Optional[List[str]]) -> List[Dict[str, Any]]:
    """Drop duplicate deletes by primary key, keeping the last occurrence.

    Replaces boto3's ``overwrite_by_pkeys`` buffer dedup, which only ever saw
    the current flush chunk and so could not collapse a duplicate that straddled
    two chunks. For identical DeleteRequests the retained copy is equivalent;
    doing it up front also keeps the delete count honest.
    """
    if not primary_keys:
        return list(keys)

    positions: Dict[Any, int] = {}
    unique: List[Dict[str, Any]] = []
    for key in keys:
        identity = tuple(str(key.get(name)) for name in primary_keys)
        existing = positions.get(identity)
        if existing is None:
            positions[identity] = len(unique)
            unique.append(key)
        else:
            unique[existing] = key
    return unique


def _flush_delete_requests(client: Any, table_name: str, requests: List[Dict[str, Any]], log: Any) -> None:
    """Send DeleteRequests, retrying unprocessed items with bounded backoff.

    Raises:
        AppError: RESOURCE_BUSY when items are still unprocessed after
            MAX_BATCH_WRITE_ATTEMPTS attempts, so a throttled delete surfaces as
            a retryable error rather than spinning until the Lambda times out.
    """
    pending = requests
    for attempt in range(1, MAX_BATCH_WRITE_ATTEMPTS + 1):
        response = client.batch_write_item(RequestItems={table_name: pending})
        pending = (response.get("UnprocessedItems") or {}).get(table_name) or []
        if not pending:
            return
        if attempt < MAX_BATCH_WRITE_ATTEMPTS:
            time.sleep(BATCH_WRITE_BACKOFF_SECONDS * attempt)

    log.warning(
        f"Batch delete from {table_name} left items unprocessed",
        pending_count=len(pending),
        attempts=MAX_BATCH_WRITE_ATTEMPTS,
    )
    raise AppError(ErrorCode.RESOURCE_BUSY, "Temporarily unable to delete data. Please retry.")


def batch_delete_keys(
    table: Any,
    keys: List[Dict[str, Any]],
    primary_keys: Optional[List[str]] = None,
    *,
    logger: Any = None,
) -> int:
    """Delete a list of keys in batches of 25, returning the count deleted.

    Args:
        table: DynamoDB Table resource.
        keys: List of key dicts to delete.
        primary_keys: Optional list of primary key attribute names for deduplication.
        logger: Optional logger instance.

    Returns:
        Number of items deleted.

    Raises:
        AppError: RESOURCE_BUSY on throttling (as an exception or as
            UnprocessedItems that survive the retry cap), INTERNAL_ERROR on
            other failures.
    """
    if not keys:
        return 0

    log = logger if logger is not None else _default_logger
    table_name = getattr(table, "name", str(table))
    unique = _drop_duplicate_delete_keys(keys, primary_keys)
    deleted_count = 0

    for i in range(0, len(unique), BATCH_SIZE):
        batch = unique[i : i + BATCH_SIZE]
        requests = [{"DeleteRequest": {"Key": key}} for key in batch]
        try:
            _flush_delete_requests(table.meta.client, table_name, requests, log)
        except AppError:
            raise
        except Exception as e:
            _raise_delete_error(table_name, e, log)
        deleted_count += len(batch)
        log.info(f"Deleted batch of {len(batch)} items from {table_name}")

    return deleted_count


def delete_order_keys(orders: List[Dict[str, Any]], *, logger: Any = None) -> int:
    """Delete the given order items by primary key, returning the count deleted.

    The single shared path for deleting orders by key: every caller builds keys
    through this so the key shape (and its string coercion) lives in one place.
    """
    order_keys = [{"campaignId": str(order["campaignId"]), "orderId": str(order["orderId"])} for order in orders]
    return batch_delete_keys(
        tables.orders,
        order_keys,
        primary_keys=["campaignId", "orderId"],
        logger=logger,
    )


def _table_name(table: Any, env_var: str) -> str:
    """Return the table name from the table resource or environment variable."""
    name = getattr(table, "name", None)
    if isinstance(name, str) and name:
        return name
    return str(get_required_env(env_var))


def _verify_order_keys_deleted(order_keys: List[Dict[str, Any]]) -> None:
    """Verify deleted orders are absent from the base table.

    Uses strongly consistent batch reads on the exact keys that were deleted,
    which deterministically reflects the completed deletes. The orderId-index
    GSI cannot be used here: it is eventually consistent and can keep showing
    deleted rows for an unbounded time. Raises AppError if any key persists.
    """
    if not order_keys:
        return

    unique_keys = _drop_duplicate_delete_keys(
        [{"campaignId": str(key["campaignId"]), "orderId": str(key["orderId"])} for key in order_keys],
        ["campaignId", "orderId"],
    )

    def _on_persisting_order(item: Dict[str, Any]) -> None:
        logger.error(
            "Order still present after delete verification",
            campaign_id=item.get("campaignId"),
            order_id=item.get("orderId"),
        )
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to delete order")

    table_name = _table_name(tables.orders, "ORDERS_TABLE_NAME")
    batch_get_chunked(
        table_name,
        unique_keys,
        _on_persisting_order,
        consistent_read=True,
        logger=logger,
    )


def _verify_campaign_deleted(profile_id: str, campaign_id: str) -> None:
    """Verify a deleted campaign is absent from the base table.

    Uses a strongly consistent batch read on the exact key that was deleted,
    which deterministically reflects the completed delete. The campaignId-index
    GSI cannot be used here: it is eventually consistent and can keep showing a
    deleted row for an unbounded time. Raises AppError if the key persists.
    """
    keys = [{"profileId": profile_id, "campaignId": campaign_id}]

    def _on_persisting_campaign(item: Dict[str, Any]) -> None:
        persisting_profile_id = item.get("profileId", profile_id)
        persisting_campaign_id = item.get("campaignId", campaign_id)
        logger.error(
            "Campaign still present after delete verification",
            profile_id=persisting_profile_id,
            campaign_id=persisting_campaign_id,
        )
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to delete campaign")

    table_name = _table_name(tables.campaigns, "CAMPAIGNS_TABLE_NAME")
    batch_get_chunked(
        table_name,
        keys,
        _on_persisting_campaign,
        consistent_read=True,
        logger=logger,
    )


def delete_orders_for_campaign(campaign_id: str, *, logger: Any = None) -> int:
    """Delete all orders for a campaign and verify they are gone.

    The Slice 3C guards run FIRST, before any order is read or deleted: an
    ACTIVE Unit Campaign membership on the campaign and Scout custody of With
    Scout inventory for it each refuse with CONFLICT, so every deletion path
    -- including the account-deletion cascades, which reach campaigns with
    zero orders through this helper -- cannot bypass them. Orders linked to a
    Unit Campaign or carrying fulfillment history block the deletion with
    CONFLICT before any order is deleted: destroying them would orphan records
    the Unit Campaign fulfillment flow depends on.

    Args:
        campaign_id: The campaign ID (with CAMPAIGN# prefix).
        logger: Optional logger instance.

    Returns:
        Number of orders deleted.

    Raises:
        AppError: CONFLICT when a membership/custody guard is active or any
            order blocks deletion, or if a deleted order is still present
            afterwards or deletion fails.
    """
    _assert_campaign_deletion_guards(campaign_id)
    orders = _query_order_keys_for_campaign(campaign_id)
    if not orders:
        return 0

    if any(order_blocks_delete(order) for order in orders):
        raise AppError(ErrorCode.CONFLICT, _ORDER_BLOCKS_DELETE_MESSAGE)

    log = logger if logger is not None else _default_logger
    deleted_count = delete_order_keys(orders, logger=log)
    _verify_order_keys_deleted(orders)

    log.info("Deleted orders for campaign", campaign_id=campaign_id, count=deleted_count)
    return deleted_count


def _assert_no_active_unit_membership(db_campaign_id: str) -> None:
    """Refuse deletion while the campaign holds an ACTIVE Unit Campaign membership.

    Slice 3C: joining a Unit Campaign writes a ``CAMPAIGN_JOIN#<campaignId>``
    GUARD row into the units table whose ``activeUnitCampaignId`` is cleared
    when the membership is removed. A strongly consistent read of that row --
    the same pattern the profile cascade's membership guard uses -- refuses
    the deletion with CONFLICT while the membership is active, so the caller
    must remove the campaign from its Unit Campaign first.
    """
    response = tables.units.get_item(
        Key={"pk": f"CAMPAIGN_JOIN#{db_campaign_id}", "sk": "GUARD"},
        ConsistentRead=True,
    )
    item = response.get("Item")
    if item is not None and item.get("activeUnitCampaignId"):
        raise AppError(ErrorCode.CONFLICT, _ACTIVE_UNIT_MEMBERSHIP_MESSAGE)


def _assert_no_scout_custody(profile_id: str, db_campaign_id: str) -> None:
    """Refuse deletion while the Scout holds With Scout inventory for this campaign.

    Slice 3C: the unit-campaign ledger's ``profileId-sk-index`` GSI carries
    the custody rows for a profile; a ``CUSTODY#`` row for this campaign with
    a positive ``withScoutQty`` means the Scout still holds With Scout
    inventory, so the campaign cannot be deleted until that custody is
    cleared.
    """
    rows = query_all_items(
        tables.unit_campaign_ledger,
        {
            "IndexName": "profileId-sk-index",
            "KeyConditionExpression": "profileId = :pid AND begins_with(sk, :prefix)",
            "ExpressionAttributeValues": {":pid": profile_id, ":prefix": "CUSTODY#"},
        },
    )
    for row in rows:
        if row.get("campaignId") == db_campaign_id and int(row.get("withScoutQty", 0)) > 0:
            raise AppError(ErrorCode.CONFLICT, _SCOUT_CUSTODY_MESSAGE)


def _assert_campaign_deletion_guards(campaign_id: str) -> None:
    """Run the Slice 3C membership and custody guards for one campaign.

    Both guards refuse with CONFLICT: an ACTIVE Unit Campaign membership, and
    Scout custody of With Scout inventory for the campaign. The custody check
    keys on the campaign row's profileId, so it runs only when the
    campaignId-index GSI still projects a row carrying one; the membership
    guard reads the units table directly and always runs. Every order-deletion
    path shares this pair -- including the account-deletion cascades, which
    reach campaigns with zero orders -- so no caller can bypass it.
    """
    _assert_no_active_unit_membership(campaign_id)
    campaign = _get_campaign_by_id(campaign_id)
    if campaign is None:
        return
    profile_id = campaign.get("profileId")
    if profile_id:
        _assert_no_scout_custody(profile_id, campaign_id)


@with_error_handling(error_message="Failed to delete campaign orders")
def delete_campaign_orders(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """Delete all orders for a campaign (AppSync Lambda resolver).

    Expects event.arguments.campaignId. Returns { deletedCount: int }.

    Verifies with strongly consistent reads that each deleted order is gone
    from the orders table before returning success. Raises AppError if a
    deleted order is still present.

    Authorization: the caller must have WRITE access to the profile that owns the
    campaign. This is enforced here in the handler so a resolver rewire or a
    second datasource cannot bypass it.

    The Slice 3C guards -- an ACTIVE Unit Campaign membership on the campaign
    and Scout custody of With Scout inventory for it, each refusing with
    CONFLICT -- run inside ``delete_orders_for_campaign``, after this handler's
    authorization (an unauthorized caller still gets FORBIDDEN/NOT_FOUND with
    no existence leak) and before any order is deleted.
    """
    campaign_id_arg = event.get("arguments", {}).get("campaignId", "")
    if not campaign_id_arg:
        raise AppError(ErrorCode.INVALID_INPUT, "campaignId is required")

    caller_account_id = get_caller_id(event)
    if not caller_account_id:
        raise AppError(ErrorCode.UNAUTHORIZED, "Caller identity is required")

    db_campaign_id = ensure_campaign_id(campaign_id_arg)
    assert db_campaign_id is not None

    campaign = _get_campaign_by_id(db_campaign_id)
    if not campaign:
        raise AppError(ErrorCode.NOT_FOUND, f"Campaign {campaign_id_arg} not found")

    profile_id = campaign.get("profileId")
    if not profile_id:
        raise AppError(ErrorCode.NOT_FOUND, f"Campaign {campaign_id_arg} has no profile")

    require_profile_access(caller_account_id, profile_id, "WRITE")

    deleted_count = delete_orders_for_campaign(db_campaign_id)
    return {"deletedCount": deleted_count}
