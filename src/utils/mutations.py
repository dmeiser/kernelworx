from __future__ import annotations

import hashlib
import json
import math
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Callable, Mapping, Optional, Sequence, cast

from botocore.exceptions import BotoCoreError, ClientError

from .dynamodb import get_dynamodb_client
from .dynamodb_errors import PER_ITEM_CONTENTION_CODES as PER_ITEM_CONTENTION_CODES
from .dynamodb_errors import PER_ITEM_THROTTLE_CODES as PER_ITEM_THROTTLE_CODES
from .dynamodb_errors import (
    RETRYABLE_TX_CANCEL_CODES,
    TOP_LEVEL_TX_CONTENTION_CODES,
    cancellation_codes,
    cancellation_reasons,
    is_transient_client_error,
)
from .errors import AppError, ErrorCode
from .logging import get_logger

if TYPE_CHECKING:  # pragma: no cover
    from mypy_boto3_dynamodb.client import DynamoDBClient

logger = get_logger(__name__)

MAX_TRANSACTION_ACTIONS: int = 90

_PK_MAX_BYTES = 1024

MARKER_TTL_SECONDS: int = 7 * 24 * 60 * 60

MARKER_TTL_ATTRIBUTE: str = "expiresAtEpoch"

MARKER_STATUS_IN_FLIGHT = "IN_FLIGHT"
MARKER_STATUS_COMPLETED = "COMPLETED"

MARKER_PUT_CONDITION: str = "attribute_not_exists(#pk)"
NEW_ITEM_PUT_CONDITION: str = "attribute_not_exists(#pk) AND attribute_not_exists(#sk)"
MARKER_GUARD_ATTRIBUTE: str = "pk"

MARKER_PK_PREFIX = "IDEM"
MARKER_SK_PREFIX = "IDEM"
BOOTSTRAP_SCOPE = "BOOTSTRAP"

_IDEMPOTENCY_KEY_MAX_CHARS = 128
_SCOPE_MAX_CHARS = 512

_MARKER_CORRUPT_MESSAGE = "Idempotency marker is unreadable; refusing to re-run the mutation."

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_KEY_SAFE = re.compile(r"^[A-Za-z0-9#:_\-.]+$")


def _canonical_scalar(value: Any) -> Optional[str]:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return json.dumps(value.strip())
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise TypeError(f"non-finite number in fingerprint input: {value!r}")
        if isinstance(value, float) and value.is_integer():
            return json.dumps(int(value))
        return json.dumps(value)
    if value is None:
        return "null"
    return None


def _canonical_mapping(value: Mapping[Any, Any], *, drop_none: bool) -> str:
    entries = sorted(((str(k), v) for k, v in value.items()), key=lambda entry: entry[0])
    parts = [
        f"{json.dumps(key)}:{_canonical_json(item, drop_none=drop_none)}"
        for key, item in entries
        if not (drop_none and item is None)
    ]
    if not parts:
        return "{}"
    return "{" + ",".join(parts) + "}"


def _canonical_json(value: Any, *, drop_none: bool) -> str:
    scalar = _canonical_scalar(value)
    if scalar is not None:
        return scalar
    if isinstance(value, Mapping):
        return _canonical_mapping(value, drop_none=drop_none)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(_canonical_json(item, drop_none=drop_none) for item in value) + "]"
    raise TypeError(f"unsupported value in fingerprint input: {type(value).__name__}")


def normalized_fingerprint(payload: Mapping[str, Any], *, drop_none: bool = False) -> str:
    try:
        canonical = _canonical_json(payload, drop_none=drop_none)
    except TypeError as exc:
        raise AppError(ErrorCode.INVALID_INPUT, "Request content cannot be fingerprinted") from exc
    return f"sha256:{hashlib.sha256(canonical.encode('utf-8')).hexdigest()}"


