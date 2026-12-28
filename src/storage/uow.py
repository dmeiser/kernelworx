"""
Single-transaction write unit for Lambda handlers.

A :class:`TransactUnitOfWork` collects DynamoDB writes in memory and sends
them as ONE ``TransactWriteItems`` call, so a multi-table write either lands
entirely or not at all, and a failed ``ConditionExpression`` anywhere in the
batch cancels the whole thing as a typed CONFLICT/RESOURCE_BUSY instead of a
half-applied mutation.

Money-adjacent writes that can be retried by the client carry an
``add_idempotency_marker``: the marker row (keyed
``IDEM#<actor>#<operation>#<scope>``) stores a SHA-256 fingerprint of the
request payload, so a replay with the SAME payload returns the stored result
and a replay with a DIFFERENT payload is refused as CONFLICT -- a retried
checkout can never silently apply two different orders under one key.

Items are plain Python dicts at the boundary and DynamoDB wire format inside
the batch: :func:`serialize_item` converts at queue time, and
:func:`deserialize_item` is the inverse for callers reading raw client
responses.
"""

import hashlib
import json
import os
import time
from decimal import Decimal
from typing import Any, Callable, Optional, cast

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import ClientError

# Handle both Lambda (absolute) and unit test (relative) imports
try:  # pragma: no cover
    from utils.boto import DEFAULT_BOTO_CONFIG
    from utils.dynamodb_errors import (
        TRANSACTION_CANCELED_CODE,
        classify_dynamodb_error,
        extract_cancellation_reasons,
    )
    from utils.errors import AppError, ErrorCode
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.boto import DEFAULT_BOTO_CONFIG
    from ..utils.dynamodb_errors import (
        TRANSACTION_CANCELED_CODE,
        classify_dynamodb_error,
        extract_cancellation_reasons,
    )
    from ..utils.errors import AppError, ErrorCode

# A cancellation callback receives the raw per-operation reasons and the
# ClientError itself; it may raise (its error wins) or return (the classified
# error is raised regardless), so the caller decides how to surface it.
CancellationHandler = Callable[[list[dict[str, Any]], ClientError], None]

# TransactWriteItems' hard bound on operations per transaction.
_MAX_TRANSACTION_ITEMS = 100

# Idempotency markers are reclamation-only state: the request fingerprint
# comparison is what makes a replay safe, and the TTL just keeps the marker
# table from growing forever (a week covers any realistic client retry window).
DEFAULT_MARKER_TTL_SECONDS = 7 * 86400

_SERIALIZER = TypeSerializer()
_DESERIALIZER = TypeDeserializer()


def serialize_value(value: Any) -> dict[str, Any]:
    """Convert one plain Python value to its DynamoDB wire-format descriptor."""
    return cast(dict[str, Any], _SERIALIZER.serialize(value))


def serialize_item(item: dict[str, Any]) -> dict[str, Any]:
    """Convert a whole plain Python item to DynamoDB wire format."""
    return {key: serialize_value(value) for key, value in item.items()}


def deserialize_item(raw_item: dict[str, Any]) -> dict[str, Any]:
    """Convert a whole DynamoDB wire-format item back to plain Python values.

    The deserializer converts one attribute descriptor at a time, so the item
    is walked attribute by attribute -- the exact inverse of
    :func:`serialize_item`, including an empty item.
    """
    return {key: _DESERIALIZER.deserialize(value) for key, value in raw_item.items()}


def compute_request_fingerprint(payload: Any) -> str:
    """SHA-256 hex digest of the payload's canonical JSON form.

    Canonical means sorted keys and no insignificant whitespace, so two
    structurally equal payloads produce the same digest regardless of the
    key order they arrived in; ``default=str`` stringifies non-JSON-native
    values (a Decimal money field, a datetime) instead of raising.
    """
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


