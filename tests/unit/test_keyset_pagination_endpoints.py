from unittest.mock import MagicMock, patch

import pytest

from src.handlers.show_and_sell_events import _event_in_window
from src.handlers.show_and_sell_we_owe import _we_owe_after_boundary
from src.utils import (
    inventory_models,
    show_and_sell_finalization_models,
    show_and_sell_models,
    unit_auth,
    unit_campaign_models,
    unit_models,
)
from src.utils.errors import AppError, ErrorCode


@pytest.mark.parametrize(
    "call",
    [
        lambda: unit_auth.list_unit_grants_page("unit-1", limit=2, start_sk="WRONG#a"),
        lambda: unit_models.list_active_invites_page(
            "unit-1", limit=2, start_created_at="2026-01-01T00:00:00Z", start_pk="WRONG#a"
        ),
        lambda: unit_campaign_models.list_unit_campaigns_page(
            "unit-1", limit=2, start_created_at="2026-01-01T00:00:00Z", start_pk="WRONG#a"
        ),
        lambda: unit_campaign_models.list_memberships_page("uc-1", limit=2, start_sk="WRONG#a"),
        lambda: show_and_sell_models.query_partition_prefix_rows_page(
            object(), "SSE#1", "SIGNUP#", limit=2, start_sk="WRONG#a"
        ),
        lambda: show_and_sell_models.list_campaign_events_page(
            "uc-1", limit=2, cursor_start_at="2026-01-01T00:00:00Z", cursor_pk="WRONG#a"
        ),
        lambda: show_and_sell_finalization_models.unit_campaign_credit_rows_page(
            "uc-1", "APPROVED", limit=2, cursor_pk="WRONG#a", cursor_sk="CREDIT#f1#p1"
        ),
        lambda: show_and_sell_finalization_models.unit_campaign_credit_rows_page(
            "uc-1", "APPROVED", limit=2, cursor_pk="SHOW_AND_SELL#e1", cursor_sk="WRONG#f1#p1"
        ),
        lambda: inventory_models.campaign_allocation_rows_page("uc-1", limit=2, start_sk="WRONG#a"),
        lambda: inventory_models.campaign_allocation_rows_page(
            "uc-1", product_id="prod-1", limit=2, start_sk="PRODUCT#prod-2#EVENT#e1"
        ),
    ],
)
def test_native_page_helpers_reject_foreign_cursor_prefixes(call: object) -> None:
    assert callable(call)
    with pytest.raises(AppError) as raised:
        call()
    assert raised.value.error_code == ErrorCode.INVALID_INPUT


def test_exact_allocation_page_respects_start_sk() -> None:
    row = {"pk": "UNIT_CAMPAIGN#uc-1", "sk": "PRODUCT#prod-1#EVENT#e1", "entityType": "EventInventoryAllocation"}
    with patch.object(inventory_models, "_read_exact_allocation", return_value=[row]):
        rows, has_more = inventory_models.campaign_allocation_rows_page(
            "uc-1", product_id="prod-1", show_and_sell_id="e1", limit=1
        )
        assert rows == [row]
        assert has_more is False
        rows, has_more = inventory_models.campaign_allocation_rows_page(
            "uc-1", product_id="prod-1", show_and_sell_id="e1", limit=1, start_sk="PRODUCT#prod-1#EVENT#e1"
        )
        assert rows == []
        assert has_more is False
        rows, has_more = inventory_models.campaign_allocation_rows_page(
            "uc-1", product_id="prod-1", show_and_sell_id="e1", limit=1, start_sk="PRODUCT#prod-1#EVENT#e0"
        )
        assert rows == [row]
        assert has_more is False


def test_list_unit_grants_page_passes_grant_start_key() -> None:
    with patch.object(unit_auth, "query_keyset_page", return_value=([], False)) as query:
        assert unit_auth.list_unit_grants_page("unit-1", limit=2, start_sk="GRANT#acct-1") == ([], False)
    assert query.call_args.kwargs["start_key"] == {"pk": "UNIT#unit-1", "sk": "GRANT#acct-1"}


def test_list_unit_ids_for_account_page_follows_continuation_and_skips_empty_or_duplicate_ids() -> None:
    assert unit_auth._verify_grants_in_order("acct-1", []) == []

    fake_table = MagicMock(table_name="units")
    calls: list[dict[str, object]] = []

    def fake_query(**kwargs: object) -> dict[str, object]:
        calls.append(dict(kwargs))
        if "ExclusiveStartKey" not in kwargs:
            return {
                "Items": [{"unitId": ""}, {"unitId": "u1"}, {"unitId": "u1"}],
                "LastEvaluatedKey": {"accountId": "acct-1", "unitId": "u1", "pk": "UNIT#u1", "sk": "GRANT#acct-1"},
            }
        return {"Items": [{"unitId": "u2"}]}

    fake_table.query.side_effect = fake_query

    def fake_batch_get(_table_name: str, keys: list[dict[str, str]], on_item: object, **_kw: object) -> None:
        assert callable(on_item)
        for key in keys:
            on_item({"unitId": key["pk"].removeprefix("UNIT#")})

    with (
        patch.object(unit_auth, "tables", MagicMock(units=fake_table)),
        patch.object(unit_auth, "batch_get_chunked", side_effect=fake_batch_get),
    ):
        ids, has_more = unit_auth.list_unit_ids_for_account_page("ACCOUNT#acct-1", limit=5)

    assert ids == ["u1", "u2"]
    assert has_more is False
    assert calls[0]["KeyConditionExpression"].get_expression()["values"][1] == "acct-1"
    assert calls[1]["ExclusiveStartKey"] == {
        "accountId": "acct-1",
        "unitId": "u1",
        "pk": "UNIT#u1",
        "sk": "GRANT#acct-1",
    }


def test_we_owe_after_boundary_rejects_malformed_cursors_and_orders_mixed_directions() -> None:
    for bad in (["a"], [0, "2026-01-01"], [True, "2026-01-01", "w1"], [0, 1, "w1"], [0, "2026-01-01", 1]):
        with pytest.raises(AppError) as raised:
            _we_owe_after_boundary([0, "2026-01-01", "w1"], bad)
        assert raised.value.error_code == ErrorCode.INVALID_INPUT

    assert _we_owe_after_boundary([1, "2026-01-09", "w9"], [0, "2026-01-01", "w1"]) is True
    assert _we_owe_after_boundary([0, "2026-01-09", "w9"], [1, "2026-01-01", "w1"]) is False
    assert _we_owe_after_boundary([0, "2026-01-01", "w1"], [0, "2026-01-02", "w2"]) is True
    assert _we_owe_after_boundary([0, "2026-01-02", "w2"], [0, "2026-01-01", "w1"]) is False


def test_finalization_child_page_queries_without_python_row_filter_for_native_limit() -> None:
    for fn in (
        show_and_sell_finalization_models.finalization_return_line_rows_page,
        show_and_sell_finalization_models.finalization_sale_snapshot_rows_page,
        show_and_sell_finalization_models.finalization_work_snapshot_rows_page,
        show_and_sell_finalization_models.finalization_credit_rows_page,
    ):
        with patch.object(show_and_sell_models, "query_keyset_page", return_value=([], False)) as query:
            assert fn("e1", "fin-1", limit=20) == ([], False)
        assert query.call_args.kwargs["row_filter"] is None
        assert "FilterExpression" not in query.call_args.args[1]


