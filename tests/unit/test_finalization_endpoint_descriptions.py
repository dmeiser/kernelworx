from __future__ import annotations

import re
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List

import pytest

from src.utils import show_and_sell_finalization_models as fm
from src.utils import show_and_sell_models as ssm
from tests.unit.show_sell_finalization_fixtures import (
    ADMIN,
    SCOUT_A,
    SCOUT_B,
    SCOUT_C,
    FinalizationLane,
    approve,
    arrange_confirmed_work,
    assign,
    campaign_total,
    create_past_event,
    event_version,
    receive_stock,
    reopen,
    seed_finalization_lane,
    sell,
)
from tests.unit.show_sell_fixtures import (
    account_id,
    dispatch_unit_event,
    seed_show_sell_fixtures,
    unit_campaign_membership_item,
    unit_operation_event,
)

SDL_PATH = Path(__file__).resolve().parents[2] / "tofu" / "application" / "schema" / "schema.graphql"

MUTATION_ENDPOINTS = ("finalizeShowAndSell", "reopenShowAndSell", "updateShowAndSellRoundingDraft")
QUERY_ENDPOINTS = (
    "showAndSellFinalizationPreview",
    "showAndSellFinalizations",
    "showAndSellFinalization",
    "showAndSellFinalizationSaleSnapshots",
    "showAndSellFinalizationWorkSnapshots",
    "showAndSellFinalizationReturnLines",
    "showAndSellFinalizationCredits",
    "unitCampaignCreditAllocations",
    "unitCampaignPendingAllocations",
    "scoutCampaignCreditAllocations",
    "scoutCampaignPendingAllocations",
)

SURFACE_PATTERN = re.compile(r"finalization|finalize|credit|rounding|reopen|preview|pending", re.I)

TRIO = (SCOUT_A, SCOUT_B, SCOUT_C)

FORBIDDEN_ON_PARTICIPANT_SURFACE = (
    fm.FINALIZATION_ID_ATTRIBUTE,
    fm.CASH_ATTRIBUTE,
    fm.WHOLE_POOL_CENTS_ATTRIBUTE,
    fm.ACTUAL_CASH_CENTS_ATTRIBUTE,
    fm.APPROVED_BY_ATTRIBUTE,
    "buyerName",
    "actualCashCents",
    "returnLines",
)


def _declared_fields(type_name: str) -> Dict[str, str]:
    body = re.search(r"\ntype " + type_name + r" \{\n(.*?)\n\}\n", SDL_PATH.read_text(encoding="utf-8"), re.S)
    assert body is not None, f"the shipped SDL declares no {type_name} type"
    lines = body.group(1).splitlines()
    fields: Dict[str, str] = {}
    description = ""
    index = 0
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if stripped.startswith('"""'):
            collected = [stripped.strip('"')]
            while not (stripped.endswith('"""') and len(stripped) > 3):
                index += 1
                stripped = lines[index].strip()
                collected.append(stripped.strip('"'))
            description = " ".join(part for part in collected if part).strip()
            index += 1
            continue
        if re.match(r"^  [a-z][A-Za-z0-9]*\s*[(:]", line):
            name = re.match(r"^  ([a-z][A-Za-z0-9]*)", line).group(1)
            fields[name] = description
            description = ""
        elif stripped and not stripped.startswith("#"):
            description = ""
        index += 1
    return fields


def _surface_fields(type_name: str) -> Dict[str, str]:
    return {name: desc for name, desc in _declared_fields(type_name).items() if SURFACE_PATTERN.search(name)}


