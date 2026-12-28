"""Unit tests for the transactional write unit (``src.storage.uow``).

The unit's contract: writes queue as plain dicts in memory, commit as ONE
``TransactWriteItems`` call (all-or-nothing), and a failed condition or a
transaction conflict leaves a typed CONFLICT/RESOURCE_BUSY instead of a
half-applied mutation. Retry-safety rides on the idempotency marker: a replay
with the same payload returns the stored result, a replay with a different
payload is refused as CONFLICT.

Everything here runs against an injected mock client -- the seam the module
documents for tests -- except the default-client path, which is exercised
through a patched shared resource.
"""

import json
import time
from decimal import Decimal
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

from src.storage.uow import (
    _MAX_TRANSACTION_ITEMS,
    DEFAULT_MARKER_TTL_SECONDS,
    TransactUnitOfWork,
    _normalize_decimals,
    build_idempotency_key,
    check_idempotency_replay,
    compute_request_fingerprint,
    deserialize_item,
    serialize_item,
    serialize_value,
    version_condition,
)
from src.utils.boto import DEFAULT_BOTO_CONFIG
from src.utils.errors import AppError, ErrorCode


def _client_error(code: str, extra_response: Dict[str, Any] | None = None) -> ClientError:
    """Build the ClientError a failing ``transact_write_items`` would raise."""
    response: Dict[str, Any] = {"Error": {"Code": code, "Message": "test failure"}}
    if extra_response:
        response.update(extra_response)
    return ClientError(response, "TransactWriteItems")


def _canceled(reason_codes: List[str]) -> ClientError:
    """Build a TransactionCanceledException carrying the given per-operation reasons."""
    return _client_error(
        "TransactionCanceledException",
        {"CancellationReasons": [{"Code": code} for code in reason_codes]},
    )


def _unit_with_one_put() -> TransactUnitOfWork:
    unit = TransactUnitOfWork()
    unit.put("kernelworx-orders-v2-ue1-dev", {"orderId": "ORDER#1"})
    return unit


class TestSerialization:
    """Plain dicts at the boundary, DynamoDB wire format inside the batch."""

    def test_serialize_value_descriptors(self) -> None:
        assert serialize_value("x") == {"S": "x"}
        assert serialize_value(5) == {"N": "5"}
        assert serialize_value(None) == {"NULL": True}
        assert serialize_value(True) == {"BOOL": True}
        assert serialize_value(Decimal("10.50")) == {"N": "10.50"}

    def test_item_round_trip(self) -> None:
        item: Dict[str, Any] = {
            "pk": "ORDER#1",
            "count": 3,
            "active": True,
            "tags": ["a", "b"],
            "nested": {"x": 1},
            "note": None,
            "amount": Decimal("10.50"),
        }
        assert deserialize_item(serialize_item(item)) == item

    def test_empty_item(self) -> None:
        assert serialize_item({}) == {}
        assert deserialize_item({}) == {}


class TestFingerprintAndKey:
    """The replay-safety primitives."""

    def test_key_order_does_not_change_the_digest(self) -> None:
        assert compute_request_fingerprint({"a": 1, "b": 2}) == compute_request_fingerprint({"b": 2, "a": 1})

    def test_different_payloads_digest_differently(self) -> None:
        assert compute_request_fingerprint({"a": 1}) != compute_request_fingerprint({"a": 2})

    def test_non_json_native_values_stringify(self) -> None:
        """A Decimal money field fingerprints as its string form, never raising."""
        assert compute_request_fingerprint({"price": Decimal("10.50")}) == compute_request_fingerprint(
            {"price": "10.50"}
        )

    def test_digest_is_sha256_hex(self) -> None:
        assert len(compute_request_fingerprint({"a": 1})) == 64

    def test_marker_key_shape(self) -> None:
        assert build_idempotency_key("ACCOUNT#1", "checkout", "order-1") == {
            "pk": "IDEM#ACCOUNT#1#checkout#order-1",
            "sk": "IDEM",
        }