def test_commitment_rows_page_uses_native_limit_when_unfiltered_and_filter_expression_when_active() -> None:
    with patch.object(show_and_sell_models, "query_keyset_page", return_value=([], False)) as query:
        show_and_sell_models.commitment_rows_page("prof-1", limit=5, include_cancelled=True)
    assert query.call_args.kwargs["row_filter"] is None
    assert "FilterExpression" not in query.call_args.args[1]

    with patch.object(show_and_sell_models, "query_keyset_page", return_value=([], False)) as query:
        show_and_sell_models.commitment_rows_page("prof-1", limit=5, include_cancelled=False, campaign_ids={"uc-1"})
    assert query.call_args.args[1]["FilterExpression"] == "#status = :status"
    row_filter = query.call_args.kwargs["row_filter"]
    assert row_filter({"unitCampaignId": "uc-1"}) is True
    assert row_filter({"unitCampaignId": "uc-2"}) is False


def test_list_campaign_events_page_uses_gsi_bounds_and_stops_at_limit_plus_one() -> None:
    calls: list[dict[str, object]] = []
    fake_table = MagicMock()

    def fake_query(**kwargs: object) -> dict[str, object]:
        calls.append(dict(kwargs))
        if "ExclusiveStartKey" not in kwargs:
            return {
                "Items": [{"showAndSellId": "e1"}],
                "LastEvaluatedKey": {
                    "unitCampaignId": "uc-1",
                    "startAt": "2026-01-01",
                    "pk": "SHOW_AND_SELL#e1",
                    "sk": "METADATA",
                },
            }
        return {"Items": [{"showAndSellId": "e2"}, {"showAndSellId": "e3"}]}

    fake_table.query.side_effect = fake_query

    def fake_load(ids: list[str]) -> list[dict[str, object]]:
        return [{"showAndSellId": eid, "pk": f"SHOW_AND_SELL#{eid}", "startAt": "2026-01-01"} for eid in ids]

    with (
        patch.object(show_and_sell_models, "tables", MagicMock(show_and_sells=fake_table)),
        patch.object(show_and_sell_models, "load_events_by_ids", side_effect=fake_load),
    ):
        rows, has_more = show_and_sell_models.list_campaign_events_page(
            "uc-1",
            limit=1,
            start_at="2026-01-01T00:00:00Z",
            end_at="2026-01-31T00:00:00Z",
        )
    assert [row["showAndSellId"] for row in rows] == ["e1"]
    assert has_more is True
    assert "BETWEEN :startAt AND :endAt" in str(calls[0]["KeyConditionExpression"])
    assert calls[1]["ExclusiveStartKey"] == {
        "unitCampaignId": "uc-1",
        "startAt": "2026-01-01",
        "pk": "SHOW_AND_SELL#e1",
        "sk": "METADATA",
    }

    fake_table.query.side_effect = None
    fake_table.query.return_value = {"Items": [{"showAndSellId": "e1"}]}
    with (
        patch.object(show_and_sell_models, "tables", MagicMock(show_and_sells=fake_table)),
        patch.object(show_and_sell_models, "load_events_by_ids", side_effect=fake_load),
    ):
        rows, has_more = show_and_sell_models.list_campaign_events_page(
            "uc-1",
            limit=2,
            start_at="2026-01-01T00:00:00Z",
            cursor_start_at="2026-01-01T00:00:00Z",
            cursor_pk="SHOW_AND_SELL#e0",
        )
    assert len(rows) == 1
    assert has_more is False
    assert "#startAt >= :startAt" in str(fake_table.query.call_args.kwargs["KeyConditionExpression"])
    assert fake_table.query.call_args.kwargs["ExclusiveStartKey"]["pk"] == "SHOW_AND_SELL#e0"

    with (
        patch.object(show_and_sell_models, "tables", MagicMock(show_and_sells=fake_table)),
        patch.object(show_and_sell_models, "load_events_by_ids", side_effect=fake_load),
    ):
        show_and_sell_models.list_campaign_events_page("uc-1", limit=2, end_at="2026-01-31T00:00:00Z")
    assert "#startAt <= :endAt" in str(fake_table.query.call_args.kwargs["KeyConditionExpression"])


def test_list_campaign_events_page_skips_unselected_rows() -> None:
    fake_table = MagicMock()
    fake_table.query.return_value = {"Items": [{"showAndSellId": "e1"}, {"showAndSellId": "e2"}]}
    with (
        patch.object(show_and_sell_models, "tables", MagicMock(show_and_sells=fake_table)),
        patch.object(
            show_and_sell_models,
            "load_events_by_ids",
            return_value=[{"showAndSellId": "e1"}, {"showAndSellId": "e2"}],
        ),
    ):
        rows, has_more = show_and_sell_models.list_campaign_events_page(
            "uc-1",
            limit=1,
            select=lambda row: row if row["showAndSellId"] == "e2" else None,
        )
    assert [row["showAndSellId"] for row in rows] == ["e2"]
    assert has_more is False


def test_scoped_credit_rows_page_paginates_gsi_chunks_and_stops_at_limit_plus_one() -> None:
    calls: list[dict[str, object]] = []
    fake_table = MagicMock(table_name="show-and-sells")

    def fake_query(**kwargs: object) -> dict[str, object]:
        calls.append(dict(kwargs))
        if "ExclusiveStartKey" not in kwargs:
            return {
                "Items": [
                    {"showAndSellId": "e1", "finalizationId": "f1", "profileId": "p1"},
                    {"showAndSellId": "e1", "finalizationId": "f1", "profileId": "p2"},
                ],
                "LastEvaluatedKey": {
                    "unitCampaignId": "uc-1",
                    "status": "APPROVED",
                    "pk": "SHOW_AND_SELL#e1",
                    "sk": "CREDIT#f1#p2",
                },
            }
        return {"Items": []}

    fake_table.query.side_effect = fake_query

    def fake_batch_get(_table_name: str, keys: list[dict[str, str]], on_item: object, **_kw: object) -> None:
        assert callable(on_item)
        for key in keys:
            on_item(
                {
                    "pk": key["pk"],
                    "sk": key["sk"],
                    "entityType": show_and_sell_finalization_models.CREDIT_ENTITY_TYPE,
                    "status": "APPROVED",
                    "showAndSellId": "e1",
                    "finalizationId": "f1",
                    "profileId": key["sk"].rsplit("#", 1)[-1],
                }
            )

    with (
        patch.object(show_and_sell_finalization_models, "tables", MagicMock(show_and_sells=fake_table)),
        patch.object(show_and_sell_finalization_models, "batch_get_chunked", side_effect=fake_batch_get),
    ):
        rows, has_more = show_and_sell_finalization_models.unit_campaign_credit_rows_page("uc-1", "APPROVED", limit=1)
    assert [row["profileId"] for row in rows] == ["p1"]
    assert has_more is True

    with (
        patch.object(show_and_sell_finalization_models, "tables", MagicMock(show_and_sells=fake_table)),
        patch.object(show_and_sell_finalization_models, "batch_get_chunked", side_effect=fake_batch_get),
    ):
        rows, has_more = show_and_sell_finalization_models.unit_campaign_credit_rows_page(
            "uc-1",
            "APPROVED",
            limit=2,
            row_filter=lambda row: row["profileId"] == "p2",
        )
    assert [row["profileId"] for row in rows] == ["p2"]
    assert has_more is False
    assert calls[2]["ExclusiveStartKey"]["sk"] == "CREDIT#f1#p2"

    fake_table.query.side_effect = None
    fake_table.query.return_value = {"Items": []}
    with (
        patch.object(show_and_sell_finalization_models, "tables", MagicMock(show_and_sells=fake_table)),
        patch.object(show_and_sell_finalization_models, "batch_get_chunked", side_effect=fake_batch_get),
    ):
        rows, has_more = show_and_sell_finalization_models.campaign_credit_rows_page(
            "camp-1",
            "APPROVED",
            limit=2,
            cursor_pk="SHOW_AND_SELL#e1",
            cursor_sk="CREDIT#f1#p1",
        )
    assert rows == []
    assert has_more is False
    assert fake_table.query.call_args.kwargs["ExclusiveStartKey"] == {
        "campaignId": "camp-1",
        "status": "APPROVED",
        "pk": "SHOW_AND_SELL#e1",
        "sk": "CREDIT#f1#p1",
    }


