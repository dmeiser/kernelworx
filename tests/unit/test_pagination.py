from decimal import Decimal
from typing import Any, List
from unittest.mock import MagicMock, call, patch

import pytest
from botocore.exceptions import ClientError

from src.utils.errors import AppError
from src.utils.pagination import (
    decode_page_cursor,
    encode_keyset_cursor,
    paginate_keyset_page,
    parse_page_limit,
    query_all_items,
    query_all_items_iter,
)


class TestQueryAllItems:
    def test_returns_items_from_single_page(self) -> None:
        table = MagicMock()
        table.query.return_value = {
            "Items": [{"pk": "1"}, {"pk": "2"}],
        }

        result = query_all_items(
            table,
            {
                "KeyConditionExpression": "pk = :pk",
                "ExpressionAttributeValues": {":pk": "value"},
            },
        )

        assert result == [{"pk": "1"}, {"pk": "2"}]
        table.query.assert_called_once_with(
            KeyConditionExpression="pk = :pk",
            ExpressionAttributeValues={":pk": "value"},
        )

    def test_follows_last_evaluated_key(self) -> None:
        table = MagicMock()
        table.query.side_effect = [
            {
                "Items": [{"pk": "1"}],
                "LastEvaluatedKey": {"pk": "1"},
            },
            {
                "Items": [{"pk": "2"}, {"pk": "3"}],
                "LastEvaluatedKey": {"pk": "3"},
            },
            {
                "Items": [{"pk": "4"}],
            },
        ]

        result = query_all_items(
            table,
            {
                "KeyConditionExpression": "pk = :pk",
                "ExpressionAttributeValues": {":pk": "value"},
            },
        )

        assert result == [{"pk": "1"}, {"pk": "2"}, {"pk": "3"}, {"pk": "4"}]
        assert table.query.call_count == 3
        calls: List[Any] = [
            call(
                KeyConditionExpression="pk = :pk",
                ExpressionAttributeValues={":pk": "value"},
            ),
            call(
                KeyConditionExpression="pk = :pk",
                ExpressionAttributeValues={":pk": "value"},
                ExclusiveStartKey={"pk": "1"},
            ),
            call(
                KeyConditionExpression="pk = :pk",
                ExpressionAttributeValues={":pk": "value"},
                ExclusiveStartKey={"pk": "3"},
            ),
        ]
        table.query.assert_has_calls(calls)

    def test_returns_empty_list_when_no_items(self) -> None:
        table = MagicMock()
        table.query.return_value = {}

        result = query_all_items(
            table,
            {
                "KeyConditionExpression": "pk = :pk",
                "ExpressionAttributeValues": {":pk": "value"},
            },
        )

        assert result == []

    def test_passes_through_index_and_projection(self) -> None:
        table = MagicMock()
        table.query.return_value = {"Items": [{"id": "1"}]}

        result = query_all_items(
            table,
            {
                "IndexName": "my-index",
                "KeyConditionExpression": "pk = :pk",
                "ProjectionExpression": "id",
                "ExpressionAttributeValues": {":pk": "value"},
            },
        )

        assert result == [{"id": "1"}]
        table.query.assert_called_once_with(
            IndexName="my-index",
            KeyConditionExpression="pk = :pk",
            ProjectionExpression="id",
            ExpressionAttributeValues={":pk": "value"},
        )

    def test_does_not_mutate_query_kwargs(self) -> None:
        table = MagicMock()
        table.query.side_effect = [
            {"Items": [{"pk": "1"}], "LastEvaluatedKey": {"pk": "1"}},
            {"Items": [{"pk": "2"}]},
        ]

        kwargs = {
            "KeyConditionExpression": "pk = :pk",
            "ExpressionAttributeValues": {":pk": "value"},
        }
        original = dict(kwargs)

        query_all_items(table, kwargs)

        assert kwargs == original