class TestCheckIdempotencyReplay:
    """The strongly-consistent marker read that makes a retry safe."""

    def _replay(self, item: Dict[str, Any] | None) -> Any:
        table = MagicMock()
        table.get_item.return_value = {} if item is None else {"Item": item}
        return check_idempotency_replay(
            table,
            actor_id="ACCOUNT#1",
            operation="checkout",
            scope="order-1",
            request_fingerprint="fp",
        )

    def test_new_write_returns_none(self) -> None:
        table = MagicMock()
        table.get_item.return_value = {}
        result = check_idempotency_replay(
            table,
            actor_id="ACCOUNT#1",
            operation="checkout",
            scope="order-1",
            request_fingerprint="fp",
        )
        assert result is None
        # The read is strongly consistent: a retry racing the original write
        # must see the marker the original committed.
        table.get_item.assert_called_once_with(
            Key=build_idempotency_key("ACCOUNT#1", "checkout", "order-1"), ConsistentRead=True
        )

    def test_replay_with_payload_returns_stored_result(self) -> None:
        item = {"requestFingerprint": "fp", "resultId": "R1", "resultPayload": {"orderId": "ORDER#1"}}
        assert self._replay(item) == {"orderId": "ORDER#1"}

    def test_replay_without_payload_returns_bare_result_id(self) -> None:
        item = {"requestFingerprint": "fp", "resultId": "R1"}
        assert self._replay(item) == {"resultId": "R1"}

    def test_replay_with_different_fingerprint_is_conflict(self) -> None:
        """The same key reused for different parameters is refused, never honored."""
        item = {"requestFingerprint": "other", "resultId": "R1"}
        with pytest.raises(AppError) as exc_info:
            self._replay(item)
        assert exc_info.value.error_code == ErrorCode.CONFLICT

    def test_replay_normalizes_decimal_payloads(self) -> None:
        """A Decimal money field never reaches the caller's json.dumps as a raw Decimal."""
        item = {
            "requestFingerprint": "fp",
            "resultId": "R1",
            "resultPayload": {
                "totalCents": Decimal("1000"),
                "fee": Decimal("1.50"),
                "lines": [{"subtotal": Decimal("2.25")}],
                "orderId": "ORDER#1",
            },
        }
        result = self._replay(item)
        assert result == {
            "totalCents": 1000,
            "fee": 1.5,
            "lines": [{"subtotal": 2.25}],
            "orderId": "ORDER#1",
        }
        # The Lambda runtime's serializer has no Decimal encoder: the
        # normalized payload must survive json.dumps untouched.
        assert json.dumps(result) is not None


class TestNormalizeDecimals:
    """Decimal leaves become JSON-native numbers at any container depth."""

    def test_whole_decimal_becomes_int(self) -> None:
        result = _normalize_decimals(Decimal("1000"))
        assert result == 1000
        assert isinstance(result, int)

    def test_fractional_decimal_becomes_float(self) -> None:
        result = _normalize_decimals(Decimal("1.50"))
        assert result == 1.5
        assert isinstance(result, float)

    def test_zero_and_negative_decimals_normalize(self) -> None:
        assert _normalize_decimals(Decimal("0")) == 0
        assert _normalize_decimals(Decimal("-2.50")) == -2.5

    def test_containers_are_walked(self) -> None:
        assert _normalize_decimals({"a": Decimal("1.5"), "b": [Decimal("2"), {"c": Decimal("2.25")}]}) == {
            "a": 1.5,
            "b": [2, {"c": 2.25}],
        }

    def test_non_decimal_values_pass_through(self) -> None:
        assert _normalize_decimals("ORDER#1") == "ORDER#1"
        assert _normalize_decimals(None) is None
        assert _normalize_decimals(42) == 42


class TestVersionCondition:
    """The optimistic-locking triple callers queue with."""

    def test_default_attribute(self) -> None:
        assert version_condition(7) == ("#v = :expectedVersion", {"#v": "version"}, {":expectedVersion": 7})

    def test_custom_attribute(self) -> None:
        condition, names, values = version_condition(3, attr_name="revision")
        assert condition == "#v = :expectedVersion"
        assert names == {"#v": "revision"}
        assert values == {":expectedVersion": 3}


