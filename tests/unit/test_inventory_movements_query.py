from __future__ import annotations

from typing import Any, Dict, List

import pytest
from botocore.exceptions import ClientError

from src.utils import inventory_models as inv
from src.utils.dynamodb import tables
from tests.unit.dynamodb_query_guard import key_attributes_by_index, violating_key_attribute
from tests.unit.table_schemas import create_inventory_table_schema

CAMPAIGN = "uc-pack-3149-fall-2026"
OTHER_CAMPAIGN = "uc-crew-529-denver"
PRODUCT = "CATALOG#fixture-default#prod-1"
SIBLING = "CATALOG#fixture-default#prod-10"
NESTED = "CATALOG#fixture-default#prod-1#MOVEMENT"
SCOUT = "PROFILE#devon-uuid"
EVENT = "SSE#morning"
NOW = "2026-11-07T08:00:00+00:00"
LATER = "2026-11-07T09:00:00+00:00"

_SCOPES = key_attributes_by_index(create_inventory_table_schema())


def _movement(product_id: str, movement_id: str, occurred_at: str, **overrides: Any) -> Dict[str, Any]:
    arguments: Dict[str, Any] = {
        "movement_id": movement_id,
        "unit_campaign_id": CAMPAIGN,
        "product_id": product_id,
        "movement_type": inv.RECEIPT,
        "actor_account_id": "acct-avery",
        "occurred_at": occurred_at,
        "idempotency_key": f"idem-{movement_id}",
        "kernel_physical_delta": 1,
        "inventory_version": 1,
    }
    arguments.update(overrides)
    return inv.build_inventory_movement_item(**arguments)


def _seed(inventory_table: Any) -> None:
    for item in (
        inv.build_inventory_balance_item(
            unit_campaign_id=CAMPAIGN, product_id=PRODUCT, kernel_physical_qty=3, now_iso=NOW
        ),
        inv.build_event_inventory_allocation_item(
            unit_campaign_id=CAMPAIGN,
            product_id=PRODUCT,
            show_and_sell_id=EVENT,
            start_at=NOW,
            end_at=LATER,
            allocated_qty=2,
            now_iso=NOW,
        ),
        inv.build_scout_custody_balance_item(
            unit_campaign_id=CAMPAIGN,
            product_id=PRODUCT,
            profile_id=SCOUT,
            campaign_id="CAMPAIGN#devon-fixture",
            with_scout_qty=1,
            now_iso=NOW,
        ),
        _movement(PRODUCT, "mov-1", NOW),
        _movement(PRODUCT, "mov-2", LATER, movement_type=inv.STOCK_ADJUSTMENT, reason="miscount"),
        _movement(SIBLING, "mov-3", LATER),
        _movement(NESTED, "mov-4", LATER),
        _movement(PRODUCT, "mov-other", LATER, unit_campaign_id=OTHER_CAMPAIGN),
    ):
        inventory_table.put_item(Item=item)


def test_the_sort_key_filter_this_read_used_to_carry_is_the_call_the_service_refuses(
    inventory_table: Any,
) -> None:
    with pytest.raises(ClientError) as raised:
        tables.inventory.query(
            KeyConditionExpression="#pk = :pk",
            ExpressionAttributeNames={"#sk": "sk"},
            ExpressionAttributeValues={":pk": inv.inventory_pk(CAMPAIGN), ":marker": f"#{inv.MOVEMENT_SK_MARKER}#"},
            FilterExpression="contains(#sk, :marker)",
        )
    error = raised.value.response["Error"]
    assert error["Code"] == "ValidationException"
    assert error["Message"] == (
        "Filter Expression can only contain non-primary key attributes: Primary key attribute: sk"
    )


def test_a_scan_may_still_filter_the_sort_key_because_a_scan_has_no_key_condition(
    inventory_table: Any,
) -> None:
    _seed(inventory_table)
    response = tables.inventory.scan(
        ExpressionAttributeNames={"#sk": "sk"},
        ExpressionAttributeValues={":prefix": inv.product_scope_prefix(PRODUCT)},
        FilterExpression="begins_with(#sk, :prefix)",
    )
    assert response["Items"]


def test_an_index_query_may_filter_a_base_table_key_attribute_that_the_index_does_not_key(
    inventory_table: Any,
) -> None:
    _seed(inventory_table)
    inventory_table.put_item(
        Item=_movement(
            PRODUCT,
            "mov-issue",
            LATER,
            movement_type=inv.SCOUT_ISSUE,
            profile_id=SCOUT,
            show_and_sell_id=EVENT,
            with_scout_delta=1,
            kernel_physical_delta=0,
        )
    )
    response = tables.inventory.query(
        IndexName="showAndSellId-index",
        KeyConditionExpression="showAndSellId = :event",
        ExpressionAttributeNames={"#sk": "sk"},
        ExpressionAttributeValues={
            ":event": EVENT,
            ":prefix": inv.MOVEMENT_SK_PREFIX,
        },
        FilterExpression="begins_with(#sk, :prefix)",
    )
    assert [row["movementId"] for row in response["Items"]] == ["mov-issue"]


def test_a_value_placeholder_named_like_a_key_is_not_an_attribute_reference(inventory_table: Any) -> None:
    _seed(inventory_table)
    response = tables.inventory.query(
        KeyConditionExpression="#pk = :pk",
        ExpressionAttributeNames={"#pk": "pk", "#entityType": inv.ENTITY_TYPE_ATTRIBUTE},
        ExpressionAttributeValues={":pk": inv.inventory_pk(CAMPAIGN), ":sk": inv.MOVEMENT_ENTITY_TYPE},
        FilterExpression="#entityType = :sk",
    )
    assert len(response["Items"]) == 4