@pytest.fixture
def endpoint_world(
    units_table: Any,
    unit_campaigns_table: Any,
    catalogs_table: Any,
    profiles_table: Any,
    campaigns_table: Any,
    shares_table: Any,
    inventory_table: Any,
    show_and_sells_table: Any,
) -> Dict[str, Any]:
    seed_show_sell_fixtures(
        units_table,
        unit_campaigns_table=unit_campaigns_table,
        catalogs_table=catalogs_table,
        profiles_table=profiles_table,
        campaigns_table=campaigns_table,
        shares_table=shares_table,
    )
    lane = replace(FinalizationLane.new("endpoints"), prices=(Decimal("20.00"), Decimal("20.00")))
    seed_finalization_lane(units_table, unit_campaigns_table, catalogs_table, lane=lane)
    for scout in TRIO:
        unit_campaigns_table.put_item(
            Item=unit_campaign_membership_item(
                lane.lane_campaign,
                lane.pack,
                str(_profile(scout)["campaignId"]),
                str(_profile(scout)["profileId"]),
                joined_by=scout,
            )
        )
    return {
        "lane": lane,
        "units": units_table,
        "unit_campaigns": unit_campaigns_table,
        "catalogs": catalogs_table,
        "inventory": inventory_table,
    }


def _profile(scout: str) -> Dict[str, Any]:
    from tests.unit.show_sell_finalization_fixtures import PROFILES

    return PROFILES[scout]


def _call(field: str, caller: Any, **arguments: Any) -> Any:
    return dispatch_unit_event(unit_operation_event(field, caller, arguments=arguments), None)


def _mutation(field: str, mutation: Dict[str, Any], caller: Any = ADMIN) -> Any:
    return dispatch_unit_event(unit_operation_event(field, caller, input=mutation), None)


def _ok(answer: Any) -> Dict[str, Any]:
    assert not (isinstance(answer, dict) and answer.get("__isError")), answer
    return answer


def _refused(answer: Any, code: str) -> Dict[str, Any]:
    assert isinstance(answer, dict) and answer.get("__isError"), answer
    assert answer["errorCode"] == code, answer
    return answer


def _garage_lane(lane: FinalizationLane, world: Dict[str, Any]) -> Dict[str, Any]:
    event_id = create_past_event(lane, label="garage", start_step=-300, end_step=-240)
    receive_stock(lane, product_a=5)
    assign(event_id, {lane.product_a: 5}, lane=lane, label="garage-assign")
    arrange_confirmed_work(
        event_id, {scout: 60 for scout in TRIO}, lane=lane, label="garage", start_step=-300, end_step=-240
    )
    sell(event_id, [(lane.product_a, 5, 0)], lane=lane, label="garage-sale", buyer="Wren Caller", sale_at_step=-270)
    first = approve(
        event_id, lane=lane, returns=[(lane.product_a, 0)], actual_cash_cents=10000, rounding=[(SCOUT_B, 1)], label="v1"
    )
    reopen(event_id, lane=lane, label="reopen")
    second = approve(
        event_id, lane=lane, returns=[(lane.product_a, 0)], actual_cash_cents=10000, rounding=[(SCOUT_A, 1)], label="v2"
    )
    return {
        "event": event_id,
        "first": str(first["finalization"][fm.FINALIZATION_ID_ATTRIBUTE]),
        "second": str(second["finalization"][fm.FINALIZATION_ID_ATTRIBUTE]),
    }


def _empty_version_lane(lane: FinalizationLane, world: Dict[str, Any]) -> str:
    receive_stock(lane, product_b=2)
    event_id = create_past_event(lane, label="no-sale", start_step=-180, end_step=-120)
    assign(event_id, {lane.product_b: 1}, lane=lane, label="no-sale-assign")
    arrange_confirmed_work(event_id, {SCOUT_C: 60}, lane=lane, label="no-sale", start_step=-180, end_step=-120)
    approve(event_id, lane=lane, returns=[(lane.product_b, 1)], actual_cash_cents=0, label="no-sale-approve")
    return event_id


def _rows(answer: Dict[str, Any]) -> List[Dict[str, Any]]:
    return list(answer["items"])


def test_the_shipped_sdl_describes_every_endpoint_on_the_finalization_surface() -> None:
    mutations, queries = _surface_fields("Mutation"), _surface_fields("Query")
    assert sorted(mutations) == sorted(MUTATION_ENDPOINTS), mutations
    assert sorted(queries) == sorted(QUERY_ENDPOINTS), queries

    for name, description in list(mutations.items()) + list(queries.items()):
        assert len(description) > 80, (name, description)
        assert "." in description, (name, description)