def test_event_in_window_rejects_authoritative_rows_outside_filter_bounds() -> None:
    window = {"startAt": "2026-01-10T00:00:00Z", "endAt": "2026-01-20T00:00:00Z"}
    assert _event_in_window({"startAt": "2026-01-09T23:59:59Z"}, window) is False
    assert _event_in_window({"startAt": "2026-01-20T00:00:01Z"}, window) is False
    assert _event_in_window({"startAt": "2026-01-15T00:00:00Z"}, window) is True


def test_list_campaign_events_page_sets_limit_and_hydrates_sub_batches() -> None:
    query_calls: list[dict[str, object]] = []
    batch_sizes: list[int] = []
    fake_table = MagicMock()

    def fake_query(**kwargs: object) -> dict[str, object]:
        query_calls.append(dict(kwargs))
        return {"Items": [{"showAndSellId": f"e{i}"} for i in range(6)]}

    def fake_load(ids: list[str]) -> list[dict[str, object]]:
        batch_sizes.append(len(ids))
        return [{"showAndSellId": eid, "pk": f"SHOW_AND_SELL#{eid}", "startAt": "2026-01-01"} for eid in ids]

    fake_table.query.side_effect = fake_query
    with (
        patch.object(show_and_sell_models, "tables", MagicMock(show_and_sells=fake_table)),
        patch.object(show_and_sell_models, "load_events_by_ids", side_effect=fake_load),
    ):
        rows, has_more = show_and_sell_models.list_campaign_events_page("uc-1", limit=1)

    assert [row["showAndSellId"] for row in rows] == ["e0"]
    assert has_more is True
    assert query_calls[0]["Limit"] == 100
    assert batch_sizes == [6]


def test_scoped_credit_rows_page_preserves_gsi_order_without_omitting_rows() -> None:
    # Physical GSI order is [pB, pA] while _credit_identity(pA) < _credit_identity(pB).
    # Re-sorting before paginating with ExclusiveStartKey would silently omit pB on page 2.
    gsi_items = [
        {"showAndSellId": "e1", "finalizationId": "f1", "profileId": "pB", "status": "APPROVED"},
        {"showAndSellId": "e1", "finalizationId": "f1", "profileId": "pA", "status": "APPROVED"},
    ]
    fake_table = MagicMock(table_name="show-and-sells")

    def fake_query(**kwargs: object) -> dict[str, object]:
        start_key = kwargs.get("ExclusiveStartKey")
        if start_key is None:
            return {"Items": gsi_items}
        assert isinstance(start_key, dict)
        idx = next(
            i
            for i, item in enumerate(gsi_items)
            if f"CREDIT#{item['finalizationId']}#{item['profileId']}" == start_key["sk"]
        )
        return {"Items": gsi_items[idx + 1 :]}

    def fake_batch_get(_table_name: str, keys: list[dict[str, str]], on_item: object, **_kw: object) -> None:
        assert callable(on_item)
        # Return out of order to ensure _collect_credit_chunk restores GSI order.
        for key in reversed(keys):
            on_item(
                {
                    "pk": key["pk"],
                    "sk": key["sk"],
                    "entityType": show_and_sell_finalization_models.CREDIT_ENTITY_TYPE,
                    "status": "APPROVED",
                    "showAndSellId": "e1",
                    "finalizationId": "f1",
                    "profileId": key["sk"].rsplit("#", 1)[-1],
                }
            )

    fake_table.query.side_effect = fake_query
    with (
        patch.object(show_and_sell_finalization_models, "tables", MagicMock(show_and_sells=fake_table)),
        patch.object(show_and_sell_finalization_models, "batch_get_chunked", side_effect=fake_batch_get),
    ):
        page1, more1 = show_and_sell_finalization_models.unit_campaign_credit_rows_page("uc-1", "APPROVED", limit=1)
        assert [row["profileId"] for row in page1] == ["pB"]
        assert more1 is True

        page2, more2 = show_and_sell_finalization_models.unit_campaign_credit_rows_page(
            "uc-1",
            "APPROVED",
            limit=1,
            cursor_pk=page1[0]["pk"],
            cursor_sk=page1[0]["sk"],
        )
        assert [row["profileId"] for row in page2] == ["pA"]
        assert more2 is False