@pytest.mark.parametrize(
    ("filter_expression", "names", "expected"),
    [
        ("contains(#sk, :marker)", {"#sk": "sk"}, "sk"),
        ("#sk = :metadata", {"#sk": "sk"}, "sk"),
        ("begins_with(pk, :prefix)", {}, "pk"),
        ("#pk = :pk and begins_with(#sk, :prefix)", {"#pk": "pk", "#sk": "sk"}, "pk"),
        ("sk.nested = :value", {}, "sk"),
        ("#entityType = :movementEntityType", {"#entityType": inv.ENTITY_TYPE_ATTRIBUTE}, None),
        ("#entityType = :movementEntityType and #productId = :movementProductId", {}, None),
        ("#movementType = :movementType and #occurredAt >= :startAt", {}, None),
        ("#entityType = :sk", {}, None),
        ("attribute_not_exists(version)", {}, None),
        ("size(#entityType) > :length", {"#entityType": inv.ENTITY_TYPE_ATTRIBUTE}, None),
    ],
)
def test_the_guard_names_the_key_attribute_a_filter_over_reaches_and_nothing_else(
    filter_expression: str, names: Dict[str, str], expected: str | None
) -> None:
    params = {"TableName": "kernelworx-inventory-ue1-dev", "FilterExpression": filter_expression}
    if names:
        params["ExpressionAttributeNames"] = names
    assert violating_key_attribute(params, _SCOPES) == expected


def test_an_index_scope_joins_the_rejection_for_its_own_keys() -> None:
    params = {
        "TableName": "kernelworx-inventory-ue1-dev",
        "IndexName": "showAndSellId-index",
        "FilterExpression": "#event = :event",
        "ExpressionAttributeNames": {"#event": "showAndSellId"},
    }
    assert violating_key_attribute(params, _SCOPES) == "showAndSellId"
    params["FilterExpression"] = "#sk = :metadata"
    params["ExpressionAttributeNames"] = {"#sk": "sk"}
    assert violating_key_attribute(params, _SCOPES) is None


def test_the_history_read_names_no_key_attribute_in_its_filter(inventory_table: Any, monkeypatch: Any) -> None:
    captured: List[Dict[str, Any]] = []
    real_query_all_items = inv.query_all_items

    def _capture(table: Any, query_kwargs: Dict[str, Any], max_items: Any = None) -> List[Dict[str, Any]]:
        captured.append(dict(query_kwargs))
        return real_query_all_items(table, query_kwargs, max_items=max_items)

    monkeypatch.setattr(inv, "query_all_items", _capture)
    _seed(inventory_table)
    inv.list_inventory_movements(CAMPAIGN)
    inv.list_inventory_movements(CAMPAIGN, product_id=PRODUCT, movement_type=inv.RECEIPT)

    assert len(captured) == 3
    for query in captured:
        assert violating_key_attribute(query, _SCOPES) is None
    campaign_wide, product_index, product_legacy = captured
    assert campaign_wide["IndexName"] == "unitCampaignId-occurredAt-index"
    assert campaign_wide["KeyConditionExpression"] == "#unitCampaignId = :unitCampaignId"
    assert campaign_wide["ExpressionAttributeValues"][":unitCampaignId"] == CAMPAIGN
    assert campaign_wide["FilterExpression"] == "#entityType = :movementEntityType"
    assert product_index["IndexName"] == "campaignProductId-occurredAt-index"
    assert product_index["KeyConditionExpression"] == "#campaignProductId = :campaignProductId"
    assert product_index["ExpressionAttributeValues"][":campaignProductId"] == inv.campaign_product_key(
        CAMPAIGN, PRODUCT
    )
    assert product_legacy["KeyConditionExpression"] == "#pk = :pk and begins_with(#sk, :prefix)"
    assert product_legacy["ExpressionAttributeValues"][":prefix"] == inv.product_movement_prefix(PRODUCT)


def test_a_history_read_answers_only_movement_rows_of_one_campaign(inventory_table: Any) -> None:
    _seed(inventory_table)
    rows = inv.list_inventory_movements(CAMPAIGN)
    assert [row["movementId"] for row in rows] == ["mov-1", "mov-2", "mov-3", "mov-4"]
    assert all(row[inv.ENTITY_TYPE_ATTRIBUTE] == inv.MOVEMENT_ENTITY_TYPE for row in rows)


def test_a_product_filter_selects_one_product_even_when_another_id_contains_it(inventory_table: Any) -> None:
    _seed(inventory_table)
    rows = inv.list_inventory_movements(CAMPAIGN, product_id=PRODUCT)
    assert [row["movementId"] for row in rows] == ["mov-1", "mov-2"]
    assert all(row[inv.PRODUCT_ID_ATTRIBUTE] == PRODUCT for row in rows)
    assert [row["movementId"] for row in inv.list_inventory_movements(CAMPAIGN, product_id=NESTED)] == ["mov-4"]


