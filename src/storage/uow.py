from __future__ import annotations

import copy
import hashlib
import json
import time
from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import ClientError

if TYPE_CHECKING:  # pragma: no cover
    from src.utils.dynamodb import ALL_TRANSIENT_ERROR_CODES, get_dynamodb_client
    from src.utils.errors import AppError, ErrorCode
else:  # pragma: no cover
    try:
        from utils.dynamodb import ALL_TRANSIENT_ERROR_CODES, get_dynamodb_client
        from utils.errors import AppError, ErrorCode
    except ModuleNotFoundError:
        from ..utils.dynamodb import ALL_TRANSIENT_ERROR_CODES, get_dynamodb_client
        from ..utils.errors import AppError, ErrorCode

MAX_TRANSACT_ITEMS = 90

_REASON_THROTTLING_CODES = frozenset(
    {
        "TransactionConflict",
        "ThrottlingError",
        "ProvisionedThroughputExceeded",
    }
)
_RECHECK_ERROR_CODES = frozenset({ErrorCode.CONFLICT, ErrorCode.RESOURCE_BUSY})

_serializer = TypeSerializer()
_deserializer = TypeDeserializer()


def _serialize_map(values: Mapping[str, Any]) -> dict[str, Any]:
    return {key: _serializer.serialize(value) for key, value in values.items()}