def test_scoped_credit_rows_page_sets_limit_hydrates_sub_batches_and_supports_unfiltered_gsi_paging() -> None:
    query_calls: list[dict[str, object]] = []
    batch_sizes: list[int] = []
    fake_table = MagicMock(table_name="show-and-sells")

    def fake_query(**kwargs: object) -> dict[str, object]:
        query_calls.append(dict(kwargs))
        all_items = [
            {"showAndSellId": "", "finalizationId": "f1", "profileId": "skip"},
            {"showAndSellId": "e1", "finalizationId": "f1", "profileId": "p1", "status": "APPROVED"},
            {"showAndSellId": "e1", "finalizationId": "f1", "profileId": "p1", "status": "APPROVED"},
            {"showAndSellId": "e1", "finalizationId": "f1", "profileId": "p2", "status": "APPROVED"},
            {"showAndSellId": "e1", "finalizationId": "f1", "profileId": "p3", "status": "SUSPENDED"},
            {"showAndSellId": "e1", "finalizationId": "f1", "profileId": "p4", "status": "SUSPENDED"},
            {"showAndSellId": "e1", "finalizationId": "f1", "profileId": "p5", "status": "SUPERSEDED"},
        ]
        values = kwargs.get("ExpressionAttributeValues")
        status_filter = values.get(":status") if isinstance(values, dict) else None
        if status_filter is None:
            return {"Items": all_items}
        return {"Items": [item for item in all_items if item.get("status", status_filter) == status_filter]}

    base_rows = {
        "CREDIT#f1#p1": {"status": "SUPERSEDED"},  # stale relative to GSI item (APPROVED)
        "CREDIT#f1#p2": {"status": "SUSPENDED", "entityType": "OtherEntity"},
        "CREDIT#f1#p3": {"status": "SUSPENDED"},
        "CREDIT#f1#p4": {"status": "SUPERSEDED"},  # drifted outside allowed_statuses
        "CREDIT#f1#p5": {"status": "SUPERSEDED"},
    }

    def fake_batch_get(_table_name: str, keys: list[dict[str, str]], on_item: object, **_kw: object) -> None:
        assert callable(on_item)
        batch_sizes.append(len(keys))
        for key in keys:
            spec = base_rows.get(key["sk"])
            if spec is None:
                continue
            on_item(
                {
                    "pk": key["pk"],
                    "sk": key["sk"],
                    "entityType": spec.get("entityType", show_and_sell_finalization_models.CREDIT_ENTITY_TYPE),
                    "status": spec["status"],
                    "showAndSellId": "e1",
                    "finalizationId": "f1",
                    "profileId": key["sk"].rsplit("#", 1)[-1],
                }
            )

    fake_table.query.side_effect = fake_query
    with (
        patch.object(show_and_sell_finalization_models, "tables", MagicMock(show_and_sells=fake_table)),
        patch.object(show_and_sell_finalization_models, "batch_get_chunked", side_effect=fake_batch_get),
    ):
        rows, has_more = show_and_sell_finalization_models.campaign_credit_rows_page(
            "camp-1",
            None,
            allowed_statuses=("APPROVED", "SUSPENDED"),
            limit=1,
            cursor_pk="SHOW_AND_SELL#e1",
            cursor_sk="CREDIT#f1#p0",
            cursor_status="APPROVED",
        )

    assert [row["profileId"] for row in rows] == ["p3"]
    assert has_more is False
    assert query_calls[0]["KeyConditionExpression"] == "#scope = :scope AND #status = :status"
    assert query_calls[0]["ExpressionAttributeValues"][":status"] == "APPROVED"
    assert query_calls[0]["FilterExpression"] == "#entityType = :creditType"
    assert query_calls[0]["Limit"] == 100
    assert query_calls[0]["ExclusiveStartKey"] == {
        "campaignId": "camp-1",
        "status": "APPROVED",
        "pk": "SHOW_AND_SELL#e1",
        "sk": "CREDIT#f1#p0",
    }
    assert query_calls[1]["KeyConditionExpression"] == "#scope = :scope AND #status = :status"
    assert query_calls[1]["ExpressionAttributeValues"][":status"] == "SUSPENDED"
    assert query_calls[1]["FilterExpression"] == "#entityType = :creditType"
    assert "ExclusiveStartKey" not in query_calls[1]
    assert batch_sizes[0] == 2  # floored batch window deduped p1 and skipped 1 malformed entry

    # Direct checks for missing/disallowed cursor_status, wanted mismatch, and allowed mismatch.
    with pytest.raises(AppError) as raised:
        show_and_sell_finalization_models.unit_campaign_credit_rows_page(
            "uc-1", None, limit=2, cursor_pk="SHOW_AND_SELL#e1", cursor_sk="CREDIT#f1#p1"
        )
    assert raised.value.error_code == ErrorCode.INVALID_INPUT

    with pytest.raises(AppError) as raised:
        show_and_sell_finalization_models.campaign_credit_rows_page(
            "camp-1",
            None,
            allowed_statuses=("APPROVED", "SUSPENDED"),
            limit=2,
            cursor_pk="SHOW_AND_SELL#e1",
            cursor_sk="CREDIT#f1#p1",
            cursor_status="SUPERSEDED",
        )
    assert raised.value.error_code == ErrorCode.INVALID_INPUT

    # First page with allowed_statuses and no cursor starts at the first sorted status.
    query_calls.clear()

    def empty_query(**kwargs: object) -> dict[str, object]:
        query_calls.append(dict(kwargs))
        return {"Items": []}

    fake_table.query.side_effect = empty_query
    with (
        patch.object(show_and_sell_finalization_models, "tables", MagicMock(show_and_sells=fake_table)),
        patch.object(show_and_sell_finalization_models, "batch_get_chunked", side_effect=fake_batch_get),
    ):
        assert show_and_sell_finalization_models.campaign_credit_rows_page(
            "camp-1", None, allowed_statuses=("APPROVED", "SUSPENDED"), limit=1
        ) == ([], False)
    assert [call["ExpressionAttributeValues"][":status"] for call in query_calls] == ["APPROVED", "SUSPENDED"]

    # First page of an unfiltered query with no allowed_statuses queries #scope = :scope with no #status filter.
    query_calls.clear()
    with (
        patch.object(show_and_sell_finalization_models, "tables", MagicMock(show_and_sells=fake_table)),
        patch.object(show_and_sell_finalization_models, "batch_get_chunked", side_effect=fake_batch_get),
    ):
        assert show_and_sell_finalization_models.unit_campaign_credit_rows_page("uc-1", None, limit=1) == ([], False)
    assert query_calls[0]["KeyConditionExpression"] == "#scope = :scope"
    assert query_calls[0]["FilterExpression"] == "#entityType = :creditType"

    # Unfiltered query with allowed_statuses stops as soon as the first partition hits limit + 1.
    query_calls.clear()
    base_rows["CREDIT#f1#p6"] = {"status": "SUSPENDED"}

    def suspended_query(**kwargs: object) -> dict[str, object]:
        query_calls.append(dict(kwargs))
        return {
            "Items": [
                {"showAndSellId": "e1", "finalizationId": "f1", "profileId": "p3", "status": "SUSPENDED"},
                {"showAndSellId": "e1", "finalizationId": "f1", "profileId": "p6", "status": "SUSPENDED"},
            ]
        }

    fake_table.query.side_effect = suspended_query
    with (
        patch.object(show_and_sell_finalization_models, "tables", MagicMock(show_and_sells=fake_table)),
        patch.object(show_and_sell_finalization_models, "batch_get_chunked", side_effect=fake_batch_get),
    ):
        rows, has_more = show_and_sell_finalization_models.campaign_credit_rows_page(
            "camp-1",
            None,
            allowed_statuses=("APPROVED", "SUSPENDED"),
            limit=1,
            cursor_pk="SHOW_AND_SELL#e1",
            cursor_sk="CREDIT#f1#p0",
            cursor_status="SUSPENDED",
        )
    assert [row["profileId"] for row in rows] == ["p3"]
    assert has_more is True
    assert len(query_calls) == 1
    assert query_calls[0]["ExpressionAttributeValues"][":status"] == "SUSPENDED"
    assert query_calls[0]["ExclusiveStartKey"]["status"] == "SUSPENDED"

    # Restore fake_query for remaining assertions in this test.
    fake_table.query.side_effect = fake_query

    assert (
        show_and_sell_finalization_models._credit_row_matches(
            {"entityType": show_and_sell_finalization_models.CREDIT_ENTITY_TYPE, "status": "SUSPENDED"},
            None,
            "APPROVED",
            None,
            None,
        )
        is False
    )
    assert (
        show_and_sell_finalization_models._credit_row_matches(
            {"entityType": show_and_sell_finalization_models.CREDIT_ENTITY_TYPE, "status": "SUPERSEDED"},
            None,
            None,
            frozenset({"APPROVED", "SUSPENDED"}),
            None,
        )
        is False
    )

    # Empty sub-batch (only invalid entries) hits the `if ordered:` false branch cleanly.
    assert (
        show_and_sell_finalization_models._collect_credit_chunk(
            [{"showAndSellId": "", "finalizationId": "", "profileId": ""}],
            None,
            None,
            [],
            1,
            None,
        )
        is False
    )

    # Bounded Limit + sub-batch early stop when unfiltered query has >= limit+1 valid rows.
    valid_items = [
        {"showAndSellId": "e1", "finalizationId": "f1", "profileId": f"p{i}", "status": "APPROVED"} for i in range(6)
    ]
    batch_sizes.clear()
    fake_table.query.side_effect = None
    fake_table.query.return_value = {"Items": valid_items}

    def fake_batch_valid(_table_name: str, keys: list[dict[str, str]], on_item: object, **_kw: object) -> None:
        assert callable(on_item)
        batch_sizes.append(len(keys))
        for key in keys:
            on_item(
                {
                    "pk": key["pk"],
                    "sk": key["sk"],
                    "entityType": show_and_sell_finalization_models.CREDIT_ENTITY_TYPE,
                    "status": "APPROVED",
                    "showAndSellId": "e1",
                    "finalizationId": "f1",
                    "profileId": key["sk"].rsplit("#", 1)[-1],
                }
            )

    with (
        patch.object(show_and_sell_finalization_models, "tables", MagicMock(show_and_sells=fake_table)),
        patch.object(show_and_sell_finalization_models, "batch_get_chunked", side_effect=fake_batch_valid),
    ):
        rows, has_more = show_and_sell_finalization_models.unit_campaign_credit_rows_page("uc-1", None, limit=1)
    assert [row["profileId"] for row in rows] == ["p0"]
    assert has_more is True
    assert batch_sizes == [6]