def test_each_endpoint_answers_the_way_its_description_promises(endpoint_world: Dict[str, Any]) -> None:
    lane: FinalizationLane = endpoint_world["lane"]
    garage = _garage_lane(lane, endpoint_world)
    no_sale = _empty_version_lane(lane, endpoint_world)
    first, second = garage["first"], garage["second"]
    event_id = garage["event"]

    refused_preview = _refused(_call("showAndSellFinalizationPreview", ADMIN, showAndSellId=event_id), "CONFLICT")
    assert "approved" in refused_preview["message"].lower(), refused_preview["message"]
    assert not any("pending" in str(row) for row in refused_preview.values())

    history = _ok(_call("showAndSellFinalizations", ADMIN, showAndSellId=event_id))
    assert [row["finalizationId"] for row in _rows(history)] == [first, second], history
    assert [row[fm.VERSION_NUMBER_ATTRIBUTE] for row in _rows(history)] == [1, 2], history
    assert [row[fm.STATUS_ATTRIBUTE] for row in _rows(history)] == ["SUPERSEDED", fm.FINALIZATION_STATUS_APPROVED]
    assert _rows(history)[0].get(fm.PREVIOUS_FINALIZATION_ID_ATTRIBUTE) in (None, "")
    assert str(_rows(history)[1][fm.PREVIOUS_FINALIZATION_ID_ATTRIBUTE]) == first
    assert history["pageInfo"]["hasNextPage"] is False and history["pageInfo"]["endCursor"] is None

    never = create_past_event(lane, label="never-finalized", start_step=-600, end_step=-540)
    empty_history = _ok(_call("showAndSellFinalizations", ADMIN, showAndSellId=never))
    assert _rows(empty_history) == [], empty_history

    page_one = _ok(_call("showAndSellFinalizations", ADMIN, showAndSellId=event_id, page={"limit": 1}))
    assert len(_rows(page_one)) == 1 and page_one["pageInfo"]["hasNextPage"] is True
    cursor = str(page_one["pageInfo"]["endCursor"])
    page_two = _ok(
        _call("showAndSellFinalizations", ADMIN, showAndSellId=event_id, page={"limit": 1, "cursor": cursor})
    )
    assert [row["finalizationId"] for row in _rows(page_two)] == [second], page_two
    assert page_two["pageInfo"]["hasNextPage"] is False
    _refused(
        _call("showAndSellFinalizations", ADMIN, showAndSellId=never, page={"limit": 1, "cursor": cursor}),
        "INVALID_INPUT",
    )

    detail = _ok(_call("showAndSellFinalization", ADMIN, showAndSellId=event_id, finalizationId=second))
    assert str(detail[fm.FINALIZATION_ID_ATTRIBUTE]) == second
    assert int(detail[fm.WHOLE_POOL_CENTS_ATTRIBUTE]) == 10000
    assert str(detail[fm.STATUS_ATTRIBUTE]) == fm.FINALIZATION_STATUS_APPROVED
    assert int(detail[fm.CASH_ATTRIBUTE][fm.DISCREPANCY_CENTS_ATTRIBUTE]) == 0
    assert str(detail[fm.PREVIOUS_FINALIZATION_ID_ATTRIBUTE]) == first
    assert _ok(_call("showAndSellFinalization", ADMIN, showAndSellId=event_id, finalizationId="fin-nope")) is None

    no_sale_version = _latest(no_sale)
    expected_children = {
        "showAndSellFinalizationSaleSnapshots": [(event_id, second, 1), (no_sale, no_sale_version, 0)],
        "showAndSellFinalizationWorkSnapshots": [(event_id, second, 3), (no_sale, no_sale_version, 1)],
        "showAndSellFinalizationReturnLines": [(event_id, second, 1), (no_sale, no_sale_version, 1)],
        "showAndSellFinalizationCredits": [(event_id, second, 3), (no_sale, no_sale_version, 1)],
    }
    for field, cases in expected_children.items():
        for scoped_event, version, count in cases:
            rows = _rows(_ok(_call(field, ADMIN, showAndSellId=scoped_event, finalizationId=version)))
            assert len(rows) == count, (field, scoped_event, version, rows)
            unknown = _refused(_call(field, ADMIN, showAndSellId=scoped_event, finalizationId="fin-nope"), "NOT_FOUND")
            assert "finalization" in unknown["message"].lower(), unknown

    sale_snapshots = _rows(
        _ok(_call("showAndSellFinalizationSaleSnapshots", ADMIN, showAndSellId=event_id, finalizationId=first))
    )
    assert len(sale_snapshots) == 1, sale_snapshots
    frozen = sale_snapshots[0]["paymentMethodSnapshot"]
    assert str(frozen["displayName"]) == "Cash" and str(frozen["methodCode"]) == "CASH", sale_snapshots[0]
    assert int(sale_snapshots[0]["totalCents"]) == 10000 and len(sale_snapshots[0]["lineItems"]) == 1, sale_snapshots[0]
    assert str(sale_snapshots[0]["buyerName"]) == "Wren Caller", sale_snapshots[0]

    credits_by_version = {
        version: {
            str(row[fm.PROFILE_ID_ATTRIBUTE]): (
                int(row[fm.BASE_AMOUNT_CENTS_ATTRIBUTE]),
                int(row[fm.ROUNDING_CREDIT_CENTS_ATTRIBUTE]),
                int(row[fm.AMOUNT_CENTS_ATTRIBUTE]),
                str(row[fm.STATUS_ATTRIBUTE]),
            )
            for row in _rows(
                _ok(_call("showAndSellFinalizationCredits", ADMIN, showAndSellId=event_id, finalizationId=version))
            )
        }
        for version in (first, second)
    }
    assert credits_by_version[first][str(_profile(SCOUT_B)["profileId"])] == (3333, 1, 3334, "SUPERSEDED")
    assert credits_by_version[second][str(_profile(SCOUT_A)["profileId"])] == (
        3333,
        1,
        3334,
        fm.ALLOCATION_STATUS_APPROVED,
    )
    for version in (first, second):
        assert sum(row[2] for row in credits_by_version[version].values()) == 10000, version

    all_rows = _rows(_ok(_call("unitCampaignCreditAllocations", ADMIN, unitCampaignId=lane.lane_campaign)))
    assert len(all_rows) == 7, all_rows
    approved_only = _rows(
        _ok(_call("unitCampaignCreditAllocations", ADMIN, unitCampaignId=lane.lane_campaign, status="APPROVED"))
    )
    assert {str(row[fm.STATUS_ATTRIBUTE]) for row in approved_only} == {fm.ALLOCATION_STATUS_APPROVED}
    assert len(approved_only) == 4, approved_only
    scoped_to_event = _rows(
        _ok(_call("unitCampaignCreditAllocations", ADMIN, unitCampaignId=lane.lane_campaign, showAndSellId=event_id))
    )
    assert len(scoped_to_event) == 6, scoped_to_event
    assert not any(str(row[fm.STATUS_ATTRIBUTE]) == "PENDING" for row in all_rows), all_rows
    assert all(fm.FINALIZATION_ID_ATTRIBUTE in row for row in all_rows), "a raw row must name its version"

    devon = _ok(
        _call(
            "scoutCampaignCreditAllocations",
            SCOUT_A,
            campaignId=str(_profile(SCOUT_A)["campaignId"]),
            unitCampaignId=lane.lane_campaign,
        )
    )
    rows = _rows(devon)
    assert {str(row[fm.PROFILE_ID_ATTRIBUTE]) for row in rows} == {str(_profile(SCOUT_A)["profileId"])}, rows
    assert {str(row["creditState"]) for row in rows} <= {
        fm.ALLOCATION_STATUS_APPROVED,
        "SUPERSEDED",
        fm.ALLOCATION_STATUS_SUSPENDED,
    }, rows
    for row in rows:
        forbidden = [key for key in FORBIDDEN_ON_PARTICIPANT_SURFACE if key in row]
        assert not forbidden, (forbidden, row)
    assert all(row.get("amountCents") is not None and row.get("actualMinutes") is not None for row in rows), rows
    assert all(row.get("eventVersion") and row.get("updatedAt") for row in rows), rows

    pending_after_approval = _ok(
        _call(
            "scoutCampaignPendingAllocations",
            SCOUT_A,
            campaignId=str(_profile(SCOUT_A)["campaignId"]),
            unitCampaignId=lane.lane_campaign,
        )
    )
    assert _rows(pending_after_approval) == [], pending_after_approval

    reopened = reopen(event_id, lane=lane, label="reopen-twice-for-the-pending-read")
    assert reopened["finalization"][fm.STATUS_ATTRIBUTE] == fm.FINALIZATION_STATUS_SUSPENDED
    pending_now = _ok(
        _call(
            "scoutCampaignPendingAllocations",
            SCOUT_A,
            campaignId=str(_profile(SCOUT_A)["campaignId"]),
            unitCampaignId=lane.lane_campaign,
        )
    )
    assert [int(row["pendingAmountCents"]) for row in _rows(pending_now)] == [3333], pending_now
    assert all(row.get("computedAt") and row.get("eventVersion") for row in _rows(pending_now)), pending_now
    preview = _ok(_call("showAndSellFinalizationPreview", ADMIN, showAndSellId=event_id))
    assert int(preview["wholePoolCents"]) == 10000, preview
    assert [int(row["baseAmountCents"]) for row in preview["baseAllocations"]] == [3333, 3333, 3333], preview
    assert (
        sum(int(row["baseAmountCents"]) for row in preview["baseAllocations"]) + int(preview["unassignedCents"])
        == 10000
    )
    assert [int(row["pendingAmountCents"]) for row in _rows(pending_now)] == [3333], pending_now

    drafted = _ok(
        _mutation(
            "updateShowAndSellRoundingDraft",
            {
                "showAndSellId": event_id,
                "assignments": [{"profileId": str(_profile(SCOUT_C)["profileId"]), "cents": 1}],
                "version": {"expectedVersion": event_version(event_id)},
                "idempotency": {"idempotencyKey": lane.key("draft-open")},
            },
        )
    )
    drafted_by = {
        str(row["profileId"]): (int(row["roundingCreditCents"]), int(row["amountCents"]))
        for row in drafted["baseAllocations"]
    }
    assert drafted_by[str(_profile(SCOUT_C)["profileId"])] == (1, 3334), drafted_by
    assert int(drafted["wholePoolCents"]) == 10000 and len(drafted["baseAllocations"]) == 3, drafted
    third = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 0)],
        actual_cash_cents=10000,
        rounding=[(SCOUT_C, 1)],
        label="v3-from-draft",
    )
    third_id = str(third["finalization"][fm.FINALIZATION_ID_ATTRIBUTE])
    drafted_credits = {
        str(row[fm.PROFILE_ID_ATTRIBUTE]): int(row[fm.ROUNDING_CREDIT_CENTS_ATTRIBUTE])
        for row in _rows(
            _ok(_call("showAndSellFinalizationCredits", ADMIN, showAndSellId=event_id, finalizationId=third_id))
        )
    }
    assert drafted_credits[str(_profile(SCOUT_C)["profileId"])] == 1, drafted_credits
    assert sum(drafted_credits.values()) == 1, drafted_credits
    _refused(
        _mutation(
            "updateShowAndSellRoundingDraft",
            {
                "showAndSellId": event_id,
                "assignments": [{"profileId": str(_profile(SCOUT_A)["profileId"]), "cents": 1}],
                "version": {"expectedVersion": event_version(event_id)},
                "idempotency": {"idempotencyKey": lane.key("draft-closed")},
            },
        ),
        "CONFLICT",
    )

    replay_key = lane.key("replay-me")
    mutation = {
        "showAndSellId": never,
        "returns": [{"productId": lane.product_a, "actualQty": 0}],
        "cash": {"actualCashCents": 0},
        "roundingAssignments": [],
        "version": {"expectedVersion": event_version(never)},
        "idempotency": {"idempotencyKey": replay_key},
    }
    published = _ok(_mutation("finalizeShowAndSell", mutation))
    again = _ok(_mutation("finalizeShowAndSell", mutation))
    assert (
        published["finalization"][fm.FINALIZATION_ID_ATTRIBUTE] == again["finalization"][fm.FINALIZATION_ID_ATTRIBUTE]
    ), "a replay must not publish a second version"
    assert len(_rows(_ok(_call("showAndSellFinalizations", ADMIN, showAndSellId=never)))) == 1

    _refused(
        _mutation(
            "finalizeShowAndSell",
            {
                "showAndSellId": never,
                "returns": [{"productId": lane.product_a, "actualQty": 0}],
                "cash": {"actualCashCents": 0},
                "roundingAssignments": [],
                "version": {"expectedVersion": 99},
                "idempotency": {"idempotencyKey": lane.key("stale")},
            },
        ),
        "CONFLICT",
    )

    _refused(
        _mutation(
            "reopenShowAndSell",
            {
                "showAndSellId": never,
                "reason": "",
                "version": {"expectedVersion": event_version(never)},
                "idempotency": {"idempotencyKey": lane.key("reopen-no-reason")},
            },
        ),
        "INVALID_INPUT",
    )
    balances_before = str(sorted(_balance_totals(lane).items()))
    reopened_never = _ok(
        _mutation(
            "reopenShowAndSell",
            {
                "showAndSellId": never,
                "reason": "the count was taken before the boxes were re-shelved",
                "version": {"expectedVersion": event_version(never)},
                "idempotency": {"idempotencyKey": lane.key("reopen-ok")},
            },
        )
    )
    assert reopened_never["finalization"][fm.STATUS_ATTRIBUTE] == fm.FINALIZATION_STATUS_SUSPENDED
    assert str(sorted(_balance_totals(lane).items())) == balances_before