def test_every_other_filter_still_selects_its_own_slice(inventory_table: Any) -> None:
    _seed(inventory_table)
    tables.inventory.put_item(
        Item=_movement(
            PRODUCT,
            "mov-issue",
            LATER,
            movement_type=inv.SCOUT_ISSUE,
            profile_id=SCOUT,
            show_and_sell_id=EVENT,
            with_scout_delta=1,
            kernel_physical_delta=0,
        )
    )
    assert [row["movementId"] for row in inv.list_inventory_movements(CAMPAIGN, movement_type=inv.SCOUT_ISSUE)] == [
        "mov-issue"
    ]
    assert [row["movementId"] for row in inv.list_inventory_movements(CAMPAIGN, show_and_sell_id=EVENT)] == [
        "mov-issue"
    ]
    assert [row["movementId"] for row in inv.list_inventory_movements(CAMPAIGN, profile_id=SCOUT)] == ["mov-issue"]
    assert [row["movementId"] for row in inv.list_inventory_movements(CAMPAIGN, start_at=LATER)] == [
        "mov-2",
        "mov-3",
        "mov-4",
        "mov-issue",
    ]
    assert [row["movementId"] for row in inv.list_inventory_movements(CAMPAIGN, end_at=NOW)] == ["mov-1"]
    combined = inv.list_inventory_movements(CAMPAIGN, product_id=PRODUCT, movement_type=inv.STOCK_ADJUSTMENT)
    assert [(row["movementId"], row[inv.REASON_ATTRIBUTE]) for row in combined] == [("mov-2", "miscount")]


def test_position_reads_bound_sort_key_range_and_exclude_movements(inventory_table: Any, monkeypatch: Any) -> None:
    tables.inventory.put_item(
        Item=inv.build_inventory_balance_item(
            unit_campaign_id=CAMPAIGN, product_id=PRODUCT, kernel_physical_qty=10, now_iso=NOW
        )
    )
    tables.inventory.put_item(
        Item=inv.build_scout_custody_balance_item(
            unit_campaign_id=CAMPAIGN,
            product_id=PRODUCT,
            profile_id=SCOUT,
            campaign_id="CAMPAIGN#devon",
            with_scout_qty=2,
            now_iso=NOW,
        )
    )
    tables.inventory.put_item(
        Item=inv.build_event_inventory_allocation_item(
            unit_campaign_id=CAMPAIGN,
            product_id=PRODUCT,
            show_and_sell_id=EVENT,
            start_at=NOW,
            end_at=LATER,
            allocated_qty=3,
            now_iso=NOW,
        )
    )
    emoji_event = "\U0001f600-emoji-event"
    tables.inventory.put_item(
        Item=inv.build_event_inventory_allocation_item(
            unit_campaign_id=CAMPAIGN,
            product_id=PRODUCT,
            show_and_sell_id=emoji_event,
            start_at=NOW,
            end_at=LATER,
            allocated_qty=1,
            now_iso=NOW,
        )
    )
    for index in range(10):
        tables.inventory.put_item(Item=_movement(PRODUCT, f"mov-bulk-{index}", f"2026-11-07T08:{index:02d}:00+00:00"))

    captured: List[Dict[str, Any]] = []
    real_query = tables.inventory.query

    def _capture_query(**kwargs: Any) -> Dict[str, Any]:
        captured.append(dict(kwargs))
        return real_query(**kwargs)

    monkeypatch.setattr(tables.inventory, "query", _capture_query)

    rows = inv.read_inventory_product_rows(CAMPAIGN, PRODUCT)
    assert {row[inv.ENTITY_TYPE_ATTRIBUTE] for row in rows} == {
        inv.BALANCE_ENTITY_TYPE,
        inv.CUSTODY_ENTITY_TYPE,
        inv.ALLOCATION_ENTITY_TYPE,
    }
    assert any(row.get(inv.SHOW_AND_SELL_ID_ATTRIBUTE) == emoji_event for row in rows)
    product_query = captured[-1]
    assert product_query["KeyConditionExpression"] == "#pk = :pk and #sk BETWEEN :start and :end"
    assert product_query["ExpressionAttributeValues"][":start"].startswith(inv.PRODUCT_KEY_PREFIX)
    assert product_query["ExpressionAttributeValues"][":end"].startswith(inv.PRODUCT_KEY_PREFIX)
    assert violating_key_attribute(product_query, _SCOPES) is None

    campaign_rows = inv.read_campaign_inventory_rows(CAMPAIGN)
    assert all(row[inv.ENTITY_TYPE_ATTRIBUTE] != inv.MOVEMENT_ENTITY_TYPE for row in campaign_rows)
    campaign_query = captured[-1]
    assert campaign_query["KeyConditionExpression"] == "#pk = :pk and begins_with(#sk, :productPrefix)"
    assert campaign_query["ExpressionAttributeValues"][":productPrefix"] == inv.PRODUCT_KEY_PREFIX
    assert "#entityType IN (:balance, :allocation, :custody)" in campaign_query["FilterExpression"]
    assert violating_key_attribute(campaign_query, _SCOPES) is None