def test_unfiltered_credit_handlers_use_native_paged_gsi_helpers() -> None:
    from src.handlers import participant_data, show_and_sell_finalization_reads

    row = {
        "pk": "SHOW_AND_SELL#e1",
        "sk": "CREDIT#f1#p1",
        "showAndSellId": "e1",
        "finalizationId": "f1",
        "unitCampaignId": "uc-1",
        "campaignId": "camp-1",
        "profileId": "p1",
        "allocationId": "alloc-1",
        "actualMinutes": 60,
        "baseAmountCents": 1000,
        "roundingCreditCents": 0,
        "amountCents": 1000,
        "status": "APPROVED",
        "createdAt": "2026-01-01T00:00:00Z",
        "updatedAt": "2026-01-01T00:00:00Z",
    }

    with (
        patch.object(participant_data, "scout_campaign_read_scope", return_value=("camp-1", "uc-1", {"p1"})),
        patch.object(
            show_and_sell_finalization_models,
            "campaign_credit_rows_page",
            return_value=([row], True),
        ) as paged,
        patch.object(
            show_and_sell_finalization_models,
            "campaign_credit_rows",
            side_effect=AssertionError("must not materialize all credit partitions"),
        ),
        patch.object(participant_data, "_credit_event_version", return_value=1),
    ):
        result = participant_data._scout_campaign_credit_allocations(
            {"arguments": {"campaignId": "camp-1", "unitCampaignId": "uc-1", "page": {"limit": 1}}}, "acct-1"
        )
    assert result["pageInfo"]["hasNextPage"] is True
    assert result["pageInfo"]["endCursor"]
    assert paged.call_args.args == ("camp-1", None)
    assert paged.call_args.kwargs["allowed_statuses"] == sorted(show_and_sell_finalization_models.ALLOCATION_STATUSES)
    assert paged.call_args.kwargs["authoritative_status"] is True

    with (
        patch.object(show_and_sell_finalization_reads, "_credit_admin_guard", return_value={"unitCampaignId": "uc-1"}),
        patch.object(
            show_and_sell_finalization_models,
            "unit_campaign_credit_rows_page",
            return_value=([row], True),
        ) as unit_paged,
        patch.object(
            show_and_sell_finalization_models,
            "unit_campaign_credit_rows",
            side_effect=AssertionError("must not materialize all credit partitions"),
        ),
        patch.object(show_and_sell_finalization_reads, "_credit_version_number", return_value=1),
    ):
        unit_result = show_and_sell_finalization_reads.unit_campaign_credit_allocations(
            {"arguments": {"unitCampaignId": "uc-1", "page": {"limit": 1}}}, "acct-1"
        )
    assert unit_result["pageInfo"]["hasNextPage"] is True
    assert unit_result["pageInfo"]["endCursor"]
    assert unit_paged.call_args.args == ("uc-1", None)
    assert unit_paged.call_args.kwargs["allowed_statuses"] == sorted(
        show_and_sell_finalization_models.ALLOCATION_STATUSES
    )
    assert unit_paged.call_args.kwargs["authoritative_status"] is True


def test_credit_scope_and_candidate_helpers_filter_non_visible_and_incomplete_rows() -> None:
    from src.handlers import participant_data

    assert (
        participant_data._credit_row_in_scope(
            {"status": "SUPERSEDED", "unitCampaignId": "uc-1", "profileId": "p1"}, "uc-1", {"p1"}
        )
        is False
    )

    with patch.object(
        show_and_sell_finalization_models,
        "query_all_items",
        side_effect=[
            [
                {"entityType": "OtherEntity", "showAndSellId": "e1", "finalizationId": "f1", "profileId": "p1"},
                {
                    "entityType": show_and_sell_finalization_models.CREDIT_ENTITY_TYPE,
                    "showAndSellId": "e1",
                    "finalizationId": "",
                    "profileId": "p1",
                },
                {
                    "entityType": show_and_sell_finalization_models.CREDIT_ENTITY_TYPE,
                    "showAndSellId": "e1",
                    "finalizationId": "f1",
                    "profileId": "p1",
                },
            ],
            [],
            [],
        ],
    ):
        candidates = show_and_sell_finalization_models._credit_candidates(
            show_and_sell_finalization_models.CREDIT_UNIT_CAMPAIGN_INDEX,
            show_and_sell_finalization_models.UNIT_CAMPAIGN_ID_ATTRIBUTE,
            "uc-1",
        )
    assert candidates == [("e1", "f1", "p1")]


def test_list_campaign_events_page_preserves_gsi_order_and_uses_gsi_cursor_key() -> None:
    # Tied startAt in physical GSI order [bbb, aaa, ccc]; base-table startAt for bbb drifted forward.
    gsi_items = [
        {"showAndSellId": "", "startAt": "2026-01-10", "pk": "SHOW_AND_SELL#skip"},
        {"showAndSellId": "bbb", "startAt": "2026-01-10", "pk": "SHOW_AND_SELL#bbb"},
        {"showAndSellId": "bbb", "startAt": "2026-01-10", "pk": "SHOW_AND_SELL#bbb"},
        {"showAndSellId": "missing", "startAt": "2026-01-10", "pk": "SHOW_AND_SELL#missing"},
        {"showAndSellId": "aaa", "startAt": "2026-01-10", "pk": "SHOW_AND_SELL#aaa"},
        {"showAndSellId": "ccc", "startAt": "2026-01-10", "pk": "SHOW_AND_SELL#ccc"},
    ]
    base_events = {
        "bbb": {"showAndSellId": "bbb", "pk": "SHOW_AND_SELL#bbb", "startAt": "2026-01-25"},
        "aaa": {"showAndSellId": "aaa", "pk": "SHOW_AND_SELL#aaa", "startAt": "2026-01-10"},
        "ccc": {"showAndSellId": "ccc", "pk": "SHOW_AND_SELL#ccc", "startAt": "2026-01-10"},
    }
    fake_table = MagicMock()

    def fake_query(**kwargs: object) -> dict[str, object]:
        start_key = kwargs.get("ExclusiveStartKey")
        if start_key is None:
            return {"Items": gsi_items}
        assert isinstance(start_key, dict)
        idx = max(i for i, item in enumerate(gsi_items) if item["pk"] == start_key["pk"])
        return {"Items": gsi_items[idx + 1 :]}

    def fake_load(ids: list[str]) -> list[dict[str, object]]:
        # Mimic load_events_by_ids sorting by (startAt, showAndSellId).
        rows = [base_events[eid] for eid in ids if eid in base_events]
        return sorted(rows, key=lambda r: (str(r["startAt"]), str(r["showAndSellId"])))

    fake_table.query.side_effect = fake_query
    with (
        patch.object(show_and_sell_models, "tables", MagicMock(show_and_sells=fake_table)),
        patch.object(show_and_sell_models, "load_events_by_ids", side_effect=fake_load),
    ):
        cursor1: list[str] = []
        page1, more1 = show_and_sell_models.list_campaign_events_page("uc-1", limit=1, cursor_out=cursor1)
        assert [r["showAndSellId"] for r in page1] == ["bbb"]
        assert more1 is True
        # Must use GSI startAt (2026-01-10), not drifted base-table startAt (2026-01-25).
        assert cursor1 == ["2026-01-10", "SHOW_AND_SELL#bbb"]

        cursor2: list[str] = []
        page2, more2 = show_and_sell_models.list_campaign_events_page(
            "uc-1", limit=1, cursor_start_at=cursor1[0], cursor_pk=cursor1[1], cursor_out=cursor2
        )
        assert [r["showAndSellId"] for r in page2] == ["aaa"]
        assert more2 is True
        assert cursor2 == ["2026-01-10", "SHOW_AND_SELL#aaa"]

        page3, more3 = show_and_sell_models.list_campaign_events_page(
            "uc-1", limit=1, cursor_start_at=cursor2[0], cursor_pk=cursor2[1]
        )
        assert [r["showAndSellId"] for r in page3] == ["ccc"]
        assert more3 is False

    # Empty sub-batch with only skipped IDs hits the `if not entries:` branch.
    assert show_and_sell_models._collect_event_chunk([{"showAndSellId": ""}], [], [], set(), 1, None) is False


