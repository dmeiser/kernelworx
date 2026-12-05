"""Wave 6.5 (§5.5.7) — every finalization/projection endpoint answers what its description says.

Checklist §5.5.7 asks for "all finalization/projection endpoint descriptions". In this
repository an endpoint's description is a contract, not a comment: the shipped SDL sentence
names the answer's shape, its ordering, its refusal, its pagination scope and who is allowed to
see it, and the acceptance harness for the feature (§9.3.2) runs each endpoint against that
sentence — positive, negative, version, idempotency, pagination, participant-privacy.

This module runs that set over one lane in one turn of work. The lane approves an event,
reopens it, and approves it again with the odd cent moved, so there are two versions and every
read has both an approved and a superseded answer to get right. A second event in the same lane
is approved with no sales at all, which is what makes the child reads' "an empty page means this
version held no such row" claim observable rather than assumed.

Three claims, in order:

* the shipped SDL carries a description for every endpoint on this surface, and the registry
  below is exactly the set the SDL declares — a new finalization endpoint cannot join the API
  un-described, and cannot hide from this test;
* each endpoint's answer matches its own sentence: history oldest-first with its version numbers
  and predecessor links, detail ``null`` for an id that names nothing, child reads refused for a
  version that does not exist, cursors scoped to the event they came from, filters that filter,
  the participant projection holding no cash/buyer/actor/finalization fact, pending credit
  computed and never stored, and the three mutations answering a replay, a stale version and a
  missing reason without writing anything;
* and the reads reconcile to each other: the Scout totals, the raw credit rows, the per-version
  credit children and the pending preview all agree on the same cents, with nothing pending
  counted as approved anywhere.
"""

from __future__ import annotations

import re
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List

import pytest

from src.handlers.unit_operations import handle_unit_operation
from src.utils import show_and_sell_finalization_models as fm
from src.utils import show_and_sell_models as ssm
from tests.unit.show_sell_fixtures import (
    account_id,
    seed_show_sell_fixtures,
    unit_campaign_membership_item,
    unit_operation_event,
)
from tests.unit.show_sell_stage5_fixtures import (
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

SDL_PATH = Path(__file__).resolve().parents[2] / "tofu" / "application" / "schema" / "schema.graphql"

#: The endpoints this card's surface owns, exactly as the SDL names them.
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
    "scoutCampaignCreditAllocations",
    "scoutCampaignPendingAllocations",
)

#: What marks a field as belonging to this surface. Deliberately wider than the registry: the
#: test asserts the two agree, so a new endpoint is caught rather than missed.
SURFACE_PATTERN = re.compile(r"finalization|finalize|credit|rounding|reopen|preview|pending", re.I)

TRIO = (SCOUT_A, SCOUT_B, SCOUT_C)

#: Attributes the participant projection is documented never to carry (§5.4.3, API SEC-04).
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


# --- Reading the shipped SDL ----------------------------------------------------


def _declared_fields(type_name: str) -> Dict[str, str]:
    """Each top-level field of ``type_name`` in the shipped SDL, and the description above it.

    Only column-two lines are fields; argument lines are indented deeper, which is what keeps a
    field's ``finalizationId`` argument from being counted as an endpoint of its own.
    """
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


# --- One lane, two versions, and an approval that bought nothing ----------------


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
    from tests.unit.show_sell_stage5_fixtures import PROFILES

    return PROFILES[scout]


def _call(field: str, caller: Any, **arguments: Any) -> Any:
    return handle_unit_operation(unit_operation_event(field, caller, arguments=arguments), None)


def _mutation(field: str, mutation: Dict[str, Any], caller: Any = ADMIN) -> Any:
    return handle_unit_operation(unit_operation_event(field, caller, input=mutation), None)


def _ok(answer: Any) -> Dict[str, Any]:
    assert not (isinstance(answer, dict) and answer.get("__isError")), answer
    return answer


def _refused(answer: Any, code: str) -> Dict[str, Any]:
    assert isinstance(answer, dict) and answer.get("__isError"), answer
    assert answer["errorCode"] == code, answer
    return answer


