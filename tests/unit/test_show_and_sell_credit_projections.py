from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

import pytest

from src.handlers import participant_data, show_and_sell_finalization, show_and_sell_preview, unit_common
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

SECOND_EVENT = "SSE#credit-second"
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


def _seed_commitment(
    world: Dict[str, Any],
    event_id: str,
    profile_id: str,
    *,
    status: str = ssm.SIGNUP_ACTIVE,
    slot_id: Optional[str] = None,
) -> None:
    event = _stored_event(world["show_and_sells"], event_id)
    assert event is not None
    item = ssm.build_scout_commitment_item(
        profile_id=profile_id,
        unit_campaign_id=str(event[ssm.UNIT_CAMPAIGN_ID_ATTRIBUTE]),
        show_and_sell_id=event_id,
        slot_id=slot_id or f"slot-{event_id.split('#', 1)[-1]}",
        start_at=str(event[ssm.START_AT_ATTRIBUTE]),
        end_at=str(event[ssm.END_AT_ATTRIBUTE]),
        now_iso=str(event[ssm.START_AT_ATTRIBUTE]),
        version=1,
        status=status,
    )
    world["unit_campaigns"].put_item(Item=item)


def _seed_membership(world: Dict[str, Any], profile_id: str, *, joined_by: str = "Avery") -> None:
    world["unit_campaigns"].put_item(
        Item=unit_campaign_membership_item(
            unit_campaign_id=CAMPAIGN,
            unit_id=PACK_3149,
            campaign_id=SCOUT_CAMPAIGN,
            profile_id=profile_id,
            joined_by=joined_by,
        )
    )


def _seed_two_shares_with_participation(world: Dict[str, Any]) -> None:
    _two_shares(world)
    for profile_id in (A_SCOUT, B_SCOUT):
        _seed_membership(world, profile_id)
        _seed_commitment(world, ENDED_EVENT, profile_id)


def test_a_revoked_share_stops_answering_pending_credit_too(world: Dict[str, Any]) -> None:
    _ended(world, boxes=12, split="TIME_WORKED")
    _seed_two_shares_with_participation(world)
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
    world["show_and_sells"].update_item(
        Key=ssm.event_metadata_key(ENDED_EVENT),
        UpdateExpression=f"SET #{ssm.ALLOCATION_DRAFT_ATTRIBUTE} = :draft",
        ExpressionAttributeNames={f"#{ssm.ALLOCATION_DRAFT_ATTRIBUTE}": ssm.ALLOCATION_DRAFT_ATTRIBUTE},
        ExpressionAttributeValues={":draft": draft},
    )


def test_a_reopened_shortage_is_a_blocker_for_the_admin_and_no_sentence_for_the_scout(
    world: Dict[str, Any],
) -> None:
    _ended(world, boxes=12, split="TIME_WORKED")
    _seed_two_shares_with_participation(world)
    _sell(world, boxes=12, key="shortage-sale")
    version = int(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE])
    _ok(_finalize(world, returns=[_return(actual=0)], cash=_cash(6000), version=version, key="approve-shortage"))
    _ok(_reopen(world, key="reopen-shortage"))
    _save_allocation_draft(world, {PRODUCT: 11})

    picture = _ok(_query("showAndSellFinalizationPreview", "Avery", showAndSellId=ENDED_EVENT))
    blockers = [issue for issue in picture["issues"] if issue["code"] == "RETURN_TARGET_BELOW_SALES"]
    assert [(issue["field"], issue["productId"]) for issue in blockers] == [("returnLines", PRODUCT)], picture["issues"]
    assert "sell 12" in blockers[0]["message"] and "holds 11" in blockers[0]["message"], blockers[0]["message"]
    assert "Caramel 1" in blockers[0]["message"] and PRODUCT not in blockers[0]["message"]

    assert picture["wholePoolCents"] == 6000
    assert [row["profileId"] for row in picture["baseAllocations"]] == [A_SCOUT, B_SCOUT]
    assert picture["cashPreview"]["calculatedExpectedCents"] == 6000
    assert picture["returnLines"] == [], "the blocked product names no count until it can be priced"

    refused = assert_is_error(
        _finalize(world, returns=[_return(actual=1)], cash=_cash(6000), key="approve-shortage-2"), "CONFLICT"
    )
    assert "sell 12" in refused["message"] and "holds 11" in refused["message"], refused["message"]
    assert "Caramel 1" in refused["message"] and PRODUCT not in refused["message"]

    rows = _pending_rows("Avery", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)
    assert [row["profileId"] for row in rows] == [A_SCOUT, B_SCOUT], "the pending page still answers"
    assert set(rows[0]) == PENDING_FIELDS
    wire = json.dumps(rows)
    for fact in (PRODUCT, "holds 11", "sell 12", "RETURN_TARGET_BELOW_SALES", "returnLines"):
        assert fact not in wire, fact