def test_custody_and_allocation_reads_use_exact_keys_and_prefixes(inventory_table: Any, monkeypatch: Any) -> None:
    tables.inventory.put_item(
        Item=inv.build_scout_custody_balance_item(
            unit_campaign_id=CAMPAIGN,
            product_id=PRODUCT,
            profile_id=SCOUT,
            campaign_id="CAMPAIGN#devon",
            with_scout_qty=2,
            now_iso=NOW,
        )
    )
    tables.inventory.put_item(
        Item=inv.build_event_inventory_allocation_item(
            unit_campaign_id=CAMPAIGN,
            product_id=PRODUCT,
            show_and_sell_id=EVENT,
            start_at=NOW,
            end_at=LATER,
            allocated_qty=3,
            now_iso=NOW,
        )
    )

    assert [r["profileId"] for r in inv.campaign_custody_rows(CAMPAIGN, profile_id=SCOUT, product_id=PRODUCT)] == [
        SCOUT
    ]
    assert inv.campaign_custody_rows(CAMPAIGN, profile_id="PROFILE#missing", product_id=PRODUCT) == []
    assert [r["profileId"] for r in inv.campaign_custody_rows(CAMPAIGN, product_id=PRODUCT)] == [SCOUT]
    assert [r["profileId"] for r in inv.campaign_custody_rows(CAMPAIGN, profile_id=SCOUT)] == [SCOUT]
    assert [r["profileId"] for r in inv.campaign_custody_rows(CAMPAIGN, profile_id=SCOUT, consistent=False)] == [SCOUT]

    assert [
        r["showAndSellId"]
        for r in inv.campaign_allocation_rows(CAMPAIGN, product_id=PRODUCT, show_and_sell_id=EVENT, status="OPEN")
    ] == [EVENT]
    assert inv.campaign_allocation_rows(CAMPAIGN, product_id=PRODUCT, show_and_sell_id=EVENT, status="RELEASED") == []
    assert inv.campaign_allocation_rows(CAMPAIGN, product_id=PRODUCT, show_and_sell_id="SSE#missing") == []
    assert [r["showAndSellId"] for r in inv.campaign_allocation_rows(CAMPAIGN, product_id=PRODUCT)] == [EVENT]
    assert [
        r["showAndSellId"] for r in inv.campaign_allocation_rows(CAMPAIGN, show_and_sell_id=EVENT, status="OPEN")
    ] == [EVENT]
    assert inv.campaign_allocation_rows(CAMPAIGN, show_and_sell_id=EVENT, status="CANCELLED") == []

    # Wrong entityType stored at exact custody key returns empty.
    monkeypatch.setattr(inv, "read_scout_custody", lambda *_args: {"entityType": inv.BALANCE_ENTITY_TYPE})
    assert inv.campaign_custody_rows(CAMPAIGN, profile_id=SCOUT, product_id=PRODUCT) == []
    assert inv.product_inventory_sections([{"entityType": inv.MOVEMENT_ENTITY_TYPE}]) == {
        "balance": [],
        "allocations": [],
        "custody": [],
    }
    monkeypatch.setattr(inv, "read_campaign_inventory_rows", lambda *_args: [{"entityType": inv.MOVEMENT_ENTITY_TYPE}])
    assert inv.campaign_product_sections(CAMPAIGN) == {}


def test_product_movement_page_uses_bounded_reverse_query_and_cursor(inventory_table: Any, monkeypatch: Any) -> None:
    for minute in range(5):
        tables.inventory.put_item(Item=_movement(PRODUCT, f"mov-p-{minute}", f"2026-11-07T08:0{minute}:00+00:00"))
    tables.inventory.put_item(Item=_movement(NESTED, "mov-nested", "2026-11-07T08:09:00+00:00"))

    captured: List[Dict[str, Any]] = []
    real_query = tables.inventory.query

    def _capture_query(**kwargs: Any) -> Dict[str, Any]:
        captured.append(dict(kwargs))
        return real_query(**kwargs)

    monkeypatch.setattr(tables.inventory, "query", _capture_query)

    page1, has_more1 = inv.list_inventory_movements_page(CAMPAIGN, product_id=PRODUCT, limit=2, consistent=True)
    assert [r["movementId"] for r in page1] == ["mov-p-4", "mov-p-3"]
    assert has_more1 is True
    new_query, legacy_query = captured[-2], captured[-1]
    assert new_query["ScanIndexForward"] is False
    assert new_query["Limit"] == 50
    assert new_query["ConsistentRead"] is True
    assert legacy_query["ScanIndexForward"] is False
    assert legacy_query["Limit"] == 3
    assert legacy_query["ConsistentRead"] is True

    cursor = (str(page1[-1]["occurredAt"]), str(page1[-1]["movementId"]))
    page2, has_more2 = inv.list_inventory_movements_page(CAMPAIGN, product_id=PRODUCT, limit=2, cursor_boundary=cursor)
    assert [r["movementId"] for r in page2] == ["mov-p-2", "mov-p-1"]
    assert has_more2 is True
    assert captured[-2]["IndexName"] == "campaignProductId-occurredAt-index"
    assert captured[-1]["ExclusiveStartKey"] == {
        "pk": inv.inventory_pk(CAMPAIGN),
        "sk": f"{inv.product_movement_prefix(PRODUCT)}{cursor[0]}#{cursor[1]}",
    }

    cursor2 = (str(page2[-1]["occurredAt"]), str(page2[-1]["movementId"]))
    page3, has_more3 = inv.list_inventory_movements_page(CAMPAIGN, product_id=PRODUCT, limit=2, cursor_boundary=cursor2)
    assert [r["movementId"] for r in page3] == ["mov-p-0"]
    assert has_more3 is False

    # Multi-page query loop where filter removes rows on the first page.
    pages = iter(
        [
            {"Items": [], "LastEvaluatedKey": {"pk": inv.inventory_pk(CAMPAIGN), "sk": "k1"}},
            {"Items": [{"movementId": "m-late", "occurredAt": LATER}]},
        ]
    )
    monkeypatch.setattr(tables.inventory, "query", lambda **_kwargs: next(pages))
    filtered_rows, filtered_more = inv._drain_movement_page_query(
        {"KeyConditionExpression": "#pk = :pk", "ExpressionAttributeValues": {":pk": inv.inventory_pk(CAMPAIGN)}},
        limit=2,
    )
    assert [r["movementId"] for r in filtered_rows] == ["m-late"]
    assert filtered_more is False


