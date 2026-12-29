from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

from src.utils.dynamodb import BATCH_GET_CHUNK_SIZE, batch_get_chunked


def test_batch_get_chunked_deduplicates_keys_preserving_order() -> None:
    resource = MagicMock()
    resource.batch_get_item.return_value = {"Responses": {"t": [{"pk": "1", "sk": "a"}]}}
    seen: list[dict[str, Any]] = []
    keys = [
        {"pk": "2", "sk": "b"},
        {"pk": "1", "sk": "a"},
        {"sk": "b", "pk": "2"},
        {"pk": "3", "sk": "c"},
        {"pk": "1", "sk": "a"},
    ]

    with patch("src.utils.dynamodb.get_dynamodb_resource", return_value=resource):
        batch_get_chunked("t", keys, seen.append)

    assert resource.batch_get_item.call_count == 1
    sent_keys = resource.batch_get_item.call_args.kwargs["RequestItems"]["t"]["Keys"]
    assert sent_keys == [
        {"pk": "2", "sk": "b"},
        {"pk": "1", "sk": "a"},
        {"pk": "3", "sk": "c"},
    ]
    assert seen == [{"pk": "1", "sk": "a"}]


def test_batch_get_chunked_dedup_prevents_unnecessary_chunking() -> None:
    resource = MagicMock()
    resource.batch_get_item.return_value = {"Responses": {"t": []}}
    keys = [{"id": str(i % 50)} for i in range(BATCH_GET_CHUNK_SIZE + 25)]

    with patch("src.utils.dynamodb.get_dynamodb_resource", return_value=resource):
        batch_get_chunked("t", keys, MagicMock())

    assert resource.batch_get_item.call_count == 1
    assert len(resource.batch_get_item.call_args.kwargs["RequestItems"]["t"]["Keys"]) == 50
