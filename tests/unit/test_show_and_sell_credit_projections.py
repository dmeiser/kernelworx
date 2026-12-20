"""Wave 6.4 — the credit projections an admin reports over and a Scout sees (§5.4.2-§5.4.4).

Resolver-level cases for the three scoped credit reads:

- ``unitCampaignCreditAllocations`` — the Unit Admin's raw credit dataset across every
  event the campaign finalized: APPROVED, SUSPENDED and SUPERSEDED rows with their
  filters and their cursor, no server-side aggregation, and never a pending share
  (SPLIT-06, DATA-Q-02);
- ``scoutCampaignCreditAllocations`` — the same rows narrowed to one Scout Campaign and
  projected to the participant type: no finalization identity, actor, cash, return or
  buyer field, and no other Scout's row for a participant caller (DATA-Q-04). The four
  doors are the four the checklist names — owner, READ share, WRITE share, Unit Admin
  with an authorized scope — and a revoked share stops answering the moment it is gone;
- ``scoutCampaignPendingAllocations`` — the pending figure, computed from the preview on
  every call and stored nowhere, so the real lifecycle (pending → approved → suspended →
  new approved) is what moves it, and a re-finalization retires the stale pending rows
  without deleting anything (§5.17, DATA-Q-04A).

The approved, suspended and superseded rows of the two credit reads are written through
the model layer, because what is under test is the read; the pending read's lifecycle is
driven through the real ``finalizeShowAndSell`` and ``reopenShowAndSell`` mutations, so
the credit it suspends and replaces is the credit the product actually wrote.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

import pytest

from src.handlers import show_and_sell_operations as uo
from src.handlers.participant_data import (
    SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD,
    SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD,
)
from src.handlers.show_and_sell_operations import (
    FINALIZE_SHOW_AND_SELL_FIELD,
    REOPEN_SHOW_AND_SELL_FIELD,
    UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD,
)
from src.utils import show_and_sell_finalization_models as fm
from src.utils import show_and_sell_models as ssm
from tests.unit.show_sell_fixtures import (
    PACK_3149,
    PACK_3149_OLD,
    PROFILES,
    account_id,
    assert_is_error,
    dispatch_unit_event,
    membership_guard_item,
    seed_show_sell_fixtures,
    unit_campaign_membership_item,
    unit_operation_event,
)
from tests.unit.test_show_and_sell_finalization import (
    _cash,
    _ended,
    _finalize,
    _ok,
    _return,
    _two_shares,
)
from tests.unit.test_show_and_sell_finalization_preview import (
    A_SCOUT,
    B_SCOUT,
    ENDED_EVENT,
    SCOUT_CAMPAIGN,
    _sell,
)
from tests.unit.test_show_and_sell_reopening import _reopen
from tests.unit.test_show_and_sell_sales import (
    CAMPAIGN,
    OTHER_PRODUCT,
    PRODUCT,
    _offer_products,
    _seed_signup,
    _stored_event,
)

#: A second event under the same Unit Campaign, so a scoped read proves it spans events.
SECOND_EVENT = "SSE#credit-second"
#: A Scout Campaign with no credit at all, for the empty-scope answer.
EMPTY_CAMPAIGN = "CAMPAIGN#camp-nobody-fixture"
DEVON_PROFILE = PROFILES["Devon"]["profileId"]
DEVON_CAMPAIGN = "CAMPAIGN#camp-devon-fixture"
AVERY_PROFILE = PROFILES["Avery"]["profileId"]
AVERY_CAMPAIGN = "CAMPAIGN#camp-avery-fixture"

ADMIN_FIELDS = {
    "allocationId",
    "finalizationId",
    "versionNumber",
    "showAndSellId",
    "unitCampaignId",
    "campaignId",
    "profileId",
    "actualMinutes",
    "baseAmountCents",
    "roundingCreditCents",
    "amountCents",
    "status",
    "createdAt",
    "updatedAt",
}
PARTICIPANT_FIELDS = {
    "showAndSellId",
    "unitCampaignId",
    "campaignId",
    "profileId",
    "actualMinutes",
    "amountCents",
    "creditState",
    "eventVersion",
    "updatedAt",
}
PENDING_FIELDS = {
    "showAndSellId",
    "unitCampaignId",
    "campaignId",
    "profileId",
    "pendingAmountCents",
    "eventVersion",
    "computedAt",
}


@pytest.fixture
def world(
    units_table: Any,
    unit_campaigns_table: Any,
    catalogs_table: Any,
    profiles_table: Any,
    campaigns_table: Any,
    shares_table: Any,
    inventory_table: Any,
    show_and_sells_table: Any,
) -> Dict[str, Any]:
    """The Stage 1 persona world plus the event aggregate the credit rows live on."""
    seed_show_sell_fixtures(
        units_table,
        unit_campaigns_table=unit_campaigns_table,
        catalogs_table=catalogs_table,
        profiles_table=profiles_table,
        campaigns_table=campaigns_table,
        shares_table=shares_table,
    )
    _offer_products(catalogs_table, 4)
    unit_campaigns_table.put_item(
        Item=unit_campaign_membership_item(
            unit_campaign_id=CAMPAIGN,
            unit_id=PACK_3149,
            campaign_id=AVERY_CAMPAIGN,
            profile_id=AVERY_PROFILE,
            joined_by="Avery",
        )
    )
    return {
        "show_and_sells": show_and_sells_table,
        "inventory": inventory_table,
        "catalogs": catalogs_table,
        "units": units_table,
        "unit_campaigns": unit_campaigns_table,
        "profiles": profiles_table,
        "shares": shares_table,
    }


def _query(field: str, caller: Any = "Avery", **arguments: Any) -> Any:
    return dispatch_unit_event(unit_operation_event(field, caller, arguments=arguments), None)


def _admin_rows(caller: Any = "Avery", **arguments: Any) -> List[Dict[str, Any]]:
    answer = _ok(_query(UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, caller, unitCampaignId=CAMPAIGN, **arguments))
    return list(answer["items"])


def _scout_rows(caller: Any = "Devon", campaign_id: str = DEVON_CAMPAIGN, **arguments: Any) -> List[Dict[str, Any]]:
    answer = _ok(_query(SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, caller, campaignId=campaign_id, **arguments))
    return list(answer["items"])


def test_a_revoked_share_stops_answering_pending_credit_too(world: Dict[str, Any]) -> None:
    """The pending read rides the same door, and it is the harder case.

    Its figure is computed from the preview on the spot, so an authorization that outlived
    the share row would not merely return a stale row — it would run the other Scout's
    preview and hand back a number that was never the caller's to see. With the share gone
    the scope is not the caller's, and the answer is the one a scope that does not exist
    gets (§5.4.4, AUTH-U-02/05).
    """
    _ended(world, boxes=12, split="TIME_WORKED")
    _two_shares(world)
    _sell(world, boxes=12, key="revoke-pending")
    world["profiles"].put_item(
        Item={
            "ownerAccountId": f"ACCOUNT#{account_id('Avery')}",
            "profileId": A_SCOUT,
            "sellerName": "Work6 Scout A Fixture",
            "createdAt": "2026-11-01T00:00:00+00:00",
            "updatedAt": "2026-11-01T00:00:00+00:00",
        }
    )
    world["unit_campaigns"].put_item(
        Item=unit_campaign_membership_item(
            unit_campaign_id=CAMPAIGN,
            unit_id=PACK_3149,
            campaign_id=SCOUT_CAMPAIGN,
            profile_id=A_SCOUT,
            joined_by="Riley",
        )
    )
    world["shares"].put_item(
        Item={"profileId": A_SCOUT, "targetAccountId": f"ACCOUNT#{account_id('Riley')}", "permissions": ["READ"]}
    )
    assert [row["profileId"] for row in _pending_rows("Riley", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)] == [A_SCOUT]

    world["shares"].delete_item(Key={"profileId": A_SCOUT, "targetAccountId": f"ACCOUNT#{account_id('Riley')}"})
    assert_is_error(
        _query(SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD, "Riley", campaignId=SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN),
        "NOT_FOUND",
    )


def _pending_rows_error(caller: Any = "Avery", campaign_id: str = SCOUT_CAMPAIGN, **arguments: Any) -> Dict[str, Any]:
    answer = _query(SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD, caller, campaignId=campaign_id, **arguments)
    return assert_is_error(answer, "NOT_FOUND")


def _pending_rows(caller: Any = "Avery", campaign_id: str = SCOUT_CAMPAIGN, **arguments: Any) -> List[Dict[str, Any]]:
    answer = _ok(_query(SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD, caller, campaignId=campaign_id, **arguments))
    return list(answer["items"])


def _save_allocation_draft(world: Dict[str, Any], draft: Dict[str, int]) -> None:
    """Raise (or lower) a reopened event's allocation target, as the draft mutation does."""
    world["show_and_sells"].update_item(
        Key=ssm.event_metadata_key(ENDED_EVENT),
        UpdateExpression=f"SET #{ssm.ALLOCATION_DRAFT_ATTRIBUTE} = :draft",
        ExpressionAttributeNames={f"#{ssm.ALLOCATION_DRAFT_ATTRIBUTE}": ssm.ALLOCATION_DRAFT_ATTRIBUTE},
        ExpressionAttributeValues={":draft": draft},
    )