class TestQueuedOperations:
    """put/update/delete/condition_check serialize at queue time; commit is a pure send."""

    def test_put_without_expressions(self) -> None:
        unit = TransactUnitOfWork()
        unit.put("T", {"pk": "a"})
        assert unit._items == [{"Put": {"TableName": "T", "Item": {"pk": {"S": "a"}}}}]

    def test_put_with_all_expression_clauses(self) -> None:
        unit = TransactUnitOfWork()
        unit.put(
            "T",
            {"pk": "a"},
            condition="attribute_not_exists(pk)",
            expr_names={"#n": "name"},
            expr_values={":v": Decimal("1.50")},
        )
        operation = unit._items[0]["Put"]
        assert operation["ConditionExpression"] == "attribute_not_exists(pk)"
        assert operation["ExpressionAttributeNames"] == {"#n": "name"}
        # Values are serialized at queue time, so the batch carries wire format end to end.
        assert operation["ExpressionAttributeValues"] == {":v": {"N": "1.50"}}

    def test_put_with_condition_only(self) -> None:
        unit = TransactUnitOfWork()
        unit.put("T", {"pk": "a"}, condition="attribute_exists(pk)")
        assert unit._items[0]["Put"]["ConditionExpression"] == "attribute_exists(pk)"
        assert "ExpressionAttributeNames" not in unit._items[0]["Put"]
        assert "ExpressionAttributeValues" not in unit._items[0]["Put"]

    def test_update_queues_key_and_expression(self) -> None:
        unit = TransactUnitOfWork()
        unit.update("T", {"pk": "a", "sk": "b"}, "SET #s = :s", expr_names={"#s": "status"}, expr_values={":s": "NEW"})
        assert unit._items == [
            {
                "Update": {
                    "TableName": "T",
                    "Key": {"pk": {"S": "a"}, "sk": {"S": "b"}},
                    "UpdateExpression": "SET #s = :s",
                    "ExpressionAttributeNames": {"#s": "status"},
                    "ExpressionAttributeValues": {":s": {"S": "NEW"}},
                }
            }
        ]

    def test_delete_queues_key(self) -> None:
        unit = TransactUnitOfWork()
        unit.delete("T", {"pk": "a"})
        assert unit._items == [{"Delete": {"TableName": "T", "Key": {"pk": {"S": "a"}}}}]

    def test_condition_check_queues_guard(self) -> None:
        unit = TransactUnitOfWork()
        unit.condition_check("T", {"pk": "a"}, "attribute_exists(pk)")
        assert unit._items == [
            {
                "ConditionCheck": {
                    "TableName": "T",
                    "Key": {"pk": {"S": "a"}},
                    "ConditionExpression": "attribute_exists(pk)",
                }
            }
        ]


class TestIdempotencyMarker:
    """The retry-safety row: first write to claim the key wins."""

    def test_marker_without_payload(self) -> None:
        unit = TransactUnitOfWork()
        unit.add_idempotency_marker(
            "kernelworx-idempotency-ue1-dev",
            actor_id="ACCOUNT#1",
            operation="checkout",
            scope="order-1",
            request_fingerprint="fp",
            result_id="R1",
        )
        operation = unit._items[0]["Put"]
        assert operation["TableName"] == "kernelworx-idempotency-ue1-dev"
        assert operation["ConditionExpression"] == "attribute_not_exists(pk)"
        item = deserialize_item(operation["Item"])
        assert item["pk"] == "IDEM#ACCOUNT#1#checkout#order-1"
        assert item["sk"] == "IDEM"
        assert item["requestFingerprint"] == "fp"
        assert item["resultId"] == "R1"
        assert "resultPayload" not in item

    def test_marker_with_payload(self) -> None:
        unit = TransactUnitOfWork()
        unit.add_idempotency_marker(
            "T",
            actor_id="ACCOUNT#1",
            operation="checkout",
            scope="order-1",
            request_fingerprint="fp",
            result_id="R1",
            result_payload={"orderId": "ORDER#1"},
        )
        item = deserialize_item(unit._items[0]["Put"]["Item"])
        assert item["resultPayload"] == {"orderId": "ORDER#1"}

    def test_marker_ttl_is_epoch_seconds(self) -> None:
        before = int(time.time())
        unit = TransactUnitOfWork()
        unit.add_idempotency_marker(
            "T",
            actor_id="ACCOUNT#1",
            operation="checkout",
            scope="order-1",
            request_fingerprint="fp",
            result_id="R1",
            ttl_seconds=60,
        )
        expires = deserialize_item(unit._items[0]["Put"]["Item"])["expiresAtEpoch"]
        assert before + 60 <= expires <= int(time.time()) + 60

    def test_default_ttl_is_one_week(self) -> None:
        assert DEFAULT_MARKER_TTL_SECONDS == 7 * 86400