def _validate_idempotency_key(idempotency_key: str) -> str:
    if not isinstance(idempotency_key, str):
        raise AppError(ErrorCode.INVALID_INPUT, "idempotencyKey must be a string")
    key = idempotency_key.strip()
    if not key or len(key) > _IDEMPOTENCY_KEY_MAX_CHARS:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"idempotencyKey must be 1-{_IDEMPOTENCY_KEY_MAX_CHARS} characters after trimming",
        )
    if _CONTROL_CHARS.search(key) or not _KEY_SAFE.fullmatch(key):
        raise AppError(ErrorCode.INVALID_INPUT, "idempotencyKey contains unsupported characters")
    return key


def _validate_scope(scope: str) -> str:
    if not isinstance(scope, str):
        raise AppError(ErrorCode.INVALID_INPUT, "idempotency scope must be a string")
    value = scope.strip()
    if not value or len(value) > _SCOPE_MAX_CHARS:
        raise AppError(ErrorCode.INVALID_INPUT, "idempotency scope is missing or too long")
    if _CONTROL_CHARS.search(value) or not _KEY_SAFE.fullmatch(value):
        raise AppError(ErrorCode.INVALID_INPUT, "idempotency scope contains unsupported characters")
    return value


def _escape_key_segment(segment: str) -> str:
    return segment.replace("#", "%23")


def marker_partition_key(actor_id: str, operation: str, scope: str) -> str:
    pk = (
        f"{MARKER_PK_PREFIX}#{_escape_key_segment(_validate_scope(actor_id))}"
        f"#{_escape_key_segment(_validate_scope(operation))}"
        f"#{_escape_key_segment(_validate_scope(scope))}"
    )
    if len(pk.encode("utf-8")) > _PK_MAX_BYTES:
        raise AppError(ErrorCode.INVALID_INPUT, "idempotency marker key exceeds the partition-key size limit")
    return pk


def marker_sort_key(idempotency_key: str) -> str:
    return f"{MARKER_SK_PREFIX}#{_validate_idempotency_key(idempotency_key)}"


@dataclass(frozen=True)
class MarkerKeys:
    table_key: str
    table_name: str
    pk: str
    sk: str


@dataclass(frozen=True)
class MutationOutcome:
    replayed: bool
    result_id: Optional[str] = None
    result: Any = None


def marker_keys(
    *,
    table_key: str,
    table_name: str,
    actor_id: str,
    operation: str,
    scope: str,
    idempotency_key: str,
) -> MarkerKeys:
    return MarkerKeys(
        table_key=table_key,
        table_name=table_name,
        pk=marker_partition_key(actor_id, operation, scope),
        sk=marker_sort_key(idempotency_key),
    )


def marker_ttl_epoch(now_epoch: Optional[int] = None) -> int:
    base = now_epoch if now_epoch is not None else int(time.time())
    return base + MARKER_TTL_SECONDS


_EXPRESSION_ALIAS_PATTERN = re.compile(r"#[A-Za-z0-9_]+")


def _wire_scalar(value: Any) -> Optional[dict[str, Any]]:
    if isinstance(value, bool):
        return {"BOOL": value}
    if isinstance(value, (int, Decimal)):
        return {"N": str(value)}
    if isinstance(value, float):
        return {"N": repr(value)}
    if value is None:
        return {"NULL": True}
    return None


def wire_value(value: Any) -> dict[str, Any]:
    scalar = _wire_scalar(value)
    if scalar is not None:
        return scalar
    if isinstance(value, (set, frozenset)):
        return {"SS": sorted(str(member) for member in value)}
    if isinstance(value, (list, tuple)):
        return {"L": [wire_value(entry) for entry in value]}
    if isinstance(value, Mapping):
        return {"M": {str(name): wire_value(entry) for name, entry in value.items()}}
    return {"S": str(value)}


def wire_item(item: Mapping[str, Any]) -> dict[str, Any]:
    return {name: wire_value(value) for name, value in item.items()}


def wire_key(key: Mapping[str, Any]) -> dict[str, Any]:
    return wire_item(key)


def _register_expression_aliases(names: dict[str, str], expression: str) -> None:
    for token in _EXPRESSION_ALIAS_PATTERN.findall(expression):
        names.setdefault(token, token[1:])