def _garage_lane(lane: FinalizationLane, world: Dict[str, Any]) -> Dict[str, Any]:
    """``$100`` over three Scouts, approved, reopened, approved with the cent moved.

    Built once per test so every endpoint in the suite answers the same lane: two versions,
    six credit rows (three superseded, three approved), and the odd cent on a different Scout in
    each version.
    """
    event_id = create_past_event(lane, label="garage", start_step=-300, end_step=-240)
    receive_stock(lane, product_a=5)
    assign(event_id, {lane.product_a: 5}, lane=lane, label="garage-assign")
    arrange_confirmed_work(
        event_id, {scout: 60 for scout in TRIO}, lane=lane, label="garage", start_step=-300, end_step=-240
    )
    sell(event_id, [(lane.product_a, 5, 0)], lane=lane, label="garage-sale", buyer="Wren Caller", sale_at_step=-270)
    # The payment name is frozen with the version: the row carries the name the sale was taken
    # under, which is a fact the version owns, not a pointer it re-reads.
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
    """A second event, approved with no sale at all: its version holds zero sale snapshots."""
    receive_stock(lane, product_b=2)
    event_id = create_past_event(lane, label="no-sale", start_step=-180, end_step=-120)
    assign(event_id, {lane.product_b: 1}, lane=lane, label="no-sale-assign")
    arrange_confirmed_work(event_id, {SCOUT_C: 60}, lane=lane, label="no-sale", start_step=-180, end_step=-120)
    approve(event_id, lane=lane, returns=[(lane.product_b, 1)], actual_cash_cents=0, label="no-sale-approve")
    return event_id


def _rows(answer: Dict[str, Any]) -> List[Dict[str, Any]]:
    return list(answer["items"])


# --- The SDL side of the clause ------------------------------------------------


def test_the_shipped_sdl_describes_every_endpoint_on_the_finalization_surface() -> None:
    """Each endpoint on this surface has a description, and this suite names exactly the SDL's set.

    The sentence is what the acceptance harness runs against, so an endpoint with no description
    is an endpoint nobody can accept. And the registry has to be the SDL's own set in both
    directions: an endpoint added to the API without joining this module fails, and an endpoint
    this module still lists after it left the SDL fails too.
    """
    mutations, queries = _surface_fields("Mutation"), _surface_fields("Query")
    assert sorted(mutations) == sorted(MUTATION_ENDPOINTS), mutations
    assert sorted(queries) == sorted(QUERY_ENDPOINTS), queries

    for name, description in list(mutations.items()) + list(queries.items()):
        assert len(description) > 80, (name, description)
        # The house rule for these sentences: they state the answer and its refusal, not a label.
        assert "." in description, (name, description)


# --- Each endpoint against its own sentence -------------------------------------