class TestQueryRetry:
    def _throughput_error(self) -> ClientError:
        return ClientError(
            {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "throttled"}},
            "Query",
        )

    def test_retries_throughput_error_and_returns_items(self) -> None:
        table = MagicMock()
        table.query.side_effect = [
            self._throughput_error(),
            {"Items": [{"pk": "1"}]},
        ]

        with patch("src.utils.pagination.time.sleep") as mock_sleep:
            result = query_all_items(
                table,
                {
                    "KeyConditionExpression": "pk = :pk",
                    "ExpressionAttributeValues": {":pk": "value"},
                },
            )

        assert result == [{"pk": "1"}]
        assert table.query.call_count == 2
        mock_sleep.assert_called_once()

    def test_raises_after_exhausting_retries(self) -> None:
        table = MagicMock()
        table.query.side_effect = [
            self._throughput_error(),
            self._throughput_error(),
            self._throughput_error(),
            self._throughput_error(),
        ]

        with patch("src.utils.pagination.time.sleep"):
            with pytest.raises(ClientError):
                query_all_items(
                    table,
                    {
                        "KeyConditionExpression": "pk = :pk",
                        "ExpressionAttributeValues": {":pk": "value"},
                    },
                )

        assert table.query.call_count == 4

    def test_does_not_retry_other_client_errors(self) -> None:
        table = MagicMock()
        table.query.side_effect = ClientError(
            {"Error": {"Code": "InternalServerError", "Message": "oops"}},
            "Query",
        )

        with pytest.raises(ClientError):
            query_all_items(
                table,
                {
                    "KeyConditionExpression": "pk = :pk",
                    "ExpressionAttributeValues": {":pk": "value"},
                },
            )

        table.query.assert_called_once()

    def test_does_not_retry_non_client_error(self) -> None:
        table = MagicMock()
        table.query.side_effect = ValueError("not a ClientError")

        with pytest.raises(ValueError):
            query_all_items(
                table,
                {
                    "KeyConditionExpression": "pk = :pk",
                    "ExpressionAttributeValues": {":pk": "value"},
                },
            )

        table.query.assert_called_once()

    def test_does_not_retry_client_error_with_non_dict_response(self) -> None:
        table = MagicMock()
        exc = ClientError({"Error": {"Code": "ProvisionedThroughputExceededException"}}, "Query")
        exc.response = None  # type: ignore[assignment]
        table.query.side_effect = exc

        with pytest.raises(ClientError):
            query_all_items(
                table,
                {
                    "KeyConditionExpression": "pk = :pk",
                    "ExpressionAttributeValues": {":pk": "value"},
                },
            )

        table.query.assert_called_once()


class TestIterators:
    def test_query_all_items_iter_yields_without_aggregating(self) -> None:
        table = MagicMock()
        table.query.side_effect = [
            {"Items": [{"pk": "1"}], "LastEvaluatedKey": {"pk": "1"}},
            {"Items": [{"pk": "2"}]},
        ]

        gen = query_all_items_iter(
            table,
            {
                "KeyConditionExpression": "pk = :pk",
                "ExpressionAttributeValues": {":pk": "value"},
            },
        )

        assert next(gen) == {"pk": "1"}
        assert table.query.call_count == 1
        assert next(gen) == {"pk": "2"}
        assert table.query.call_count == 2


class TestMaxItems:
    def test_query_all_items_stops_at_max_items(self) -> None:
        table = MagicMock()
        table.query.side_effect = [
            {"Items": [{"pk": "1"}, {"pk": "2"}], "LastEvaluatedKey": {"pk": "2"}},
            {"Items": [{"pk": "3"}, {"pk": "4"}]},
        ]

        result = query_all_items(
            table,
            {
                "KeyConditionExpression": "pk = :pk",
                "ExpressionAttributeValues": {":pk": "value"},
            },
            max_items=3,
        )

        assert result == [{"pk": "1"}, {"pk": "2"}, {"pk": "3"}]
        assert table.query.call_count == 2

    def test_query_all_items_does_not_follow_last_evaluated_key_after_reaching_max_items(self) -> None:
        table = MagicMock()
        table.query.side_effect = [
            {"Items": [{"pk": "1"}], "LastEvaluatedKey": {"pk": "1"}},
            {"Items": [{"pk": "2"}]},
        ]

        result = query_all_items(
            table,
            {
                "KeyConditionExpression": "pk = :pk",
                "ExpressionAttributeValues": {":pk": "value"},
                "Limit": 1,
            },
            max_items=1,
        )

        assert result == [{"pk": "1"}]
        assert table.query.call_count == 1

    def test_query_all_items_iter_stops_at_max_items(self) -> None:
        table = MagicMock()
        table.query.return_value = {"Items": [{"pk": "1"}, {"pk": "2"}, {"pk": "3"}]}

        result = list(
            query_all_items_iter(
                table,
                {
                    "KeyConditionExpression": "pk = :pk",
                    "ExpressionAttributeValues": {":pk": "value"},
                },
                max_items=2,
            )
        )

        assert result == [{"pk": "1"}, {"pk": "2"}]


class TestScanAllItems:
    """Strongly consistent base-table scan pagination."""

    def test_scan_all_items_follows_last_evaluated_key(self) -> None:
        from src.utils.pagination import scan_all_items

        table = MagicMock()
        table.scan.side_effect = [
            {"Items": [{"unitId": "u1"}], "LastEvaluatedKey": {"pk": "UNIT#u1", "sk": "METADATA"}},
            {"Items": [{"unitId": "u2"}]},
        ]

        result = scan_all_items(table, {"ConsistentRead": True})

        assert result == [{"unitId": "u1"}, {"unitId": "u2"}]
        assert table.scan.call_count == 2
        assert table.scan.call_args_list[1].kwargs["ExclusiveStartKey"] == {"pk": "UNIT#u1", "sk": "METADATA"}

    def test_scan_all_items_stops_at_max_items(self) -> None:
        from src.utils.pagination import scan_all_items

        table = MagicMock()
        table.scan.return_value = {"Items": [{"pk": "1"}, {"pk": "2"}], "LastEvaluatedKey": {"pk": "2"}}

        assert scan_all_items(table, {}, max_items=1) == [{"pk": "1"}]
        assert table.scan.call_count == 1