def test_inventory_operations_keyset_cursors_survive_mid_walk_inserts() -> None:
    import base64
    import json

    from src.handlers import inventory_operations

    def _decode_cursor(token: str) -> dict[str, object]:
        payload = json.loads(base64.urlsafe_b64decode(token.encode("utf-8")).decode("utf-8"))
        assert "k" in payload and "o" not in payload
        return dict(payload)

    # 1. inventoryPositions (unfiltered, sorted by productId) + empty page_pids guard
    sections: dict[str, dict[str, object]] = {"prod-b": {}, "prod-c": {}}
    with (
        patch.object(inventory_operations, "campaign_admin_guard", return_value={"unitCampaignId": "uc-1"}),
        patch.object(
            inventory_operations.inventory_models, "campaign_product_sections", side_effect=lambda *_: sections
        ) as sections_mock,
        patch.object(
            inventory_operations,
            "position_payload",
            side_effect=lambda _uc, pid, _b: {"productId": pid},
        ),
    ):
        p1 = inventory_operations._inventory_positions(
            {"arguments": {"unitCampaignId": "uc-1", "page": {"limit": 1}}}, "a"
        )
        assert [i["productId"] for i in p1["items"]] == ["prod-b"]
        assert _decode_cursor(p1["pageInfo"]["endCursor"])["k"] == ["prod-b"]
        # Insert a row sorting ahead of page 1's last key mid-walk.
        sections["prod-a"] = {}
        p2 = inventory_operations._inventory_positions(
            {"arguments": {"unitCampaignId": "uc-1", "page": {"limit": 1, "cursor": p1["pageInfo"]["endCursor"]}}}, "a"
        )
        assert [i["productId"] for i in p2["items"]] == ["prod-c"]
        assert p2["pageInfo"]["hasNextPage"] is False

        # Explicit productIds paginated past the end skips campaign_product_sections entirely.
        from src.utils.pagination import cursor_scope, encode_keyset_cursor

        past_end_scope = cursor_scope("inventoryPositions#uc-1#prod-a")
        past_end_cursor = encode_keyset_cursor(past_end_scope, [0, "prod-a"])
        sections_mock.reset_mock()
        empty_page = inventory_operations._inventory_positions(
            {
                "arguments": {
                    "unitCampaignId": "uc-1",
                    "productIds": ["prod-a"],
                    "page": {"limit": 1, "cursor": past_end_cursor},
                }
            },
            "a",
        )
        assert empty_page["items"] == []
        assert empty_page["pageInfo"]["hasNextPage"] is False
        sections_mock.assert_not_called()

    # 2. scoutCustodyBalances
    custody_rows = [
        {"productId": "prod-b", "profileId": "p1", "quantity": 2},
        {"productId": "prod-c", "profileId": "p1", "quantity": 3},
    ]
    with (
        patch.object(inventory_operations, "campaign_admin_guard", return_value={"unitCampaignId": "uc-1"}),
        patch.object(
            inventory_operations.inventory_models, "campaign_custody_rows", side_effect=lambda *_, **__: custody_rows
        ),
        patch.object(inventory_operations, "custody_payload", side_effect=lambda r: dict(r)),
    ):
        c1 = inventory_operations._scout_custody_balances(
            {"arguments": {"unitCampaignId": "uc-1", "page": {"limit": 1}}}, "a"
        )
        assert [i["productId"] for i in c1["items"]] == ["prod-b"]
        assert _decode_cursor(c1["pageInfo"]["endCursor"])["k"] == ["prod-b", "p1"]
        custody_rows.insert(0, {"productId": "prod-a", "profileId": "p1", "quantity": 1})
        c2 = inventory_operations._scout_custody_balances(
            {"arguments": {"unitCampaignId": "uc-1", "page": {"limit": 1, "cursor": c1["pageInfo"]["endCursor"]}}}, "a"
        )
        assert [i["productId"] for i in c2["items"]] == ["prod-c"]
        assert c2["pageInfo"]["hasNextPage"] is False

    # 3. orderFulfillments
    fulfillment_rows = [
        {"createdAt": "2026-01-02T00:00:00+00:00", "fulfillmentId": "f2"},
        {"createdAt": "2026-01-03T00:00:00+00:00", "fulfillmentId": "f3"},
    ]
    with (
        patch.object(inventory_operations, "_order_for_fulfillment", return_value={"orderId": "ord-1"}),
        patch.object(
            inventory_operations.order_fulfillment_models, "fulfillment_rows", side_effect=lambda *_: fulfillment_rows
        ),
        patch.object(
            inventory_operations.order_fulfillment_models, "fulfillment_payload", side_effect=lambda r: dict(r)
        ),
    ):
        f1 = inventory_operations._order_fulfillments({"arguments": {"orderId": "ord-1", "page": {"limit": 1}}}, "a")
        assert [i["fulfillmentId"] for i in f1["items"]] == ["f2"]
        assert _decode_cursor(f1["pageInfo"]["endCursor"])["k"] == ["2026-01-02T00:00:00+00:00", "f2"]
        fulfillment_rows.insert(0, {"createdAt": "2026-01-01T00:00:00+00:00", "fulfillmentId": "f1"})
        f2 = inventory_operations._order_fulfillments(
            {"arguments": {"orderId": "ord-1", "page": {"limit": 1, "cursor": f1["pageInfo"]["endCursor"]}}}, "a"
        )
        assert [i["fulfillmentId"] for i in f2["items"]] == ["f3"]
        assert f2["pageInfo"]["hasNextPage"] is False

    # 4. unitScoutCampaignOrders (indexed path: page 1 checks unindexed once, page 2 skips check)
    indexed_orders = [
        {"orderId": "ord-2", "orderDate": "2026-01-02T00:00:00Z", "unitCampaignId": "uc-1"},
        {"orderId": "ord-1", "orderDate": "2026-01-01T00:00:00Z", "unitCampaignId": "uc-1"},
    ]
    iter_page_sizes: list[object] = []

    def fake_iter_orders(
        _uc: str, *, upper_sort_key: object = None, page_size: object = None, **_kw: object
    ) -> list[dict[str, object]]:
        iter_page_sizes.append(page_size)
        if upper_sort_key is None:
            return list(indexed_orders)
        return [
            r
            for r in indexed_orders
            if inventory_operations.order_fulfillment_models.build_order_sort_key(r["orderDate"], r["orderId"])
            <= str(upper_sort_key)
        ]

    with (
        patch.object(inventory_operations, "campaign_admin_guard", return_value={"unitCampaignId": "uc-1"}),
        patch.object(
            inventory_operations.order_fulfillment_models,
            "scout_campaign_has_unindexed_joined_orders",
            return_value=False,
        ) as unindexed_check,
        patch.object(
            inventory_operations.order_fulfillment_models,
            "iter_unit_campaign_order_rows",
            side_effect=fake_iter_orders,
        ),
        patch.object(
            inventory_operations.order_fulfillment_models,
            "scout_campaign_order_rows",
            side_effect=AssertionError("must use orderSortKey GSI when indexed"),
        ),
        patch.object(inventory_operations, "_unit_order_payload", side_effect=lambda r: dict(r)),
    ):
        o1 = inventory_operations._unit_scout_campaign_orders(
            {"arguments": {"unitCampaignId": "uc-1", "campaignId": "sc-1", "page": {"limit": 1}}}, "a"
        )
        assert [i["orderId"] for i in o1["items"]] == ["ord-2"]
        assert _decode_cursor(o1["pageInfo"]["endCursor"])["k"] == ["2026-01-02T00:00:00+00:00", "ord-2"]
        assert unindexed_check.call_count == 1
        assert iter_page_sizes == [2]

        # Insert newer order sorting ahead of page 1's last key mid-walk.
        indexed_orders.insert(0, {"orderId": "ord-3", "orderDate": "2026-01-03T00:00:00Z", "unitCampaignId": "uc-1"})
        o2 = inventory_operations._unit_scout_campaign_orders(
            {
                "arguments": {
                    "unitCampaignId": "uc-1",
                    "campaignId": "sc-1",
                    "page": {"limit": 1, "cursor": o1["pageInfo"]["endCursor"]},
                }
            },
            "a",
        )
        assert [i["orderId"] for i in o2["items"]] == ["ord-1"]
        assert o2["pageInfo"]["hasNextPage"] is False
        # Continuation page must NOT re-run scout_campaign_has_unindexed_joined_orders.
        assert unindexed_check.call_count == 1
        assert iter_page_sizes == [2, 2]

        # Malformed or foreign cursor fails immediately without touching DynamoDB.
        with pytest.raises(AppError) as raised:
            inventory_operations._unit_scout_campaign_orders(
                {"arguments": {"unitCampaignId": "uc-1", "campaignId": "sc-1", "page": {"cursor": "bad"}}}, "a"
            )
        assert raised.value.error_code == ErrorCode.INVALID_INPUT
        assert unindexed_check.call_count == 1

    # Legacy fallback path: page 1 checks unindexed once; page 2 stays on legacy path without re-checking.
    with (
        patch.object(inventory_operations, "campaign_admin_guard", return_value={"unitCampaignId": "uc-1"}),
        patch.object(
            inventory_operations.order_fulfillment_models,
            "scout_campaign_has_unindexed_joined_orders",
            return_value=True,
        ) as legacy_unindexed_check,
        patch.object(
            inventory_operations.order_fulfillment_models,
            "iter_unit_campaign_order_rows",
            side_effect=AssertionError("legacy walk must stay on fallback path"),
        ),
        patch.object(
            inventory_operations.order_fulfillment_models,
            "scout_campaign_order_rows",
            return_value=list(indexed_orders),
        ),
        patch.object(inventory_operations, "_unit_order_payload", side_effect=lambda r: dict(r)),
    ):
        legacy1 = inventory_operations._unit_scout_campaign_orders(
            {"arguments": {"unitCampaignId": "uc-1", "campaignId": "sc-1", "page": {"limit": 1}}}, "a"
        )
        assert [i["orderId"] for i in legacy1["items"]] == ["ord-3"]
        assert legacy1["pageInfo"]["hasNextPage"] is True
        assert legacy_unindexed_check.call_count == 1

        legacy2 = inventory_operations._unit_scout_campaign_orders(
            {
                "arguments": {
                    "unitCampaignId": "uc-1",
                    "campaignId": "sc-1",
                    "page": {"limit": 1, "cursor": legacy1["pageInfo"]["endCursor"]},
                }
            },
            "a",
        )
        assert [i["orderId"] for i in legacy2["items"]] == ["ord-2"]
        assert legacy2["pageInfo"]["hasNextPage"] is True
        assert legacy_unindexed_check.call_count == 1