def _latest(event_id: str) -> str:
    row = ssm.load_show_and_sell_or_not_found(event_id)
    return str(row[ssm.LATEST_FINALIZATION_ID_ATTRIBUTE])


def _balance_totals(lane: FinalizationLane) -> Dict[str, int]:
    from tests.unit.show_sell_finalization_fixtures import campaign_balances

    return {product: sum(values.values()) for product, values in campaign_balances(lane.lane_campaign).items()}


def test_the_projection_reads_all_answer_the_same_cents(endpoint_world: Dict[str, Any]) -> None:
    lane: FinalizationLane = endpoint_world["lane"]
    garage = _garage_lane(lane, endpoint_world)
    event_id, second = garage["event"], garage["second"]

    raw = _rows(
        _ok(_call("unitCampaignCreditAllocations", ADMIN, unitCampaignId=lane.lane_campaign, status="APPROVED"))
    )
    per_scout_from_rows: Dict[str, int] = {}
    for row in raw:
        if str(row[fm.SHOW_AND_SELL_ID_ATTRIBUTE]) != event_id:
            continue
        per_scout_from_rows[str(row[fm.PROFILE_ID_ATTRIBUTE])] = per_scout_from_rows.get(
            str(row[fm.PROFILE_ID_ATTRIBUTE]), 0
        ) + int(row[fm.AMOUNT_CENTS_ATTRIBUTE])

    version_rows = _rows(
        _ok(_call("showAndSellFinalizationCredits", ADMIN, showAndSellId=event_id, finalizationId=second))
    )
    per_scout_from_version = {
        str(row[fm.PROFILE_ID_ATTRIBUTE]): int(row[fm.AMOUNT_CENTS_ATTRIBUTE]) for row in version_rows
    }
    assert per_scout_from_rows == per_scout_from_version, (per_scout_from_rows, per_scout_from_version)
    assert sum(per_scout_from_version.values()) == 10000

    for scout in TRIO:
        profile_id = str(_profile(scout)["profileId"])
        total = campaign_total(lane.lane_campaign, str(_profile(scout)["campaignId"]))
        assert total is not None
        assert int(total[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE]) == per_scout_from_version[profile_id], (
            scout,
            total,
            per_scout_from_version[profile_id],
        )
        participant = _ok(
            _call(
                "scoutCampaignCreditAllocations",
                scout,
                campaignId=str(_profile(scout)["campaignId"]),
                unitCampaignId=lane.lane_campaign,
            )
        )
        approved = [row for row in _rows(participant) if str(row["creditState"]) == fm.ALLOCATION_STATUS_APPROVED]
        assert sum(int(row[fm.AMOUNT_CENTS_ATTRIBUTE]) for row in approved) == per_scout_from_version[profile_id], scout

    detail = _ok(_call("showAndSellFinalization", ADMIN, showAndSellId=event_id, finalizationId=second))
    assert int(detail[fm.WHOLE_POOL_CENTS_ATTRIBUTE]) == sum(per_scout_from_version.values())
    assert int(detail[fm.CASH_ATTRIBUTE][fm.CALCULATED_EXPECTED_CENTS_ATTRIBUTE]) == 10000
    assert int(detail[fm.CASH_ATTRIBUTE][fm.ACTUAL_CASH_CENTS_ATTRIBUTE]) == 10000
    assert account_id(ADMIN) == str(detail[fm.APPROVED_BY_ATTRIBUTE])


