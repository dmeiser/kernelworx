import time
from typing import TYPE_CHECKING, Any, Dict, List, NoReturn, Optional, Tuple, cast

import botocore.exceptions
from boto3.dynamodb.types import TypeSerializer

try:  # pragma: no cover
    from utils.appsync_types import get_caller_id
    from utils.auth import require_profile_access
    from utils.dynamodb import batch_get_chunked, get_dynamodb_client, get_required_env, tables
    from utils.errors import AppError, ErrorCode
    from utils.ids import ensure_campaign_id
    from utils.logging import get_logger
    from utils.pagination import query_all_items
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.appsync_types import get_caller_id
    from ..utils.auth import require_profile_access
    from ..utils.dynamodb import batch_get_chunked, get_dynamodb_client, get_required_env, tables
    from ..utils.errors import AppError, ErrorCode
    from ..utils.ids import ensure_campaign_id
    from ..utils.logging import get_logger
    from ..utils.pagination import query_all_items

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

MAX_BATCH_WRITE_ATTEMPTS = 5
BATCH_WRITE_BACKOFF_SECONDS = 0.05


def _get_campaign_by_id(campaign_id: str) -> Optional[Dict[str, Any]]:
    response = tables.campaigns.query(
        IndexName="campaignId-index",
        KeyConditionExpression="campaignId = :campaignId",
        ExpressionAttributeValues={":campaignId": campaign_id},
        Limit=1,
    )
    items = response.get("Items", [])
    return items[0] if items else None


def _query_order_keys_for_campaign(campaign_id: str) -> List[Dict[str, Any]]:
    orders: List[Dict[str, Any]] = query_all_items(
        tables.orders,
        {
            "KeyConditionExpression": "campaignId = :cid",
            "ExpressionAttributeValues": {":cid": campaign_id},
            "ProjectionExpression": "campaignId, orderId",
        },
    )
    return orders


def _raise_delete_error(table_name: str, exc: Exception, log: Any = None) -> NoReturn:
    from .admin_operations import _raise_batch_lookup_error

    target_log = log if log is not None else _default_logger
    _raise_batch_lookup_error(
        f"delete batch from {table_name}",
        target_log,
        exc,
        busy_message="Temporarily unable to delete data. Please retry.",
    )


def _drop_duplicate_delete_keys(keys: List[Dict[str, Any]], primary_keys: Optional[List[str]]) -> List[Dict[str, Any]]:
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


ORDER_FULFILLMENT_VERSION_ATTRIBUTE = "fulfillmentVersion"
# DynamoDB TransactWriteItems caps at 100 actions; 1 slot is reserved for the Order Delete.
MAX_ORDER_DELETE_TRANSACTION_ACTIONS = 100
MAX_ORDER_DELETE_FULFILLMENTS = MAX_ORDER_DELETE_TRANSACTION_ACTIONS - 1
_RETRYABLE_TX_CANCEL_CODES = frozenset(
    {"ThrottlingError", "ProvisionedThroughputExceeded", "TransactionConflict", "RequestLimitExceeded"}
)
_TOP_LEVEL_TX_CONTENTION_CODES = frozenset({"TransactionInProgressException", "TransactionConflictException"})
_type_serializer = TypeSerializer()


def _serialize_map(values: Dict[str, Any]) -> Dict[str, Any]:
    return {k: _type_serializer.serialize(v) for k, v in values.items()}


def _order_delete_too_large_error(order_id: str) -> AppError:
    return AppError(
        ErrorCode.CONFLICT,
        (
            f"Order {order_id} has more than {MAX_ORDER_DELETE_FULFILLMENTS} fulfillment records "
            "and cannot be deleted in one atomic write; nothing was deleted."
        ),
        details={
            "subcode": ErrorCode.OPERATION_TOO_LARGE,
            "maxChildren": MAX_ORDER_DELETE_FULFILLMENTS,
            "maxActions": MAX_ORDER_DELETE_TRANSACTION_ACTIONS,
            "reduction": "Orders with more than 99 fulfillment records cannot be hard-deleted atomically.",
        },
    )