def test_scout_custody_balances_sorts_product_ids_with_hash_separator() -> None:
    from src.handlers import inventory_operations

    # DynamoDB sk order places PRODUCT#A#B#CUSTODY#p1 before PRODUCT#A#CUSTODY#p1
    # because 'B' < 'C'; sorting by _custody_key keeps "A" before "A#B" with no drop.
    custody_rows = [
        {"productId": "A#B", "profileId": "p1", "withScoutQty": 2},
        {"productId": "A", "profileId": "p1", "withScoutQty": 3},
    ]
    with (
        patch.object(inventory_operations, "campaign_admin_guard", return_value={"unitCampaignId": "uc-1"}),
        patch.object(inventory_operations.inventory_models, "campaign_custody_rows", return_value=custody_rows),
        patch.object(inventory_operations, "custody_payload", side_effect=lambda r: dict(r)),
    ):
        page1 = inventory_operations._scout_custody_balances(
            {"arguments": {"unitCampaignId": "uc-1", "page": {"limit": 1}}}, "a"
        )
        page2 = inventory_operations._scout_custody_balances(
            {
                "arguments": {
                    "unitCampaignId": "uc-1",
                    "page": {"limit": 1, "cursor": page1["pageInfo"]["endCursor"]},
                }
            },
            "a",
        )
    assert [row["productId"] for row in page1["items"]] == ["A"]
    assert page1["pageInfo"]["hasNextPage"] is True
    assert [row["productId"] for row in page2["items"]] == ["A#B"]
    assert page2["pageInfo"]["hasNextPage"] is False
    assert page1["totalWithScoutQty"] == 5


def test_unit_campaign_credit_allocations_preserves_authoritative_status_during_gsi_lag() -> None:
    from src.handlers import show_and_sell_finalization_reads
    from src.utils.pagination import decode_string_cursor

    query_calls: list[dict[str, object]] = []
    fake_table = MagicMock(table_name="show-and-sells")

    # Credit p1 was just approved on the base table while its GSI entry still carries SUSPENDED.
    gsi_items = [
        {"showAndSellId": "e1", "finalizationId": "f1", "profileId": "p1", "status": "SUSPENDED"},
        {"showAndSellId": "e1", "finalizationId": "f1", "profileId": "p2", "status": "SUSPENDED"},
    ]

    def fake_query(**kwargs: object) -> dict[str, object]:
        query_calls.append(dict(kwargs))
        values = kwargs.get("ExpressionAttributeValues")
        status_key = values.get(":status") if isinstance(values, dict) else None
        items = [item for item in gsi_items if item["status"] == status_key]
        start_key = kwargs.get("ExclusiveStartKey")
        if isinstance(start_key, dict):
            target_profile = str(start_key["sk"]).rsplit("#", 1)[-1]
            idx = next((i for i, item in enumerate(items) if item["profileId"] == target_profile), -1)
            items = items[idx + 1 :]
        return {"Items": items}

    base_rows = {
        "CREDIT#f1#p1": "APPROVED",
        "CREDIT#f1#p2": "SUSPENDED",
    }

    def fake_batch_get(_table_name: str, keys: list[dict[str, str]], on_item: object, **_kw: object) -> None:
        assert callable(on_item)
        for key in keys:
            on_item(
                {
                    "pk": key["pk"],
                    "sk": key["sk"],
                    "entityType": show_and_sell_finalization_models.CREDIT_ENTITY_TYPE,
                    "status": base_rows[key["sk"]],
                    "showAndSellId": "e1",
                    "finalizationId": "f1",
                    "unitCampaignId": "uc-1",
                    "campaignId": "camp-1",
                    "profileId": key["sk"].rsplit("#", 1)[-1],
                    "allocationId": f"alloc-{key['sk']}",
                    "actualMinutes": 60,
                    "baseAmountCents": 1000,
                    "roundingCreditCents": 0,
                    "amountCents": 1000,
                    "createdAt": "2026-01-01T00:00:00Z",
                    "updatedAt": "2026-01-01T00:00:00Z",
                }
            )

    fake_table.query.side_effect = fake_query
    with (
        patch.object(show_and_sell_finalization_reads, "_credit_admin_guard", return_value={"unitCampaignId": "uc-1"}),
        patch.object(show_and_sell_finalization_reads, "_credit_version_number", return_value=1),
        patch.object(show_and_sell_finalization_models, "tables", MagicMock(show_and_sells=fake_table)),
        patch.object(show_and_sell_finalization_models, "batch_get_chunked", side_effect=fake_batch_get),
    ):
        # Filtered by status=APPROVED still finds p1 despite lagging SUSPENDED GSI entry.
        filtered = show_and_sell_finalization_reads.unit_campaign_credit_allocations(
            {"arguments": {"unitCampaignId": "uc-1", "status": "APPROVED", "page": {"limit": 1}}}, "acct-1"
        )
        assert [row["profileId"] for row in filtered["items"]] == ["p1"]
        assert filtered["items"][0]["status"] == "APPROVED"
        assert filtered["pageInfo"]["hasNextPage"] is False

        # Unfiltered page 1 returns p1 with base status APPROVED and emits GSI cursor status SUSPENDED.
        page1 = show_and_sell_finalization_reads.unit_campaign_credit_allocations(
            {"arguments": {"unitCampaignId": "uc-1", "page": {"limit": 1}}}, "acct-1"
        )
        assert [row["profileId"] for row in page1["items"]] == ["p1"]
        assert page1["items"][0]["status"] == "APPROVED"
        assert page1["pageInfo"]["hasNextPage"] is True
        cursor = page1["pageInfo"]["endCursor"]
        assert cursor
        decoded_scope = show_and_sell_finalization_reads.cursor_scope(
            "unitCampaignCreditAllocations#uc-1#[null,null,null,null]"
        )
        assert decode_string_cursor(decoded_scope, cursor, expected_count=3) == [
            "SHOW_AND_SELL#e1",
            "CREDIT#f1#p1",
            "SUSPENDED",
        ]

        # Page 2 resumes in SUSPENDED using the GSI cursor status instead of rewinding to APPROVED.
        query_calls.clear()
        page2 = show_and_sell_finalization_reads.unit_campaign_credit_allocations(
            {"arguments": {"unitCampaignId": "uc-1", "page": {"limit": 1, "cursor": cursor}}}, "acct-1"
        )
        assert [row["profileId"] for row in page2["items"]] == ["p2"]
        assert page2["pageInfo"]["hasNextPage"] is False
        assert query_calls[0]["ExclusiveStartKey"]["status"] == "SUSPENDED"

        # Direct call with matched_cursors=None still matches rows cleanly.
        matched_without_cursors: list[dict[str, object]] = []
        assert (
            show_and_sell_finalization_models._collect_credit_chunk(
                gsi_items[:1],
                None,
                None,
                matched_without_cursors,
                1,
                None,
                authoritative_status=True,
            )
            is False
        )
        assert [row["profileId"] for row in matched_without_cursors] == ["p1"]