def test_legacy_movement_rows_dual_read_deduplicated_and_raw_cursor_ms(inventory_table: Any, monkeypatch: Any) -> None:
    def _legacy_item(movement_id: str, occurred_at: str, product_id: str = PRODUCT) -> Dict[str, Any]:
        item = _movement(product_id, movement_id, occurred_at)
        item["sk"] = f"{inv.product_movement_prefix(product_id)}{occurred_at}#{movement_id}"
        item.pop(inv.CAMPAIGN_PRODUCT_ID_ATTRIBUTE, None)
        return item

    def _js_ms_item(movement_id: str, raw_moment: str, product_id: str = PRODUCT) -> Dict[str, Any]:
        item = _movement(product_id, movement_id, raw_moment)
        item["occurredAt"] = raw_moment
        item["sk"] = f"{inv.MOVEMENT_SK_PREFIX}{raw_moment}#{movement_id}"
        return item

    # Seed new JS-style 3-digit millisecond rows, legacy rows, and one duplicate movementId across both layouts.
    js_older = "2026-11-17T08:00:00.123+00:00"
    js_newer = "2026-11-17T08:00:00.456+00:00"
    tables.inventory.put_item(Item=_js_ms_item("mov-js-1", js_older))
    tables.inventory.put_item(Item=_js_ms_item("mov-js-2", js_newer))
    tables.inventory.put_item(Item=_legacy_item("mov-leg-1", "2026-11-17T07:00:00+00:00"))
    tables.inventory.put_item(Item=_legacy_item("mov-js-1", js_older))
    tables.inventory.put_item(Item=_legacy_item("mov-other-prod", "2026-11-17T09:00:00+00:00", product_id=SIBLING))

    # Unfiltered reads (index-backed) include BOTH legacy and new rows, deduplicated, and exclude non-movement rows.
    all_unpaged = inv.list_inventory_movements(CAMPAIGN)
    assert [r["movementId"] for r in all_unpaged] == ["mov-leg-1", "mov-js-1", "mov-js-2", "mov-other-prod"]
    all_paged, _ = inv.list_inventory_movements_page(CAMPAIGN, limit=10)
    assert [r["movementId"] for r in all_paged] == ["mov-other-prod", "mov-js-2", "mov-js-1", "mov-leg-1"]

    # Product-scoped reads dual-read GSI + legacy prefix, deduplicate by movementId, and respect product isolation.
    prod_unpaged = inv.list_inventory_movements(CAMPAIGN, product_id=PRODUCT)
    assert [r["movementId"] for r in prod_unpaged] == ["mov-leg-1", "mov-js-1", "mov-js-2"]

    # Consistent limit=1 cursor pagination with raw 3-digit millisecond timestamps advances without repeating rows.
    captured: List[Dict[str, Any]] = []
    real_query = tables.inventory.query

    def _capture(**kwargs: Any) -> Dict[str, Any]:
        captured.append(dict(kwargs))
        return real_query(**kwargs)

    monkeypatch.setattr(tables.inventory, "query", _capture)

    # Consistent campaign-wide reads (product_id=None) also dual-read and deduplicate legacy + new rows.
    consistent_all = inv.list_inventory_movements(CAMPAIGN, consistent=True)
    assert [r["movementId"] for r in consistent_all] == ["mov-leg-1", "mov-js-1", "mov-js-2", "mov-other-prod"]
    consistent_page, consistent_more = inv.list_inventory_movements_page(CAMPAIGN, limit=2, consistent=True)
    assert [r["movementId"] for r in consistent_page] == ["mov-other-prod", "mov-js-2"]
    assert consistent_more is True
    consistent_page_all, consistent_more_all = inv.list_inventory_movements_page(CAMPAIGN, limit=10, consistent=True)
    assert [r["movementId"] for r in consistent_page_all] == ["mov-other-prod", "mov-js-2", "mov-js-1", "mov-leg-1"]
    assert consistent_more_all is False

    p1, more1 = inv.list_inventory_movements_page(CAMPAIGN, product_id=PRODUCT, limit=1, consistent=True)
    assert [r["movementId"] for r in p1] == ["mov-js-2"]
    assert more1 is True

    c1 = (str(p1[-1]["occurredAt"]), str(p1[-1]["movementId"]))
    captured.clear()
    p2, more2 = inv.list_inventory_movements_page(
        CAMPAIGN, product_id=PRODUCT, limit=1, cursor_boundary=c1, consistent=True
    )
    assert [r["movementId"] for r in p2] == ["mov-js-1"]
    assert more2 is True
    first_new = next(q for q in captured if q["ExpressionAttributeValues"][":prefix"] == inv.MOVEMENT_SK_PREFIX)
    first_legacy = next(
        q for q in captured if q["ExpressionAttributeValues"][":prefix"] == inv.product_movement_prefix(PRODUCT)
    )
    assert first_new["ExclusiveStartKey"]["sk"] == f"{inv.MOVEMENT_SK_PREFIX}{js_newer}#mov-js-2"
    assert first_legacy["ExclusiveStartKey"]["sk"] == f"{inv.product_movement_prefix(PRODUCT)}{js_newer}#mov-js-2"

    c2 = (str(p2[-1]["occurredAt"]), str(p2[-1]["movementId"]))
    captured.clear()
    p3, more3 = inv.list_inventory_movements_page(
        CAMPAIGN, product_id=PRODUCT, limit=1, cursor_boundary=c2, consistent=True
    )
    assert [r["movementId"] for r in p3] == ["mov-leg-1"]
    assert more3 is False
    first_new_p3 = next(q for q in captured if q["ExpressionAttributeValues"][":prefix"] == inv.MOVEMENT_SK_PREFIX)
    assert first_new_p3["ExclusiveStartKey"]["sk"] == f"{inv.MOVEMENT_SK_PREFIX}{js_older}#mov-js-1"


