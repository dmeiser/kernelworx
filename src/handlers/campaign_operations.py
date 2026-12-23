import time
from typing import TYPE_CHECKING, Any, Dict, List, NoReturn, Optional, Set, Tuple, cast

import botocore.exceptions
from boto3.dynamodb.types import TypeSerializer

try:  # pragma: no cover
    from utils import inventory_models, show_and_sell_finalization_models, show_and_sell_models, unit_campaign_models
    from utils.appsync_types import get_caller_id
    from utils.auth import require_profile_access
    from utils.dynamodb import batch_get_chunked, get_dynamodb_client, get_required_env, tables
    from utils.errors import AppError, ErrorCode
    from utils.ids import ensure_campaign_id
    from utils.logging import get_logger
    from utils.mutations import MAX_TRANSACTION_ACTIONS, classify_transaction_error, wire_key, wire_value
    from utils.pagination import query_all_items
    from utils.unit_deletion import DELETION_CLAIM_TTL_SECONDS, new_deletion_claim_token, release_unjoined_campaign_rows
except ModuleNotFoundError:  # pragma: no cover
    from ..utils import inventory_models, show_and_sell_finalization_models, show_and_sell_models, unit_campaign_models
    from ..utils.appsync_types import get_caller_id
    from ..utils.auth import require_profile_access
    from ..utils.dynamodb import batch_get_chunked, get_dynamodb_client, get_required_env, tables
    from ..utils.errors import AppError, ErrorCode
    from ..utils.ids import ensure_campaign_id
    from ..utils.logging import get_logger
    from ..utils.mutations import MAX_TRANSACTION_ACTIONS, classify_transaction_error, wire_key, wire_value
    from ..utils.pagination import query_all_items
    from ..utils.unit_deletion import (
        DELETION_CLAIM_TTL_SECONDS,
        new_deletion_claim_token,
        release_unjoined_campaign_rows,
    )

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


def _get_campaign_consistent(profile_id: str, campaign_id: str) -> Optional[Dict[str, Any]]:
    response = tables.campaigns.get_item(
        Key={"profileId": profile_id, "campaignId": campaign_id},
        ConsistentRead=True,
    )
    item = response.get("Item")
    return item if isinstance(item, dict) else None