def build_idempotency_key(actor_id: str, operation: str, scope: str) -> dict[str, str]:
    """The base-table key of one actor's idempotency marker for an operation scope.

    The actor is the partition key's leading segment, so every marker one actor
    can ever hold shares a partition (one query per actor, no scatter); the
    operation and scope distinguish retries of DIFFERENT writes by the same
    actor, which must not collide.
    """
    return {"pk": f"IDEM#{actor_id}#{operation}#{scope}", "sk": "IDEM"}


def _decimal_to_number(value: Decimal) -> int | float:
    """Convert a single Decimal leaf to int when whole, else float."""
    return int(value) if value == value.to_integral_value() else float(value)


def _normalize_dict(mapping: dict[Any, Any]) -> dict[Any, Any]:
    """Recursively normalize Decimal values in a dictionary."""
    return {key: _normalize_decimals(item) for key, item in mapping.items()}


def _normalize_decimals(value: Any) -> Any:
    """Convert Decimal leaves to JSON-native numbers, walking dicts and lists.

    A replayed marker payload is handed back to the caller's JSON serializer,
    and the Lambda runtime's ``json.dumps`` has no Decimal encoder: a whole
    Decimal becomes an ``int``, a fractional one becomes a ``float``, and every
    container is walked so a Decimal at any depth is converted. Values that are
    not Decimals pass through unchanged.
    """
    if isinstance(value, Decimal):
        return _decimal_to_number(value)
    if isinstance(value, dict):
        return _normalize_dict(value)
    if isinstance(value, list):
        return [_normalize_decimals(item) for item in value]
    return value


def check_idempotency_replay(
    table: Any,
    *,
    actor_id: str,
    operation: str,
    scope: str,
    request_fingerprint: str,
) -> Optional[dict[str, Any]]:
    """Read a prior marker for this key, or None when the write is new.

    The read is strongly consistent: a retry that races the original write
    must see the marker the original committed, or the replay would apply the
    operation twice. A marker under a DIFFERENT request fingerprint is the
    same idempotency key reused for different parameters -- refused as
    CONFLICT, never silently honored. A stored marker returns its result
    payload -- normalized so a Decimal money field never reaches the caller's
    ``json.dumps`` as a raw Decimal -- and the bare result id otherwise.
    """
    key = build_idempotency_key(actor_id, operation, scope)
    response = table.get_item(Key=key, ConsistentRead=True)
    item = response.get("Item")
    if item is None:
        return None
    if item.get("requestFingerprint") != request_fingerprint:
        raise AppError(ErrorCode.CONFLICT, "Idempotency key reused with different parameters")
    payload = item.get("resultPayload")
    if isinstance(payload, dict):
        return cast(dict[str, Any], _normalize_decimals(payload))
    return {"resultId": item.get("resultId")}


def version_condition(
    expected_version: int, *, attr_name: str = "version"
) -> tuple[str, dict[str, str], dict[str, Any]]:
    """The (condition, names, values) triple for an optimistic-locking version check.

    Callers queue the write with this condition and the matching expression
    fragments; a row whose version moved since the read fails the condition
    and the whole transaction cancels as CONFLICT rather than overwriting the
    concurrent writer.
    """
    return ("#v = :expectedVersion", {"#v": attr_name}, {":expectedVersion": expected_version})


def _apply_expressions(
    operation: dict[str, Any],
    condition: Optional[str],
    expr_names: Optional[dict[str, str]],
    expr_values: Optional[dict[str, Any]],
) -> None:
    """Attach the optional condition/name/value clauses to one queued operation.

    Expression values are serialized here, at queue time, so the batch carries
    wire format end to end and commit() is a pure send.
    """
    if condition is not None:
        operation["ConditionExpression"] = condition
    if expr_names is not None:
        operation["ExpressionAttributeNames"] = expr_names
    if expr_values is not None:
        operation["ExpressionAttributeValues"] = serialize_item(expr_values)