def _build_update_expression(
    sets: Mapping[str, Any],
    removes: Sequence[str],
    names: dict[str, str],
    values: dict[str, Any],
    *,
    increment_version: bool,
    allow_none_as_remove: bool,
) -> str:
    set_parts: list[str] = []
    removed = list(removes)
    if increment_version:
        values[":one"] = 1
        set_parts.append("#version = #version + :one")
    for attribute, value in sets.items():
        if allow_none_as_remove and value is None:
            removed.append(attribute)
            continue
        names[f"#{attribute}"] = attribute
        values[f":{attribute}"] = value
        set_parts.append(f"#{attribute} = :{attribute}")
    parts: list[str] = []
    if set_parts:
        parts.append("SET " + ", ".join(set_parts))
    if removed:
        for attribute in removed:
            names[f"#{attribute}"] = attribute
        parts.append("REMOVE " + ", ".join(f"#{attribute}" for attribute in removed))
    return " ".join(parts)


def versioned_update_action(
    table_name: str,
    key: Mapping[str, Any],
    *,
    expected_version: int,
    sets: Optional[Mapping[str, Any]] = None,
    removes: Sequence[str] = (),
    extra_conditions: Sequence[tuple[str, str, Any]] = (),
    version_attribute: str = "version",
    increment_version: bool = False,
    allow_none_as_remove: bool = False,
) -> tuple[str, dict[str, Any]]:
    names: dict[str, str] = {"#version": version_attribute}
    values: dict[str, Any] = {":expectedVersion": expected_version}
    update_expression = _build_update_expression(
        sets or {},
        removes,
        names,
        values,
        increment_version=increment_version,
        allow_none_as_remove=allow_none_as_remove,
    )
    condition_parts = ["#version = :expectedVersion"]
    for placeholder, expression, value in extra_conditions:
        _register_expression_aliases(names, expression)
        values[placeholder] = value
        condition_parts.append(expression)
    return (
        "Update",
        {
            "TableName": table_name,
            "Key": wire_key(key),
            "UpdateExpression": update_expression,
            "ConditionExpression": " AND ".join(condition_parts),
            "ExpressionAttributeNames": names,
            "ExpressionAttributeValues": wire_item(values),
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def put_new_item_action(
    table_name: str,
    item: Mapping[str, Any],
    *,
    encoder: Callable[[Mapping[str, Any]], dict[str, Any]] = wire_item,
) -> tuple[str, dict[str, Any]]:
    return (
        "Put",
        {
            "TableName": table_name,
            "Item": encoder(item),
            "ConditionExpression": NEW_ITEM_PUT_CONDITION,
            "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def build_marker_item(
    keys: MarkerKeys,
    *,
    fingerprint: str,
    result_id: Optional[str] = None,
    status: str = MARKER_STATUS_IN_FLIGHT,
    now_epoch: Optional[int] = None,
    result_payload: Optional[str] = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "pk": {"S": keys.pk},
        "sk": {"S": keys.sk},
        "fingerprint": {"S": fingerprint},
        "status": {"S": status},
        MARKER_TTL_ATTRIBUTE: {"N": str(marker_ttl_epoch(now_epoch))},
    }
    if result_id is not None:
        item["resultId"] = {"S": result_id}
    if result_payload is not None:
        item["resultPayload"] = {"S": result_payload}
    return item


class WritePlan:
    def __init__(self, max_actions: int = MAX_TRANSACTION_ACTIONS) -> None:
        if max_actions < 1 or max_actions > MAX_TRANSACTION_ACTIONS:
            raise ValueError(f"max_actions must stay within the {MAX_TRANSACTION_ACTIONS}-action write budget")
        self._max_actions = max_actions
        self._items: list[dict[str, Any]] = []
        self._tables: set[str] = set()

    @property
    def action_count(self) -> int:
        return len(self._items)

    @property
    def max_actions(self) -> int:
        return self._max_actions

    @property
    def tables(self) -> frozenset[str]:
        return frozenset(self._tables)

    def add(self, action: str, item: Mapping[str, Any]) -> None:
        if action not in {"Put", "Update", "Delete", "ConditionCheck"}:
            raise AppError(ErrorCode.INVALID_INPUT, f"unsupported transaction action {action!r}")
        table = item.get("TableName")
        if not isinstance(table, str) or not table:
            raise AppError(ErrorCode.INVALID_INPUT, "transaction action is missing TableName")
        if action == "ConditionCheck" and not item.get("ConditionExpression"):
            raise AppError(ErrorCode.INVALID_INPUT, "a ConditionCheck must carry a ConditionExpression")
        if len(self._items) >= self._max_actions:
            logger.warning(
                "Write plan exceeds the transaction budget",
                table_name=table,
                action=action,
                planned_actions=len(self._items) + 1,
                max_actions=self._max_actions,
            )
            raise self.too_large_error(self._max_actions + 1)
        self._items.append({action: dict(item)})
        self._tables.add(table)

    def transact_items(self) -> list[dict[str, Any]]:
        return [dict(entry) for entry in self._items]

    @staticmethod
    def too_large_error(planned_actions: int) -> AppError:
        return AppError(
            ErrorCode.CONFLICT,
            ("This request is too large for one atomic write. Split it into smaller independent requests."),
            details={
                "subcode": ErrorCode.OPERATION_TOO_LARGE,
                "plannedActions": planned_actions,
                "maxActions": MAX_TRANSACTION_ACTIONS,
                "reduction": "Split the operation into independent requests that each fit the write budget.",
            },
        )


def _get_client() -> "DynamoDBClient":
    return get_dynamodb_client()


def _contention_or_conflict_batch_error(exc: ClientError, operation: str) -> AppError:
    retryable_reasons = [c for c in cancellation_codes(exc) if c in RETRYABLE_TX_CANCEL_CODES]
    if retryable_reasons:
        logger.warning(
            "Transaction cancelled by retryable contention",
            operation=operation,
            cancellation_reasons=retryable_reasons,
        )
        return AppError(ErrorCode.RESOURCE_BUSY, "Temporarily unable to write. Please retry.")
    logger.warning(
        "Transaction cancelled",
        operation=operation,
        cancellation_reasons=cancellation_codes(exc),
    )
    return AppError(
        ErrorCode.CONFLICT,
        "The resource changed underneath this request. Re-read and try again.",
        details={"subcode": "VERSION_MISMATCH"},
    )


def _is_oversize_validation_exception(exc: ClientError, code: str) -> bool:
    return code == "ValidationException" and _is_oversize_or_duplicate_transaction(exc)


def _oversize_or_duplicate_error(exc: ClientError, operation: str) -> AppError:
    logger.warning(
        "Transaction rejected as oversized or duplicated",
        operation=operation,
        error=str(exc),
    )
    return AppError(
        ErrorCode.CONFLICT,
        "This request is too large for one atomic write. Split it into smaller independent requests.",
        details={
            "subcode": ErrorCode.OPERATION_TOO_LARGE,
            "reduction": "Split the operation into independent requests that each fit the write budget.",
        },
    )


def _is_top_level_contention(exc: ClientError, code: str) -> bool:
    return code in TOP_LEVEL_TX_CONTENTION_CODES or is_transient_client_error(exc)


def classify_transaction_error(exc: BaseException, *, operation: str) -> AppError:
    if isinstance(exc, ClientError):
        code = exc.response.get("Error", {}).get("Code", "")
        if code in ("TransactionCanceledException", "ConditionalCheckFailedException"):
            return _contention_or_conflict_batch_error(exc, operation)
        if _is_oversize_validation_exception(exc, code):
            return _oversize_or_duplicate_error(exc, operation)
        if _is_top_level_contention(exc, code):
            logger.warning("Transaction blocked by in-flight activity", operation=operation, error_code=code)
            return AppError(ErrorCode.RESOURCE_BUSY, "Temporarily unable to write. Please retry.")
        logger.error("Transaction failed", operation=operation, error=str(exc), error_code=code)
        return AppError(ErrorCode.INTERNAL_ERROR, "Failed to save changes")
    if isinstance(exc, BotoCoreError):
        logger.warning("Transaction failed at the transport layer", operation=operation, error=str(exc))
        return AppError(ErrorCode.RESOURCE_BUSY, "Temporarily unable to write. Please retry.")
    logger.error("Transaction failed unexpectedly", operation=operation, error=str(exc))
    return AppError(ErrorCode.INTERNAL_ERROR, "Failed to save changes")


_OVERSIZE_OR_DUPLICATE_MARKERS = (
    "more than 100 items",
    "multiple operations on one item",
)


def _is_oversize_or_duplicate_transaction(exc: ClientError) -> bool:
    message = str(exc.response.get("Error", {}).get("Message", "")).lower()
    return any(marker in message for marker in _OVERSIZE_OR_DUPLICATE_MARKERS)


def _is_marker_put(action: Mapping[str, Any], keys: MarkerKeys) -> bool:
    put = action.get("Put")
    if not isinstance(put, dict):
        return False
    if put.get("TableName") != keys.table_name:
        return False
    condition = put.get("ConditionExpression")
    names = put.get("ExpressionAttributeNames")
    if condition != MARKER_PUT_CONDITION:
        return False
    if not isinstance(names, dict) or names.get("#pk") != MARKER_GUARD_ATTRIBUTE:
        return False
    item = put.get("Item")
    return isinstance(item, dict) and item.get("pk") == {"S": keys.pk} and item.get("sk") == {"S": keys.sk}


def _is_marker_condition_rejection(exc: BaseException) -> bool:
    if not isinstance(exc, ClientError):
        return False
    if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
        return False
    for reason in cancellation_reasons(exc):
        item = reason.get("Item")
        if not isinstance(item, dict):
            continue
        sk = item.get("sk")
        if (
            "fingerprint" in item
            and "status" in item
            and isinstance(sk, dict)
            and str(sk.get("S", "")).startswith(f"{MARKER_SK_PREFIX}#")
        ):
            return True
    return False


def _marker_from_item(item: Mapping[str, Any]) -> tuple[str, str, Optional[str], Optional[str]]:
    fingerprint = item.get("fingerprint")
    status = item.get("status")
    if not isinstance(fingerprint, dict) or not isinstance(fingerprint.get("S"), str):
        raise AppError(ErrorCode.INTERNAL_ERROR, _MARKER_CORRUPT_MESSAGE)
    if not isinstance(status, dict) or not isinstance(status.get("S"), str):
        raise AppError(ErrorCode.INTERNAL_ERROR, _MARKER_CORRUPT_MESSAGE)
    return (
        fingerprint["S"],
        status["S"],
        _string_attribute(item.get("resultId")),
        _string_attribute(item.get("resultPayload")),
    )


def _string_attribute(value: Any) -> Optional[str]:
    if isinstance(value, dict):
        text = value.get("S")
        if isinstance(text, str):
            return text
    return None


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _render_result_payload(builder: Optional[Callable[[], Any]], *, operation: str, keys: MarkerKeys) -> Optional[str]:
    if builder is None:
        return None
    try:
        return json.dumps(builder())
    except TypeError, ValueError:
        logger.warning(
            "Idempotency result payload could not be stored; replay will re-read",
            operation=operation,
            table_name=keys.table_name,
        )
        return None


class IdempotentMutationRunner:
    def __init__(self, client: Optional["DynamoDBClient"] = None) -> None:
        self._client = client

    def _get_client(self) -> "DynamoDBClient":
        return self._client if self._client is not None else _get_client()

    def load_marker(self, keys: MarkerKeys) -> Optional[dict[str, Any]]:
        try:
            response = self._get_client().get_item(
                TableName=keys.table_name,
                Key={"pk": {"S": keys.pk}, "sk": {"S": keys.sk}},
                ConsistentRead=True,
            )
        except (ClientError, BotoCoreError) as exc:
            raise classify_transaction_error(exc, operation="loadIdempotencyMarker") from exc
        item = response.get("Item")
        return item if isinstance(item, dict) else None

    def replay_or_reject(
        self,
        keys: MarkerKeys,
        fingerprint: str,
        *,
        operation: str,
        load_result: Optional[Callable[[str], Any]] = None,
    ) -> tuple[bool, Any]:
        marker = self.load_marker(keys)
        if marker is None:
            return (False, None)
        marker_fingerprint, status, result_id, result_payload = _marker_from_item(marker)
        if marker_fingerprint != fingerprint:
            logger.warning(
                "Idempotency key reused with different content",
                operation=operation,
                table_name=keys.table_name,
            )
            raise AppError(
                ErrorCode.INVALID_INPUT,
                "This idempotencyKey was already used with different request content.",
                details={"subcode": "IDEMPOTENCY_FINGERPRINT_MISMATCH"},
            )
        if status not in (MARKER_STATUS_COMPLETED, MARKER_STATUS_IN_FLIGHT):
            logger.error("Idempotency marker status is unknown", operation=operation, status=status)
            raise AppError(ErrorCode.INTERNAL_ERROR, _MARKER_CORRUPT_MESSAGE)
        return (
            True,
            self._replayed_result(
                keys,
                operation=operation,
                result_id=result_id,
                result_payload=result_payload,
                load_result=load_result,
            ),
        )

    def _replayed_result(
        self,
        keys: MarkerKeys,
        *,
        operation: str,
        result_id: Optional[str],
        result_payload: Optional[str],
        load_result: Optional[Callable[[str], Any]],
    ) -> Any:
        if result_payload is not None:
            try:
                return json.loads(result_payload)
            except ValueError:
                logger.error(
                    "Idempotency marker payload is unreadable", operation=operation, table_name=keys.table_name
                )
                raise AppError(ErrorCode.INTERNAL_ERROR, _MARKER_CORRUPT_MESSAGE) from None
        if load_result is None or result_id is None:
            logger.error(
                "Idempotency marker cannot be replayed",
                operation=operation,
                table_name=keys.table_name,
                has_result_id=result_id is not None,
                has_loader=load_result is not None,
            )
            raise AppError(ErrorCode.INTERNAL_ERROR, _MARKER_CORRUPT_MESSAGE)
        return load_result(result_id)

    def execute(
        self,
        keys: MarkerKeys,
        plan: WritePlan,
        *,
        operation: str,
        fingerprint: str,
        result_id: Optional[str] = None,
        load_result: Optional[Callable[[str], Any]] = None,
        result_payload: Optional[Callable[[], Any]] = None,
        backfill_marker: bool = True,
        skip_replay: bool = False,
    ) -> MutationOutcome:
        if not skip_replay:
            handled, replayed = self.replay_or_reject(keys, fingerprint, operation=operation, load_result=load_result)
            if handled:
                return MutationOutcome(replayed=True, result=replayed)
        items = _validated_execute_items(plan, keys)
        try:
            self._get_client().transact_write_items(TransactItems=cast(Any, items))
        except (ClientError, BotoCoreError) as exc:
            classified = classify_transaction_error(exc, operation=operation)
            if classified.error_code == ErrorCode.CONFLICT and _is_marker_condition_rejection(exc):
                handled, replayed = self.replay_or_reject(
                    keys, fingerprint, operation=operation, load_result=load_result
                )
                if handled:
                    return MutationOutcome(replayed=True, result=replayed)
                logger.warning("Idempotency marker raced", operation=operation, table_name=keys.table_name)
                raise AppError(
                    ErrorCode.RESOURCE_BUSY,
                    "An earlier attempt with this idempotencyKey is still finishing. Retry shortly.",
                    details={"subcode": "IDEMPOTENCY_KEY_RACE"},
                ) from exc
            raise classified from exc
        self._backfill_marker_result(
            keys,
            operation=operation,
            fingerprint=fingerprint,
            result_id=result_id,
            load_result=load_result,
            result_payload=result_payload,
            backfill_marker=backfill_marker,
        )
        return MutationOutcome(replayed=False, result_id=result_id)

    def _backfill_marker_result(
        self,
        keys: MarkerKeys,
        *,
        operation: str,
        fingerprint: str,
        result_id: Optional[str],
        load_result: Optional[Callable[[str], Any]],
        result_payload: Optional[Callable[[], Any]],
        backfill_marker: bool,
    ) -> None:
        if not (backfill_marker and result_id is not None):
            return
        try:
            self.complete_marker(
                keys,
                fingerprint=fingerprint,
                result_id=result_id,
                result_payload=_render_result_payload(result_payload, operation=operation, keys=keys),
            )
        except (AppError, ClientError, BotoCoreError) as exc:
            if load_result is None:
                raise
            logger.warning(
                "Idempotency result payload backfill failed after commit; replay falls back to result loader",
                operation=operation,
                table_name=keys.table_name,
                error_code=exc.error_code if isinstance(exc, AppError) else type(exc).__name__,
            )

    def stage_marker(
        self,
        plan: WritePlan,
        keys: MarkerKeys,
        *,
        fingerprint: str,
        result_id: str,
        result_payload: Optional[str] = None,
    ) -> None:
        if not isinstance(result_id, str) or not result_id.strip():
            raise AppError(ErrorCode.INVALID_INPUT, "an idempotency marker needs its result id before writing")
        plan.add(
            "Put",
            {
                "TableName": keys.table_name,
                "Item": build_marker_item(
                    keys,
                    fingerprint=fingerprint,
                    result_id=result_id,
                    status=MARKER_STATUS_COMPLETED,
                    result_payload=result_payload,
                ),
                "ConditionExpression": MARKER_PUT_CONDITION,
                "ExpressionAttributeNames": {"#pk": MARKER_GUARD_ATTRIBUTE},
                "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
            },
        )

    def complete_marker(
        self,
        keys: MarkerKeys,
        *,
        fingerprint: str,
        result_id: str,
        result_payload: Optional[str] = None,
    ) -> None:
        try:
            self._get_client().update_item(
                TableName=keys.table_name,
                Key={"pk": {"S": keys.pk}, "sk": {"S": keys.sk}},
                UpdateExpression=_marker_completion_expression(result_payload),
                ExpressionAttributeNames={
                    "#status": "status",
                    "#resultId": "resultId",
                    "#updatedAt": "updatedAt",
                    "#fingerprint": "fingerprint",
                    **({"#payload": "resultPayload"} if result_payload is not None else {}),
                },
                ExpressionAttributeValues={
                    ":completed": {"S": MARKER_STATUS_COMPLETED},
                    ":in_flight": {"S": MARKER_STATUS_IN_FLIGHT},
                    ":resultId": {"S": result_id},
                    ":now": {"S": utc_now_iso()},
                    ":fingerprint": {"S": fingerprint},
                    **({":payload": {"S": result_payload}} if result_payload is not None else {}),
                },
                ConditionExpression="#fingerprint = :fingerprint AND (#status = :in_flight OR #status = :completed)",
            )
        except (ClientError, BotoCoreError) as exc:
            raise classify_transaction_error(exc, operation="completeIdempotencyMarker") from exc


def _validated_execute_items(plan: WritePlan, keys: MarkerKeys) -> list[dict[str, Any]]:
    items = plan.transact_items()
    if not items:
        raise AppError(ErrorCode.INVALID_INPUT, "A mutation must stage at least one write action")
    if plan.action_count > MAX_TRANSACTION_ACTIONS:
        raise WritePlan.too_large_error(plan.action_count)
    if not _is_marker_put(items[0], keys):
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "the write plan must stage this mutation's conditional idempotency marker Put as its first action",
        )
    return items


def _marker_completion_expression(result_payload: Optional[str]) -> str:
    base = "SET #status = :completed, #resultId = :resultId, #updatedAt = :now"
    if result_payload is None:
        return base
    return base + ", #payload = :payload"