def test_campaign_movement_page_uses_indexes_and_bounded_heap(inventory_table: Any, monkeypatch: Any) -> None:
    same_moment = "2026-11-07T10:00:00+00:00"
    for idx in range(4):
        tables.inventory.put_item(
            Item=_movement(
                PRODUCT,
                f"mov-type-{idx}",
                f"2026-11-07T08:0{idx}:00+00:00",
                movement_type=inv.RECEIPT,
            )
        )
    tables.inventory.put_item(
        Item=_movement(PRODUCT, "mov-type-older", "2026-11-07T07:00:00+00:00", movement_type=inv.RECEIPT)
    )
    tables.inventory.put_item(
        Item=_movement(
            PRODUCT,
            "mov-issue-1",
            same_moment,
            movement_type=inv.SCOUT_ISSUE,
            profile_id=SCOUT,
            show_and_sell_id=EVENT,
            with_scout_delta=1,
            kernel_physical_delta=0,
        )
    )
    tables.inventory.put_item(
        Item=_movement(
            PRODUCT,
            "mov-issue-2",
            "2026-11-07T11:00:00+00:00",
            movement_type=inv.SCOUT_ISSUE,
            profile_id=SCOUT,
            show_and_sell_id=EVENT,
            with_scout_delta=1,
            kernel_physical_delta=0,
        )
    )

    captured: List[Dict[str, Any]] = []
    real_query = tables.inventory.query

    def _capture_query(**kwargs: Any) -> Dict[str, Any]:
        captured.append(dict(kwargs))
        return real_query(**kwargs)

    monkeypatch.setattr(tables.inventory, "query", _capture_query)

    # profileId GSI path
    by_profile, more_p = inv.list_inventory_movements_page(CAMPAIGN, profile_id=SCOUT, limit=1)
    assert [r["movementId"] for r in by_profile] == ["mov-issue-2"]
    assert more_p is True
    assert captured[-1]["IndexName"] == "profileId-unitCampaignId-index"

    # showAndSellId GSI path
    by_event, more_e = inv.list_inventory_movements_page(CAMPAIGN, show_and_sell_id=EVENT, limit=5)
    assert [r["movementId"] for r in by_event] == ["mov-issue-2", "mov-issue-1"]
    assert more_e is False
    assert captured[-1]["IndexName"] == "showAndSellId-index"

    # movementType GSI path: start + end, start only, end only, cursor + tie-boundary early break
    both_bounds, _ = inv.list_inventory_movements_page(
        CAMPAIGN,
        movement_type=inv.RECEIPT,
        start_at="2026-11-07T08:01:00+00:00",
        end_at="2026-11-07T08:02:00+00:00",
        limit=5,
    )
    assert [r["movementId"] for r in both_bounds] == ["mov-type-2", "mov-type-1"]
    assert captured[-1]["IndexName"] == "unitCampaignId-occurredAt-index"

    start_only, _ = inv.list_inventory_movements_page(
        CAMPAIGN, movement_type=inv.RECEIPT, start_at="2026-11-07T08:02:00+00:00", limit=5
    )
    assert [r["movementId"] for r in start_only] == ["mov-type-3", "mov-type-2"]

    # movementType GSI path: end_at only and tie-boundary early break
    end_only, _ = inv.list_inventory_movements_page(
        CAMPAIGN, movement_type=inv.RECEIPT, end_at="2026-11-07T08:01:00+00:00", limit=5
    )
    assert [r["movementId"] for r in end_only] == ["mov-type-1", "mov-type-0", "mov-type-older"]

    # Seed one more at the same moment as mov-type-0 so the heap fills and then breaks on mov-type-older.
    tables.inventory.put_item(
        Item=_movement(PRODUCT, "mov-type-0b", "2026-11-07T08:00:00+00:00", movement_type=inv.RECEIPT)
    )
    tie_page, tie_more = inv.list_inventory_movements_page(CAMPAIGN, movement_type=inv.RECEIPT, limit=2)
    assert [r["movementId"] for r in tie_page] == ["mov-type-3", "mov-type-2"]
    assert tie_more is True

    page_m, more_m = inv.list_inventory_movements_page(CAMPAIGN, movement_type=inv.RECEIPT, limit=2)
    assert [r["movementId"] for r in page_m] == ["mov-type-3", "mov-type-2"]
    assert more_m is True

    cursor_m = (str(page_m[-1]["occurredAt"]), str(page_m[-1]["movementId"]))
    page_m2, more_m2 = inv.list_inventory_movements_page(
        CAMPAIGN, movement_type=inv.RECEIPT, limit=2, cursor_boundary=cursor_m
    )
    assert [r["movementId"] for r in page_m2] == ["mov-type-1", "mov-type-0b"]
    assert more_m2 is True

    # Cursor strictly older than end_at exercises effective_end narrowing.
    page_m3, more_m3 = inv.list_inventory_movements_page(
        CAMPAIGN,
        movement_type=inv.RECEIPT,
        end_at="2026-11-07T09:00:00+00:00",
        cursor_boundary=cursor_m,
        limit=1,
    )
    assert [r["movementId"] for r in page_m3] == ["mov-type-1"]
    assert more_m3 is True

    # Base table with consistent=True seeks MOVEMENT# descending and dual-reads legacy PRODUCT#.
    captured.clear()
    consistent_rows, consistent_more = inv.list_inventory_movements_page(CAMPAIGN, limit=2, consistent=True)
    assert [r["movementId"] for r in consistent_rows] == ["mov-issue-2", "mov-issue-1"]
    assert consistent_more is True
    new_query = next(q for q in captured if q["ExpressionAttributeValues"][":prefix"] == inv.MOVEMENT_SK_PREFIX)
    legacy_query = next(q for q in captured if q["ExpressionAttributeValues"][":prefix"] == inv.PRODUCT_KEY_PREFIX)
    assert new_query.get("ConsistentRead") is True
    assert new_query["KeyConditionExpression"] == "#pk = :pk and begins_with(#sk, :prefix)"
    assert new_query["ScanIndexForward"] is False
    assert "IndexName" not in new_query
    assert legacy_query.get("ConsistentRead") is True
    assert legacy_query["KeyConditionExpression"] == "#pk = :pk and begins_with(#sk, :prefix)"
    assert "IndexName" not in legacy_query


