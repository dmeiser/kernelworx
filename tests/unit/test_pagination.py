"""Unit tests for src/utils/pagination.py."""

from typing import Any, List
from unittest.mock import MagicMock, call, patch

import pytest
from botocore.exceptions import ClientError

from src.utils.errors import AppError
from src.utils.pagination import (
    encode_keyset_cursor,
    paginate_keyset_page,
    query_all_items,
    query_all_items_iter,
)


class TestQueryAllItems:
    """Tests for query_all_items pagination helper."""

    def test_returns_items_from_single_page(self) -> None:
        """Helper returns Items when query returns one page."""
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
        """Helper follows pagination across multiple pages."""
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
        """Helper returns empty list when query returns no items."""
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
        """Helper preserves IndexName and ProjectionExpression kwargs."""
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
        """Helper must not mutate the caller-provided kwargs dict."""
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
    """Tests for retry behavior on throughput errors."""

    def _throughput_error(self) -> ClientError:
        return ClientError(
            {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "throttled"}},
            "Query",
        )

    def test_retries_throughput_error_and_returns_items(self) -> None:
        """Retry query on throughput error before succeeding."""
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
        """Raise throughput error after max retries exceeded."""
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
        """Non-throughput ClientError is raised immediately."""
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
        """A plain exception is raised immediately."""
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
        """ClientError without a dict response is raised immediately."""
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
    """Tests for generator-based pagination helpers."""

    def test_query_all_items_iter_yields_without_aggregating(self) -> None:
        """Iterator yields items one at a time instead of building a list."""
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
    """Tests for max_items limit."""

    def test_query_all_items_stops_at_max_items(self) -> None:
        """List helper stops pagination once max_items is reached."""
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

    def test_query_all_items_iter_stops_at_max_items(self) -> None:
        """Iterator stops yielding once max_items is reached."""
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


class TestKeysetPagination:
    """The keyset cursor contract (API contract §3.1, PAGE-01).

    ``paginate_page`` counts rows that were ahead of the caller; a read whose rows are
    live records can have those rows change between pages, and the count then cuts in
    front of rows nobody ever served. These cases pin the boundary behavior instead.
    """

    @staticmethod
    def _rows(*ids: str) -> List[dict[str, Any]]:
        """A newest-first list, one row per id, position equal to the id."""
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
        """PAGE-01: the boundary is a row the caller holds, so a deletion cannot move it.

        With an offset, deleting the first row shifts ``b`` out of page two's reach and
        the walk ends having served ``c`` and ``d`` — a short list that looks complete.
        """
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
        """The doc-level rule, checked as behavior: no cursor means from the top."""
        page = paginate_keyset_page(self._rows("c", "b"), key_of=self._key, scope="s", page=None)
        assert [row["id"] for row in page["items"]] == ["c", "b"]
        assert page["pageInfo"] == {"endCursor": None, "hasNextPage": False}


def _keyset_token(payload: Any) -> str:
    """A cursor with a payload of the caller's choosing, for the forged cases."""
    import base64
    import json

    return base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("utf-8")