def test_a_reopened_shortage_is_a_blocker_for_the_admin_and_no_sentence_for_the_scout(
    world: Dict[str, Any],
) -> None:
    """The settlement that cannot price a product is named to the Admin, never to a Scout.

    A saved target below what the sales sold is reachable through an ordinary allocation
    edit while the event is open again (``test_show_and_sell_reopening`` proves it), and it
    is exactly the state a pending read used to inherit: the pending read ran the whole
    admin preview, the return settlement raised, and AppSync forwarded a sentence naming the
    product, the quantity that sold and the quantity the event holds — to a Scout asking what
    it is owed, with the Scout's whole page lost behind it (§5.4.4, DATA-Q-04A).

    So the two reads answer differently now, on purpose: the Admin sees the blocker beside the
    rest of the picture the Admin needs in order to fix it, and the Scout's pending figure is
    computed without the settlement ever running. Approval still refuses — it prices the same
    target and raises there (§5.2).
    """
    _ended(world, boxes=12, split="TIME_WORKED")
    _two_shares(world)
    _sell(world, boxes=12, key="shortage-sale")
    version = int(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE])
    _ok(_finalize(world, returns=[_return(actual=0)], cash=_cash(6000), version=version, key="approve-shortage"))
    _ok(_reopen(world, key="reopen-shortage"))
    _save_allocation_draft(world, {PRODUCT: 11})

    picture = _ok(_query("showAndSellFinalizationPreview", "Avery", showAndSellId=ENDED_EVENT))
    blockers = [issue for issue in picture["issues"] if issue["code"] == "RETURN_TARGET_BELOW_SALES"]
    assert [(issue["field"], issue["productId"]) for issue in blockers] == [("returnLines", PRODUCT)], picture["issues"]
    assert "sell 12" in blockers[0]["message"] and "holds 11" in blockers[0]["message"], blockers[0]["message"]

    # The rest of the picture survives: the pool, both shares and the cash are what the
    # Admin reads in order to decide whether to raise the target or correct the sale.
    assert picture["wholePoolCents"] == 6000
    assert [row["profileId"] for row in picture["baseAllocations"]] == [A_SCOUT, B_SCOUT]
    assert picture["cashPreview"]["calculatedExpectedCents"] == 6000
    assert picture["returnLines"] == [], "the blocked product names no count until it can be priced"

    refused = assert_is_error(
        _finalize(world, returns=[_return(actual=1)], cash=_cash(6000), key="approve-shortage-2"), "CONFLICT"
    )
    assert "sell 12" in refused["message"] and "holds 11" in refused["message"], refused["message"]

    rows = _pending_rows("Avery", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)
    assert [row["profileId"] for row in rows] == [A_SCOUT, B_SCOUT], "the pending page still answers"
    assert set(rows[0]) == PENDING_FIELDS
    wire = json.dumps(rows)
    for fact in (PRODUCT, "holds 11", "sell 12", "RETURN_TARGET_BELOW_SALES", "returnLines"):
        assert fact not in wire, fact


def _mark_marker_legacy(world: Dict[str, Any], *, operation: str, idempotency_key: str) -> None:
    """Rewrite a completed marker as one written before the credit type named its version."""
    marker = uo._show_and_sell_marker(
        caller_id=account_id("Avery"), operation=operation, scope=ENDED_EVENT, idempotency_key=idempotency_key
    )
    stored = world["show_and_sells"].get_item(Key={"pk": marker.pk, "sk": marker.sk})["Item"]
    answer = json.loads(stored["resultPayload"])
    for row in answer["scoutAllocations"]:
        row.pop("versionNumber", None)
    world["show_and_sells"].update_item(
        Key={"pk": marker.pk, "sk": marker.sk},
        UpdateExpression="SET #payload = :payload",
        ExpressionAttributeNames={"#payload": "resultPayload"},
        ExpressionAttributeValues={":payload": json.dumps(answer)},
    )


def test_a_retry_of_a_committed_approval_answers_the_version_number_a_legacy_marker_never_stored(
    world: Dict[str, Any],
) -> None:
    """A marker written before ``versionNumber`` existed still answers a retry.

    The credit type gained the field after the first approvals committed, and a completed
    marker stores the first answer verbatim — replaying that text is the idempotency
    contract, so the retry of a committed write cannot be refused by a schema the first
    attempt never had to satisfy. The number is filled from the stored answer's own
    finalization, and everything else comes back byte for byte (§6.1, §5.4.2).
    """
    _ended(world, boxes=12, split="TIME_WORKED")
    _two_shares(world)
    _sell(world, boxes=12, key="legacy-sale")
    version = int(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE])
    answer = _ok(_finalize(world, returns=[_return(actual=0)], cash=_cash(6000), version=version, key="approve-legacy"))
    assert [row["versionNumber"] for row in answer["scoutAllocations"]] == [1, 1]

    _mark_marker_legacy(world, operation=FINALIZE_SHOW_AND_SELL_FIELD, idempotency_key="approve-legacy")

    replayed = _ok(
        _finalize(world, returns=[_return(actual=0)], cash=_cash(6000), version=version, key="approve-legacy")
    )
    assert replayed == answer
    assert [row["versionNumber"] for row in replayed["scoutAllocations"]] == [1, 1]