class TestBatchSizeBounds:
    """TransactWriteItems' 1-100 operation bound is enforced before any AWS call."""

    def test_empty_unit_is_refused(self) -> None:
        unit = TransactUnitOfWork()
        client = MagicMock()
        with pytest.raises(AppError) as exc_info:
            unit.commit(client)
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
        assert "0" in exc_info.value.message
        client.transact_write_items.assert_not_called()

    def test_oversized_unit_is_refused(self) -> None:
        unit = TransactUnitOfWork()
        for index in range(_MAX_TRANSACTION_ITEMS + 1):
            unit.put("T", {"pk": f"a{index}"})
        client = MagicMock()
        with pytest.raises(AppError) as exc_info:
            unit.commit(client)
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
        assert str(_MAX_TRANSACTION_ITEMS + 1) in exc_info.value.message
        client.transact_write_items.assert_not_called()

    def test_exactly_at_the_bound_is_sent(self) -> None:
        unit = TransactUnitOfWork()
        for index in range(_MAX_TRANSACTION_ITEMS):
            unit.put("T", {"pk": f"a{index}"})
        client = MagicMock()
        unit.commit(client)
        assert client.transact_write_items.call_count == 1


class TestCommit:
    """One send, and every failure shape leaves the typed vocabulary."""

    def test_injected_client_receives_the_batch(self) -> None:
        unit = _unit_with_one_put()
        client = MagicMock()
        unit.commit(client)
        client.transact_write_items.assert_called_once_with(TransactItems=unit._items)

    def test_default_client_uses_plain_low_level_dynamodb_client(self) -> None:
        unit = _unit_with_one_put()
        client = MagicMock()
        with patch("src.storage.uow.boto3.client", return_value=client) as mock_client:
            unit.commit()
        mock_client.assert_called_once_with("dynamodb", endpoint_url=None, config=DEFAULT_BOTO_CONFIG)
        client.transact_write_items.assert_called_once_with(TransactItems=unit._items)

    def test_conditional_check_failure_is_conflict(self) -> None:
        unit = _unit_with_one_put()
        client = MagicMock()
        client.transact_write_items.side_effect = _client_error("ConditionalCheckFailedException")
        with pytest.raises(AppError) as exc_info:
            unit.commit(client, conflict_message="Row moved on")
        assert exc_info.value.error_code == ErrorCode.CONFLICT
        assert exc_info.value.message == "Row moved on"

    def test_transaction_conflict_is_retryable(self) -> None:
        unit = _unit_with_one_put()
        client = MagicMock()
        client.transact_write_items.side_effect = _canceled(["TransactionConflict"])
        with pytest.raises(AppError) as exc_info:
            unit.commit(client)
        assert exc_info.value.error_code == ErrorCode.RESOURCE_BUSY

    def test_throttling_is_retryable(self) -> None:
        unit = _unit_with_one_put()
        client = MagicMock()
        client.transact_write_items.side_effect = _client_error("ThrottlingException")
        with pytest.raises(AppError) as exc_info:
            unit.commit(client)
        assert exc_info.value.error_code == ErrorCode.RESOURCE_BUSY

    def test_anything_else_is_database_error(self) -> None:
        unit = _unit_with_one_put()
        client = MagicMock()
        client.transact_write_items.side_effect = _client_error("ValidationException")
        with pytest.raises(AppError) as exc_info:
            unit.commit(client)
        assert exc_info.value.error_code == ErrorCode.DATABASE_ERROR

    def test_cancellation_callback_sees_the_reasons_before_the_raise(self) -> None:
        """A conditional-conflict cancellation reports its reasons, then raises CONFLICT."""
        unit = _unit_with_one_put()
        client = MagicMock()
        error = _canceled(["ConditionalCheckFailed"])
        client.transact_write_items.side_effect = error
        callback = MagicMock()
        with pytest.raises(AppError) as exc_info:
            unit.commit(client, on_cancellation=callback)
        callback.assert_called_once_with(error.response["CancellationReasons"], error)
        assert exc_info.value.error_code == ErrorCode.CONFLICT

    def test_callback_is_silent_for_transient_cancellation(self) -> None:
        """A retryable cancellation is not a conflict: no callback, RESOURCE_BUSY."""
        unit = _unit_with_one_put()
        client = MagicMock()
        client.transact_write_items.side_effect = _canceled(["TransactionConflict"])
        callback = MagicMock()
        with pytest.raises(AppError) as exc_info:
            unit.commit(client, on_cancellation=callback)
        callback.assert_not_called()
        assert exc_info.value.error_code == ErrorCode.RESOURCE_BUSY

    def test_callback_is_silent_for_other_cancellation_reasons(self) -> None:
        """Reasons that are neither transient nor conditional are not reported either."""
        unit = _unit_with_one_put()
        client = MagicMock()
        client.transact_write_items.side_effect = _canceled(["ItemCollectionSizeLimitExceeded"])
        callback = MagicMock()
        with pytest.raises(AppError):
            unit.commit(client, on_cancellation=callback)
        callback.assert_not_called()

    def test_callback_is_silent_without_cancellation_reasons(self) -> None:
        """A bare cancellation carries no reasons: nothing to report, DATABASE_ERROR."""
        unit = _unit_with_one_put()
        client = MagicMock()
        client.transact_write_items.side_effect = _client_error("TransactionCanceledException")
        callback = MagicMock()
        with pytest.raises(AppError) as exc_info:
            unit.commit(client, on_cancellation=callback)
        callback.assert_not_called()
        assert exc_info.value.error_code == ErrorCode.DATABASE_ERROR

    def test_cancellation_without_callback_still_raises(self) -> None:
        unit = _unit_with_one_put()
        client = MagicMock()
        client.transact_write_items.side_effect = _canceled(["TransactionConflict"])
        with pytest.raises(AppError) as exc_info:
            unit.commit(client)
        assert exc_info.value.error_code == ErrorCode.RESOURCE_BUSY

    def test_classified_error_is_chained_from_the_client_error(self) -> None:
        """The typed error leaving commit remembers the wire failure that caused it."""
        unit = _unit_with_one_put()
        client = MagicMock()
        error = _canceled(["ConditionalCheckFailed"])
        client.transact_write_items.side_effect = error
        with pytest.raises(AppError) as exc_info:
            unit.commit(client, conflict_message="Row moved on")
        assert exc_info.value.__cause__ is error

    def test_raising_callback_error_wins(self) -> None:
        """The callback may raise; its error is what leaves commit."""
        unit = _unit_with_one_put()
        client = MagicMock()
        client.transact_write_items.side_effect = _canceled(["ConditionalCheckFailed"])

        def explode(reasons: List[Dict[str, Any]], error: ClientError) -> None:
            raise ValueError("reporting failed")

        with pytest.raises(ValueError, match="reporting failed"):
            unit.commit(client, on_cancellation=explode)

    def test_callback_is_not_called_for_non_cancellation_errors(self) -> None:
        unit = _unit_with_one_put()
        client = MagicMock()
        client.transact_write_items.side_effect = _client_error("ConditionalCheckFailedException")
        callback = MagicMock()
        with pytest.raises(AppError):
            unit.commit(client, on_cancellation=callback)
        callback.assert_not_called()