def _default_client() -> Any:
    """Return a plain low-level DynamoDB client (no resource auto-serializer hooks).

    ``get_dynamodb_resource().meta.client`` carries the resource's item
    auto-serialization transforms, which double-serialize wire-format dicts
    already produced by :func:`serialize_item`. The shared ``DEFAULT_BOTO_CONFIG``
    bounds the socket (SHOULD-2) so a hung peer fails fast.
    """
    return boto3.client("dynamodb", endpoint_url=os.getenv("DYNAMODB_ENDPOINT"), config=DEFAULT_BOTO_CONFIG)


# The cancellation reason codes that mean "the same call may well succeed
# later": a cancellation carrying any of them is retryable, never a caller-side
# conflict worth reporting through the cancellation callback.
_TRANSIENT_CANCELLATION_REASON_CODES = frozenset(
    {"TransactionConflict", "ThrottlingError", "ProvisionedThroughputExceeded"}
)

# The reason code DynamoDB reports when an operation's ConditionExpression
# failed inside the transaction -- the one cancellation shape the reporting
# callback should see: a real conflict the caller can act on.
_CONFLICT_CANCELLATION_REASON_CODE = "ConditionalCheckFailed"


def _cancellation_is_conditional_conflict(reasons: list[dict[str, Any]]) -> bool:
    """True when a cancellation's reasons report a caller-side conditional conflict.

    The callback only fires for the one cancellation shape worth reporting:
    the reasons must be present, carry no transient code (a retryable
    cancellation is not a conflict), and include at least one
    ``ConditionalCheckFailed``.
    """
    codes = [str(reason.get("Code", "")) for reason in reasons]
    if not codes:
        return False
    if any(code in _TRANSIENT_CANCELLATION_REASON_CODES for code in codes):
        return False
    return _CONFLICT_CANCELLATION_REASON_CODE in codes