def test_a_retry_of_a_committed_reopen_answers_the_version_number_a_legacy_marker_never_stored(
    world: Dict[str, Any],
) -> None:
    """The same contract on the other mutation that carries credit rows."""
    _ended(world, boxes=12, split="TIME_WORKED")
    _two_shares(world)
    _sell(world, boxes=12, key="legacy-reopen-sale")
    version = int(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE])
    _ok(_finalize(world, returns=[_return(actual=0)], cash=_cash(6000), version=version, key="approve-before-reopen"))
    reopened_at = int(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE])
    answer = _ok(_reopen(world, version=reopened_at, key="reopen-legacy"))
    assert [row["versionNumber"] for row in answer["scoutAllocations"]] == [1, 1]

    _mark_marker_legacy(world, operation=REOPEN_SHOW_AND_SELL_FIELD, idempotency_key="reopen-legacy")

    replayed = _ok(_reopen(world, version=reopened_at, key="reopen-legacy"))
    assert replayed == answer
    assert [row["versionNumber"] for row in replayed["scoutAllocations"]] == [1, 1]


def test_the_replay_enrichment_derives_only_what_the_stored_answer_already_holds() -> None:
    """The legacy fill is a fill, not a repair: where it cannot derive the number it changes nothing.

    A marker's stored answer is somebody else's bytes — a response this deploy never wrote —
    so the two guards that leave it alone are exercised directly: an answer with no
    finalization to take the number from, and one whose finalization carries no usable number.
    Neither may be rewritten into a guess, and a row that already names its version, or is not
    a row at all, is passed through untouched.
    """
    no_finalization = {"scoutAllocations": [{"allocationId": "a"}]}
    assert uo._answer_with_version_number(no_finalization) == no_finalization

    no_number = {"finalization": {"versionNumber": "1"}, "scoutAllocations": [{"allocationId": "a"}]}
    assert uo._answer_with_version_number(no_number) == no_number
    assert "versionNumber" not in no_number["scoutAllocations"][0]

    already = {"finalization": {"versionNumber": 2}, "scoutAllocations": [{"allocationId": "a", "versionNumber": 9}]}
    assert uo._answer_with_version_number(already)["scoutAllocations"] == [{"allocationId": "a", "versionNumber": 9}]

    odd_rows = {"finalization": {"versionNumber": 2}, "scoutAllocations": ["not a row"]}
    assert uo._answer_with_version_number(odd_rows)["scoutAllocations"] == ["not a row"]


def _seed_finalization(
    world: Dict[str, Any],
    finalization_id: str,
    *,
    version_number: int,
    event_id: str = ENDED_EVENT,
    previous: Optional[str] = None,
) -> Dict[str, Any]:
    """One approved version row, written through the model layer."""
    row = fm.build_finalization_row(
        show_and_sell_id=event_id,
        unit_campaign_id=CAMPAIGN,
        finalization_id=finalization_id,
        version_number=version_number,
        whole_pool_cents=1500,
        split_method="EQUAL",
        cash=fm.cash_reconciliation(calculated_expected_cents=1500, actual_cash_cents=1500),
        previous_finalization_id=previous,
        approved_by_account_id=account_id("Avery"),
        approved_at=f"2026-11-0{version_number}T12:00:00+00:00",
        source_event_version=version_number + 3,
    )
    world["show_and_sells"].put_item(Item=row)
    return row


def _seed_credit(
    world: Dict[str, Any],
    finalization: Dict[str, Any],
    profile_id: str,
    *,
    base: int,
    rounding: int = 0,
    minutes: int = 120,
    status: str = fm.ALLOCATION_STATUS_APPROVED,
    campaign_id: str = SCOUT_CAMPAIGN,
) -> Dict[str, Any]:
    """One credit row under that version, in the status the version reached."""
    row = fm.build_credit_row(
        finalization=finalization,
        campaign_id=campaign_id,
        profile_id=profile_id,
        actual_minutes=minutes,
        base_amount_cents=base,
        rounding_credit_cents=rounding,
        created_at="2026-11-01T12:00:00+00:00",
        updated_at="2026-11-02T12:00:00+00:00",
        status=status,
    )
    world["show_and_sells"].put_item(Item=row)
    return row


def _seed_credit_history(world: Dict[str, Any]) -> Dict[str, str]:
    """Two events, three versions, every credit status the lifecycle reaches."""
    first = _seed_finalization(world, "fin-first", version_number=1)
    second = _seed_finalization(world, "fin-second", version_number=2, previous="fin-first")
    third = _seed_finalization(world, "fin-third", version_number=3, previous="fin-second", event_id=SECOND_EVENT)
    _seed_credit(world, first, A_SCOUT, base=900, rounding=100)
    _seed_credit(world, first, B_SCOUT, base=500)
    _seed_credit(world, second, A_SCOUT, base=700, status=fm.ALLOCATION_STATUS_SUPERSEDED)
    _seed_credit(world, third, B_SCOUT, base=1000, status=fm.ALLOCATION_STATUS_SUSPENDED, minutes=90)
    return {"first": "fin-first", "second": "fin-second", "third": "fin-third"}


# --- §5.4.2 — the Unit Admin's raw credit dataset --------------------------------