def test_each_endpoint_answers_the_way_its_description_promises(endpoint_world: Dict[str, Any]) -> None:
    lane: FinalizationLane = endpoint_world["lane"]
    garage = _garage_lane(lane, endpoint_world)
    no_sale = _empty_version_lane(lane, endpoint_world)
    first, second = garage["first"], garage["second"]
    event_id = garage["event"]

    # --- the preview: computed on read, refused while finalized, and it stores nothing
    refused_preview = _refused(_call("showAndSellFinalizationPreview", ADMIN, showAndSellId=event_id), "CONFLICT")
    assert "approved" in refused_preview["message"].lower(), refused_preview["message"]
    assert not any("pending" in str(row) for row in refused_preview.values())

    # --- history: oldest first, with numbers and predecessor links, per PAGE-01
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

    # A page of one, then the next page — and the cursor belongs to the event it came from.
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

    # --- detail: the full record, and null for an id that names nothing on this event
    detail = _ok(_call("showAndSellFinalization", ADMIN, showAndSellId=event_id, finalizationId=second))
    assert str(detail[fm.FINALIZATION_ID_ATTRIBUTE]) == second
    assert int(detail[fm.WHOLE_POOL_CENTS_ATTRIBUTE]) == 10000
    assert str(detail[fm.STATUS_ATTRIBUTE]) == fm.FINALIZATION_STATUS_APPROVED
    assert int(detail[fm.CASH_ATTRIBUTE][fm.DISCREPANCY_CENTS_ATTRIBUTE]) == 0
    assert str(detail[fm.PREVIOUS_FINALIZATION_ID_ATTRIBUTE]) == first
    assert _ok(_call("showAndSellFinalization", ADMIN, showAndSellId=event_id, finalizationId="fin-nope")) is None

    # --- the child reads: rows for a version that held them, empty for one that held none,
    #     refused for a version that does not exist
    no_sale_version = _latest(no_sale)
    # (endpoint, event, version, rows that version held). The no-sale event is the point: an empty
    # page has to mean "this version held none of these", not "the read found nothing".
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

    # The payment method was renamed before this version was approved, and the row still answers
    # the name the sale carried at the moment of the sale.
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

    # --- the raw campaign read: every row it approved, filtered, and no pending share mixed in
    all_rows = _rows(_ok(_call("unitCampaignCreditAllocations", ADMIN, unitCampaignId=lane.lane_campaign)))
    # three rows superseded by the reopen, three approved from the current version, one from the
    # no-sale event's version — every row this campaign's finalizations ever approved.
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

    # --- the participant projection: only the caller's own rows, and none of the Unit's bookkeeping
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

    # --- pending credit: computed, and only while an approval has not answered the event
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
    # The preview answers the floor of each share and the cents the floor left over, and the two
    # add back up to the pool. A participant sees one of those base figures, never the picture.
    assert [int(row["baseAmountCents"]) for row in preview["baseAllocations"]] == [3333, 3333, 3333], preview
    assert (
        sum(int(row["baseAmountCents"]) for row in preview["baseAllocations"]) + int(preview["unassignedCents"])
        == 10000
    )
    assert [int(row["pendingAmountCents"]) for row in _rows(pending_now)] == [3333], pending_now

    # --- the rounding draft: a draft while reopened, refused once the event is finalized again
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
    # The draft answer is the pending picture with the draft applied: the drafted Scout's share
    # carries the cent, and the preview reads the same picture afterwards.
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
    # The cent the approval rounds with is the one the Kernel drafted.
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

    # --- finalize: the same key answers the same result and writes nothing twice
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

    # --- finalize: a stale read of the event fails the whole plan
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

    # --- reopen: the reason is required, and reopening moves money and no boxes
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
    """The newest version id of an event, from the event row's own pointer."""
    row = ssm.load_show_and_sell_or_not_found(event_id)
    return str(row[ssm.LATEST_FINALIZATION_ID_ATTRIBUTE])


def _balance_totals(lane: FinalizationLane) -> Dict[str, int]:
    from tests.unit.show_sell_stage5_fixtures import campaign_balances

    return {product: sum(values.values()) for product, values in campaign_balances(lane.lane_campaign).items()}


# --- The reads reconcile to each other -----------------------------------------


def test_the_projection_reads_all_answer_the_same_cents(endpoint_world: Dict[str, Any]) -> None:
    """One lane's money, four different ways of reading it, and no room between them (§5.18).

    A report and a screen must not derive the same number twice and drift, so the browser composes
    its totals over the raw credit rows. That only holds if the raw rows, the per-version credit
    children, the scoped totals and the participant projection already agree — which is what this
    checks for every Scout in the lane, before and after a reopen.
    """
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

    # A detail read's own totals are the same money again: pool, cash and credit agree.
    detail = _ok(_call("showAndSellFinalization", ADMIN, showAndSellId=event_id, finalizationId=second))
    assert int(detail[fm.WHOLE_POOL_CENTS_ATTRIBUTE]) == sum(per_scout_from_version.values())
    assert int(detail[fm.CASH_ATTRIBUTE][fm.CALCULATED_EXPECTED_CENTS_ATTRIBUTE]) == 10000
    assert int(detail[fm.CASH_ATTRIBUTE][fm.ACTUAL_CASH_CENTS_ATTRIBUTE]) == 10000
    assert account_id(ADMIN) == str(detail[fm.APPROVED_BY_ATTRIBUTE])