def test_scout_campaign_credit_allocations_preserves_authoritative_status_during_gsi_lag() -> None:
    from src.handlers import participant_data
    from src.utils.pagination import decode_string_cursor

    query_calls: list[dict[str, object]] = []
    fake_table = MagicMock(table_name="show-and-sells")

    # p1 transitioned SUSPENDED -> APPROVED on the base table while its GSI entry still carries SUSPENDED.
    # p3 transitioned SUSPENDED -> SUPERSEDED and must never be returned to participants.
    gsi_items = [
        {"showAndSellId": "e1", "finalizationId": "f1", "profileId": "p1", "status": "SUSPENDED"},
        {"showAndSellId": "e1", "finalizationId": "f1", "profileId": "p3", "status": "SUSPENDED"},
        {"showAndSellId": "e1", "finalizationId": "f1", "profileId": "p2", "status": "SUSPENDED"},
    ]

    def fake_query(**kwargs: object) -> dict[str, object]:
        query_calls.append(dict(kwargs))
        values = kwargs.get("ExpressionAttributeValues")
        status_key = values.get(":status") if isinstance(values, dict) else None
        items = [item for item in gsi_items if item["status"] == status_key]
        start_key = kwargs.get("ExclusiveStartKey")
        if isinstance(start_key, dict):
            target_profile = str(start_key["sk"]).rsplit("#", 1)[-1]
            idx = next((i for i, item in enumerate(items) if item["profileId"] == target_profile), -1)
            items = items[idx + 1 :]
        return {"Items": items}

    base_rows = {
        "CREDIT#f1#p1": "APPROVED",
        "CREDIT#f1#p2": "SUSPENDED",
        "CREDIT#f1#p3": "SUPERSEDED",
    }

    def fake_batch_get(_table_name: str, keys: list[dict[str, str]], on_item: object, **_kw: object) -> None:
        assert callable(on_item)
        for key in keys:
            on_item(
                {
                    "pk": key["pk"],
                    "sk": key["sk"],
                    "entityType": show_and_sell_finalization_models.CREDIT_ENTITY_TYPE,
                    "status": base_rows[key["sk"]],
                    "showAndSellId": "e1",
                    "finalizationId": "f1",
                    "unitCampaignId": "uc-1",
                    "campaignId": "camp-1",
                    "profileId": key["sk"].rsplit("#", 1)[-1],
                    "allocationId": f"alloc-{key['sk']}",
                    "actualMinutes": 60,
                    "baseAmountCents": 1000,
                    "roundingCreditCents": 0,
                    "amountCents": 1000,
                    "createdAt": "2026-01-01T00:00:00Z",
                    "updatedAt": "2026-01-01T00:00:00Z",
                }
            )

    fake_table.query.side_effect = fake_query
    with (
        patch.object(
            participant_data, "scout_campaign_read_scope", return_value=("camp-1", "uc-1", {"p1", "p2", "p3"})
        ),
        patch.object(participant_data, "_credit_event_version", return_value=1),
        patch.object(show_and_sell_finalization_models, "tables", MagicMock(show_and_sells=fake_table)),
        patch.object(show_and_sell_finalization_models, "batch_get_chunked", side_effect=fake_batch_get),
    ):
        # creditState=APPROVED still finds p1 despite lagging SUSPENDED GSI entry.
        filtered = participant_data._scout_campaign_credit_allocations(
            {
                "arguments": {
                    "campaignId": "camp-1",
                    "unitCampaignId": "uc-1",
                    "creditState": "APPROVED",
                    "page": {"limit": 1},
                }
            },
            "acct-1",
        )
        assert [row["profileId"] for row in filtered["items"]] == ["p1"]
        assert filtered["items"][0]["creditState"] == "APPROVED"
        assert filtered["pageInfo"]["hasNextPage"] is False

        # Unfiltered page 1 returns p1 (base APPROVED), emits GSI cursor status SUSPENDED.
        page1 = participant_data._scout_campaign_credit_allocations(
            {"arguments": {"campaignId": "camp-1", "unitCampaignId": "uc-1", "page": {"limit": 1}}}, "acct-1"
        )
        assert [row["profileId"] for row in page1["items"]] == ["p1"]
        assert page1["items"][0]["creditState"] == "APPROVED"
        assert page1["pageInfo"]["hasNextPage"] is True
        cursor = page1["pageInfo"]["endCursor"]
        assert cursor
        decoded_scope = participant_data.cursor_scope("scoutCampaignCreditAllocations#camp-1#uc-1#")
        assert decode_string_cursor(decoded_scope, cursor, expected_count=3) == [
            "SHOW_AND_SELL#e1",
            "CREDIT#f1#p1",
            "SUSPENDED",
        ]

        # Page 2 resumes in SUSPENDED, hides p3 (base SUPERSEDED), and returns p2.
        query_calls.clear()
        page2 = participant_data._scout_campaign_credit_allocations(
            {"arguments": {"campaignId": "camp-1", "unitCampaignId": "uc-1", "page": {"limit": 1, "cursor": cursor}}},
            "acct-1",
        )
        assert [row["profileId"] for row in page2["items"]] == ["p2"]
        assert page2["items"][0]["creditState"] == "SUSPENDED"
        assert page2["pageInfo"]["hasNextPage"] is False
        assert query_calls[0]["ExclusiveStartKey"]["status"] == "SUSPENDED"
