from decimal import Decimal
from typing import Any, List
from unittest.mock import MagicMock, call, patch

import pytest
from botocore.exceptions import ClientError

from src.utils.errors import AppError
from src.utils.pagination import (
    cursor_scope,
    decode_keyset_cursor,
    decode_page_cursor,
    decode_string_cursor,
    encode_keyset_cursor,
    keyset_page_response,
    paginate_keyset_page,
    parse_page_limit,
    query_all_items,
    query_all_items_iter,
    query_keyset_page,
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

    def test_pages_an_ascending_list_without_offset_drift_on_concurrent_delete_or_insert(self) -> None:
        rows = self._rows("a", "b", "c", "d")
        first = paginate_keyset_page(rows, key_of=self._key, scope="s", page={"limit": 2}, descending=False)
        assert [row["id"] for row in first["items"]] == ["a", "b"]
        assert first["pageInfo"]["hasNextPage"] is True

        # Concurrent delete ahead of cursor AND insert ahead of cursor must not skip or duplicate "c"/"d".
        mutated = self._rows("0", "b", "c", "d")
        second = paginate_keyset_page(
            mutated,
            key_of=self._key,
            scope="s",
            page={"limit": 2, "cursor": first["pageInfo"]["endCursor"]},
            descending=False,
        )
        assert [row["id"] for row in second["items"]] == ["c", "d"]
        assert second["pageInfo"] == {"endCursor": None, "hasNextPage": False}

    def test_rejects_mismatched_boundary_arity_or_type(self) -> None:
        rows = self._rows("a", "b")
        for bad_boundary in ([1], ["a", "b"]):
            bad = encode_keyset_cursor("s", bad_boundary)
            with pytest.raises(AppError) as raised:
                paginate_keyset_page(rows, key_of=self._key, scope="s", page={"cursor": bad}, descending=False)
            assert raised.value.error_code == "INVALID_INPUT"

    def test_custom_after_predicate_supports_mixed_sort_directions(self) -> None:
        rows = [(0, "2026-12-02", "w2"), (0, "2026-12-01", "w1"), (1, "2026-12-03", "w3")]

        def after(candidate: Any, boundary: Any) -> bool:
            if candidate[0] != boundary[0]:
                return bool(candidate[0] > boundary[0])
            return bool((candidate[1], candidate[2]) < (boundary[1], boundary[2]))

        first = paginate_keyset_page(rows, key_of=lambda r: list(r), scope="wo", page={"limit": 1}, after=after)
        assert first["items"] == [(0, "2026-12-02", "w2")]
        second = paginate_keyset_page(
            rows,
            key_of=lambda r: list(r),
            scope="wo",
            page={"limit": 2, "cursor": first["pageInfo"]["endCursor"]},
            after=after,
        )
        assert second["items"] == [(0, "2026-12-01", "w1"), (1, "2026-12-03", "w3")]
        assert second["pageInfo"] == {"endCursor": None, "hasNextPage": False}

    def test_cursor_scope_digest_is_fixed_length_and_deterministic(self) -> None:
        digest = cursor_scope("x" * 2000)
        assert len(digest) == 24
        assert digest == cursor_scope("x" * 2000)
        assert digest != cursor_scope("y" * 2000)

    def test_decode_string_cursor_validates_arity_and_non_empty_strings(self) -> None:
        assert decode_string_cursor("s", None) is None
        good = encode_keyset_cursor("s", ["a", "b"])
        assert decode_string_cursor("s", good, expected_count=2) == ["a", "b"]
        for bad in (
            encode_keyset_cursor("s", ["a"]),
            encode_keyset_cursor("s", ["", "b"]),
            encode_keyset_cursor("s", [1, "b"]),
        ):
            with pytest.raises(AppError) as raised:
                decode_string_cursor("s", bad, expected_count=2)
            assert raised.value.error_code == "INVALID_INPUT"

    def test_keyset_page_response_omits_cursor_when_done_or_empty(self) -> None:
        assert keyset_page_response([], has_more=True, scope="s", boundary_of=lambda r: [r]) == {
            "items": [],
            "pageInfo": {"endCursor": None, "hasNextPage": True},
        }
        assert keyset_page_response([{"k": "a"}], has_more=False, scope="s", boundary_of=lambda r: [r["k"]]) == {
            "items": [{"k": "a"}],
            "pageInfo": {"endCursor": None, "hasNextPage": False},
        }
        assert decode_keyset_cursor("s", None) is None


class TestQueryKeysetPage:
    def test_unfiltered_query_passes_limit_plus_one_and_uses_exclusive_start_key(self) -> None:
        calls: List[dict[str, Any]] = []
        table = MagicMock()

        def fake_query(**kwargs: Any) -> dict[str, Any]:
            calls.append(dict(kwargs))
            if "ExclusiveStartKey" not in kwargs:
                return {
                    "Items": [{"pk": "P", "sk": "S1"}, {"pk": "P", "sk": "S2"}, {"pk": "P", "sk": "S3"}],
                    "LastEvaluatedKey": {"pk": "P", "sk": "S3"},
                }
            return {"Items": [{"pk": "P", "sk": "S4"}]}

        table.query.side_effect = fake_query

        page1, has_more1 = query_keyset_page(table, {"KeyConditionExpression": "pk = :pk"}, limit=2)
        assert [row["sk"] for row in page1] == ["S1", "S2"]
        assert has_more1 is True
        assert calls[0]["Limit"] == 3
        assert "ExclusiveStartKey" not in calls[0]

        page2, has_more2 = query_keyset_page(
            table,
            {"KeyConditionExpression": "pk = :pk"},
            limit=2,
            start_key={"pk": "P", "sk": "S2"},
        )
        assert [row["sk"] for row in page2] == ["S4"]
        assert has_more2 is False
        assert calls[1]["ExclusiveStartKey"] == {"pk": "P", "sk": "S2"}
        assert calls[1]["Limit"] == 3

    def test_filtered_query_loops_across_chunks_with_bounded_limit(self) -> None:
        calls: List[dict[str, Any]] = []
        table = MagicMock()

        def fake_query(**kwargs: Any) -> dict[str, Any]:
            calls.append(dict(kwargs))
            if "ExclusiveStartKey" not in kwargs:
                return {
                    "Items": [{"sk": "S1", "keep": False}, {"sk": "S2", "keep": True}],
                    "LastEvaluatedKey": {"pk": "P", "sk": "S2"},
                }
            return {
                "Items": [{"sk": "S3", "keep": True}, {"sk": "S4", "keep": True}],
                "LastEvaluatedKey": {"pk": "P", "sk": "S4"},
            }

        table.query.side_effect = fake_query

        page, has_more = query_keyset_page(
            table,
            {"KeyConditionExpression": "pk = :pk"},
            limit=2,
            row_filter=lambda row: bool(row.get("keep")),
        )
        assert [row["sk"] for row in page] == ["S2", "S3"]
        assert has_more is True
        assert calls[0]["Limit"] == 12
        assert calls[1]["Limit"] == 8
        assert calls[1]["ExclusiveStartKey"] == {"pk": "P", "sk": "S2"}

    def test_filtered_query_stops_at_end_of_partition_when_fewer_than_limit_match(self) -> None:
        table = MagicMock()
        table.query.return_value = {"Items": [{"sk": "S1", "keep": False}, {"sk": "S2", "keep": True}]}
        page, has_more = query_keyset_page(
            table,
            {"KeyConditionExpression": "pk = :pk"},
            limit=2,
            row_filter=lambda row: bool(row.get("keep")),
        )
        assert [row["sk"] for row in page] == ["S2"]
        assert has_more is False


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
        import base64

        assert decode_page_cursor("s", None) == 0
        assert decode_page_cursor("s", _keyset_token({"v": 1, "s": "s", "o": 0})) == 0
        assert decode_page_cursor("s", _keyset_token({"v": 1, "s": "s", "o": 5})) == 5
        with pytest.raises(AppError, match="not a valid cursor"):
            decode_page_cursor("s", base64.urlsafe_b64encode(b"not-json").decode("utf-8"))
        with pytest.raises(AppError, match="different request"):
            decode_page_cursor("s", _keyset_token({"v": 1, "s": "other", "o": 1}))


def _keyset_token(payload: Any) -> str:
    import base64
    import json

    return base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("utf-8")