def _mark_marker_legacy(world: Dict[str, Any], *, operation: str, idempotency_key: str) -> None:
    marker = unit_common.show_and_sell_marker(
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
    no_finalization = {"scoutAllocations": [{"allocationId": "a"}]}
    assert show_and_sell_finalization.answer_with_version_number(no_finalization) == no_finalization

    no_number = {"finalization": {"versionNumber": "1"}, "scoutAllocations": [{"allocationId": "a"}]}
    assert show_and_sell_finalization.answer_with_version_number(no_number) == no_number
    assert "versionNumber" not in no_number["scoutAllocations"][0]

    already = {"finalization": {"versionNumber": 2}, "scoutAllocations": [{"allocationId": "a", "versionNumber": 9}]}
    assert show_and_sell_finalization.answer_with_version_number(already)["scoutAllocations"] == [
        {"allocationId": "a", "versionNumber": 9}
    ]

    odd_rows = {"finalization": {"versionNumber": 2}, "scoutAllocations": ["not a row"]}
    assert show_and_sell_finalization.answer_with_version_number(odd_rows)["scoutAllocations"] == ["not a row"]


def _seed_finalization(
    world: Dict[str, Any],
    finalization_id: str,
    *,
    version_number: int,
    event_id: str = ENDED_EVENT,
    previous: Optional[str] = None,
) -> Dict[str, Any]:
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
    first = _seed_finalization(world, "fin-first", version_number=1)
    second = _seed_finalization(world, "fin-second", version_number=2, previous="fin-first")
    third = _seed_finalization(world, "fin-third", version_number=3, previous="fin-second", event_id=SECOND_EVENT)
    _seed_credit(world, first, A_SCOUT, base=900, rounding=100)
    _seed_credit(world, first, B_SCOUT, base=500)
    _seed_credit(world, second, A_SCOUT, base=700, status=fm.ALLOCATION_STATUS_SUPERSEDED)
    _seed_credit(world, third, B_SCOUT, base=1000, status=fm.ALLOCATION_STATUS_SUSPENDED, minutes=90)
    return {"first": "fin-first", "second": "fin-second", "third": "fin-third"}


def test_the_admin_read_returns_every_credit_status_across_the_campaign(world: Dict[str, Any]) -> None:
    _seed_credit_history(world)
    rows = _admin_rows()
    assert [row["status"] for row in rows] == ["APPROVED", "APPROVED", "SUPERSEDED", "SUSPENDED"]
    assert sorted((row["showAndSellId"], row["finalizationId"], row["profileId"], row["status"]) for row in rows) == (
        sorted(
            [
                (SECOND_EVENT, "fin-third", B_SCOUT, "SUSPENDED"),
                (ENDED_EVENT, "fin-first", A_SCOUT, "APPROVED"),
                (ENDED_EVENT, "fin-first", B_SCOUT, "APPROVED"),
                (ENDED_EVENT, "fin-second", A_SCOUT, "SUPERSEDED"),
            ]
        )
    )
    assert sorted((row["finalizationId"], row["versionNumber"]) for row in rows) == [
        ("fin-first", 1),
        ("fin-first", 1),
        ("fin-second", 2),
        ("fin-third", 3),
    ]
    assert all(set(row) == ADMIN_FIELDS for row in rows)
    assert all(row["amountCents"] == row["baseAmountCents"] + row["roundingCreditCents"] for row in rows)
    assert set(_ok(_query(UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Avery", unitCampaignId=CAMPAIGN))) == {
        "items",
        "pageInfo",
    }


def test_each_credit_filter_narrows_the_same_scope_without_widening_it(world: Dict[str, Any]) -> None:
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
    _ended(world, boxes=12, split="TIME_WORKED")
    _two_shares(world)
    _sell(world, boxes=12, key="pending-preview")
    answer = _ok(_query("showAndSellFinalizationPreview", "Avery", showAndSellId=ENDED_EVENT))
    assert answer["baseAllocations"]
    assert _admin_rows() == []


def test_auth_u_credit_rows_are_answered_only_to_the_admin_of_the_owning_unit_campaign(world: Dict[str, Any]) -> None:
    _seed_credit_history(world)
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


def _seed_participant_credit(world: Dict[str, Any]) -> None:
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
    _seed_participant_credit(world)
    assert [row["profileId"] for row in _scout_rows("Riley", AVERY_CAMPAIGN)] == [AVERY_PROFILE]
    assert [row["profileId"] for row in _scout_rows("Taylor", DEVON_CAMPAIGN)] == [DEVON_PROFILE]


def test_a_unit_admin_must_name_an_authorized_scope_and_gets_only_that_scope(world: Dict[str, Any]) -> None:
    _seed_participant_credit(world)
    error = assert_is_error(
        _query(SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Avery", campaignId=DEVON_CAMPAIGN),
        "FORBIDDEN",
    )
    assert error["message"] == "Unit Admins must specify a unitCampaignId when reading credit."
    assert [row["profileId"] for row in _scout_rows("Avery", DEVON_CAMPAIGN, unitCampaignId=CAMPAIGN)] == [
        DEVON_PROFILE
    ]
    assert _scout_rows("Avery", DEVON_CAMPAIGN, unitCampaignId="uc-crew-529-spring-2027") == []


def test_a_revoked_share_stops_answering_the_moment_the_share_row_is_gone(world: Dict[str, Any]) -> None:
    _seed_participant_credit(world)
    assert [row["profileId"] for row in _scout_rows("Riley", AVERY_CAMPAIGN)] == [AVERY_PROFILE]
    world["shares"].delete_item(Key={"profileId": AVERY_PROFILE, "targetAccountId": f"ACCOUNT#{account_id('Riley')}"})
    assert_is_error(_query(SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Riley", campaignId=AVERY_CAMPAIGN), "FORBIDDEN")
    assert_is_error(
        _query(SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD, "Riley", campaignId=SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN),
        "NOT_FOUND",
    )


def test_two_scout_campaigns_answer_two_row_sets_and_never_one_merged_total(world: Dict[str, Any]) -> None:
    _seed_participant_credit(world)
    devon = _scout_rows("Devon")
    avery = _scout_rows("Riley", AVERY_CAMPAIGN)
    assert [row["campaignId"] for row in devon] == [DEVON_CAMPAIGN]
    assert [row["campaignId"] for row in avery] == [AVERY_CAMPAIGN]
    assert sum(row["amountCents"] for row in devon) == 1500
    assert sum(row["amountCents"] for row in avery) == 800


def test_the_participant_projection_carries_no_administrative_fact(world: Dict[str, Any]) -> None:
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
    _seed_participant_credit(world)
    second = _seed_finalization(world, "fin-participant-two", version_number=2, previous="fin-participant")
    _seed_credit(world, second, DEVON_PROFILE, base=700, campaign_id=DEVON_CAMPAIGN, minutes=90)


def test_a_participant_credit_page_that_cannot_be_honoured_fails_the_walk(world: Dict[str, Any]) -> None:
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
    _seed_participant_credit(world)
    assert_is_error(_query(SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, None, campaignId=DEVON_CAMPAIGN), "UNAUTHORIZED")
    assert_is_error(
        _query(SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Blake", campaignId=DEVON_CAMPAIGN, unitCampaignId=CAMPAIGN),
        "NOT_FOUND",
    )
    assert _scout_rows("Avery", EMPTY_CAMPAIGN, unitCampaignId=CAMPAIGN) == []


def test_pending_becomes_approved_then_suspended_then_approved_again(world: Dict[str, Any]) -> None:
    _ended(world, boxes=12, split="TIME_WORKED")
    _seed_two_shares_with_participation(world)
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
    assert sorted((row["profileId"], row["creditState"]) for row in credit) == [
        (A_SCOUT, "APPROVED"),
        (B_SCOUT, "APPROVED"),
    ]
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
    _seed_credit_history(world)
    assert sorted(row["versionNumber"] for row in _admin_rows()) == [1, 1, 2, 3]

    world["show_and_sells"].delete_item(
        Key={"pk": fm.show_and_sell_pk(ENDED_EVENT), "sk": fm.finalization_sk("fin-second")}
    )
    assert_is_error(_query(UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Avery", unitCampaignId=CAMPAIGN), "NOT_FOUND")


def test_the_state_filter_narrows_a_scout_s_own_credit(world: Dict[str, Any]) -> None:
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
    _ended(world, boxes=12, split="TIME_WORKED")
    _seed_two_shares_with_participation(world)
    _sell(world, boxes=12, key="pending-shape")
    preview = _ok(_query("showAndSellFinalizationPreview", "Avery", showAndSellId=ENDED_EVENT))
    rows = _pending_rows("Avery", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)
    assert set(rows[0]) == PENDING_FIELDS
    assert rows[0]["pendingAmountCents"] == preview["baseAllocations"][0]["amountCents"]
    assert rows[0]["eventVersion"] == preview["eventVersion"]
    for forbidden in ("wholePoolCents", "unassignedCents", "cashPreview", "returnLines", "issues"):
        assert forbidden not in rows[0]


def _seed_signup_pair(world: Dict[str, Any]) -> None:
    from tests.unit.test_show_and_sell_sales import _seed_signup

    _seed_signup(world["show_and_sells"], SECOND_EVENT, minutes=60, profile_id=A_SCOUT)
    _seed_signup(world["show_and_sells"], SECOND_EVENT, minutes=30, profile_id=B_SCOUT)
    for profile_id in (A_SCOUT, B_SCOUT):
        _seed_membership(world, profile_id)
        _seed_commitment(world, SECOND_EVENT, profile_id)


def test_the_pending_read_pages_and_its_cursor_is_scoped_to_the_scout_campaign(world: Dict[str, Any]) -> None:
    _ended(world, boxes=12, split="TIME_WORKED")
    _seed_two_shares_with_participation(world)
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
    _ended(world, boxes=12, split="TIME_WORKED")
    _seed_two_shares_with_participation(world)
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
    _ended(world, boxes=12, split="TIME_WORKED")
    _seed_two_shares_with_participation(world)
    _seed_signup(world["show_and_sells"], ENDED_EVENT, minutes=60, profile_id=DEVON_PROFILE)
    _seed_commitment(world, ENDED_EVENT, DEVON_PROFILE)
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

    malformed = assert_is_error(
        _query(UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, "Avery", unitCampaignId=""), "INVALID_INPUT"
    )
    assert malformed["message"] == "unitCampaignId is required", malformed["message"]


def test_the_credit_detail_reconciles_with_the_scoped_total_it_sums_to(world: Dict[str, Any]) -> None:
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
    assert len(_scout_rows("Avery", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)) == 3


def test_a_named_scope_the_caller_has_no_relation_to_is_refused_not_emptied(world: Dict[str, Any]) -> None:

    def denied(field: str, **arguments: Any) -> None:
        answer = _query(field, "Morgan", **arguments)
        assert_is_error(answer, "NOT_FOUND")

    denied(SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, campaignId=SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)
    denied(SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD, campaignId=SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)
    denied(UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, unitCampaignId=CAMPAIGN)


def test_a_scout_reading_pending_sees_only_its_own_share_of_a_shared_preview(world: Dict[str, Any]) -> None:
    _ended(world, boxes=12, split="TIME_WORKED")
    _seed_two_shares_with_participation(world)
    from tests.unit.test_show_and_sell_sales import _seed_signup

    _seed_signup(world["show_and_sells"], ENDED_EVENT, minutes=60, profile_id=DEVON_PROFILE)
    _seed_commitment(world, ENDED_EVENT, DEVON_PROFILE)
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


def test_single_scout_pending_report_only_previews_participated_events(
    world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _ended(world, boxes=12, split="TIME_WORKED")
    _seed_two_shares_with_participation(world)
    _seed_signup(world["show_and_sells"], ENDED_EVENT, minutes=60, profile_id=DEVON_PROFILE)
    _seed_membership(world, DEVON_PROFILE, joined_by="Devon")
    _seed_commitment(world, ENDED_EVENT, DEVON_PROFILE)
    other_campaign_scout = "PROFILE#other-campaign-scout"
    world["show_and_sells"].put_item(
        Item=ssm.build_show_and_sell_signup_item(
            event=dict(_stored_event(world["show_and_sells"], ENDED_EVENT) or {}),
            slot_id="slot-other-campaign",
            profile_id=other_campaign_scout,
            campaign_id=DEVON_CAMPAIGN,
            signed_up_by_account_id=account_id("Avery"),
            now_iso="2026-11-01T10:00:00+00:00",
            status=ssm.SIGNUP_ACTIVE,
            actual_minutes=60,
            confirmed_by_account_id=account_id("Avery"),
            confirmed_at="2026-11-01T10:00:00+00:00",
        )
    )
    _sell(world, boxes=12, key="perf4-event-one")

    # An unrelated pending event Devon did NOT actively participate in (only a CANCELLED commitment).
    _ended(world, boxes=4, event_id=SECOND_EVENT, product=OTHER_PRODUCT)
    _seed_signup(world["show_and_sells"], SECOND_EVENT, minutes=60, profile_id=A_SCOUT)
    _seed_commitment(world, SECOND_EVENT, DEVON_PROFILE, status=ssm.SIGNUP_CANCELLED)
    # A commitment belonging to a different Unit Campaign should also be skipped.
    world["unit_campaigns"].put_item(
        Item=ssm.build_scout_commitment_item(
            profile_id=DEVON_PROFILE,
            unit_campaign_id=PACK_3149_OLD,
            show_and_sell_id="SSE#other-unit-campaign",
            slot_id="slot-budget",
            start_at="2026-11-01T10:00:00+00:00",
            end_at="2026-11-01T11:00:00+00:00",
            now_iso="2026-11-01T10:00:00+00:00",
            version=1,
            status=ssm.SIGNUP_ACTIVE,
        )
    )
    # A commitment row without a showAndSellId should be ignored.
    world["unit_campaigns"].put_item(
        Item={
            "pk": ssm.commitment_pk(DEVON_PROFILE),
            "sk": f"{ssm.COMMITMENT_SK_PREFIX}#2026-11-02T10:00:00+00:00#{CAMPAIGN}#slot-no-event",
            ssm.UNIT_CAMPAIGN_ID_ATTRIBUTE: CAMPAIGN,
            ssm.STATUS_ATTRIBUTE: ssm.SIGNUP_ACTIVE,
        }
    )

    previewed: List[str] = []
    real_preview = show_and_sell_preview.finalization_preview_for_row

    def spy_preview(event_row: Dict[str, Any], *, with_returns: bool = True) -> Dict[str, Any]:
        previewed.append(str(event_row[ssm.SHOW_AND_SELL_ID_ATTRIBUTE]))
        return real_preview(event_row, with_returns=with_returns)

    monkeypatch.setattr(participant_data, "finalization_preview_for_row", spy_preview)

    rows = _pending_rows("Devon", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)
    assert previewed == [ENDED_EVENT]
    expected_preview = real_preview(_stored_event(world["show_and_sells"], ENDED_EVENT) or {}, with_returns=False)
    expected_share = next(
        share for share in expected_preview["baseAllocations"] if str(share["profileId"]) == DEVON_PROFILE
    )
    assert [(row["showAndSellId"], row["profileId"], row["pendingAmountCents"]) for row in rows] == [
        (ENDED_EVENT, DEVON_PROFILE, int(expected_share["amountCents"]))
    ]

    # Admin door: an unrelated pending event with no Scout from SCOUT_CAMPAIGN is not previewed.
    third_event = "SSE#credit-third-unrelated"
    _ended(world, boxes=4, event_id=third_event, product=OTHER_PRODUCT)
    previewed.clear()
    admin_rows = _pending_rows("Avery", SCOUT_CAMPAIGN, unitCampaignId=CAMPAIGN)
    assert previewed == [ENDED_EVENT]
    assert sorted(row["profileId"] for row in admin_rows) == sorted([A_SCOUT, B_SCOUT, DEVON_PROFILE])

    # Empty event ID list returns [] without querying DynamoDB.
    assert ssm.load_events_by_ids([]) == []


def test_admin_credit_filters_match_bare_and_prefixed_profile_and_campaign_ids(world: Dict[str, Any]) -> None:
    _seed_credit_history(world)
    bare_profile_rows = _admin_rows(profileId=A_SCOUT.removeprefix("PROFILE#"))
    assert bare_profile_rows
    assert bare_profile_rows == _admin_rows(profileId=A_SCOUT)
    bare_campaign_rows = _admin_rows(campaignId=SCOUT_CAMPAIGN.removeprefix("CAMPAIGN#"))
    assert bare_campaign_rows
    assert bare_campaign_rows == _admin_rows(campaignId=SCOUT_CAMPAIGN)