def test_unit_campaign_pending_allocations_computes_each_event_once_and_authorizes(
    endpoint_world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.handlers import show_and_sell_finalization_reads as finalization_reads

    lane: FinalizationLane = endpoint_world["lane"]
    receive_stock(lane, product_a=12)

    open_a = create_past_event(lane, label="open-a", start_step=-480, end_step=-420)
    assign(open_a, {lane.product_a: 3}, lane=lane, label="open-a-assign")
    arrange_confirmed_work(
        open_a, {scout: 60 for scout in TRIO}, lane=lane, label="open-a", start_step=-480, end_step=-420
    )
    sell(open_a, [(lane.product_a, 3, 0)], lane=lane, label="open-a-sale", buyer="Alex One", sale_at_step=-450)

    open_b = create_past_event(lane, label="open-b", start_step=-360, end_step=-300)
    assign(open_b, {lane.product_a: 3}, lane=lane, label="open-b-assign")
    arrange_confirmed_work(
        open_b, {scout: 60 for scout in TRIO}, lane=lane, label="open-b", start_step=-360, end_step=-300
    )
    sell(open_b, [(lane.product_a, 3, 0)], lane=lane, label="open-b-sale", buyer="Alex Two", sale_at_step=-330)

    finalized = create_past_event(lane, label="done", start_step=-240, end_step=-180)
    assign(finalized, {lane.product_a: 3}, lane=lane, label="done-assign")
    arrange_confirmed_work(
        finalized, {scout: 60 for scout in TRIO}, lane=lane, label="done", start_step=-240, end_step=-180
    )
    sell(finalized, [(lane.product_a, 3, 0)], lane=lane, label="done-sale", buyer="Alex Three", sale_at_step=-210)
    approve(finalized, lane=lane, returns=[(lane.product_a, 0)], actual_cash_cents=6000, rounding=[], label="done-v1")

    cancelled = create_past_event(lane, label="cancelled", start_step=60, end_step=120)
    _ok(
        _mutation(
            "cancelShowAndSell",
            {
                "showAndSellId": cancelled,
                "version": {"expectedVersion": event_version(cancelled)},
                "reason": "rained out",
                "idempotency": {"idempotencyKey": "cancel-pending-test"},
            },
        )
    )

    refused_non_admin = _refused(
        _call("unitCampaignPendingAllocations", SCOUT_A, unitCampaignId=lane.lane_campaign), "NOT_FOUND"
    )
    refused_unknown = _refused(
        _call("unitCampaignPendingAllocations", ADMIN, unitCampaignId="UNITCAMP#missing"), "NOT_FOUND"
    )
    assert refused_non_admin["message"] == "Unit Campaign not found"
    assert refused_unknown["message"] == refused_non_admin["message"]

    preview_calls: List[str] = []
    original_preview = finalization_reads.finalization_preview_for_row

    def tracked_preview(event_row: Dict[str, Any], *, with_returns: bool = True) -> Dict[str, Any]:
        preview_calls.append(str(event_row[ssm.SHOW_AND_SELL_ID_ATTRIBUTE]))
        return original_preview(event_row, with_returns=with_returns)

    monkeypatch.setattr(finalization_reads, "finalization_preview_for_row", tracked_preview)

    first_full = _ok(_call("unitCampaignPendingAllocations", ADMIN, unitCampaignId=lane.lane_campaign))
    rows = _rows(first_full)
    assert sorted(preview_calls) == sorted([open_a, open_b]), preview_calls
    assert len(rows) == 6, rows
    assert {str(row[fm.SHOW_AND_SELL_ID_ATTRIBUTE]) for row in rows} == {open_a, open_b}
    assert all(str(row[fm.UNIT_CAMPAIGN_ID_ATTRIBUTE]) == lane.lane_campaign for row in rows)
    assert all(int(row["pendingAmountCents"]) == 2000 for row in rows)
    assert all(row.get("computedAt") and int(row["eventVersion"]) >= 1 for row in rows)
    for row in rows:
        forbidden = [key for key in FORBIDDEN_ON_PARTICIPANT_SURFACE if key in row]
        assert not forbidden, (forbidden, row)

    sort_keys = [
        (
            str(row[fm.SHOW_AND_SELL_ID_ATTRIBUTE]),
            str(row[fm.CAMPAIGN_ID_ATTRIBUTE]),
            str(row[fm.PROFILE_ID_ATTRIBUTE]),
        )
        for row in rows
    ]
    assert sort_keys == sorted(sort_keys)

    paged: List[Dict[str, Any]] = []
    cursor: Any = None
    while True:
        page_arg: Dict[str, Any] = {"limit": 2}
        if cursor is not None:
            page_arg["cursor"] = cursor
        page = _ok(_call("unitCampaignPendingAllocations", ADMIN, unitCampaignId=lane.lane_campaign, page=page_arg))
        paged.extend(page["items"])
        if not page["pageInfo"]["hasNextPage"]:
            break
        cursor = page["pageInfo"]["endCursor"]
    assert [
        (r[fm.SHOW_AND_SELL_ID_ATTRIBUTE], r[fm.CAMPAIGN_ID_ATTRIBUTE], r[fm.PROFILE_ID_ATTRIBUTE]) for r in paged
    ] == sort_keys
    assert sorted(preview_calls[2:]) == sorted([open_a, open_b]), preview_calls

    approve(open_a, lane=lane, returns=[(lane.product_a, 0)], actual_cash_cents=6000, rounding=[], label="open-a-v1")
    after_approve = _rows(_ok(_call("unitCampaignPendingAllocations", ADMIN, unitCampaignId=lane.lane_campaign)))
    assert {str(row[fm.SHOW_AND_SELL_ID_ATTRIBUTE]) for row in after_approve} == {open_b}

    reopen(open_a, lane=lane, label="open-a-reopen")
    after_reopen = _rows(_ok(_call("unitCampaignPendingAllocations", ADMIN, unitCampaignId=lane.lane_campaign)))
    assert {str(row[fm.SHOW_AND_SELL_ID_ATTRIBUTE]) for row in after_reopen} == {open_a, open_b}