def test_the_admin_read_returns_every_credit_status_across_the_campaign(world: Dict[str, Any]) -> None:
    """APPROVED, SUSPENDED and SUPERSEDED rows come back raw, with no server-side rollup."""
    _seed_credit_history(world)
    rows = _admin_rows()
    assert [(row["showAndSellId"], row["finalizationId"], row["profileId"], row["status"]) for row in rows] == [
        (SECOND_EVENT, "fin-third", B_SCOUT, "SUSPENDED"),
        (ENDED_EVENT, "fin-first", A_SCOUT, "APPROVED"),
        (ENDED_EVENT, "fin-first", B_SCOUT, "APPROVED"),
        (ENDED_EVENT, "fin-second", A_SCOUT, "SUPERSEDED"),
    ]
    # §5.4.2 names the version among the facts an admin row carries. The credit row itself
    # stores only finalizationId, so a report that wanted the version had to join back to
    # the version by hand — and a reopen puts two versions in one page.
    assert [(row["finalizationId"], row["versionNumber"]) for row in rows] == [
        ("fin-third", 3),
        ("fin-first", 1),
        ("fin-first", 1),
        ("fin-second", 2),
    ]
    assert all(set(row) == ADMIN_FIELDS for row in rows)
    assert all(row["amountCents"] == row["baseAmountCents"] + row["roundingCreditCents"] for row in rows)
    # DATA-Q-02: the browser composes the seller summary; this answer is rows plus pageInfo.
    assert set(_ok(_query(UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Avery", unitCampaignId=CAMPAIGN))) == {
        "items",
        "pageInfo",
    }


def test_each_credit_filter_narrows_the_same_scope_without_widening_it(world: Dict[str, Any]) -> None:
    """Scout Campaign, Scout, status and event each cut the answer; a blank filter is refused."""
    _seed_credit_history(world)
    assert {row["profileId"] for row in _admin_rows(profileId=A_SCOUT)} == {A_SCOUT}
    assert {row["finalizationId"] for row in _admin_rows(status="SUSPENDED")} == {"fin-third"}
    assert {row["showAndSellId"] for row in _admin_rows(showAndSellId=SECOND_EVENT)} == {SECOND_EVENT}
    assert _admin_rows(campaignId=EMPTY_CAMPAIGN) == []
    assert {row["profileId"] for row in _admin_rows(campaignId=SCOUT_CAMPAIGN, status="APPROVED")} == {A_SCOUT, B_SCOUT}
    assert_is_error(
        _query(UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Avery", unitCampaignId=CAMPAIGN, status=""), "INVALID_INPUT"
    )


def test_a_credit_cursor_only_continues_the_filtered_read_it_came_from(world: Dict[str, Any]) -> None:
    """PAGE-01: the filters are part of the cursor scope, so a page cannot escape them."""
    _seed_credit_history(world)
    filtered = _ok(
        _query(
            UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD,
            "Avery",
            unitCampaignId=CAMPAIGN,
            profileId=A_SCOUT,
            page={"limit": 1},
        )
    )
    cursor = filtered["pageInfo"]["endCursor"]
    assert cursor is not None
    assert [row["profileId"] for row in _admin_rows(profileId=A_SCOUT, page={"limit": 1, "cursor": cursor})] == [
        A_SCOUT
    ]
    assert_is_error(
        _query(
            UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD,
            "Avery",
            unitCampaignId=CAMPAIGN,
            page={"limit": 1, "cursor": cursor},
        ),
        "INVALID_INPUT",
    )


def test_a_credit_page_that_cannot_be_honoured_fails_the_walk(world: Dict[str, Any]) -> None:
    """§7.4.4 failed-page: a page this read cannot serve is an error, not a short page.

    A seller report is the sum of every page the browser fetched, so a refusal that came
    back as ``items: []`` would be indistinguishable from the end of the data and would
    publish a total missing the Scouts behind the boundary. The refusal carries no rows.
    """
    _seed_credit_history(world)
    for limit in (0, 101):
        refused = _query(
            UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Avery", unitCampaignId=CAMPAIGN, page={"limit": limit}
        )
        assert_is_error(refused, "INVALID_INPUT")
        assert "items" not in refused, "a refused page returns no rows to publish"

    first = _ok(_query(UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Avery", unitCampaignId=CAMPAIGN, page={"limit": 1}))
    cursor = first["pageInfo"]["endCursor"]
    assert cursor is not None
    assert len(_admin_rows(page={"limit": 1, "cursor": cursor})) == 1

    for tampered in (f"{cursor}x", cursor[:-4]):
        refused = _query(
            UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Avery", unitCampaignId=CAMPAIGN, page={"cursor": tampered}
        )
        assert_is_error(refused, "INVALID_INPUT")
        assert "items" not in refused


def test_a_pending_preview_never_enters_the_admin_credit_rows(world: Dict[str, Any]) -> None:
    """SPLIT-06: pending shares are computed by the preview, and this read answers none of them."""
    _ended(world, boxes=12, split="TIME_WORKED")
    _two_shares(world)
    _sell(world, boxes=12, key="pending-preview")
    answer = _ok(_query("showAndSellFinalizationPreview", "Avery", showAndSellId=ENDED_EVENT))
    assert answer["baseAllocations"]
    assert _admin_rows() == []


def test_auth_u_credit_rows_are_answered_only_to_the_admin_of_the_owning_unit_campaign(world: Dict[str, Any]) -> None:
    """AUTH-U: tenancy is the campaign row's own Unit, never the id in the request."""
    _seed_credit_history(world)
    # Riley admins Crew 529, not Pack 3149; Devon is a Scout of it; both get the same answer
    # as a nonexistent campaign.
    assert_is_error(
        _query(UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Riley", unitCampaignId=CAMPAIGN),
        "NOT_FOUND",
    )
    assert_is_error(
        _query(UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Devon", unitCampaignId=CAMPAIGN),
        "NOT_FOUND",
    )
    assert_is_error(
        _query(UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, None, unitCampaignId=CAMPAIGN),
        "UNAUTHORIZED",
    )


# --- §5.4.3 — the Scout's own credit, participant-shaped -------------------------


def _seed_participant_credit(world: Dict[str, Any]) -> None:
    """Credit for Devon's Scout Campaign and for Avery's, in the same Unit Campaign."""
    first = _seed_finalization(world, "fin-participant", version_number=1)
    _seed_credit(world, first, DEVON_PROFILE, base=1200, rounding=300, campaign_id=DEVON_CAMPAIGN, minutes=180)
    _seed_credit(
        world,
        first,
        AVERY_PROFILE,
        base=800,
        campaign_id=AVERY_CAMPAIGN,
        status=fm.ALLOCATION_STATUS_SUSPENDED,
    )


def test_the_profile_owner_reads_own_credit_and_no_other_scout_s_row(world: Dict[str, Any]) -> None:
    _seed_participant_credit(world)
    rows = _scout_rows("Devon")
    assert [(row["profileId"], row["amountCents"], row["creditState"]) for row in rows] == [
        (DEVON_PROFILE, 1500, "APPROVED")
    ]
    assert set(rows[0]) == PARTICIPANT_FIELDS


def test_a_read_share_and_a_write_share_each_open_the_same_credit_read(world: Dict[str, Any]) -> None:
    """Riley holds READ on Avery; Taylor holds WRITE on Devon; both read that Scout's credit."""
    _seed_participant_credit(world)
    assert [row["profileId"] for row in _scout_rows("Riley", AVERY_CAMPAIGN)] == [AVERY_PROFILE]
    assert [row["profileId"] for row in _scout_rows("Taylor", DEVON_CAMPAIGN)] == [DEVON_PROFILE]


def test_a_unit_admin_must_name_an_authorized_scope_and_gets_only_that_scope(world: Dict[str, Any]) -> None:
    """The admin door needs the Unit Campaign it is reading for; naming it does not open another Unit's."""
    _seed_participant_credit(world)
    assert_is_error(
        _query(SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Avery", campaignId=DEVON_CAMPAIGN),
        "FORBIDDEN",
    )
    assert [row["profileId"] for row in _scout_rows("Avery", DEVON_CAMPAIGN, unitCampaignId=CAMPAIGN)] == [
        DEVON_PROFILE
    ]
    # Avery admins Crew 529 as well; naming that campaign answers nothing about Pack 3149's credit.
    assert _scout_rows("Avery", DEVON_CAMPAIGN, unitCampaignId="uc-crew-529-spring-2027") == []


def test_a_revoked_share_stops_answering_the_moment_the_share_row_is_gone(world: Dict[str, Any]) -> None:
    """Nothing about this read is cached across requests: the share row decides."""
    _seed_participant_credit(world)
    assert [row["profileId"] for row in _scout_rows("Riley", AVERY_CAMPAIGN)] == [AVERY_PROFILE]
    world["shares"].delete_item(Key={"profileId": AVERY_PROFILE, "targetAccountId": f"ACCOUNT#{account_id('Riley')}"})
    assert_is_error(_query(SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Riley", campaignId=AVERY_CAMPAIGN), "FORBIDDEN")
    assert_is_error(
        _query(SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD, "Riley", campaignId=SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN),
        "NOT_FOUND",
    )


def test_two_scout_campaigns_answer_two_row_sets_and_never_one_merged_total(world: Dict[str, Any]) -> None:
    """§5.18: a scope-spanning view reconciles each scoped projection itself; this read merges nothing."""
    _seed_participant_credit(world)
    devon = _scout_rows("Devon")
    avery = _scout_rows("Riley", AVERY_CAMPAIGN)
    assert [row["campaignId"] for row in devon] == [DEVON_CAMPAIGN]
    assert [row["campaignId"] for row in avery] == [AVERY_CAMPAIGN]
    assert sum(row["amountCents"] for row in devon) == 1500
    assert sum(row["amountCents"] for row in avery) == 800


def test_the_participant_projection_carries_no_administrative_fact(world: Dict[str, Any]) -> None:
    """DATA-Q-04: no finalization identity, actor, cash, return, or buyer field is reachable here."""
    _seed_participant_credit(world)
    rows = _scout_rows("Avery", DEVON_CAMPAIGN, unitCampaignId=CAMPAIGN)
    assert rows
    forbidden = {"finalizationId", "allocationId", "baseAmountCents", "roundingCreditCents", "createdAt"}
    for row in rows:
        assert set(row) == PARTICIPANT_FIELDS
        assert not forbidden & set(row)
        assert row["eventVersion"] == 4
        assert row["creditState"] in {"APPROVED", "SUSPENDED"}


def _seed_two_credits_for_one_scout(world: Dict[str, Any]) -> None:
    """Two credit rows one Scout can see, so the walk has a page boundary in its middle."""
    _seed_participant_credit(world)
    second = _seed_finalization(world, "fin-participant-two", version_number=2, previous="fin-participant")
    _seed_credit(world, second, DEVON_PROFILE, base=700, campaign_id=DEVON_CAMPAIGN, minutes=90)


def test_a_participant_credit_page_that_cannot_be_honoured_fails_the_walk(world: Dict[str, Any]) -> None:
    """§7.4.5 failed-page: the participant walk refuses too, with no rows behind it.

    The Scout's own report is assembled the same way — every page or nothing — so the
    participant door answers the impossible page with the same refusal the admin door gives.

    Two visible rows, not one: with a single row the first request is terminal and a bogus
    cursor proves nothing about a continuation. Here page 1 at limit 1 names a cursor, the
    honest continuation arrives, and the broken continuations are refused mid-walk.
    """
    _seed_two_credits_for_one_scout(world)
    for limit in (0, 101):
        refused = _query(
            SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Devon", campaignId=DEVON_CAMPAIGN, page={"limit": limit}
        )
        assert_is_error(refused, "INVALID_INPUT")
        assert "items" not in refused

    first = _ok(_query(SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Devon", campaignId=DEVON_CAMPAIGN, page={"limit": 1}))
    assert len(first["items"]) == 1
    cursor = first["pageInfo"]["endCursor"]
    assert first["pageInfo"]["hasNextPage"] is True
    assert cursor is not None
    assert (
        len(
            _ok(
                _query(
                    SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD,
                    "Devon",
                    campaignId=DEVON_CAMPAIGN,
                    page={"limit": 1, "cursor": cursor},
                )
            )["items"]
        )
        == 1
    )

    for broken in ("not-a-cursor", f"p{cursor}", cursor[: len(cursor) // 2], "p-1"):
        refused = _query(
            SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD,
            "Devon",
            campaignId=DEVON_CAMPAIGN,
            page={"limit": 1, "cursor": broken},
        )
        assert_is_error(refused, "INVALID_INPUT")
        assert "items" not in refused


def test_anonymous_and_cross_tenant_callers_get_no_participant_credit(world: Dict[str, Any]) -> None:
    """The API-key path never reaches a participant read, and another Unit's admin gets nothing."""
    _seed_participant_credit(world)
    assert_is_error(_query(SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, None, campaignId=DEVON_CAMPAIGN), "UNAUTHORIZED")
    assert_is_error(
        _query(SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Blake", campaignId=DEVON_CAMPAIGN, unitCampaignId=CAMPAIGN),
        "NOT_FOUND",
    )
    assert _scout_rows("Avery", EMPTY_CAMPAIGN, unitCampaignId=CAMPAIGN) == []


# --- §5.4.4 — pending credit, computed and never stored --------------------------


def test_pending_becomes_approved_then_suspended_then_approved_again(world: Dict[str, Any]) -> None:
    """The lifecycle the checklist names, driven through the real writers.

    The pending rows come and go with the event's state; the approved credit is a
    different read, and nothing is deleted behind the transitions.
    """
    _ended(world, boxes=12, split="TIME_WORKED")
    _two_shares(world)
    _sell(world, boxes=12, key="pending-life")
    pending = _pending_rows("Avery", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)
    assert [(row["profileId"], row["pendingAmountCents"]) for row in pending] == [(A_SCOUT, 4000), (B_SCOUT, 2000)]
    assert set(pending[0]) == PENDING_FIELDS

    version = int(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE])
    approved = _ok(_finalize(world, returns=[_return(actual=0)], cash=_cash(6000), version=version))
    assert approved["scoutAllocations"]
    assert _pending_rows("Avery", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN) == []
    assert [
        (row["profileId"], row["amountCents"], row["creditState"])
        for row in _scout_rows("Avery", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)
    ] == [
        (A_SCOUT, 4000, "APPROVED"),
        (B_SCOUT, 2000, "APPROVED"),
    ]

    reopened = _ok(_reopen(world, key="reopen-life"))
    assert reopened["finalization"]["status"] == "SUSPENDED"
    assert [
        (row["profileId"], row["creditState"]) for row in _scout_rows("Avery", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)
    ] == [
        (A_SCOUT, "SUSPENDED"),
        (B_SCOUT, "SUSPENDED"),
    ]
    assert [
        (row["profileId"], row["pendingAmountCents"])
        for row in _pending_rows("Avery", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)
    ] == [
        (A_SCOUT, 4000),
        (B_SCOUT, 2000),
    ]

    version = int(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE])
    _ok(_finalize(world, returns=[_return(actual=0)], cash=_cash(6000), version=version, key="approve-2"))
    assert _pending_rows("Avery", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN) == []
    credit = _scout_rows("Avery", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)
    # §5.4.3: the participant's credit read answers APPROVED and SUSPENDED only. The
    # retired version's rows are not absent from the books — they are administrative
    # history, read from the event's version list where the version that retired them is
    # named beside them — and a Scout screen that received them would show a credit the
    # browser cannot tell apart from a live one.
    assert sorted((row["profileId"], row["creditState"]) for row in credit) == [
        (A_SCOUT, "APPROVED"),
        (B_SCOUT, "APPROVED"),
    ]
    # The retired rows are still there for the Admin, named by the version they belong to.
    assert sorted((row["versionNumber"], row["status"]) for row in _admin_rows()) == [
        (1, "SUPERSEDED"),
        (1, "SUPERSEDED"),
        (2, "APPROVED"),
        (2, "APPROVED"),
    ]
    refused = _query(
        SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD,
        "Avery",
        campaignId=SCOUT_CAMPAIGN,
        unitCampaignId=CAMPAIGN,
        creditState="SUPERSEDED",
    )
    assert_is_error(refused, "INVALID_INPUT")
    approved = [row for row in credit if row["creditState"] == "APPROVED"]
    assert [(row["profileId"], row["amountCents"]) for row in approved] == [(A_SCOUT, 4000), (B_SCOUT, 2000)]
    assert len({row["eventVersion"] for row in approved}) == 1


def test_a_credit_row_without_its_version_row_answers_not_found(world: Dict[str, Any]) -> None:
    """The version number a credit page prints is read from the version, never inferred.

    A credit row names the version by id; the number a report sorts and prints lives on
    the version row. With that row gone there is nothing to read the number from, and
    inventing one — from the row's order on the page, or from the event's current
    version — would print a number the books never approved.
    """
    _seed_credit_history(world)
    assert sorted(row["versionNumber"] for row in _admin_rows()) == [1, 1, 2, 3]

    world["show_and_sells"].delete_item(
        Key={"pk": fm.show_and_sell_pk(ENDED_EVENT), "sk": fm.finalization_sk("fin-second")}
    )
    assert_is_error(_query(UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Avery", unitCampaignId=CAMPAIGN), "NOT_FOUND")


def test_the_state_filter_narrows_a_scout_s_own_credit(world: Dict[str, Any]) -> None:
    """``creditState`` selects which of the Scout's own rows come back; it never invents a state.

    An empty page for a state the scope holds no rows in is the correct answer — the read
    is not free to widen the filter to make the page look useful, and it is not free to
    answer SUPERSEDED here (that version is read from the event's history).
    """
    _ended(world, boxes=12, split="TIME_WORKED")
    _two_shares(world)
    _sell(world, boxes=12, key="filter-life")

    version = int(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE])
    _ok(_finalize(world, returns=[_return(actual=0)], cash=_cash(6000), version=version, key="approve-filter"))
    assert [
        (row["profileId"], row["creditState"])
        for row in _scout_rows("Avery", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN, creditState="APPROVED")
    ] == [(A_SCOUT, "APPROVED"), (B_SCOUT, "APPROVED")]
    assert _scout_rows("Avery", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN, creditState="SUSPENDED") == []

    _ok(_reopen(world, key="reopen-filter"))
    assert [
        (row["profileId"], row["creditState"])
        for row in _scout_rows("Avery", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN, creditState="SUSPENDED")
    ] == [(A_SCOUT, "SUSPENDED"), (B_SCOUT, "SUSPENDED")]
    assert _scout_rows("Avery", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN, creditState="APPROVED") == []


def test_a_pending_row_is_the_preview_s_share_and_nothing_else(world: Dict[str, Any]) -> None:
    """The pool, the cash, the returns, the blockers, and other Scouts' shares stay behind the preview."""
    _ended(world, boxes=12, split="TIME_WORKED")
    _two_shares(world)
    _sell(world, boxes=12, key="pending-shape")
    preview = _ok(_query("showAndSellFinalizationPreview", "Avery", showAndSellId=ENDED_EVENT))
    rows = _pending_rows("Avery", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)
    assert set(rows[0]) == PENDING_FIELDS
    assert rows[0]["pendingAmountCents"] == preview["baseAllocations"][0]["amountCents"]
    assert rows[0]["eventVersion"] == preview["eventVersion"]
    for forbidden in ("wholePoolCents", "unassignedCents", "cashPreview", "returnLines", "issues"):
        assert forbidden not in rows[0]


def _seed_signup_pair(world: Dict[str, Any]) -> None:
    """The same two confirmed Scouts on the second event, so paging crosses events."""
    from tests.unit.test_show_and_sell_sales import _seed_signup

    _seed_signup(world["show_and_sells"], SECOND_EVENT, minutes=60, profile_id=A_SCOUT)
    _seed_signup(world["show_and_sells"], SECOND_EVENT, minutes=30, profile_id=B_SCOUT)


def test_the_pending_read_pages_and_its_cursor_is_scoped_to_the_scout_campaign(world: Dict[str, Any]) -> None:
    """PAGE-01 at this surface: the cursor continues one campaign's computed rows."""
    _ended(world, boxes=12, split="TIME_WORKED")
    _two_shares(world)
    _sell(world, boxes=12, key="page-a")
    _ended(world, boxes=4, event_id=SECOND_EVENT, product=OTHER_PRODUCT)
    _seed_signup_pair(world)
    first = _ok(
        _query(
            SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD,
            "Avery",
            campaignId=SCOUT_CAMPAIGN,
            unitCampaignId=CAMPAIGN,
            page={"limit": 2},
        )
    )
    assert {row["showAndSellId"] for row in first["items"]} == {SECOND_EVENT}
    cursor = first["pageInfo"]["endCursor"]
    assert cursor is not None
    second = _ok(
        _query(
            SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD,
            "Avery",
            campaignId=SCOUT_CAMPAIGN,
            unitCampaignId=CAMPAIGN,
            page={"limit": 2, "cursor": cursor},
        )
    )
    assert {row["showAndSellId"] for row in second["items"]} == {ENDED_EVENT}
    assert_is_error(
        _query(
            SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD,
            "Avery",
            campaignId=DEVON_CAMPAIGN,
            unitCampaignId=CAMPAIGN,
            page={"limit": 2, "cursor": cursor},
        ),
        "INVALID_INPUT",
    )


def test_a_pending_page_that_cannot_be_honoured_fails_the_walk(world: Dict[str, Any]) -> None:
    """§7.4.5 failed-page: a pending figure the read cannot page answers nothing.

    Pending rows are computed per call, so a request this read cannot page cannot
    be answered from a stale window either; it is the same refusal, with no rows to sum.

    Two events are settled, not one, so the refused cursor is a continuation the walk was
    actually in the middle of, and every refused answer — first page or mid-walk — carries
    no `items` for a browser to sum.
    """
    _ended(world, boxes=12, split="TIME_WORKED")
    _two_shares(world)
    _sell(world, boxes=12, key="page-fail")
    _ended(world, boxes=4, event_id=SECOND_EVENT, product=OTHER_PRODUCT)
    _seed_signup_pair(world)
    for page in ({"limit": 0}, {"limit": 101}):
        refused = _query(
            SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD,
            "Avery",
            campaignId=SCOUT_CAMPAIGN,
            unitCampaignId=CAMPAIGN,
            page=page,
        )
        assert_is_error(refused, "INVALID_INPUT")
        assert "items" not in refused

    first = _ok(
        _query(
            SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD,
            "Avery",
            campaignId=SCOUT_CAMPAIGN,
            unitCampaignId=CAMPAIGN,
            page={"limit": 1},
        )
    )
    assert len(first["items"]) == 1
    cursor = first["pageInfo"]["endCursor"]
    assert first["pageInfo"]["hasNextPage"] is True
    assert cursor is not None
    assert (
        len(
            _ok(
                _query(
                    SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD,
                    "Avery",
                    campaignId=SCOUT_CAMPAIGN,
                    unitCampaignId=CAMPAIGN,
                    page={"limit": 1, "cursor": cursor},
                )
            )["items"]
        )
        == 1
    )

    for broken in ("not-a-cursor", f"p{cursor}", cursor[: len(cursor) // 2], "p-1"):
        refused = _query(
            SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD,
            "Avery",
            campaignId=SCOUT_CAMPAIGN,
            unitCampaignId=CAMPAIGN,
            page={"limit": 1, "cursor": broken},
        )
        assert_is_error(refused, "INVALID_INPUT")
        assert "items" not in refused


def test_pending_rows_are_refused_cross_tenant_and_for_an_api_key_caller(world: Dict[str, Any]) -> None:
    """A Unit Admin of another Unit, and an unauthenticated caller, compute nothing."""
    _ended(world, boxes=12, split="TIME_WORKED")
    _two_shares(world)
    _sell(world, boxes=12, key="pending-deny")
    assert_is_error(
        _query(SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD, "Riley", campaignId=SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN),
        "NOT_FOUND",
    )
    assert_is_error(_query(SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD, None, campaignId=SCOUT_CAMPAIGN), "UNAUTHORIZED")
    assert_is_error(_query(SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD, "Avery", campaignId=SCOUT_CAMPAIGN), "FORBIDDEN")


def test_a_scout_naming_only_its_campaign_reads_pending_credit_beside_its_join_guard(world: Dict[str, Any]) -> None:
    """QA F1: the bare participant read fell off the join guard riding its roster read.

    A Scout asking what it is still owed names only its own ``campaignId`` — the SDL marks
    ``unitCampaignId`` required for, and authorizing for, a Unit Admin, and the sibling
    credit read answers the identical bare call. The pending read derived the Unit Campaign
    scopes to compute over by naming ``unitCampaignId`` on every row the roster index
    returned. The join guard carries that same ``campaignId`` at
    ``SCOUT_CAMPAIGN#<campaignId>`` / ``MEMBERSHIP_GUARD`` and has no ``unitCampaignId`` of
    its own, so the read raised inside itself and answered ``INTERNAL_ERROR`` — on every
    joined campaign, because every joined campaign has a guard. The same Scout naming the
    scope answered correctly, which is exactly the pair QA reported.
    """
    _ended(world, boxes=12, split="TIME_WORKED")
    _two_shares(world)
    _seed_signup(world["show_and_sells"], ENDED_EVENT, minutes=60, profile_id=DEVON_PROFILE)
    world["unit_campaigns"].put_item(
        Item=unit_campaign_membership_item(
            unit_campaign_id=CAMPAIGN,
            unit_id=PACK_3149,
            campaign_id=SCOUT_CAMPAIGN,
            profile_id=DEVON_PROFILE,
            joined_by="Devon",
        )
    )
    world["unit_campaigns"].put_item(
        Item=membership_guard_item(SCOUT_CAMPAIGN, DEVON_PROFILE, active_unit_campaign_id=CAMPAIGN, unit_id=PACK_3149)
    )
    _sell(world, boxes=12, key="pending-guard")

    rows = _pending_rows("Devon", SCOUT_CAMPAIGN)
    assert [(row["profileId"], row["campaignId"]) for row in rows] == [(DEVON_PROFILE, SCOUT_CAMPAIGN)], rows
    assert set(rows[0]) == PENDING_FIELDS
    assert rows[0]["pendingAmountCents"] > 0


def test_the_admin_credit_read_denies_a_foreign_scope_as_a_missing_one(world: Dict[str, Any]) -> None:
    """QA F2: one sentence for both ways the admin's credit scope is unavailable.

    ``require_unit_admin`` answers ``"Unit not found"`` — correct at a surface the caller
    addresses by Unit, where the denial must not confirm the Unit exists. This read
    addresses a *Unit Campaign* and resolves its row before the Unit, so that sentence told
    a caller holding no grant anywhere that the id it guessed names a real campaign: QA's
    pair, a foreign Unit Admin on the real scope and any caller on a fabricated one, was
    distinguishable by message alone while the code matched. Both answer the campaign
    sentence; the reason stays in ``details``, which the resolver does not forward.
    """
    _ended(world, boxes=12, split="TIME_WORKED")
    _two_shares(world)
    _sell(world, boxes=12, key="deny-parity")

    foreign = assert_is_error(
        _query(UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Riley", unitCampaignId=CAMPAIGN), "NOT_FOUND"
    )
    no_grant = assert_is_error(
        _query(UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Devon", unitCampaignId=CAMPAIGN), "NOT_FOUND"
    )
    missing = assert_is_error(
        _query(UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Riley", unitCampaignId="uc-pack-3149-never-created"),
        "NOT_FOUND",
    )
    assert (foreign["errorCode"], foreign["message"]) == (missing["errorCode"], missing["message"])
    assert (no_grant["errorCode"], no_grant["message"]) == (missing["errorCode"], missing["message"])
    assert CAMPAIGN not in foreign["message"] and "unit-pack-3149" not in foreign["message"].lower()

    # One sentence for both ways the scope is unavailable says nothing about an argument
    # that was never a scope to begin with: an empty id is still itself, and a caller that
    # cannot address a Unit Campaign hears the input error rather than a denial.
    malformed = assert_is_error(
        _query(UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Avery", unitCampaignId=""), "INVALID_INPUT"
    )
    assert malformed["message"] == "unitCampaignId is required", malformed["message"]


def test_the_credit_detail_reconciles_with_the_scoped_total_it_sums_to(world: Dict[str, Any]) -> None:
    """DM-AC-08: the read is the detail the scoped total is checked against, not a second total."""
    _ended(world, boxes=12, split="TIME_WORKED")
    _two_shares(world)
    _sell(world, boxes=12, key="reconcile")
    version = int(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE])
    _ok(_finalize(world, returns=[_return(actual=0)], cash=_cash(6000), version=version, key="approve-reconcile"))
    admin_rows = [row for row in _admin_rows() if row["status"] == "APPROVED"]
    total = fm.load_campaign_total(CAMPAIGN, SCOUT_CAMPAIGN)
    assert total is not None
    assert sum(row["amountCents"] for row in admin_rows) == int(total[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE])
    fm.reconcile_total_with_credits(total, admin_rows)
    scout_rows = _scout_rows("Avery", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)
    assert sum(row["amountCents"] for row in scout_rows) == int(total[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE])


def test_a_credit_row_that_cannot_name_its_own_identity_is_skipped(world: Dict[str, Any]) -> None:
    """A projected row missing an identity part is dropped — not answered, not fatal.

    The index is discovery and the base table is authority (SEC-06), so a row that
    reached the index without the three parts its key is built from contributes
    nothing rather than a page item with a null Scout on it.
    """
    _seed_credit_history(world)
    world["show_and_sells"].put_item(
        Item={
            "pk": ssm.show_and_sell_pk(ENDED_EVENT),
            "sk": "CREDIT#fin-torn",
            "entityType": fm.CREDIT_ENTITY_TYPE,
            "unitCampaignId": CAMPAIGN,
            "campaignId": SCOUT_CAMPAIGN,
            "status": "APPROVED",
        }
    )
    assert len(_admin_rows()) == 4
    # Three, not four: the torn row is dropped, and the SUPERSEDED row of the seeded
    # history is administrative state the participant read does not answer (§5.4.3).
    assert len(_scout_rows("Avery", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)) == 3


def test_a_named_scope_the_caller_has_no_relation_to_is_refused_not_emptied(world: Dict[str, Any]) -> None:
    """A Scout Campaign the caller is not in, named inside a Unit Campaign they are not Admin of.

    A wrong guess here answers ``[]`` and looks like "no credit yet", which is a different
    truth than "you may not read this". Both participant reads answer the same way, and the
    Admin's raw read refuses for the same reason: the scope named is not the caller's to read.
    """

    def denied(field: str, **arguments: Any) -> None:
        answer = _query(field, "Morgan", **arguments)
        # The denial is NOT_FOUND, not FORBIDDEN: §3.3 and AUTH-U-02/05 answer a caller
        # with no grant on the Unit exactly like a caller who named a Unit that does not
        # exist, so a denial never confirms that the scope is real.
        assert_is_error(answer, "NOT_FOUND")

    denied(SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, campaignId=SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)
    denied(SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD, campaignId=SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)
    denied(UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, unitCampaignId=CAMPAIGN)


def test_a_scout_reading_pending_sees_only_its_own_share_of_a_shared_preview(world: Dict[str, Any]) -> None:
    """Three confirmed Scouts, one preview, one row each — and the rows never mix.

    Devon reads the same preview the Admin's screen shows, and the two other Scouts' shares
    in it are skipped rather than returned nameless: the pool and the other shares stay
    behind the preview, so a Scout cannot reconstruct them from what comes back.
    """
    _ended(world, boxes=12, split="TIME_WORKED")
    _two_shares(world)
    from tests.unit.test_show_and_sell_sales import _seed_signup

    _seed_signup(world["show_and_sells"], ENDED_EVENT, minutes=60, profile_id=DEVON_PROFILE)
    world["unit_campaigns"].put_item(
        Item=unit_campaign_membership_item(
            unit_campaign_id=CAMPAIGN,
            unit_id=PACK_3149,
            campaign_id=SCOUT_CAMPAIGN,
            profile_id=DEVON_PROFILE,
            joined_by="Devon",
        )
    )
    _sell(world, boxes=12, key="pending-shared")

    preview = _ok(_query("showAndSellFinalizationPreview", "Avery", showAndSellId=ENDED_EVENT))
    assert {str(share["profileId"]) for share in preview["baseAllocations"]} == {A_SCOUT, B_SCOUT, DEVON_PROFILE}

    rows = _pending_rows("Devon", SCOUT_CAMPAIGN)
    assert [(row["profileId"], row["campaignId"]) for row in rows] == [(DEVON_PROFILE, SCOUT_CAMPAIGN)], rows
    assert set(rows[0]) == PENDING_FIELDS
    assert rows[0]["pendingAmountCents"] < sum(int(share["amountCents"]) for share in preview["baseAllocations"]), (
        "a Scout's pending figure is a share, not the pool"
    )

    admin_rows = _pending_rows("Avery", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)
    assert sorted(row["profileId"] for row in admin_rows) == sorted([A_SCOUT, B_SCOUT, DEVON_PROFILE]), admin_rows


def test_a_scout_naming_its_own_unit_campaign_scope_keeps_only_its_own_rows(world: Dict[str, Any]) -> None:
    """A participant may narrow its own read to one Unit Campaign; narrowing is not widening.

    The scope argument is the Admin's authorization, not the Scout's. A Scout that names a
    Unit Campaign it belongs to gets its own credit inside that scope — and still never
    another Scout's row, which is what a shared family profile would otherwise expose. And
    a scope it has no credit in answers empty rather than reaching across.
    """
    for scout in ("Devon", "Avery"):
        world["unit_campaigns"].put_item(
            Item=unit_campaign_membership_item(
                unit_campaign_id=CAMPAIGN,
                unit_id=PACK_3149,
                campaign_id=SCOUT_CAMPAIGN,
                profile_id=str(PROFILES[scout]["profileId"]),
                joined_by=scout,
            )
        )
    version = _seed_finalization(world, "fin-scoped", version_number=1)
    _seed_credit(world, version, DEVON_PROFILE, base=1500, campaign_id=SCOUT_CAMPAIGN)
    _seed_credit(world, version, AVERY_PROFILE, base=900, campaign_id=SCOUT_CAMPAIGN)

    scoped = _ok(
        _query(SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Devon", campaignId=SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)
    )
    assert [(row["profileId"], row["amountCents"]) for row in scoped["items"]] == [(DEVON_PROFILE, 1500)], scoped
    assert set(scoped["items"][0]) == PARTICIPANT_FIELDS

    # A Unit Campaign this Scout has no relation to is not a scope it may read, and the
    # answer is the one a scope that does not exist gets. An empty page would say "no
    # credit here", which is a different fact than "not yours to read" — and it would tell
    # the caller that the scope is real (AUTH-U-02/05).
    unrelated = _query(
        SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Devon", campaignId=SCOUT_CAMPAIGN, unitCampaignId=PACK_3149_OLD
    )
    nonexistent = _query(
        SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD,
        "Devon",
        campaignId=SCOUT_CAMPAIGN,
        unitCampaignId="uc-pack-3149-never-created",
    )
    unauthorized = assert_is_error(unrelated, "NOT_FOUND")
    missing = assert_is_error(nonexistent, "NOT_FOUND")
    # The two denials are one answer where a client can see it: the code and the sentence
    # AppSync forwards are identical, so nothing on the wire says whether the scope exists
    # (AUTH-U-02/05). Details stay server-side — they are log context, not a response.
    assert (unauthorized["errorCode"], unauthorized["message"]) == (missing["errorCode"], missing["message"])

    pending_denied = _pending_rows_error("Devon", SCOUT_CAMPAIGN, unitCampaignId=PACK_3149_OLD)
    assert (pending_denied["errorCode"], pending_denied["message"]) == (
        missing["errorCode"],
        missing["message"],
    ), "the credit read and the pending read deny the same way"
    assert (pending_denied["errorCode"], pending_denied["message"]) == (
        unauthorized["errorCode"],
        unauthorized["message"],
    )

    pending = _ok(
        _query(SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD, "Devon", campaignId=SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)
    )
    assert pending["items"] == [], pending