class TestKeysetPagination:
    @staticmethod
    def _rows(*ids: str) -> List[dict[str, Any]]:
        return [{"id": item, "at": item} for item in ids]

    @staticmethod
    def _key(row: dict[str, Any]) -> list[Any]:
        return [row["at"]]

    def test_pages_a_newest_first_list_to_the_end_without_repeats(self) -> None:
        rows = self._rows("c", "b", "a")
        first = paginate_keyset_page(rows, key_of=self._key, scope="s", page={"limit": 2})
        assert [row["id"] for row in first["items"]] == ["c", "b"]
        assert first["pageInfo"]["hasNextPage"] is True

        second = paginate_keyset_page(
            rows,
            key_of=self._key,
            scope="s",
            page={"limit": 2, "cursor": first["pageInfo"]["endCursor"]},
        )
        assert [row["id"] for row in second["items"]] == ["a"]
        assert second["pageInfo"] == {"endCursor": None, "hasNextPage": False}

    def test_a_row_removed_ahead_of_the_cursor_does_not_skip_the_row_behind_it(self) -> None:
        rows = self._rows("d", "c", "b", "a")
        first = paginate_keyset_page(rows, key_of=self._key, scope="s", page={"limit": 2})
        assert [row["id"] for row in first["items"]] == ["d", "c"]

        remaining = [row for row in rows if row["id"] != "d"]
        second = paginate_keyset_page(
            remaining,
            key_of=self._key,
            scope="s",
            page={"limit": 2, "cursor": first["pageInfo"]["endCursor"]},
        )
        assert [row["id"] for row in second["items"]] == ["b", "a"]

    def test_a_cursor_is_refused_unless_this_read_and_this_filter_issued_it(self) -> None:
        for forged, message in (
            (encode_keyset_cursor("spring", ["b"]), "another filter set"),
            (_keyset_token({"v": 99, "s": "fall", "k": ["b"]}), "another cursor version"),
            (_keyset_token({"v": 1, "s": "fall", "k": [{"id": "b"}]}), "a position that is not a scalar"),
            (_keyset_token({"v": 1, "s": "fall", "k": []}), "an empty position"),
            (_keyset_token({"v": 1, "s": "fall"}), "no position at all"),
            (_keyset_token(["not", "an", "object"]), "a payload that is not an object"),
            ("bm90LWEtY3Vyc29y", "a token this server never issued"),
        ):
            with pytest.raises(AppError) as raised:
                paginate_keyset_page(self._rows("c", "b", "a"), key_of=self._key, scope="fall", page={"cursor": forged})
            assert raised.value.error_code == "INVALID_INPUT", message
            assert raised.value.message == (
                "page.cursor was issued for a different request"
                if forged == encode_keyset_cursor("spring", ["b"])
                else "page.cursor is not a valid cursor"
            ), message

    def test_a_position_only_counts_when_the_list_cannot_move(self) -> None:
        page = paginate_keyset_page(self._rows("c", "b"), key_of=self._key, scope="s", page=None)
        assert [row["id"] for row in page["items"]] == ["c", "b"]
        assert page["pageInfo"] == {"endCursor": None, "hasNextPage": False}


class TestStrictIntegerParsing:
    @pytest.mark.parametrize(
        "raw",
        [True, False, 1.9, 1.0, Decimal("1.9"), Decimal("NaN"), Decimal("Infinity"), "1.9", "abc", {"nested": 1}],
    )
    def test_parse_page_limit_rejects_non_integer_values(self, raw: Any) -> None:
        with pytest.raises(AppError) as raised:
            parse_page_limit({"limit": raw})
        assert raised.value.error_code == "INVALID_INPUT"
        assert raised.value.message == "page.limit must be an integer"

    def test_parse_page_limit_accepts_integers_and_integral_decimals(self) -> None:
        assert parse_page_limit({"limit": 10}) == 10
        assert parse_page_limit({"limit": "10"}) == 10
        assert parse_page_limit({"limit": Decimal("10")}) == 10
        assert parse_page_limit({"limit": Decimal("10.0")}) == 10

    @pytest.mark.parametrize("offset", [True, False, 1.9, 1.0, -1, "1", None])
    def test_decode_page_cursor_rejects_non_integer_or_bool_offsets(self, offset: Any) -> None:
        token = _keyset_token({"v": 1, "s": "s", "o": offset})
        with pytest.raises(AppError) as raised:
            decode_page_cursor("s", token)
        assert raised.value.error_code == "INVALID_INPUT"
        assert raised.value.message == "page.cursor is not a valid cursor"

    def test_decode_page_cursor_accepts_non_negative_int_offsets(self) -> None:
        assert decode_page_cursor("s", _keyset_token({"v": 1, "s": "s", "o": 0})) == 0
        assert decode_page_cursor("s", _keyset_token({"v": 1, "s": "s", "o": 5})) == 5


def _keyset_token(payload: Any) -> str:
    import base64
    import json

    return base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("utf-8")