class TransactUnitOfWork:
    """Batches DynamoDB writes into one all-or-nothing TransactWriteItems call.

    Queue operations with :meth:`put`/:meth:`update`/:meth:`delete`/
    :meth:`condition_check` (and :meth:`add_idempotency_marker` for the
    retry-safety row), then :meth:`commit`. The unit is single-use in
    practice: commit() sends whatever is queued and does not clear it.
    """

    def __init__(self) -> None:
        self._items: list[dict[str, Any]] = []

    def put(
        self,
        table_name: str,
        item: dict[str, Any],
        *,
        condition: Optional[str] = None,
        expr_names: Optional[dict[str, str]] = None,
        expr_values: Optional[dict[str, Any]] = None,
    ) -> None:
        """Queue a PutItem of ``item`` (plain Python) into the transaction."""
        operation: dict[str, Any] = {"TableName": table_name, "Item": serialize_item(item)}
        _apply_expressions(operation, condition, expr_names, expr_values)
        self._items.append({"Put": operation})

    def update(
        self,
        table_name: str,
        key: dict[str, Any],
        update_expression: str,
        *,
        condition: Optional[str] = None,
        expr_names: Optional[dict[str, str]] = None,
        expr_values: Optional[dict[str, Any]] = None,
    ) -> None:
        """Queue an UpdateItem of ``key`` with ``update_expression``."""
        operation: dict[str, Any] = {
            "TableName": table_name,
            "Key": serialize_item(key),
            "UpdateExpression": update_expression,
        }
        _apply_expressions(operation, condition, expr_names, expr_values)
        self._items.append({"Update": operation})

    def delete(
        self,
        table_name: str,
        key: dict[str, Any],
        *,
        condition: Optional[str] = None,
        expr_names: Optional[dict[str, str]] = None,
        expr_values: Optional[dict[str, Any]] = None,
    ) -> None:
        """Queue a DeleteItem of ``key``."""
        operation: dict[str, Any] = {"TableName": table_name, "Key": serialize_item(key)}
        _apply_expressions(operation, condition, expr_names, expr_values)
        self._items.append({"Delete": operation})

    def condition_check(
        self,
        table_name: str,
        key: dict[str, Any],
        condition: str,
        *,
        expr_names: Optional[dict[str, str]] = None,
        expr_values: Optional[dict[str, Any]] = None,
    ) -> None:
        """Queue a read-only existence/condition probe; a failed condition cancels all.

        This is the transaction's guard step: queue it FIRST and every write
        queued after it only lands if the probe passes.
        """
        operation: dict[str, Any] = {"TableName": table_name, "Key": serialize_item(key)}
        _apply_expressions(operation, condition, expr_names, expr_values)
        self._items.append({"ConditionCheck": operation})

    def add_idempotency_marker(
        self,
        table_name: str,
        *,
        actor_id: str,
        operation: str,
        scope: str,
        request_fingerprint: str,
        result_id: str,
        result_payload: Optional[dict[str, Any]] = None,
        ttl_seconds: int = DEFAULT_MARKER_TTL_SECONDS,
    ) -> None:
        """Queue the idempotency marker row for one committed result.

        The put is conditioned on ``attribute_not_exists(pk)``: the first write
        to claim the key wins, and a concurrent duplicate cancels the whole
        transaction as CONFLICT instead of double-applying. The TTL attribute
        is epoch seconds, so DynamoDB's TTL reclamation deletes the marker
        once the retry window has passed.
        """
        key = build_idempotency_key(actor_id, operation, scope)
        item: dict[str, Any] = {
            "pk": key["pk"],
            "sk": key["sk"],
            "requestFingerprint": request_fingerprint,
            "resultId": result_id,
            "expiresAtEpoch": int(time.time()) + ttl_seconds,
        }
        if result_payload is not None:
            item["resultPayload"] = result_payload
        self.put(table_name, item, condition="attribute_not_exists(pk)")

    def _validate_batch_size(self) -> None:
        """Enforce TransactWriteItems' 1-100 operation bound before the call."""
        if not 1 <= len(self._items) <= _MAX_TRANSACTION_ITEMS:
            raise AppError(
                ErrorCode.INVALID_INPUT,
                f"A transaction must carry 1-{_MAX_TRANSACTION_ITEMS} operations; this unit has {len(self._items)}.",
            )

    def _translate_failure(
        self,
        error: ClientError,
        on_cancellation: Optional[CancellationHandler],
        conflict_message: str,
    ) -> None:
        """Hand the caller the cancellation reasons, then raise the typed error.

        The callback runs BEFORE the raise, and only for a cancellation whose
        reasons report a caller-side conditional conflict: present reasons, no
        transient code, at least one ``ConditionalCheckFailed`` (see
        :func:`_cancellation_is_conditional_conflict`). Whether the callback
        returns or raises, the classified error is what leaves this method (a
        raising callback's error wins), chained from the original ClientError.
        """
        code = str(error.response.get("Error", {}).get("Code", ""))
        if code == TRANSACTION_CANCELED_CODE and on_cancellation is not None:
            reasons = extract_cancellation_reasons(error)
            if _cancellation_is_conditional_conflict(reasons):
                on_cancellation(reasons, error)
        raise classify_dynamodb_error(error, conflict_message=conflict_message) from error

    def commit(
        self,
        client: Any = None,
        *,
        on_cancellation: Optional[CancellationHandler] = None,
        conflict_message: str = "Concurrent modification conflict",
    ) -> None:
        """Send every queued write as one TransactWriteItems call.

        Without ``client`` the shared resource's client is used (the Lambda
        default); tests and multi-account paths inject one. A failed
        ConditionExpression anywhere cancels the batch as CONFLICT; a
        transaction conflict or throttling is the retryable RESOURCE_BUSY;
        anything else is DATABASE_ERROR. An empty or oversized batch is
        refused as INVALID_INPUT before any AWS call.
        """
        self._validate_batch_size()
        target = client if client is not None else _default_client()
        try:
            target.transact_write_items(TransactItems=self._items)
        except ClientError as error:
            self._translate_failure(error, on_cancellation, conflict_message)