def _normalize_deserialized(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value.is_finite() and value == value.to_integral_value() else value
    if isinstance(value, dict):
        return {key: _normalize_deserialized(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalize_deserialized(item) for item in value]
    return value


def _deserialize_map(values: Mapping[str, Any]) -> dict[str, Any]:
    return {key: _normalize_deserialized(_deserializer.deserialize(value)) for key, value in values.items()}


def _attach_expressions(
    operation: dict[str, Any],
    *,
    condition_expression: str | None,
    expression_attribute_names: Mapping[str, str] | None,
    expression_attribute_values: Mapping[str, Any] | None,
) -> None:
    if condition_expression is not None:
        operation["ConditionExpression"] = condition_expression
    if expression_attribute_names:
        operation["ExpressionAttributeNames"] = dict(expression_attribute_names)
    if expression_attribute_values:
        operation["ExpressionAttributeValues"] = _serialize_map(expression_attribute_values)


def _default_dynamodb_client() -> Any:
    return get_dynamodb_client()


def _map_cancellation(
    reasons: Sequence[Mapping[str, Any]],
    conflict_subcode: str | None,
    conflict_message: str | None = None,
) -> AppError:
    codes = {str(reason.get("Code", "")) for reason in reasons}
    if codes & _REASON_THROTTLING_CODES:
        return AppError(ErrorCode.RESOURCE_BUSY, "Transaction conflicted with concurrent writes")
    if "ConditionalCheckFailed" in codes:
        details = {"subcode": conflict_subcode} if conflict_subcode else None
        return AppError(ErrorCode.CONFLICT, conflict_message or "Transaction condition failed", details=details)
    return AppError(ErrorCode.DATABASE_ERROR, "Transaction canceled")


def _map_client_error(
    exc: ClientError,
    conflict_subcode: str | None,
    conflict_message: str | None = None,
) -> AppError:
    response = exc.response
    code = response.get("Error", {}).get("Code", "")
    if code == "TransactionCanceledException":
        return _map_cancellation(response.get("CancellationReasons", []), conflict_subcode, conflict_message)
    if code in ALL_TRANSIENT_ERROR_CODES:
        return AppError(ErrorCode.RESOURCE_BUSY, "Database is temporarily busy")
    return AppError(ErrorCode.DATABASE_ERROR, "Database transaction failed")


class TransactUnitOfWork:
    def __init__(self, client: Any | None = None) -> None:
        self._client_override = client
        self._items: list[dict[str, Any]] = []

    @property
    def item_count(self) -> int:
        return len(self._items)

    def _client(self) -> Any:
        if self._client_override is not None:
            return self._client_override
        self._client_override = _default_dynamodb_client()
        return self._client_override

    def _append(self, action: str, operation: dict[str, Any]) -> None:
        if len(self._items) >= MAX_TRANSACT_ITEMS:
            raise AppError(
                ErrorCode.CONFLICT,
                f"Transaction exceeds limit of {MAX_TRANSACT_ITEMS} items",
                details={"subcode": "OPERATION_TOO_LARGE"},
            )
        self._items.append({action: operation})

    def put(
        self,
        table_name: str,
        item: Mapping[str, Any],
        *,
        condition_expression: str | None = None,
        expression_attribute_names: Mapping[str, str] | None = None,
        expression_attribute_values: Mapping[str, Any] | None = None,
    ) -> None:
        operation: dict[str, Any] = {"TableName": table_name, "Item": _serialize_map(item)}
        _attach_expressions(
            operation,
            condition_expression=condition_expression,
            expression_attribute_names=expression_attribute_names,
            expression_attribute_values=expression_attribute_values,
        )
        self._append("Put", operation)

    def update(
        self,
        table_name: str,
        key: Mapping[str, Any],
        update_expression: str,
        *,
        condition_expression: str | None = None,
        expression_attribute_names: Mapping[str, str] | None = None,
        expression_attribute_values: Mapping[str, Any] | None = None,
    ) -> None:
        operation: dict[str, Any] = {
            "TableName": table_name,
            "Key": _serialize_map(key),
            "UpdateExpression": update_expression,
        }
        _attach_expressions(
            operation,
            condition_expression=condition_expression,
            expression_attribute_names=expression_attribute_names,
            expression_attribute_values=expression_attribute_values,
        )
        self._append("Update", operation)

    def delete(
        self,
        table_name: str,
        key: Mapping[str, Any],
        *,
        condition_expression: str | None = None,
        expression_attribute_names: Mapping[str, str] | None = None,
        expression_attribute_values: Mapping[str, Any] | None = None,
    ) -> None:
        operation: dict[str, Any] = {"TableName": table_name, "Key": _serialize_map(key)}
        _attach_expressions(
            operation,
            condition_expression=condition_expression,
            expression_attribute_names=expression_attribute_names,
            expression_attribute_values=expression_attribute_values,
        )
        self._append("Delete", operation)

    def condition_check(
        self,
        table_name: str,
        key: Mapping[str, Any],
        condition_expression: str,
        *,
        expression_attribute_names: Mapping[str, str] | None = None,
        expression_attribute_values: Mapping[str, Any] | None = None,
    ) -> None:
        operation: dict[str, Any] = {"TableName": table_name, "Key": _serialize_map(key)}
        _attach_expressions(
            operation,
            condition_expression=condition_expression,
            expression_attribute_names=expression_attribute_names,
            expression_attribute_values=expression_attribute_values,
        )
        self._append("ConditionCheck", operation)

    def commit(self, *, conflict_subcode: str | None = None, conflict_message: str | None = None) -> None:
        if not self._items:
            return
        try:
            self._client().transact_write_items(TransactItems=self._items)
        except ClientError as exc:
            raise _map_client_error(exc, conflict_subcode, conflict_message) from exc


def expected_version_condition(expected_version: int) -> tuple[str, dict[str, Any]]:
    if isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 0:
        raise AppError(ErrorCode.INVALID_INPUT, "expected_version must be a non-negative integer")
    return ("version = :expected_version", {":expected_version": expected_version})


def request_fingerprint(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _idempotency_key(actor_id: str, op: str, scope: str) -> dict[str, str]:
    return {"pk": f"IDEM#{actor_id}#{op}#{scope}", "sk": "IDEM"}


class IdempotencyGuard:
    def __init__(
        self,
        table_name: str,
        *,
        ttl_seconds: int = 7 * 86400,
        client: Any | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._table_name = table_name
        self._ttl_seconds = ttl_seconds
        self._client_override = client
        self._clock = clock

    def _client(self) -> Any:
        if self._client_override is not None:
            return self._client_override
        self._client_override = _default_dynamodb_client()
        return self._client_override

    def check(self, *, actor_id: str, op: str, scope: str, payload: Any) -> tuple[str, dict[str, Any] | None]:
        fingerprint = request_fingerprint(payload)
        key = _idempotency_key(actor_id, op, scope)
        response = self._client().get_item(
            TableName=self._table_name,
            Key=_serialize_map(key),
            ConsistentRead=True,
        )
        raw_item = response.get("Item")
        if not raw_item:
            return fingerprint, None
        item = _deserialize_map(raw_item)
        if int(item.get("expiresAtEpoch", 0)) <= int(self._clock()):
            return fingerprint, None
        if item.get("requestFingerprint") != fingerprint:
            raise AppError(
                ErrorCode.INVALID_INPUT,
                "Idempotency key reused with different request payload",
                details={"subcode": "IDEMPOTENCY_CONFLICT"},
            )
        result_payload: dict[str, Any] = copy.deepcopy(item.get("resultPayload", {}))
        return fingerprint, result_payload

    def attach_put(
        self,
        uow: TransactUnitOfWork,
        *,
        actor_id: str,
        op: str,
        scope: str,
        fingerprint: str,
        result_payload: dict[str, Any],
    ) -> None:
        key = _idempotency_key(actor_id, op, scope)
        now_epoch = int(self._clock())
        item: dict[str, Any] = {
            **key,
            "status": "COMPLETED",
            "requestFingerprint": fingerprint,
            "resultPayload": result_payload,
            "expiresAtEpoch": now_epoch + self._ttl_seconds,
        }
        # Allow overwriting expired entries that DynamoDB TTL has not reaped yet.
        uow.put(
            self._table_name,
            item,
            condition_expression="attribute_not_exists(pk) OR expiresAtEpoch <= :now",
            expression_attribute_values={":now": now_epoch},
        )

    def check_or_prepare(
        self,
        uow: TransactUnitOfWork,
        *,
        actor_id: str,
        op: str,
        scope: str,
        payload: Any,
        result_payload: dict[str, Any],
    ) -> dict[str, Any] | None:
        fingerprint, replay = self.check(actor_id=actor_id, op=op, scope=scope, payload=payload)
        if replay is not None:
            return replay
        self.attach_put(
            uow,
            actor_id=actor_id,
            op=op,
            scope=scope,
            fingerprint=fingerprint,
            result_payload=result_payload,
        )
        return None

    def _commit_or_recheck(
        self,
        uow: TransactUnitOfWork,
        *,
        actor_id: str,
        op: str,
        scope: str,
        payload: Any,
        result_payload: dict[str, Any],
        conflict_subcode: str | None = None,
        conflict_message: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        try:
            uow.commit(conflict_subcode=conflict_subcode, conflict_message=conflict_message)
        except AppError as exc:
            if exc.error_code not in _RECHECK_ERROR_CODES:
                raise
            _, saved = self.check(actor_id=actor_id, op=op, scope=scope, payload=payload)
            if saved is not None:
                return copy.deepcopy(saved), True
            raise
        return copy.deepcopy(result_payload), False

    def commit_idempotent_with_status(
        self,
        uow: TransactUnitOfWork,
        *,
        actor_id: str,
        op: str,
        scope: str,
        payload: Any,
        result_payload: dict[str, Any],
        conflict_subcode: str | None = None,
        conflict_message: str | None = None,
        checked_fingerprint: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        if checked_fingerprint is not None:
            self.attach_put(
                uow,
                actor_id=actor_id,
                op=op,
                scope=scope,
                fingerprint=checked_fingerprint,
                result_payload=result_payload,
            )
        else:
            replay = self.check_or_prepare(
                uow,
                actor_id=actor_id,
                op=op,
                scope=scope,
                payload=payload,
                result_payload=result_payload,
            )
            if replay is not None:
                return copy.deepcopy(replay), True
        return self._commit_or_recheck(
            uow,
            actor_id=actor_id,
            op=op,
            scope=scope,
            payload=payload,
            result_payload=result_payload,
            conflict_subcode=conflict_subcode,
            conflict_message=conflict_message,
        )

    def commit_idempotent(
        self,
        uow: TransactUnitOfWork,
        *,
        actor_id: str,
        op: str,
        scope: str,
        payload: Any,
        result_payload: dict[str, Any],
        conflict_subcode: str | None = None,
        conflict_message: str | None = None,
        checked_fingerprint: str | None = None,
    ) -> dict[str, Any]:
        result, _ = self.commit_idempotent_with_status(
            uow,
            actor_id=actor_id,
            op=op,
            scope=scope,
            payload=payload,
            result_payload=result_payload,
            conflict_subcode=conflict_subcode,
            conflict_message=conflict_message,
            checked_fingerprint=checked_fingerprint,
        )
        return result
