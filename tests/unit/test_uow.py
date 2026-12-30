from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from src.storage.uow import (
    MAX_TRANSACT_ITEMS,
    IdempotencyGuard,
    TransactUnitOfWork,
    expected_version_condition,
    request_fingerprint,
)
from src.utils.errors import AppError, ErrorCode


def _client_error(code: str, reasons: list[dict[str, Any]] | None = None) -> ClientError:
    payload: dict[str, Any] = {"Error": {"Code": code, "Message": "boom"}}
    if reasons is not None:
        payload["CancellationReasons"] = reasons
    return ClientError(payload, "TransactWriteItems")


class TestTransactUnitOfWork:
    def test_operations_and_commit(self) -> None:
        client = MagicMock()
        uow = TransactUnitOfWork(client=client)
        assert uow.item_count == 0
        uow.put(
            "t",
            {"pk": "A", "qty": 2},
            condition_expression="attribute_not_exists(#pk)",
            expression_attribute_names={"#pk": "pk"},
            expression_attribute_values={":zero": 0},
        )
        uow.update(
            "t",
            {"pk": "A"},
            "SET qty = :q",
            condition_expression="qty = :old",
            expression_attribute_names={"#q": "qty"},
            expression_attribute_values={":q": 3, ":old": 2},
        )
        uow.delete(
            "t",
            {"pk": "A"},
            condition_expression="attribute_exists(pk)",
        )
        uow.condition_check(
            "t",
            {"pk": "B"},
            "version = :v",
            expression_attribute_names={"#v": "version"},
            expression_attribute_values={":v": 1},
        )
        assert uow.item_count == 4
        uow.commit()
        client.transact_write_items.assert_called_once()
        transact_items = client.transact_write_items.call_args.kwargs["TransactItems"]
        assert len(transact_items) == 4
        assert transact_items[0]["Put"]["Item"] == {"pk": {"S": "A"}, "qty": {"N": "2"}}
        assert transact_items[1]["Update"]["Key"] == {"pk": {"S": "A"}}
        assert transact_items[2]["Delete"]["ConditionExpression"] == "attribute_exists(pk)"
        assert transact_items[3]["ConditionCheck"]["ExpressionAttributeValues"] == {":v": {"N": "1"}}

    def test_empty_commit_is_noop(self) -> None:
        client = MagicMock()
        uow = TransactUnitOfWork(client=client)
        uow.commit()
        client.transact_write_items.assert_not_called()

    def test_lazy_default_client(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake_client = MagicMock()
        mock_get_client = MagicMock(return_value=fake_client)
        monkeypatch.setattr("src.storage.uow.get_dynamodb_client", mock_get_client)
        uow = TransactUnitOfWork()
        uow.put("t", {"pk": "A"})
        uow.commit()
        mock_get_client.assert_called_once_with()
        fake_client.transact_write_items.assert_called_once()

    def test_enforces_max_transact_items(self) -> None:
        client = MagicMock()
        uow = TransactUnitOfWork(client=client)
        for index in range(MAX_TRANSACT_ITEMS):
            uow.put("t", {"pk": str(index)})
        with pytest.raises(AppError) as exc:
            uow.put("t", {"pk": "overflow"})
        assert exc.value.error_code == ErrorCode.CONFLICT
        assert exc.value.details == {"subcode": "OPERATION_TOO_LARGE"}
        client.transact_write_items.assert_not_called()

    @pytest.mark.parametrize(
        ("exc", "subcode", "expected_code", "expected_details"),
        [
            (
                _client_error("TransactionCanceledException", [{"Code": "TransactionConflict"}]),
                "VERSION_MISMATCH",
                ErrorCode.RESOURCE_BUSY,
                {},
            ),
            (
                _client_error("TransactionCanceledException", [{"Code": "ThrottlingError"}]),
                None,
                ErrorCode.RESOURCE_BUSY,
                {},
            ),
            (
                _client_error("TransactionCanceledException", [{"Code": "ProvisionedThroughputExceeded"}]),
                None,
                ErrorCode.RESOURCE_BUSY,
                {},
            ),
            (
                _client_error("TransactionCanceledException", [{"Code": "None"}, {"Code": "ConditionalCheckFailed"}]),
                "VERSION_MISMATCH",
                ErrorCode.CONFLICT,
                {"subcode": "VERSION_MISMATCH"},
            ),
            (
                _client_error("TransactionCanceledException", [{"Code": "ConditionalCheckFailed"}]),
                None,
                ErrorCode.CONFLICT,
                {},
            ),
            (
                _client_error("TransactionCanceledException", [{"Code": "ValidationError"}]),
                None,
                ErrorCode.DATABASE_ERROR,
                {},
            ),
            (_client_error("ProvisionedThroughputExceededException"), None, ErrorCode.RESOURCE_BUSY, {}),
            (_client_error("ThrottlingException"), None, ErrorCode.RESOURCE_BUSY, {}),
            (_client_error("TooManyRequestsException"), None, ErrorCode.RESOURCE_BUSY, {}),
            (_client_error("RequestLimitExceeded"), None, ErrorCode.RESOURCE_BUSY, {}),
            (_client_error("TransactionConflictException"), None, ErrorCode.RESOURCE_BUSY, {}),
            (_client_error("InternalServerError"), None, ErrorCode.DATABASE_ERROR, {}),
        ],
    )
    def test_error_mapping(
        self,
        exc: ClientError,
        subcode: str | None,
        expected_code: str,
        expected_details: dict[str, Any],
    ) -> None:
        client = MagicMock()
        client.transact_write_items.side_effect = exc
        uow = TransactUnitOfWork(client=client)
        uow.put("t", {"pk": "A"})
        with pytest.raises(AppError) as raised:
            uow.commit(conflict_subcode=subcode)
        assert raised.value.error_code == expected_code
        assert raised.value.details == expected_details

    def test_commit_custom_conflict_message_and_default(self) -> None:
        client = MagicMock()
        client.transact_write_items.side_effect = _client_error(
            "TransactionCanceledException", [{"Code": "ConditionalCheckFailed"}]
        )
        uow_default = TransactUnitOfWork(client=client)
        uow_default.put("t", {"pk": "A"})
        with pytest.raises(AppError) as default_exc:
            uow_default.commit(conflict_subcode="VERSION_MISMATCH")
        assert default_exc.value.message == "Transaction condition failed"

        uow_custom = TransactUnitOfWork(client=client)
        uow_custom.put("t", {"pk": "A"})
        with pytest.raises(AppError) as custom_exc:
            uow_custom.commit(conflict_subcode="VERSION_MISMATCH", conflict_message="Custom conflict")
        assert custom_exc.value.message == "Custom conflict"
        assert custom_exc.value.details == {"subcode": "VERSION_MISMATCH"}


class TestExpectedVersionAndFingerprint:
    def test_expected_version_condition(self) -> None:
        assert expected_version_condition(0) == ("version = :expected_version", {":expected_version": 0})
        assert expected_version_condition(7) == ("version = :expected_version", {":expected_version": 7})
        for bad in (-1, True, False, "1"):
            with pytest.raises(AppError) as exc:
                expected_version_condition(bad)  # type: ignore[arg-type]
            assert exc.value.error_code == ErrorCode.INVALID_INPUT

    def test_request_fingerprint_is_canonical(self) -> None:
        ts = datetime(2026, 1, 1, tzinfo=timezone.utc)
        first = request_fingerprint({"b": 2, "a": ts})
        second = request_fingerprint({"a": ts, "b": 2})
        assert first == second
        assert len(first) == 64


class TestIdempotencyGuard:
    def test_miss_prepares_conditional_put(self) -> None:
        client = MagicMock()
        client.get_item.return_value = {}
        uow = TransactUnitOfWork(client=client)
        guard = IdempotencyGuard("units", ttl_seconds=3600, client=client, clock=lambda: 1000.0)
        replay = guard.check_or_prepare(
            uow,
            actor_id="ACCOUNT#1",
            op="createUnit",
            scope="BOOTSTRAP",
            payload={"name": "Pack 1"},
            result_payload={"unitId": "UNIT#1"},
        )
        assert replay is None
        assert uow.item_count == 1
        client.get_item.assert_called_once_with(
            TableName="units",
            Key={"pk": {"S": "IDEM#ACCOUNT#1#createUnit#BOOTSTRAP"}, "sk": {"S": "IDEM"}},
            ConsistentRead=True,
        )
        uow.commit()
        put = client.transact_write_items.call_args.kwargs["TransactItems"][0]["Put"]
        assert put["ConditionExpression"] == "attribute_not_exists(pk) OR expiresAtEpoch <= :now"
        assert put["ExpressionAttributeValues"] == {":now": {"N": "1000"}}
        assert put["Item"]["expiresAtEpoch"] == {"N": "4600"}
        assert put["Item"]["resultPayload"] == {"M": {"unitId": {"S": "UNIT#1"}}}

    def test_replay_returns_stored_result(self) -> None:
        payload = {"name": "Pack 1"}
        fp = request_fingerprint(payload)
        client = MagicMock()
        client.get_item.return_value = {
            "Item": {
                "pk": {"S": "IDEM#ACCOUNT#1#createUnit#BOOTSTRAP"},
                "sk": {"S": "IDEM"},
                "expiresAtEpoch": {"N": "2000"},
                "requestFingerprint": {"S": fp},
                "resultPayload": {"M": {"unitId": {"S": "UNIT#1"}}},
            }
        }
        uow = TransactUnitOfWork(client=client)
        guard = IdempotencyGuard("units", client=client, clock=lambda: 1000.0)
        replay = guard.check_or_prepare(
            uow,
            actor_id="ACCOUNT#1",
            op="createUnit",
            scope="BOOTSTRAP",
            payload=payload,
            result_payload={"unitId": "UNIT#2"},
        )
        assert replay == {"unitId": "UNIT#1"}
        assert uow.item_count == 0

    def test_replay_normalizes_nested_integral_decimals_and_copies_defensively(self) -> None:
        payload = {"name": "Pack 1"}
        fp = request_fingerprint(payload)
        raw_item = {
            "Item": {
                "pk": {"S": "IDEM#ACCOUNT#1#createUnit#BOOTSTRAP"},
                "sk": {"S": "IDEM"},
                "expiresAtEpoch": {"N": "2000"},
                "requestFingerprint": {"S": fp},
                "resultPayload": {
                    "M": {
                        "count": {"N": "3"},
                        "ratio": {"N": "1.25"},
                        "nested": {"M": {"amountCents": {"N": "2500"}, "tags": {"L": [{"N": "7"}, {"S": "ok"}]}}},
                    }
                },
            }
        }
        client = MagicMock()
        client.get_item.return_value = raw_item
        guard = IdempotencyGuard("units", client=client, clock=lambda: 1000.0)

        _, first = guard.check(actor_id="ACCOUNT#1", op="createUnit", scope="BOOTSTRAP", payload=payload)
        assert first is not None
        assert first["count"] == 3 and type(first["count"]) is int
        assert first["ratio"] == Decimal("1.25")
        assert first["nested"]["amountCents"] == 2500 and type(first["nested"]["amountCents"]) is int
        assert first["nested"]["tags"][0] == 7 and type(first["nested"]["tags"][0]) is int
        assert first["nested"]["tags"][1] == "ok"

        first["nested"]["tags"].append("mutated")
        _, second = guard.check(actor_id="ACCOUNT#1", op="createUnit", scope="BOOTSTRAP", payload=payload)
        assert second is not None
        assert second["nested"]["tags"] == [7, "ok"]

        original_payload: dict[str, Any] = {"nested": {"items": [1]}}
        miss_client = MagicMock()
        miss_client.get_item.return_value = {}
        miss_guard = IdempotencyGuard("units", client=miss_client, clock=lambda: 1000.0)
        committed = miss_guard.commit_idempotent(
            TransactUnitOfWork(client=miss_client),
            actor_id="ACCOUNT#1",
            op="createUnit",
            scope="S2",
            payload=payload,
            result_payload=original_payload,
        )
        committed["nested"]["items"].append(2)
        assert original_payload["nested"]["items"] == [1]

    def test_expired_entry_is_treated_as_miss(self) -> None:
        client = MagicMock()
        client.get_item.return_value = {
            "Item": {
                "pk": {"S": "IDEM#a#op#s"},
                "sk": {"S": "IDEM"},
                "expiresAtEpoch": {"N": "1000"},
                "requestFingerprint": {"S": "different"},
                "resultPayload": {"M": {}},
            }
        }
        guard = IdempotencyGuard("units", client=client, clock=lambda: 1000.0)
        fp, replay = guard.check(actor_id="a", op="op", scope="s", payload={"x": 1})
        assert replay is None
        assert fp == request_fingerprint({"x": 1})

    def test_expired_entry_is_replaced_with_now_condition(self) -> None:
        client = MagicMock()
        client.get_item.return_value = {
            "Item": {
                "pk": {"S": "IDEM#a#op#s"},
                "sk": {"S": "IDEM"},
                "expiresAtEpoch": {"N": "1000"},
                "requestFingerprint": {"S": "old"},
                "resultPayload": {"M": {}},
            }
        }
        uow = TransactUnitOfWork(client=client)
        guard = IdempotencyGuard("units", ttl_seconds=60, client=client, clock=lambda: 1000.0)
        replay = guard.check_or_prepare(
            uow,
            actor_id="a",
            op="op",
            scope="s",
            payload={"x": 1},
            result_payload={"ok": True},
        )
        assert replay is None
        uow.commit()
        put = client.transact_write_items.call_args.kwargs["TransactItems"][0]["Put"]
        assert put["ConditionExpression"] == "attribute_not_exists(pk) OR expiresAtEpoch <= :now"
        assert put["ExpressionAttributeValues"] == {":now": {"N": "1000"}}
        assert put["Item"]["expiresAtEpoch"] == {"N": "1060"}

    def test_fingerprint_mismatch_raises_invalid_input(self) -> None:
        client = MagicMock()
        client.get_item.return_value = {
            "Item": {
                "pk": {"S": "IDEM#a#op#s"},
                "sk": {"S": "IDEM"},
                "expiresAtEpoch": {"N": "2000"},
                "requestFingerprint": {"S": request_fingerprint({"x": 1})},
                "resultPayload": {"M": {}},
            }
        }
        guard = IdempotencyGuard("units", client=client, clock=lambda: 1000.0)
        with pytest.raises(AppError) as exc:
            guard.check(actor_id="a", op="op", scope="s", payload={"x": 2})
        assert exc.value.error_code == ErrorCode.INVALID_INPUT
        assert exc.value.details == {"subcode": "IDEMPOTENCY_CONFLICT"}

    def test_lazy_default_client(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake_client = MagicMock()
        fake_client.get_item.return_value = {}
        mock_get_client = MagicMock(return_value=fake_client)
        monkeypatch.setattr("src.storage.uow.get_dynamodb_client", mock_get_client)
        guard = IdempotencyGuard("units")
        _, replay = guard.check(actor_id="a", op="op", scope="s", payload={"x": 1})
        assert replay is None
        mock_get_client.assert_called_once_with()

    def test_commit_idempotent_success_and_existing_replay(self) -> None:
        client = MagicMock()
        client.get_item.return_value = {}
        uow = TransactUnitOfWork(client=client)
        guard = IdempotencyGuard("units", client=client, clock=lambda: 1000.0)
        result = guard.commit_idempotent(
            uow,
            actor_id="ACCOUNT#1",
            op="createUnit",
            scope="S1",
            payload={"name": "Pack 1"},
            result_payload={"unitId": "UNIT#1"},
        )
        assert result == {"unitId": "UNIT#1"}
        client.transact_write_items.assert_called_once()

        payload = {"name": "Pack 1"}
        fp = request_fingerprint(payload)
        client.reset_mock()
        client.get_item.return_value = {
            "Item": {
                "pk": {"S": "IDEM#ACCOUNT#1#createUnit#S1"},
                "sk": {"S": "IDEM"},
                "expiresAtEpoch": {"N": "2000"},
                "requestFingerprint": {"S": fp},
                "resultPayload": {"M": {"unitId": {"S": "UNIT#ORIG"}}},
            }
        }
        replay_uow = TransactUnitOfWork(client=client)
        replayed = guard.commit_idempotent(
            replay_uow,
            actor_id="ACCOUNT#1",
            op="createUnit",
            scope="S1",
            payload=payload,
            result_payload={"unitId": "UNIT#NEW"},
        )
        assert replayed == {"unitId": "UNIT#ORIG"}
        client.transact_write_items.assert_not_called()

    def test_commit_idempotent_concurrent_conflict_cases(self) -> None:
        payload = {"name": "Pack 1"}
        fp = request_fingerprint(payload)
        client = MagicMock()
        client.transact_write_items.side_effect = _client_error(
            "TransactionCanceledException", [{"Code": "ConditionalCheckFailed"}]
        )
        guard = IdempotencyGuard("units", client=client, clock=lambda: 1000.0)

        client.get_item.side_effect = [
            {},
            {
                "Item": {
                    "pk": {"S": "IDEM#a#op#s"},
                    "sk": {"S": "IDEM"},
                    "expiresAtEpoch": {"N": "2000"},
                    "requestFingerprint": {"S": fp},
                    "resultPayload": {"M": {"unitId": {"S": "UNIT#WIN"}}},
                }
            },
        ]
        won = guard.commit_idempotent(
            TransactUnitOfWork(client=client),
            actor_id="a",
            op="op",
            scope="s",
            payload=payload,
            result_payload={"unitId": "UNIT#LOSE"},
        )
        assert won == {"unitId": "UNIT#WIN"}

        client.get_item.side_effect = [
            {},
            {
                "Item": {
                    "pk": {"S": "IDEM#a#op#s"},
                    "sk": {"S": "IDEM"},
                    "expiresAtEpoch": {"N": "2000"},
                    "requestFingerprint": {"S": request_fingerprint({"name": "Other"})},
                    "resultPayload": {"M": {}},
                }
            },
        ]
        with pytest.raises(AppError) as mismatch:
            guard.commit_idempotent(
                TransactUnitOfWork(client=client),
                actor_id="a",
                op="op",
                scope="s",
                payload=payload,
                result_payload={"unitId": "UNIT#LOSE"},
            )
        assert mismatch.value.error_code == ErrorCode.INVALID_INPUT
        assert mismatch.value.details == {"subcode": "IDEMPOTENCY_CONFLICT"}

        client.get_item.side_effect = [{}, {}]
        with pytest.raises(AppError) as conflict:
            guard.commit_idempotent(
                TransactUnitOfWork(client=client),
                actor_id="a",
                op="op",
                scope="s",
                payload=payload,
                result_payload={"unitId": "UNIT#LOSE"},
                conflict_subcode="REAL_CONFLICT",
                conflict_message="Custom idempotent conflict",
            )
        assert conflict.value.error_code == ErrorCode.CONFLICT
        assert conflict.value.message == "Custom idempotent conflict"
        assert conflict.value.details == {"subcode": "REAL_CONFLICT"}

        client.get_item.side_effect = [{}, {}]
        client.transact_write_items.side_effect = _client_error("ThrottlingException")
        with pytest.raises(AppError) as busy:
            guard.commit_idempotent(
                TransactUnitOfWork(client=client),
                actor_id="a",
                op="op",
                scope="s",
                payload=payload,
                result_payload={"unitId": "UNIT#LOSE"},
            )
        assert busy.value.error_code == ErrorCode.RESOURCE_BUSY

        # Losing concurrent retry that sees TransactionConflict returns the winner payload.
        client.transact_write_items.side_effect = _client_error(
            "TransactionCanceledException", [{"Code": "TransactionConflict"}]
        )
        client.get_item.side_effect = [
            {},
            {
                "Item": {
                    "pk": {"S": "IDEM#a#op#s"},
                    "sk": {"S": "IDEM"},
                    "expiresAtEpoch": {"N": "2000"},
                    "requestFingerprint": {"S": fp},
                    "resultPayload": {"M": {"unitId": {"S": "UNIT#BUSY_WIN"}}},
                }
            },
        ]
        busy_won = guard.commit_idempotent(
            TransactUnitOfWork(client=client),
            actor_id="a",
            op="op",
            scope="s",
            payload=payload,
            result_payload={"unitId": "UNIT#LOSE"},
        )
        assert busy_won == {"unitId": "UNIT#BUSY_WIN"}

        # Losing concurrent retry with mismatched fingerprint surfaces IDEMPOTENCY_CONFLICT.
        client.get_item.side_effect = [
            {},
            {
                "Item": {
                    "pk": {"S": "IDEM#a#op#s"},
                    "sk": {"S": "IDEM"},
                    "expiresAtEpoch": {"N": "2000"},
                    "requestFingerprint": {"S": request_fingerprint({"name": "Different"})},
                    "resultPayload": {"M": {}},
                }
            },
        ]
        with pytest.raises(AppError) as busy_mismatch:
            guard.commit_idempotent(
                TransactUnitOfWork(client=client),
                actor_id="a",
                op="op",
                scope="s",
                payload=payload,
                result_payload={"unitId": "UNIT#LOSE"},
            )
        assert busy_mismatch.value.error_code == ErrorCode.INVALID_INPUT
        assert busy_mismatch.value.details == {"subcode": "IDEMPOTENCY_CONFLICT"}

        # Non-conflict / non-busy error skips re-check and raises immediately.
        client.get_item.reset_mock()
        client.get_item.side_effect = [{}]
        client.transact_write_items.side_effect = _client_error("InternalServerError")
        with pytest.raises(AppError) as db_err:
            guard.commit_idempotent(
                TransactUnitOfWork(client=client),
                actor_id="a",
                op="op",
                scope="s",
                payload=payload,
                result_payload={"unitId": "UNIT#LOSE"},
            )
        assert db_err.value.error_code == ErrorCode.DATABASE_ERROR
        assert client.get_item.call_count == 1

    def test_commit_idempotent_checked_fingerprint_skips_duplicate_get(self) -> None:
        payload = {"name": "Pack 1"}
        fp = request_fingerprint(payload)
        client = MagicMock()
        guard = IdempotencyGuard("units", client=client, clock=lambda: 1000.0)
        committed = guard.commit_idempotent(
            TransactUnitOfWork(client=client),
            actor_id="a",
            op="op",
            scope="s",
            payload=payload,
            result_payload={"unitId": "UNIT#FAST"},
            checked_fingerprint=fp,
        )
        assert committed == {"unitId": "UNIT#FAST"}
        client.get_item.assert_not_called()
        client.transact_write_items.assert_called_once()

    def test_commit_idempotent_with_status_and_direct_recheck_replay(self) -> None:
        payload = {"name": "Pack 7"}
        fp = request_fingerprint(payload)
        winner_item = {
            "pk": {"S": "IDEM#ACCOUNT#1#createUnit#S9"},
            "sk": {"S": "IDEM"},
            "expiresAtEpoch": {"N": "2000"},
            "requestFingerprint": {"S": fp},
            "resultPayload": {"M": {"unitId": {"S": "UNIT#WIN"}}},
        }

        fresh_client = MagicMock()
        fresh_client.get_item.return_value = {}
        fresh_guard = IdempotencyGuard("units", client=fresh_client, clock=lambda: 1000.0)
        fresh_payload, fresh_replayed = fresh_guard.commit_idempotent_with_status(
            TransactUnitOfWork(client=fresh_client),
            actor_id="ACCOUNT#1",
            op="createUnit",
            scope="S9",
            payload=payload,
            result_payload={"unitId": "UNIT#FRESH"},
        )
        assert (fresh_payload, fresh_replayed) == ({"unitId": "UNIT#FRESH"}, False)

        recheck_client = MagicMock()
        recheck_client.get_item.side_effect = [{}, {"Item": winner_item}, {"Item": winner_item}]
        recheck_client.transact_write_items.side_effect = _client_error(
            "TransactionCanceledException", [{"Code": "TransactionConflict"}]
        )
        recheck_guard = IdempotencyGuard("units", client=recheck_client, clock=lambda: 1000.0)
        won_payload, won_replayed = recheck_guard.commit_idempotent_with_status(
            TransactUnitOfWork(client=recheck_client),
            actor_id="ACCOUNT#1",
            op="createUnit",
            scope="S9",
            payload=payload,
            result_payload={"unitId": "UNIT#LOSE"},
        )
        assert (won_payload, won_replayed) == ({"unitId": "UNIT#WIN"}, True)

        uow = TransactUnitOfWork(client=recheck_client)
        uow.put("units", {"pk": "UNIT#x", "sk": "METADATA"})
        rechecked, rechecked_flag = recheck_guard._commit_or_recheck(
            uow,
            actor_id="ACCOUNT#1",
            op="createUnit",
            scope="S9",
            payload=payload,
            result_payload={"unitId": "UNIT#FRESH2"},
        )
        assert (rechecked, rechecked_flag) == ({"unitId": "UNIT#WIN"}, True)

        fast_client = MagicMock()
        fast_client.get_item.return_value = {"Item": winner_item}
        fast_guard = IdempotencyGuard("units", client=fast_client, clock=lambda: 1000.0)
        replayed_now, replayed_flag = fast_guard.commit_idempotent_with_status(
            TransactUnitOfWork(client=fast_client),
            actor_id="ACCOUNT#1",
            op="createUnit",
            scope="S9",
            payload=payload,
            result_payload={"unitId": "UNIT#OTHER"},
        )
        assert (replayed_now, replayed_flag) == ({"unitId": "UNIT#WIN"}, True)
        fast_client.transact_write_items.assert_not_called()