def _query_order_keys_for_campaign(campaign_id: str) -> List[Dict[str, Any]]:
    orders: List[Dict[str, Any]] = query_all_items(
        tables.orders,
        {
            "KeyConditionExpression": "campaignId = :cid",
            "ExpressionAttributeValues": {":cid": campaign_id},
            "ProjectionExpression": "campaignId, orderId, fulfillmentVersion, unitCampaignId, unitId",
            "ConsistentRead": True,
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


def _is_unfulfilled_non_unit_order(order: Dict[str, Any]) -> bool:
    """True when no Unit link or fulfillment version exists on the Order row.

    Production writes to ``order_fulfillments`` either originate from a custody
    sale (which atomically sets ``unitId`` and ``unitCampaignId``) or run via
    ``fulfillIndividualOrderLine`` / ``reverseIndividualOrderFulfillment``
    (which require ``unitId`` and atomically increment ``fulfillmentVersion``).
    """
    return not order.get("unitCampaignId") and not order.get("unitId") and _order_fulfillment_version(order) == 0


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


def delete_order_and_fulfillments(
    campaign_id: str,
    order_id: str,
    *,
    order: Optional[Dict[str, Any]] = None,
    logger: Any = None,
) -> Tuple[bool, int]:
    log = logger if logger is not None else _default_logger
    resolved_order = order if order is not None else _read_order_for_delete(campaign_id, order_id)
    if resolved_order is None:
        return False, 0

    fulfillment_keys = _query_order_fulfillment_keys_bounded(order_id)
    observed_version = _order_fulfillment_version(resolved_order)
    try:
        if not fulfillment_keys:
            _delete_order_pinned(campaign_id, order_id, observed_version, log)
            return True, 0

        _delete_order_with_fulfillments_tx(campaign_id, order_id, observed_version, fulfillment_keys, log)
    except AppError as exc:
        if (
            order is not None
            and exc.error_code == ErrorCode.CONFLICT
            and _read_order_for_delete(campaign_id, order_id) is None
        ):
            return False, 0
        raise
    log.info("Deleted order and fulfillment history atomically", order_id=order_id, count=len(fulfillment_keys))
    return True, len(fulfillment_keys)


def delete_order_rows(orders: List[Dict[str, Any]], *, logger: Any = None) -> Tuple[int, int]:
    """Delete pinned/Unit orders first, then batch-delete unfulfilled non-Unit orders.

    Callers should pass strongly consistent order rows projecting ``campaignId``,
    ``orderId``, ``fulfillmentVersion``, ``unitCampaignId``, and ``unitId`` so
    pinned deletes skip redundant ``GetItem`` reads and unfulfilled non-Unit
    orders delete in 25-item ``BatchWriteItem`` chunks.
    """
    if not orders:
        return 0, 0

    log = logger if logger is not None else _default_logger
    batch_keys: List[Dict[str, Any]] = []
    pinned_orders: List[Dict[str, Any]] = []
    for order in orders:
        if _is_unfulfilled_non_unit_order(order):
            batch_keys.append({"campaignId": str(order["campaignId"]), "orderId": str(order["orderId"])})
        else:
            pinned_orders.append(order)

    deleted_count = 0
    fulfillments_deleted = 0
    for order in pinned_orders:
        order_deleted, fulfillment_records = delete_order_and_fulfillments(
            str(order["campaignId"]),
            str(order["orderId"]),
            order=order,
            logger=log,
        )
        fulfillments_deleted += fulfillment_records
        if order_deleted:
            deleted_count += 1

    if batch_keys:
        deleted_count += batch_delete_keys(tables.orders, batch_keys, ["campaignId", "orderId"], logger=log)

    return deleted_count, fulfillments_deleted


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
    deleted_count, _ = delete_order_rows(orders, logger=log)
    _verify_order_keys_deleted(orders)
    log.info("Deleted orders for campaign", campaign_id=campaign_id, count=deleted_count)
    return deleted_count


def _refuse_campaign_delete(reason: str) -> NoReturn:
    """Refuse the Campaign delete before any Order or membership row is removed."""
    raise AppError(ErrorCode.CONFLICT, f"Cannot delete this Campaign: {reason}")


def _total_candidate_scope_ids(candidates: List[Dict[str, Any]], campaign_id: str) -> Set[str]:
    """Unit Campaigns named by SHOW_AND_SELL_TOTAL candidates for this Scout Campaign."""
    scope_ids: Set[str] = set()
    for candidate in candidates:
        if str(candidate.get("sk") or "") != show_and_sell_finalization_models.SHOW_AND_SELL_TOTAL_SK:
            continue
        if str(candidate.get("campaignId")) == campaign_id and candidate.get("unitCampaignId"):
            scope_ids.add(str(candidate["unitCampaignId"]))
    return scope_ids


def _verified_memberships_for_campaign(
    campaign: Dict[str, Any], campaign_id: str, profile_id: str
) -> Tuple[List[Dict[str, Any]], Set[str]]:
    """Return the base-table membership rows for this Scout Campaign plus its Unit Campaign scope.

    Discovery uses ``campaignId-index`` plus the legacy ``Campaign.unitCampaignId``
    link, and every membership candidate is re-read strongly so an index lag can
    never turn an ACTIVE membership into an inert one. The index also carries
    ``SHOW_AND_SELL_TOTAL`` rows (they have ``campaignId``/``unitCampaignId``);
    those are not memberships, but their Unit Campaigns join the scope returned
    here so custody/total/event checks still run when the membership row is gone.
    """
    candidates = unit_campaign_models.list_memberships_for_campaign(campaign_id)
    legacy_unit_campaign_id = campaign.get("unitCampaignId")
    if legacy_unit_campaign_id and all(
        str(row.get("unitCampaignId")) != str(legacy_unit_campaign_id) for row in candidates
    ):
        legacy_row = unit_campaign_models.read_membership(str(legacy_unit_campaign_id), profile_id)
        if legacy_row is not None:
            candidates.append(legacy_row)

    verified: List[Dict[str, Any]] = []
    scope_ids = _total_candidate_scope_ids(candidates, campaign_id)
    seen: Set[Tuple[str, str]] = set()
    for candidate in candidates:
        if not _is_membership_candidate(candidate):
            continue
        verified_row = _verified_membership(candidate, campaign_id, profile_id, seen)
        if verified_row is not None:
            verified.append(verified_row)
            scope_ids.add(str(verified_row["unitCampaignId"]))
    return verified, scope_ids


def _is_membership_candidate(candidate: Dict[str, Any]) -> bool:
    candidate_sk = str(candidate.get("sk") or "")
    if candidate_sk == show_and_sell_finalization_models.SHOW_AND_SELL_TOTAL_SK:
        return False
    return candidate.get("sk") is None or candidate_sk.startswith(unit_campaign_models.MEMBERSHIP_SK_PREFIX)


def _verified_membership(
    candidate: Dict[str, Any], campaign_id: str, profile_id: str, seen: Set[Tuple[str, str]]
) -> Optional[Dict[str, Any]]:
    unit_campaign_id = str(candidate["unitCampaignId"])
    member_profile_id = str(candidate.get("profileId") or profile_id)
    identity = (unit_campaign_id, member_profile_id)
    if identity in seen:
        return None
    seen.add(identity)
    current = unit_campaign_models.read_membership(unit_campaign_id, member_profile_id)
    if current is None or str(current.get("campaignId")) != campaign_id:
        return None
    return dict(current)


def _assert_no_commitments_or_credit(campaign_id: str, profile_id: str, unit_campaign_ids: Set[str]) -> None:
    """Refuse while any ACTIVE commitment projection or finalized credit names this Campaign."""
    for commitment in show_and_sell_models.commitment_rows(profile_id):
        is_active = commitment.get(show_and_sell_models.STATUS_ATTRIBUTE) == show_and_sell_models.SIGNUP_ACTIVE
        if is_active and str(commitment.get(show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE)) in unit_campaign_ids:
            _refuse_campaign_delete("a Show & Sell signup or commitment record still references it.")
    if show_and_sell_finalization_models.campaign_credit_rows(campaign_id):
        _refuse_campaign_delete("finalized Show & Sell credit still references it.")


def _assert_no_event_work(campaign_id: str, profile_id: str, unit_campaign_id: str) -> None:
    """Refuse while any ACTIVE event signup or finalized work snapshot names this Scout Campaign."""
    for event in show_and_sell_models.list_campaign_events(unit_campaign_id):
        event_id = str(event[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
        for signup in show_and_sell_models.event_signup_rows(event_id):
            is_active = signup.get(show_and_sell_models.STATUS_ATTRIBUTE) == show_and_sell_models.SIGNUP_ACTIVE
            same_scout = signup.get(show_and_sell_models.PROFILE_ID_ATTRIBUTE) == profile_id
            same_campaign = signup.get(show_and_sell_models.CAMPAIGN_ID_ATTRIBUTE, campaign_id) == campaign_id
            if is_active and same_scout and same_campaign:
                _refuse_campaign_delete(f"Show & Sell signup on event {event_id} still references it.")
        for finalization in show_and_sell_finalization_models.finalization_rows(event_id):
            work_rows = show_and_sell_finalization_models.finalization_work_snapshot_rows(
                event_id, str(finalization[show_and_sell_finalization_models.FINALIZATION_ID_ATTRIBUTE])
            )
            if any(
                row.get(show_and_sell_finalization_models.CAMPAIGN_ID_ATTRIBUTE) == campaign_id for row in work_rows
            ):
                _refuse_campaign_delete(f"finalized Show & Sell work on event {event_id} still references it.")


def _assert_no_custody_or_totals(campaign_id: str, profile_id: str, unit_campaign_ids: Set[str]) -> None:
    """Refuse while With-Scout stock or a scoped credit total remains on any joined Unit Campaign."""
    for unit_campaign_id in sorted(unit_campaign_ids):
        for custody in inventory_models.campaign_custody_rows(unit_campaign_id, profile_id=profile_id):
            same_campaign = str(custody.get(inventory_models.CAMPAIGN_ID_ATTRIBUTE)) == campaign_id
            if same_campaign and int(custody.get(inventory_models.WITH_SCOUT_QTY) or 0) > 0:
                _refuse_campaign_delete(f"Scout still holds stock on Unit Campaign {unit_campaign_id}.")
        if show_and_sell_finalization_models.load_campaign_total(unit_campaign_id, campaign_id) is not None:
            _refuse_campaign_delete(f"a Show & Sell credit total still exists on Unit Campaign {unit_campaign_id}.")
        _assert_no_event_work(campaign_id, profile_id, unit_campaign_id)


def _assert_no_unit_orders_or_fulfillments(campaign_id: str) -> None:
    """Refuse while any Order or OrderFulfillment on this Campaign belongs to a Unit Campaign."""
    orders = query_all_items(
        tables.orders,
        {
            "KeyConditionExpression": "campaignId = :cid",
            "ExpressionAttributeValues": {":cid": campaign_id},
            "ProjectionExpression": "orderId, unitCampaignId, unitId, fulfillmentVersion",
            "ConsistentRead": True,
        },
    )
    for order in orders:
        if order.get("unitCampaignId"):
            _refuse_campaign_delete("a Unit-linked Order still references it.")
        if _is_unfulfilled_non_unit_order(order):
            continue
        order_id = str(order["orderId"])
        fulfillments = query_all_items(
            tables.order_fulfillments,
            {
                "KeyConditionExpression": "pk = :pk",
                "ExpressionAttributeValues": {":pk": order_id},
                "ProjectionExpression": "unitCampaignId",
                "ConsistentRead": True,
            },
        )
        if any(row.get("unitCampaignId") for row in fulfillments):
            _refuse_campaign_delete("a Unit-linked OrderFulfillment still references it.")


def _inert_membership_condition(campaign_id: str, membership: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "TableName": tables.unit_campaigns.table_name,
        "Key": wire_key({"pk": membership["pk"], "sk": membership["sk"]}),
        "ConditionExpression": "#status = :removed AND #version = :version AND #campaignId = :campaign_id",
        "ExpressionAttributeNames": {
            "#status": "status",
            "#version": "version",
            "#campaignId": "campaignId",
        },
        "ExpressionAttributeValues": {
            ":removed": wire_value(unit_campaign_models.MEMBERSHIP_STATUS_REMOVED),
            ":version": wire_value(int(membership["version"])),
            ":campaign_id": wire_value(campaign_id),
        },
    }


def _guard_condition(campaign_id: str, guard: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if guard is not None:
        return {
            "TableName": tables.unit_campaigns.table_name,
            "Key": wire_key(unit_campaign_models.guard_key(campaign_id)),
            "ConditionExpression": "attribute_not_exists(#active) AND #version = :guard_version",
            "ExpressionAttributeNames": {"#active": "activeUnitCampaignId", "#version": "membershipVersion"},
            "ExpressionAttributeValues": {
                ":guard_version": wire_value(int(guard.get("membershipVersion", 1))),
            },
        }
    return {
        "TableName": tables.unit_campaigns.table_name,
        "Key": wire_key(unit_campaign_models.guard_key(campaign_id)),
        "ConditionExpression": "attribute_not_exists(#pk)",
        "ExpressionAttributeNames": {"#pk": "pk"},
    }


def _campaign_claim_actions(
    campaign_id: str,
    profile_id: str,
    inert_memberships: List[Dict[str, Any]],
    guard: Optional[Dict[str, Any]],
    claim_token: str,
) -> List[Dict[str, Any]]:
    """Build Phase 1 TransactWriteItems: claim deletionPending while preserving membership/guard rows."""
    now_epoch = int(time.time())
    actions: List[Dict[str, Any]] = [
        {
            "Update": {
                "TableName": tables.campaigns.table_name,
                "Key": wire_key({"profileId": profile_id, "campaignId": campaign_id}),
                "UpdateExpression": "SET #deletionPending = :pending, #deletionPendingExpiresAt = :expiresAt",
                "ConditionExpression": (
                    "attribute_exists(#campaignId) "
                    "AND (attribute_not_exists(#deletionPending) "
                    "OR attribute_not_exists(#deletionPendingExpiresAt) "
                    "OR #deletionPendingExpiresAt < :nowEpoch)"
                ),
                "ExpressionAttributeNames": {
                    "#campaignId": "campaignId",
                    "#deletionPending": "deletionPending",
                    "#deletionPendingExpiresAt": "deletionPendingExpiresAt",
                },
                "ExpressionAttributeValues": {
                    ":pending": wire_value(claim_token),
                    ":expiresAt": wire_value(now_epoch + DELETION_CLAIM_TTL_SECONDS),
                    ":nowEpoch": wire_value(now_epoch),
                },
            }
        }
    ]
    for membership in inert_memberships:
        actions.append({"ConditionCheck": _inert_membership_condition(campaign_id, membership)})
    actions.append({"ConditionCheck": _guard_condition(campaign_id, guard)})
    return actions


def _inert_delete_actions(
    campaign_id: str,
    inert_memberships: List[Dict[str, Any]],
    guard: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Build Phase 3 TransactWriteItems: delete inert memberships and released guard after Orders are gone."""
    actions: List[Dict[str, Any]] = [
        {"Delete": _inert_membership_condition(campaign_id, membership)} for membership in inert_memberships
    ]
    if guard is not None:
        actions.append({"Delete": _guard_condition(campaign_id, guard)})
    return actions


def _execute_unit_transaction(actions: List[Dict[str, Any]], *, oversized_message: str) -> None:
    if len(actions) > MAX_TRANSACTION_ACTIONS:
        raise AppError(
            ErrorCode.CONFLICT,
            oversized_message,
            details={"subcode": ErrorCode.OPERATION_TOO_LARGE},
        )
    try:
        get_dynamodb_client().transact_write_items(TransactItems=actions)
    except botocore.exceptions.ClientError as exc:
        raise classify_transaction_error(exc, operation="deleteCampaign") from exc


def preflight_campaign_unit_dependencies(
    campaign: Dict[str, Any], campaign_id: str, profile_id: str
) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]], Set[str], str]:
    """Enforce impact doc §7.2 and claim ``deletionPending`` before any Order is deleted.

    Phase 1 preserves inert membership and guard rows (``ConditionCheck`` only) so
    that if Order deletion fails or times out, a retry still discovers the full
    Unit Campaign scope. Returns ``(inert_memberships, guard, unit_campaign_ids)``
    for Phase 3 cleanup after ``delete_orders_for_campaign`` completes.
    """
    guard = unit_campaign_models.read_membership_guard(campaign_id)
    active_unit_campaign_id = unit_campaign_models.guard_active_unit_campaign_id(guard)
    if active_unit_campaign_id is not None:
        _refuse_campaign_delete(f"Scout Campaign is joined to Unit Campaign {active_unit_campaign_id}.")

    memberships, discovered_scope_ids = _verified_memberships_for_campaign(campaign, campaign_id, profile_id)
    inert_memberships: List[Dict[str, Any]] = []
    unit_campaign_ids: Set[str] = set(discovered_scope_ids)
    for membership in memberships:
        unit_campaign_id = str(membership["unitCampaignId"])
        unit_campaign_ids.add(unit_campaign_id)
        if membership.get("status") != unit_campaign_models.MEMBERSHIP_STATUS_REMOVED:
            _refuse_campaign_delete(f"Scout Campaign is still active on Unit Campaign {unit_campaign_id}.")
        inert_memberships.append(membership)
    legacy_unit_campaign_id = campaign.get("unitCampaignId")
    if legacy_unit_campaign_id:
        unit_campaign_ids.add(str(legacy_unit_campaign_id))

    _assert_no_commitments_or_credit(campaign_id, profile_id, unit_campaign_ids)
    _assert_no_custody_or_totals(campaign_id, profile_id, unit_campaign_ids)
    _assert_no_unit_orders_or_fulfillments(campaign_id)

    claim_token = new_deletion_claim_token()
    claim_actions = _campaign_claim_actions(campaign_id, profile_id, inert_memberships, guard, claim_token)
    _execute_unit_transaction(
        claim_actions,
        oversized_message="This Campaign has too many inert Unit Campaign memberships to claim in one atomic write.",
    )
    return inert_memberships, guard, unit_campaign_ids, claim_token


def _cleanup_inert_unit_records(
    campaign_id: str,
    inert_memberships: List[Dict[str, Any]],
    guard: Optional[Dict[str, Any]],
) -> None:
    """Phase 3: re-check Unit orders after sweep, then delete inert membership + guard rows.

    Commitment, credit, custody, total, and event-work scans are skipped after
    Phase 1 claims ``deletionPending`` (which blocks ``joinUnitCampaign``)
    because those writes require an ACTIVE membership.
    ``_assert_no_unit_orders_or_fulfillments`` remains until ``createOrder`` /
    ``publicCreateOrder`` enforce ``deletionPending`` (WORK-663); after
    ``delete_orders_for_campaign`` completes this is a single empty query in the
    normal case.
    """
    _assert_no_unit_orders_or_fulfillments(campaign_id)
    cleanup_actions = _inert_delete_actions(campaign_id, inert_memberships, guard)
    if cleanup_actions:
        _execute_unit_transaction(
            cleanup_actions,
            oversized_message="This Campaign has too many inert Unit Campaign memberships to delete in one atomic write.",
        )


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

    consistent_campaign = _get_campaign_consistent(str(profile_id), db_campaign_id)
    if not consistent_campaign:
        raise AppError(ErrorCode.NOT_FOUND, f"Campaign {campaign_id_arg} not found")

    inert_memberships, guard, _unit_campaign_ids, claim_token = preflight_campaign_unit_dependencies(
        consistent_campaign, db_campaign_id, str(profile_id)
    )
    try:
        deleted_count = delete_orders_for_campaign(db_campaign_id)
        _cleanup_inert_unit_records(db_campaign_id, inert_memberships, guard)
    except Exception:
        release_unjoined_campaign_rows(
            str(profile_id),
            [{"campaignId": db_campaign_id}],
            claim_token=claim_token,
            allow_linked=True,
        )
        raise
    return {"deletedCount": deleted_count, "claimToken": claim_token}
