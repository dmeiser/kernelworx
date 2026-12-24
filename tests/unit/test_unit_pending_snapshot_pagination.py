from __future__ import annotations

import base64
import json
from typing import Any, Dict, List

import pytest

from src.utils import show_and_sell_finalization_models as fm
from src.utils.errors import AppError
from src.utils.pagination import encode_page_cursor

SCOPE_BASE = "unitCampaignPendingAllocations#UC-1"
UNIT_CAMPAIGN_ID = "UC-1"


def _rows(count: int) -> List[Dict[str, Any]]:
    return [
        fm.pending_allocation_payload(
            show_and_sell_id=f"SS-{index // 10:03d}",
            unit_campaign_id=UNIT_CAMPAIGN_ID,
            campaign_id=f"CAMP-{index % 5:03d}",
            profile_id=f"PROF-{index:04d}",
            pending_amount_cents=1000 + index,
            event_version=index + 1,
            computed_at="2026-12-23T00:00:00+00:00",
        )
        for index in range(count)
    ]


def _b64_json(payload: Any) -> str:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("utf-8")


def _page(scope: str, offset: int, limit: int) -> Dict[str, Any]:
    return {"limit": limit, "cursor": encode_page_cursor(scope, offset)}


def _assert_stale(error: AppError) -> None:
    assert error.error_code == "INVALID_INPUT"
    assert error.details.get("subcode") == "CURSOR_STALE"


def test_snapshot_pages_reuse_stored_rows_without_recomputing_or_gsi_indexing(
    show_and_sells_table: Any,
) -> None:
    rows = _rows(130)
    compute_calls: List[str] = []

    def compute() -> List[Dict[str, Any]]:
        compute_calls.append("compute")
        return rows

    first = fm.paginate_unit_campaign_pending(SCOPE_BASE, UNIT_CAMPAIGN_ID, {"limit": 60}, compute)
    assert first["items"] == rows[:60]
    assert first["pageInfo"]["hasNextPage"] is True
    assert compute_calls == ["compute"]

    stored = show_and_sells_table.scan()["Items"]
    assert len(stored) == 3
    assert {item["entityType"] for item in stored} == {fm.UNIT_PENDING_SNAPSHOT_ENTITY_TYPE}

    for index_name in ("unitCampaignId-startAt-index", "unitCampaignId-status-index"):
        gsi_items = show_and_sells_table.query(
            IndexName=index_name,
            KeyConditionExpression="#uc = :uc",
            ExpressionAttributeNames={"#uc": "unitCampaignId"},
            ExpressionAttributeValues={":uc": UNIT_CAMPAIGN_ID},
        )["Items"]
        assert gsi_items == []

    def forbidden_compute() -> List[Dict[str, Any]]:
        raise AssertionError("snapshot pages must not recompute pending rows")

    second = fm.paginate_unit_campaign_pending(
        SCOPE_BASE, UNIT_CAMPAIGN_ID, {"limit": 60, "cursor": first["pageInfo"]["endCursor"]}, forbidden_compute
    )
    assert second["items"] == rows[60:120]
    assert second["pageInfo"]["hasNextPage"] is True
    assert isinstance(second["items"][0]["pendingAmountCents"], int)

    third = fm.paginate_unit_campaign_pending(
        SCOPE_BASE, UNIT_CAMPAIGN_ID, {"limit": 60, "cursor": second["pageInfo"]["endCursor"]}, forbidden_compute
    )
    assert third["items"] == rows[120:]
    assert third["pageInfo"] == {"endCursor": None, "hasNextPage": False}


def test_single_page_result_writes_no_snapshot_items(show_and_sells_table: Any) -> None:
    rows = _rows(5)
    result = fm.paginate_unit_campaign_pending(SCOPE_BASE, UNIT_CAMPAIGN_ID, None, lambda: rows)
    assert result["items"] == rows
    assert result["pageInfo"] == {"endCursor": None, "hasNextPage": False}
    assert show_and_sells_table.scan()["Items"] == []


def test_cursor_at_exact_snapshot_end_returns_empty_final_page(show_and_sells_table: Any) -> None:
    rows = _rows(130)
    snapshot_id = "e" * 32
    fm._write_unit_pending_snapshot(UNIT_CAMPAIGN_ID, snapshot_id, rows, fm._epoch_now())
    page = fm.paginate_unit_campaign_pending(
        SCOPE_BASE, UNIT_CAMPAIGN_ID, _page(f"{SCOPE_BASE}#{snapshot_id}", 130, 50), lambda: rows
    )
    assert page["items"] == []
    assert page["pageInfo"] == {"endCursor": None, "hasNextPage": False}