def _query_order_fulfillment_keys_bounded(order_id: str) -> List[Dict[str, str]]:
    items = query_all_items(
        tables.order_fulfillments,
        {
            "KeyConditionExpression": "pk = :pk",
            "ExpressionAttributeValues": {":pk": str(order_id)},
            "ConsistentRead": True,
            "Limit": MAX_ORDER_DELETE_FULFILLMENTS + 1,
        },
        max_items=MAX_ORDER_DELETE_FULFILLMENTS + 1,
    )
    keys = [
        {"pk": str(item["pk"]), "sk": str(item["sk"])}
        for item in items
        if isinstance(item, dict) and item.get("pk") is not None and item.get("sk") is not None
    ]
    if len(keys) != len(items):
        raise AppError(ErrorCode.INTERNAL_ERROR, "Fulfillment history could not be verified; nothing was deleted")
    if len(keys) > MAX_ORDER_DELETE_FULFILLMENTS:
        raise _order_delete_too_large_error(order_id)
    return keys


def _cancellation_codes(error: botocore.exceptions.ClientError) -> List[str]:
    reasons = error.response.get("CancellationReasons") or []
    return [str(reason.get("Code", "")) for reason in reasons if isinstance(reason, dict)]


def _handle_order_delete_tx_error(
    error: botocore.exceptions.ClientError,
    campaign_id: str,
    order_id: str,
    observed_version: int,
    orders_table_name: str,
    log: Any,
) -> NoReturn:
    code = error.response.get("Error", {}).get("Code", "")
    if (
        code in _TOP_LEVEL_TX_CONTENTION_CODES
        or code in _RETRYABLE_TX_CANCEL_CODES
        or code in {"ProvisionedThroughputExceededException", "ThrottlingException", "TooManyRequestsException"}
    ):
        raise AppError(ErrorCode.RESOURCE_BUSY, "Temporarily unable to delete data. Please retry.") from error
    if code in ("TransactionCanceledException", "ConditionalCheckFailedException"):
        codes = _cancellation_codes(error)
        if any(reason in _RETRYABLE_TX_CANCEL_CODES for reason in codes):
            raise AppError(ErrorCode.RESOURCE_BUSY, "Temporarily unable to delete data. Please retry.") from error
        if code == "TransactionCanceledException" and "ConditionalCheckFailed" not in codes:
            log.warning(
                "Order delete transaction cancelled without version-pin failure",
                campaign_id=campaign_id,
                order_id=order_id,
                observed_version=observed_version,
                cancellation_reasons=codes,
            )
            _raise_delete_error(orders_table_name, error, log)
        log.warning(
            "Order changed while its delete was in flight; the order and its history stay for the retry",
            campaign_id=campaign_id,
            order_id=order_id,
            observed_version=observed_version,
            cancellation_reasons=codes,
        )
        raise AppError(
            ErrorCode.CONFLICT,
            f"Order {order_id} was fulfilled while its delete was in flight; "
            "nothing was deleted for it, re-read and retry",
        ) from error
    _raise_delete_error(orders_table_name, error, log)


def _delete_order_with_fulfillments_tx(
    campaign_id: str,
    order_id: str,
    observed_version: int,
    fulfillment_keys: List[Dict[str, str]],
    log: Any,
) -> None:
    orders_table_name = _table_name(tables.orders, "ORDERS_TABLE_NAME")
    fulfillments_table_name = _table_name(tables.order_fulfillments, "ORDER_FULFILLMENTS_TABLE_NAME")
    condition = _fulfillment_version_delete_condition(observed_version)

    transact_items: List[Dict[str, Any]] = [
        {"Delete": {"TableName": fulfillments_table_name, "Key": _serialize_map(child)}} for child in fulfillment_keys
    ]
    transact_items.append(
        {
            "Delete": {
                "TableName": orders_table_name,
                "Key": _serialize_map({"campaignId": campaign_id, "orderId": order_id}),
                "ConditionExpression": condition["ConditionExpression"],
                "ExpressionAttributeNames": condition["ExpressionAttributeNames"],
                "ExpressionAttributeValues": _serialize_map(condition["ExpressionAttributeValues"]),
            }
        }
    )

    try:
        get_dynamodb_client().transact_write_items(TransactItems=cast(Any, transact_items))
    except botocore.exceptions.ClientError as error:
        _handle_order_delete_tx_error(error, campaign_id, order_id, observed_version, orders_table_name, log)


