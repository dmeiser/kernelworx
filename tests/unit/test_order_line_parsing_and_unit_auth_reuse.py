from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List

import pytest

from src.handlers import inventory_operations, unit_common
from src.handlers.unit_operations import REVOKE_GRANT_FIELD, UPDATE_UNIT_FIELD, handle_unit_operation
from src.utils import dynamodb, unit_models
from src.utils.errors import AppError, ErrorCode
from src.utils.unit_auth import require_unit_admin, require_unit_admin_with_unit
from tests.unit.show_sell_fixtures import account_id, grant_item, unit_item, unit_operation_event

AVERY = account_id("Avery")
CASEY = "77777777-7777-4777-8777-777777777777"
RILEY = account_id("Riley")
PACK_ID = "unit-pack-3149-aurora"


def _seed_unit(units_table: Any, *, admins: List[str]) -> None:
    units_table.put_item(
        Item=unit_item(PACK_ID, "Pack", 3149, "Aurora", "CO", created_by=AVERY, admin_count=len(admins))
    )
    for admin in admins:
        units_table.put_item(Item=grant_item(PACK_ID, admin, created_by=AVERY))


class _RecordingUnitsTable:
    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.get_keys: List[Dict[str, Any]] = []

    def get_item(self, **kwargs: Any) -> Dict[str, Any]:
        self.get_keys.append(dict(kwargs["Key"]))
        return self._inner.get_item(**kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def _line(line_id: str | None, product_id: str = "prod-1") -> Dict[str, Any]:
    row: Dict[str, Any] = {
        "productId": product_id,
        "productName": f"Product {product_id}",
        "quantity": 1,
        "fulfilledQuantity": 0,
        "pricePerUnit": "5.00",
        "subtotal": "5.00",
    }
    if line_id is not None:
        row["lineItemId"] = line_id
    return row


def _order(order_id: str, order_date: str, lines: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "campaignId": "CAMPAIGN#c1",
        "orderId": order_id,
        "profileId": "PROFILE#p1",
        "unitId": PACK_ID,
        "unitCampaignId": "SUC#uc1",
        "orderDate": order_date,
        "orderTotal": "15.00",
        "customerName": "Pat",
        "paymentMethod": "CASH",
        "fulfillmentVersion": 0,
        "lineItems": lines,
    }


def test_order_line_rows_parses_dates_once_and_skips_stamp_when_all_lines_have_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sort_calls: List[str] = []
    parse_calls: List[Any] = []
    stamp_calls: List[str] = []

    real_sort_instant = inventory_operations._order_sort_instant
    real_parse_timestamp = unit_models.parse_timestamp
    real_stamp = inventory_operations._order_line_stamp

    def spy_sort(value: str) -> datetime:
        sort_calls.append(value)
        return real_sort_instant(value)

    def spy_parse(value: Any) -> datetime | None:
        parse_calls.append(value)
        return real_parse_timestamp(value)

    def spy_stamp(order: Any) -> str:
        stamp_calls.append(str(order["orderId"]))
        return real_stamp(order)

    monkeypatch.setattr(inventory_operations, "_order_sort_instant", spy_sort)
    monkeypatch.setattr(unit_models, "parse_timestamp", spy_parse)
    monkeypatch.setattr(inventory_operations, "_order_line_stamp", spy_stamp)

    orders = [
        _order("ORDER#1", "2026-11-10T12:00:00Z", [_line("L1"), _line("L2"), _line("L3")]),
        _order("ORDER#empty", "2026-11-10T12:00:00Z", []),
        _order("ORDER#outside", "2026-10-01T12:00:00Z", [_line("L9")]),
    ]
    filters: Dict[str, Any] = {
        "campaignId": "CAMPAIGN#c1",
        "profileId": None,
        "productId": None,
        "fulfilled": None,
        "startAt": "2026-11-01T00:00:00Z",
        "endAt": "2026-11-30T23:59:59Z",
    }

    rows = inventory_operations._order_line_rows(orders, filters, inventory_operations._participant_order_line_payload)

    assert [row["fact"]["lineItemId"] for row in rows] == ["L1", "L2", "L3"]
    assert all(row["stamp"] == "" for row in rows)
    assert all(row["sortKey"][4] == "" for row in rows)
    assert stamp_calls == []
    # Once for ORDER#1, once for ORDER#outside; ORDER#empty is skipped before parsing.
    assert sort_calls == ["2026-11-10T12:00:00Z", "2026-10-01T12:00:00Z"]
    # startAt + endAt parsed once total, plus once per non-empty order date.
    assert parse_calls == [
        "2026-11-01T00:00:00Z",
        "2026-11-30T23:59:59Z",
        "2026-11-10T12:00:00Z",
        "2026-10-01T12:00:00Z",
    ]


def test_order_line_rows_computes_stamp_once_when_any_line_lacks_id(monkeypatch: pytest.MonkeyPatch) -> None:
    sort_calls: List[str] = []
    stamp_calls: List[str] = []
    real_sort_instant = inventory_operations._order_sort_instant
    real_stamp = inventory_operations._order_line_stamp

    def spy_sort(value: str) -> datetime:
        sort_calls.append(value)
        return real_sort_instant(value)

    def spy_stamp(order: Any) -> str:
        stamp_calls.append(str(order["orderId"]))
        return real_stamp(order)

    monkeypatch.setattr(inventory_operations, "_order_sort_instant", spy_sort)
    monkeypatch.setattr(inventory_operations, "_order_line_stamp", spy_stamp)

    order = _order("ORDER#mixed", "2026-11-10T12:00:00Z", [_line("L1"), _line(None, "prod-2"), _line(None, "prod-3")])
    filters: Dict[str, Any] = {
        "campaignId": "CAMPAIGN#c1",
        "profileId": None,
        "productId": None,
        "fulfilled": None,
        "startAt": None,
        "endAt": None,
    }

    rows = inventory_operations._order_line_rows([order], filters, inventory_operations._participant_order_line_payload)

    assert len(rows) == 3
    assert stamp_calls == ["ORDER#mixed"]
    assert sort_calls == ["2026-11-10T12:00:00Z"]
    expected_stamp = real_stamp(order)
    assert rows[0]["sortKey"][4] == ""
    assert rows[1]["sortKey"][4] == expected_stamp
    assert rows[2]["sortKey"][4] == expected_stamp
    assert all(row["stamp"] == expected_stamp for row in rows)


def test_selected_order_line_rows_skips_stamp_and_parses_order_date_once(monkeypatch: pytest.MonkeyPatch) -> None:
    sort_calls: List[str] = []
    stamp_calls: List[str] = []
    real_sort_instant = inventory_operations._order_sort_instant
    real_stamp = inventory_operations._order_line_stamp

    monkeypatch.setattr(
        inventory_operations,
        "_order_sort_instant",
        lambda value: (sort_calls.append(value), real_sort_instant(value))[1],
    )
    monkeypatch.setattr(
        inventory_operations,
        "_order_line_stamp",
        lambda order: (stamp_calls.append(str(order["orderId"])), real_stamp(order))[1],
    )

    filters: Dict[str, Any] = {
        "campaignId": "CAMPAIGN#c1",
        "profileId": None,
        "productId": None,
        "fulfilled": None,
        "startAt": "2026-11-01T00:00:00Z",
        "endAt": "2026-11-30T23:59:59Z",
    }
    start_bound, end_bound = inventory_operations._parse_date_window(filters)

    assert (
        inventory_operations._selected_order_line_rows(
            _order("ORDER#empty", "2026-11-10T12:00:00Z", []),
            filters,
            None,
            start_bound=start_bound,
            end_bound=end_bound,
        )
        == []
    )
    assert (
        inventory_operations._selected_order_line_rows(
            _order("ORDER#outside", "2026-10-01T12:00:00Z", [_line("L9")]),
            filters,
            None,
            start_bound=start_bound,
            end_bound=end_bound,
        )
        == []
    )

    rows = inventory_operations._selected_order_line_rows(
        _order("ORDER#1", "2026-11-10T12:00:00Z", [_line("L1"), _line("L2"), _line("L3")]),
        filters,
        None,
        start_bound=start_bound,
        end_bound=end_bound,
    )
    assert len(rows) == 3
    assert stamp_calls == []
    assert sort_calls == ["2026-10-01T12:00:00Z", "2026-11-10T12:00:00Z"]


def test_require_unit_admin_with_unit_reuses_unit_read(units_table: Any) -> None:
    _seed_unit(units_table, admins=[AVERY])
    recording = _RecordingUnitsTable(units_table)
    dynamodb.override_table("units", recording)

    unit, grant = require_unit_admin_with_unit(AVERY, PACK_ID)
    assert unit["unitId"] == PACK_ID
    assert grant["accountId"] == AVERY
    assert [key["sk"] for key in recording.get_keys] == ["METADATA", f"GRANT#{AVERY}"]

    recording.get_keys.clear()
    active_unit = unit_common.require_active_admin(AVERY, PACK_ID)
    assert active_unit["unitId"] == PACK_ID
    assert [key["sk"] for key in recording.get_keys] == ["METADATA", f"GRANT#{AVERY}"]

    recording.get_keys.clear()
    assert require_unit_admin(AVERY, PACK_ID)["accountId"] == AVERY
    assert [key["sk"] for key in recording.get_keys] == ["METADATA", f"GRANT#{AVERY}"]

    with pytest.raises(AppError) as missing:
        require_unit_admin_with_unit(RILEY, "unit-does-not-exist")
    assert missing.value.error_code == ErrorCode.NOT_FOUND


def test_update_unit_and_revoke_grant_do_not_reread_unit_after_auth(units_table: Any) -> None:
    _seed_unit(units_table, admins=[AVERY, CASEY])
    recording = _RecordingUnitsTable(units_table)
    dynamodb.override_table("units", recording)

    updated = handle_unit_operation(
        unit_operation_event(
            UPDATE_UNIT_FIELD,
            AVERY,
            input={
                "unitId": PACK_ID,
                "city": "Boulder",
                "version": {"expectedVersion": 1},
                "idempotency": {"idempotencyKey": "perf24-update-1"},
            },
        ),
        None,
    )
    assert updated["city"] == "Boulder"
    metadata_reads_update = [key for key in recording.get_keys if key["sk"] == "METADATA"]
    # 1 read during require_unit_admin_with_unit + 1 post-write read for the returned payload.
    assert len(metadata_reads_update) == 2

    recording.get_keys.clear()
    revoked = handle_unit_operation(
        unit_operation_event(
            REVOKE_GRANT_FIELD,
            AVERY,
            input={
                "unitId": PACK_ID,
                "accountId": CASEY,
                "version": {"expectedVersion": 2},
                "idempotency": {"idempotencyKey": "perf24-revoke-1"},
            },
        ),
        None,
    )
    assert revoked["adminCount"] == 1
    metadata_reads_revoke = [key for key in recording.get_keys if key["sk"] == "METADATA"]
    # 1 read during require_unit_admin_with_unit + 1 post-write read for the returned payload.
    assert len(metadata_reads_revoke) == 2