def test_missing_first_or_middle_chunk_fails_with_cursor_stale(show_and_sells_table: Any) -> None:
    rows = _rows(130)

    missing_first = "a" * 32
    fm._write_unit_pending_snapshot(UNIT_CAMPAIGN_ID, missing_first, rows, fm._epoch_now())
    show_and_sells_table.delete_item(Key={"pk": f"UNIT_PENDING_SNAPSHOT#{missing_first}", "sk": "CHUNK#00000000"})
    with pytest.raises(AppError) as caught_first:
        fm.paginate_unit_campaign_pending(
            SCOPE_BASE, UNIT_CAMPAIGN_ID, _page(f"{SCOPE_BASE}#{missing_first}", 0, 10), lambda: rows
        )
    _assert_stale(caught_first.value)

    missing_middle = "b" * 32
    fm._write_unit_pending_snapshot(UNIT_CAMPAIGN_ID, missing_middle, rows, fm._epoch_now())
    show_and_sells_table.delete_item(Key={"pk": f"UNIT_PENDING_SNAPSHOT#{missing_middle}", "sk": "CHUNK#00000001"})
    with pytest.raises(AppError) as caught_middle:
        fm.paginate_unit_campaign_pending(
            SCOPE_BASE, UNIT_CAMPAIGN_ID, _page(f"{SCOPE_BASE}#{missing_middle}", 40, 30), lambda: rows
        )
    _assert_stale(caught_middle.value)


def test_forged_offset_beyond_snapshot_fails_with_cursor_stale(show_and_sells_table: Any) -> None:
    rows = _rows(120)
    snapshot_id = "f" * 32
    fm._write_unit_pending_snapshot(UNIT_CAMPAIGN_ID, snapshot_id, rows, fm._epoch_now())
    with pytest.raises(AppError) as caught:
        fm.paginate_unit_campaign_pending(
            SCOPE_BASE, UNIT_CAMPAIGN_ID, _page(f"{SCOPE_BASE}#{snapshot_id}", 500, 20), lambda: rows
        )
    _assert_stale(caught.value)


def test_chunk_for_other_unit_campaign_or_expired_is_refused(show_and_sells_table: Any) -> None:
    rows = _rows(60)
    wrong_tenant = "c" * 32
    fm._write_unit_pending_snapshot(UNIT_CAMPAIGN_ID, wrong_tenant, rows, fm._epoch_now())
    pk = f"UNIT_PENDING_SNAPSHOT#{wrong_tenant}"
    item = show_and_sells_table.get_item(Key={"pk": pk, "sk": "CHUNK#00000001"})["Item"]
    item["unitCampaignId"] = "UC-OTHER"
    item["sk"] = "CHUNK#00000001"
    show_and_sells_table.put_item(Item=item)
    with pytest.raises(AppError) as caught_tenant:
        fm.paginate_unit_campaign_pending(
            SCOPE_BASE, UNIT_CAMPAIGN_ID, _page(f"{SCOPE_BASE}#{wrong_tenant}", 50, 10), lambda: rows
        )
    _assert_stale(caught_tenant.value)

    expired = "d" * 32
    now_epoch = fm._epoch_now()
    fm._write_unit_pending_snapshot(UNIT_CAMPAIGN_ID, expired, rows, now_epoch)
    with pytest.raises(AppError) as caught_expired:
        fm._read_unit_pending_snapshot_page(
            SCOPE_BASE, UNIT_CAMPAIGN_ID, _page(f"{SCOPE_BASE}#{expired}", 50, 10), now_epoch + 901
        )
    _assert_stale(caught_expired.value)


def test_malformed_snapshot_cursors_are_rejected(show_and_sells_table: Any) -> None:
    rows = _rows(60)
    bad_cursors = [
        "!!!",
        _b64_json([1, 2]),
        _b64_json({"s": 5}),
        encode_page_cursor("another-scope#" + "a" * 32, 0),
        encode_page_cursor(f"{SCOPE_BASE}#{'z' * 32}", 0),
        encode_page_cursor(f"{SCOPE_BASE}#{'a' * 32}", -1),
    ]
    for cursor in bad_cursors:
        with pytest.raises(AppError) as caught:
            fm.paginate_unit_campaign_pending(
                SCOPE_BASE, UNIT_CAMPAIGN_ID, {"limit": 10, "cursor": cursor}, lambda: rows
            )
        assert caught.value.error_code == "INVALID_INPUT"