def _fulfillment_version_delete_condition(expected_version: int) -> Dict[str, Any]:
    # Spelled locally instead of importing order_fulfillment_models to avoid pulling inventory/units into unrelated Lambdas' env closures (ADR-0003).
    placeholder = f"#{ORDER_FULFILLMENT_VERSION_ATTRIBUTE}"
    equality = f"{placeholder} = :expectedFulfillmentVersion"
    version_test = f"(attribute_not_exists({placeholder}) OR {equality})" if expected_version == 0 else equality
    return {
        "ConditionExpression": f"{version_test} AND attribute_exists(#orderId)",
        "ExpressionAttributeNames": {
            placeholder: ORDER_FULFILLMENT_VERSION_ATTRIBUTE,
            "#orderId": "orderId",
        },
        "ExpressionAttributeValues": {":expectedFulfillmentVersion": expected_version},
    }


def _order_fulfillment_version(order: Dict[str, Any]) -> int:
    raw = order.get(ORDER_FULFILLMENT_VERSION_ATTRIBUTE)
    return 0 if raw is None else int(raw)


def _read_order_for_delete(campaign_id: str, order_id: str) -> Optional[Dict[str, Any]]:
    response = tables.orders.get_item(
        Key={"campaignId": campaign_id, "orderId": order_id},
        ConsistentRead=True,
    )
    item = response.get("Item")
    return item if isinstance(item, dict) else None


def _delete_order_pinned(campaign_id: str, order_id: str, observed_version: int, log: Any) -> None:
    try:
        tables.orders.delete_item(
            Key={"campaignId": campaign_id, "orderId": order_id},
            **_fulfillment_version_delete_condition(observed_version),
        )
    except botocore.exceptions.ClientError as error:
        if error.response.get("Error", {}).get("Code", "") == "ConditionalCheckFailedException":
            log.warning(
                "Order changed while its delete was in flight; the order and its history stay for the retry",
                campaign_id=campaign_id,
                order_id=order_id,
                observed_version=observed_version,
            )
            raise AppError(
                ErrorCode.CONFLICT,
                f"Order {order_id} was fulfilled while its delete was in flight; "
                "nothing was deleted for it, re-read and retry",
            ) from error
        _raise_delete_error(_table_name(tables.orders, "ORDERS_TABLE_NAME"), error, log)


def delete_order_and_fulfillments(campaign_id: str, order_id: str, *, logger: Any = None) -> Tuple[bool, int]:
    log = logger if logger is not None else _default_logger
    order = _read_order_for_delete(campaign_id, order_id)
    if order is None:
        return False, 0

    fulfillment_keys = _query_order_fulfillment_keys_bounded(order_id)
    observed_version = _order_fulfillment_version(order)
    if not fulfillment_keys:
        _delete_order_pinned(campaign_id, order_id, observed_version, log)
        return True, 0

    _delete_order_with_fulfillments_tx(campaign_id, order_id, observed_version, fulfillment_keys, log)
    log.info("Deleted order and fulfillment history atomically", order_id=order_id, count=len(fulfillment_keys))
    return True, len(fulfillment_keys)


def fulfillment_keys_for_orders(order_ids: List[str]) -> List[Dict[str, str]]:
    keys: List[Dict[str, str]] = []
    for order_id in order_ids:
        items = query_all_items(
            tables.order_fulfillments,
            {
                "KeyConditionExpression": "pk = :pk",
                "ExpressionAttributeValues": {":pk": str(order_id)},
                "ConsistentRead": True,
            },
        )
        keys.extend(
            {"pk": str(item["pk"]), "sk": str(item["sk"])}
            for item in items
            if isinstance(item, dict) and item.get("pk") is not None and item.get("sk") is not None
        )
    return keys


def _table_name(table: Any, env_var: str) -> str:
    name = getattr(table, "name", None)
    if isinstance(name, str) and name:
        return name
    return str(get_required_env(env_var))


def _verify_order_keys_deleted(order_keys: List[Dict[str, Any]]) -> None:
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
    orders = _query_order_keys_for_campaign(campaign_id)
    if not orders:
        return 0

    log = logger if logger is not None else _default_logger
    deleted_count = 0
    for order in orders:
        order_deleted, _ = delete_order_and_fulfillments(str(order["campaignId"]), str(order["orderId"]), logger=log)
        if order_deleted:
            deleted_count += 1

    _verify_order_keys_deleted(orders)
    log.info("Deleted orders for campaign", campaign_id=campaign_id, count=deleted_count)
    return deleted_count


@with_error_handling(error_message="Failed to delete campaign orders")
def delete_campaign_orders(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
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