def test_movement_type_query_partitions_by_unit_campaign(inventory_table: Any, monkeypatch: Any) -> None:
    tables.inventory.put_item(Item=_movement(PRODUCT, "mov-own", LATER, movement_type=inv.RECEIPT))
    tables.inventory.put_item(
        Item=_movement(PRODUCT, "mov-other-tenant", LATER, movement_type=inv.RECEIPT, unit_campaign_id=OTHER_CAMPAIGN)
    )

    captured: List[Dict[str, Any]] = []
    real_query = tables.inventory.query

    def _capture_query(**kwargs: Any) -> Dict[str, Any]:
        captured.append(dict(kwargs))
        return real_query(**kwargs)

    monkeypatch.setattr(tables.inventory, "query", _capture_query)

    rows, _ = inv.list_inventory_movements_page(CAMPAIGN, movement_type=inv.RECEIPT, limit=10)

    assert [r["movementId"] for r in rows] == ["mov-own"]
    query = captured[-1]
    assert query["IndexName"] == "unitCampaignId-occurredAt-index"
    assert query["KeyConditionExpression"].startswith("#unitCampaignId = :unitCampaignId")
    assert query["ExpressionAttributeValues"][":unitCampaignId"] == CAMPAIGN
    assert "#unitCampaignId" not in query["FilterExpression"]
    assert "#movementType = :movementType" in query["FilterExpression"]


def test_state_reads_never_scan_movements_and_movement_reads_never_scan_state(
    inventory_table: Any, monkeypatch: Any
) -> None:
    tables.inventory.put_item(
        Item=inv.build_inventory_balance_item(
            unit_campaign_id=CAMPAIGN, product_id=PRODUCT, kernel_physical_qty=10, now_iso=NOW
        )
    )
    tables.inventory.put_item(
        Item=inv.build_scout_custody_balance_item(
            unit_campaign_id=CAMPAIGN,
            product_id=PRODUCT,
            profile_id=SCOUT,
            campaign_id="CAMPAIGN#devon",
            with_scout_qty=2,
            now_iso=NOW,
        )
    )
    tables.inventory.put_item(
        Item=inv.build_event_inventory_allocation_item(
            unit_campaign_id=CAMPAIGN,
            product_id=PRODUCT,
            show_and_sell_id=EVENT,
            start_at=NOW,
            end_at=LATER,
            allocated_qty=3,
            now_iso=NOW,
        )
    )
    movement_count = 15
    for index in range(movement_count):
        item = _movement(PRODUCT, f"mov-scan-{index:02d}", f"2026-11-07T08:{index:02d}:00+00:00")
        assert item["sk"].startswith("MOVEMENT#")
        assert not item["sk"].startswith("PRODUCT#")
        tables.inventory.put_item(Item=item)

    records: List[tuple[Dict[str, Any], int]] = []
    real_query = tables.inventory.query

    def _capture_query(**kwargs: Any) -> Dict[str, Any]:
        response = real_query(**kwargs)
        records.append((dict(kwargs), int(response["ScannedCount"])))
        return response

    monkeypatch.setattr(tables.inventory, "query", _capture_query)

    # 1. Default inventoryPositions state read (read_campaign_inventory_rows) scans only the 3 state rows.
    records.clear()
    rows = inv.read_campaign_inventory_rows(CAMPAIGN)
    assert len(rows) == 3
    assert len(records) == 1
    assert records[0][0]["KeyConditionExpression"] == "#pk = :pk and begins_with(#sk, :productPrefix)"
    assert records[0][0]["ExpressionAttributeValues"][":productPrefix"] == "PRODUCT#"
    assert records[0][1] == 3

    # 2. Unfiltered scoutCustodyBalances (campaign_custody_rows without product_id) scans only the 3 state rows.
    records.clear()
    custody = inv.campaign_custody_rows(CAMPAIGN)
    assert len(custody) == 1
    assert records[0][0]["KeyConditionExpression"] == "#pk = :pk and begins_with(#sk, :prefix)"
    assert records[0][0]["ExpressionAttributeValues"][":prefix"] == "PRODUCT#"
    assert records[0][1] == 3

    # 3. deleteCampaign preflight (campaign_custody_rows with profile_id, no product_id, consistent=True).
    records.clear()
    preflight_custody = inv.campaign_custody_rows(CAMPAIGN, profile_id=SCOUT, consistent=True)
    assert len(preflight_custody) == 1
    assert records[0][0]["KeyConditionExpression"] == "#pk = :pk and begins_with(#sk, :prefix)"
    assert records[0][0]["ExpressionAttributeValues"][":prefix"] == "PRODUCT#"
    assert records[0][1] == 3

    # 4. eventInventoryAllocations (campaign_allocation_rows without product_id) scans only the 3 state rows.
    records.clear()
    allocations = inv.campaign_allocation_rows(CAMPAIGN)
    assert len(allocations) == 1
    assert records[0][0]["KeyConditionExpression"] == "#pk = :pk and begins_with(#sk, :prefix)"
    assert records[0][0]["ExpressionAttributeValues"][":prefix"] == "PRODUCT#"
    assert records[0][1] == 3

    # 5. Unfiltered list_inventory_movements uses unitCampaignId-occurredAt-index (zero state rows).
    records.clear()
    movements = inv.list_inventory_movements(CAMPAIGN)
    assert len(movements) == movement_count
    assert records[0][0]["IndexName"] == "unitCampaignId-occurredAt-index"
    assert records[0][0]["KeyConditionExpression"] == "#unitCampaignId = :unitCampaignId"
    assert records[0][1] == movement_count

    # 6. Unfiltered base-table list_inventory_movements_page seeks MOVEMENT# descending (plus legacy PRODUCT# dual-read).
    records.clear()
    page, has_more = inv.list_inventory_movements_page(CAMPAIGN, limit=2, consistent=True)
    assert [r["movementId"] for r in page] == ["mov-scan-14", "mov-scan-13"]
    assert has_more is True
    new_record = next(
        rec for rec in records if rec[0]["ExpressionAttributeValues"].get(":prefix") == inv.MOVEMENT_SK_PREFIX
    )
    assert new_record[0]["KeyConditionExpression"] == "#pk = :pk and begins_with(#sk, :prefix)"
    assert new_record[0]["ScanIndexForward"] is False
    assert new_record[1] == movement_count
    assert any(rec[0]["ExpressionAttributeValues"].get(":prefix") == inv.PRODUCT_KEY_PREFIX for rec in records)

    # Unordered GSI paths still replace the heap minimum when a newer row arrives after the heap fills.
    unsorted = [
        {"occurredAt": "2026-11-07T08:00:00+00:00", "movementId": "m-1"},
        {"occurredAt": "2026-11-07T08:01:00+00:00", "movementId": "m-2"},
        {"occurredAt": "2026-11-07T08:02:00+00:00", "movementId": "m-3"},
    ]
    top, more = inv._collect_top_movements(unsorted, limit=1, cursor_boundary=None, ordered_by_occurred_at=False)
    assert [row["movementId"] for row in top] == ["m-3"]
    assert more is True


def test_movement_cursor_boundary_rejects_malformed_keyset() -> None:
    from src.handlers import inventory_operations as ops
    from src.utils.errors import AppError

    assert ops._movement_cursor_boundary(None) is None
    assert ops._movement_cursor_boundary([NOW, "mov-1"]) == (NOW, "mov-1")
    with pytest.raises(AppError, match="not a valid cursor"):
        ops._movement_cursor_boundary(["only-one"])
    with pytest.raises(AppError, match="not a valid cursor"):
        ops._movement_cursor_boundary([123, "mov-1"])


def test_list_inventory_movements_page_short_circuits_when_cursor_before_start_at(
    inventory_table: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    start_at = "2026-11-07T08:00:00+00:00"
    cursor_before = ("2026-11-07T07:59:59+00:00", "mov-old")
    tables.inventory.put_item(Item=_movement(PRODUCT, "mov-at-start-a", start_at, movement_type=inv.RECEIPT))
    tables.inventory.put_item(
        Item=_movement(PRODUCT, "mov-in-window", "2026-11-07T09:00:00+00:00", movement_type=inv.RECEIPT)
    )
    calls: List[Dict[str, Any]] = []
    real_query = tables.inventory.query

    def _capture_query(**kwargs: Any) -> Dict[str, Any]:
        calls.append(dict(kwargs))
        return real_query(**kwargs)

    monkeypatch.setattr(tables.inventory, "query", _capture_query)

    # movementType GSI path: with and without end_at, previously emitted BETWEEN with :startAt > :endAt.
    assert inv.list_inventory_movements_page(
        CAMPAIGN,
        movement_type=inv.RECEIPT,
        start_at=start_at,
        end_at="2026-11-07T10:00:00+00:00",
        cursor_boundary=cursor_before,
        limit=5,
    ) == ([], False)
    assert inv.list_inventory_movements_page(
        CAMPAIGN,
        movement_type=inv.RECEIPT,
        start_at=start_at,
        cursor_boundary=cursor_before,
        limit=5,
    ) == ([], False)
    # Other query paths also short-circuit without querying DynamoDB.
    for extra in (
        {"product_id": PRODUCT},
        {"profile_id": SCOUT},
        {"show_and_sell_id": EVENT},
        {},
    ):
        assert inv.list_inventory_movements_page(
            CAMPAIGN,
            start_at=start_at,
            cursor_boundary=cursor_before,
            limit=5,
            **extra,
        ) == ([], False)
    assert calls == []

    # Boundary equality (cursor_boundary[0] == start_at) must still query DynamoDB and return earlier tie rows.
    rows, has_more = inv.list_inventory_movements_page(
        CAMPAIGN,
        movement_type=inv.RECEIPT,
        start_at=start_at,
        end_at="2026-11-07T10:00:00+00:00",
        cursor_boundary=(start_at, "mov-at-start-b"),
        limit=5,
    )
    assert [r["movementId"] for r in rows] == ["mov-at-start-a"]
    assert has_more is False
    assert len(calls) == 1
