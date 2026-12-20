"""Wave 6.3 — reopening an approved version and approving it again (§5.3.1-§5.3.3).

Resolver-level cases for ``reopenShowAndSell``, the draft corrections a reopened event
accepts, and ``finalizeShowAndSell`` run over a REOPENED event. The approved version is
produced by the real ``finalizeShowAndSell`` mutation, so the suspended credit, the
subtracted totals and the untouched stock rows in these tests are the rows the product
actually wrote at first approval — not a fixture that happens to look like them.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Sequence, cast

import botocore.client
import pytest
from botocore.exceptions import ClientError

from src.handlers import show_and_sell_operations as uo
from src.handlers.inventory_operations import RECORD_RECEIPT_FIELD
from src.handlers.show_and_sell_operations import (
    REOPEN_SHOW_AND_SELL_FIELD,
)
from src.utils import inventory_models as inv
from src.utils import show_and_sell_finalization_models as fm
from src.utils import show_and_sell_models as ssm
from src.utils import show_and_sell_sale_models as sm
from src.utils.dynamodb import get_dynamodb_client
from tests.unit.show_sell_fixtures import (
    account_id,
    assert_is_error,
    dispatch_unit_event,
    seed_show_sell_fixtures,
    unit_operation_event,
)
from tests.unit.test_show_and_sell_events import _seed_slot
from tests.unit.test_show_and_sell_finalization import (
    _assign,
    _cash,
    _ended,
    _ended_over_products,
    _finalize,
    _movements,
    _return,
    _rows,
    _two_shares,
)
from tests.unit.test_show_and_sell_finalization_preview import A_SCOUT, B_SCOUT, C_SCOUT, ENDED_EVENT, _sell
from tests.unit.test_show_and_sell_sales import (
    AVERY,
    CAMPAIGN,
    CATALOG_ID,
    ENDED_END,
    ENDED_SALE_AT,
    ENDED_START,
    OTHER_PRODUCT,
    PRICE_CENTS,
    PRODUCT,
    _create,
    _line,
    _offer_products,
    _seed_balance,
    _seed_signup,
    _seed_we_owe_state,
    _stored_event,
)

_WORK_SLOT = "slot-budget"
_THIRD_PRODUCT = f"{CATALOG_ID}#prod-3"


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
    """The same approved-version world the first-finalization resolver cases use."""
    seed_show_sell_fixtures(
        units_table,
        unit_campaigns_table=unit_campaigns_table,
        catalogs_table=catalogs_table,
        profiles_table=profiles_table,
        campaigns_table=campaigns_table,
        shares_table=shares_table,
    )
    _offer_products(catalogs_table, 4)
    return {
        "show_and_sells": show_and_sells_table,
        "inventory": inventory_table,
        "catalogs": catalogs_table,
        "units": units_table,
        "unit_campaigns": unit_campaigns_table,
    }


def _stored_signup_minutes(world: Dict[str, Any], profile_id: str) -> int:
    """The minutes one Scout's signup row now carries."""
    row = ssm.read_signup(ENDED_EVENT, _WORK_SLOT, profile_id)
    assert row is not None
    return int(row[ssm.ACTUAL_MINUTES_ATTRIBUTE])


def _approved(world: Dict[str, Any]) -> Dict[str, Any]:
    """One $60, 240/120-minute approved version with two exact credits."""
    _ended(world, boxes=12, split="TIME_WORKED")
    _two_shares(world)
    _sell(world, boxes=12, key="reopen-sale")
    version = int(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE])
    return _ok(_finalize(world, cash=_cash(6000), version=version))


def _ok(payload: Any) -> Dict[str, Any]:
    assert not (isinstance(payload, dict) and payload.get("__isError")), f"expected success, got {payload!r}"
    return payload


def _reopen(
    world: Dict[str, Any],
    *,
    reason: Any = "counted the returned boxes twice",
    version: Any = None,
    key: str = "reopen-1",
    caller: Any = "Avery",
    event_id: str = ENDED_EVENT,
) -> Any:
    if version is None:
        version = int(_stored_event(world["show_and_sells"], event_id)[ssm.VERSION_ATTRIBUTE])
    input: Dict[str, Any] = {
        "showAndSellId": event_id,
        "reason": reason,
        "version": {"expectedVersion": version},
        "idempotency": {"idempotencyKey": key},
    }
    return dispatch_unit_event(unit_operation_event(REOPEN_SHOW_AND_SELL_FIELD, caller, input=input), None)


def _totals(world: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [row for row in world["unit_campaigns"].scan()["Items"] if row.get("entityType") == fm.TOTAL_ENTITY_TYPE]


def _unchanged_rows(world: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    """Every row reopening promises not to touch: stock, allocations, sales and obligations."""
    return {
        kind: [dict(row) for row in _rows(world["inventory"], kind)]
        for kind in (inv.BALANCE_ENTITY_TYPE, inv.ALLOCATION_ENTITY_TYPE, inv.MOVEMENT_ENTITY_TYPE)
    } | {
        kind: [dict(row) for row in _rows(world["show_and_sells"], kind)]
        for kind in (sm.SALE_ENTITY_TYPE, sm.WE_OWE_ENTITY_TYPE)
    }


# --- FIN-M-03-01: the approved version suspends and credit leaves the total -----------


def test_fin_m_03_01_reopen_suspends_credit_and_leaves_returned_stock_where_it_was(
    world: Dict[str, Any],
) -> None:
    approved = _approved(world)
    before = _unchanged_rows(world)
    version = int(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE])
    answer = _ok(_reopen(world, version=version))

    event = _stored_event(world["show_and_sells"], ENDED_EVENT)
    assert event[ssm.STATUS_ATTRIBUTE] == ssm.STATUS_REOPENED
    assert event[ssm.VERSION_ATTRIBUTE] == version + 1
    assert ssm.APPROVED_FINALIZATION_ID_ATTRIBUTE not in event
    assert event[ssm.LATEST_FINALIZATION_ID_ATTRIBUTE] == approved["finalization"]["finalizationId"]
    assert answer["event"]["status"] == ssm.STATUS_REOPENED
    assert answer["event"][ssm.LATEST_FINALIZATION_ID_ATTRIBUTE] == approved["finalization"]["finalizationId"]

    finalization = fm.read_finalization(ENDED_EVENT, approved["finalization"]["finalizationId"])
    assert finalization is not None
    assert finalization[fm.STATUS_ATTRIBUTE] == fm.FINALIZATION_STATUS_SUSPENDED
    assert finalization[fm.WHOLE_POOL_CENTS_ATTRIBUTE] == 6000, "business values stay frozen on the version"
    assert answer["finalization"]["status"] == fm.FINALIZATION_STATUS_SUSPENDED
    credits = fm.finalization_credit_rows(ENDED_EVENT, approved["finalization"]["finalizationId"])
    assert {row[fm.PROFILE_ID_ATTRIBUTE]: row[fm.AMOUNT_CENTS_ATTRIBUTE] for row in credits} == {
        A_SCOUT: 4000,
        B_SCOUT: 2000,
    }
    assert {row[fm.STATUS_ATTRIBUTE] for row in credits} == {fm.ALLOCATION_STATUS_SUSPENDED}
    assert {row["status"] for row in answer["scoutAllocations"]} == {fm.ALLOCATION_STATUS_SUSPENDED}

    assert sum(int(row[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE]) for row in _totals(world)) == 0
    assert _unchanged_rows(world) == before, "REOPEN-02: no stock, allocation, movement, sale or obligation moves"


def test_finalize_and_reopen_return_the_full_event_detail_with_allocations_and_slots(
    world: Dict[str, Any],
) -> None:
    """Finalize and reopen answers carry the non-null ``allocations`` and ``slots`` of ``ShowAndSellAdmin``.

    ``event_admin_payload`` omits both fields, so a mutation that committed and then
    selected ``event { allocations slots }`` failed schema validation after the write.
    Both the fresh answer and the marker-less reload must use ``_event_detail``.
    """
    _ended(world, boxes=12, split="TIME_WORKED")
    _seed_slot(world["show_and_sells"], ENDED_EVENT, "slot-2", start_at=ENDED_START, end_at=ENDED_END)
    _seed_slot(world["show_and_sells"], ENDED_EVENT, "slot-1", start_at=ENDED_START, end_at=ENDED_END)
    _two_shares(world)
    _sell(world, boxes=12, key="detail-sale")
    finalize_version = int(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE])
    approved = _ok(_finalize(world, returns=[_return(actual=0)], cash=_cash(6000), version=finalize_version))
    approved_event = approved["event"]
    assert [row["productId"] for row in approved_event["allocations"]] == [PRODUCT]
    assert [row["slotId"] for row in approved_event["slots"]] == ["slot-1", "slot-2"]

    reopen_version = int(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE])
    reopened = _ok(_reopen(world, version=reopen_version))
    reopened_event = reopened["event"]
    assert reopened_event["status"] == ssm.STATUS_REOPENED
    assert [row["productId"] for row in reopened_event["allocations"]] == [PRODUCT]
    assert [row["slotId"] for row in reopened_event["slots"]] == ["slot-1", "slot-2"]

    for operation, key, replay in (
        (
            uo.FINALIZE_SHOW_AND_SELL_FIELD,
            "approve-1",
            lambda: _finalize(world, returns=[_return(actual=0)], cash=_cash(6000), version=finalize_version),
        ),
        (REOPEN_SHOW_AND_SELL_FIELD, "reopen-1", lambda: _reopen(world, version=reopen_version)),
    ):
        marker = uo._show_and_sell_marker(
            caller_id=account_id("Avery"), operation=operation, scope=ENDED_EVENT, idempotency_key=key
        )
        world["show_and_sells"].update_item(
            Key={"pk": marker.pk, "sk": marker.sk}, UpdateExpression="REMOVE resultPayload"
        )
        reloaded = _ok(replay())
        assert [row["productId"] for row in reloaded["event"]["allocations"]] == [PRODUCT]
        assert [row["slotId"] for row in reloaded["event"]["slots"]] == ["slot-1", "slot-2"]


def test_a_retry_of_a_pre_fix_marker_fills_missing_allocations_and_slots_without_rewriting_the_answer(
    world: Dict[str, Any],
) -> None:
    """A marker stored before the ``_event_detail`` fix replays with ``allocations`` and ``slots`` filled.

    The stored answer predates the deploy, so its ``event`` came from ``event_admin_payload``.
    Replaying it verbatim would fail the non-null schema after the write committed; filling
    only the missing child lists keeps the frozen status and every other stored byte intact.
    """
    _ended(world, boxes=12, split="TIME_WORKED")
    _seed_slot(world["show_and_sells"], ENDED_EVENT, "slot-1", start_at=ENDED_START, end_at=ENDED_END)
    _two_shares(world)
    _sell(world, boxes=12, key="legacy-detail-sale")
    finalize_version = int(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE])
    approved = _ok(_finalize(world, returns=[_return(actual=0)], cash=_cash(6000), version=finalize_version))
    reopen_version = int(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE])
    reopened = _ok(_reopen(world, version=reopen_version))

    for operation, key, answer, replay in (
        (
            uo.FINALIZE_SHOW_AND_SELL_FIELD,
            "approve-1",
            approved,
            lambda: _finalize(world, returns=[_return(actual=0)], cash=_cash(6000), version=finalize_version),
        ),
        (REOPEN_SHOW_AND_SELL_FIELD, "reopen-1", reopened, lambda: _reopen(world, version=reopen_version)),
    ):
        legacy_event = ssm.event_admin_payload(_stored_event(world["show_and_sells"], ENDED_EVENT))
        legacy_payload = json.dumps({**answer, "event": legacy_event})
        marker = uo._show_and_sell_marker(
            caller_id=account_id("Avery"), operation=operation, scope=ENDED_EVENT, idempotency_key=key
        )
        world["show_and_sells"].update_item(
            Key={"pk": marker.pk, "sk": marker.sk},
            UpdateExpression="SET resultPayload = :payload",
            ExpressionAttributeValues={":payload": legacy_payload},
        )
        replayed = _ok(replay())
        assert [row["productId"] for row in replayed["event"]["allocations"]] == [PRODUCT]
        assert [row["slotId"] for row in replayed["event"]["slots"]] == ["slot-1"]
        assert replayed["event"]["status"] == legacy_event["status"]
        assert replayed["finalization"] == answer["finalization"]
        assert replayed["scoutAllocations"] == answer["scoutAllocations"]

    stored_event = _stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.SHOW_AND_SELL_ID_ATTRIBUTE]
    partial_allocations = {"event": {"showAndSellId": stored_event, "slots": []}}
    assert uo._enrich_replayed_answer(partial_allocations)["event"]["allocations"][0]["productId"] == PRODUCT
    assert uo._enrich_replayed_answer(partial_allocations)["event"]["slots"] == []
    partial_slots = {"event": {"showAndSellId": stored_event, "allocations": []}}
    assert uo._enrich_replayed_answer(partial_slots)["event"]["slots"][0]["slotId"] == "slot-1"
    assert uo._enrich_replayed_answer(partial_slots)["event"]["allocations"] == []
    for odd_event in ("not-a-dict", {}, {"showAndSellId": ""}):
        odd = {"event": odd_event}
        assert uo._enrich_replayed_answer(odd) == odd


def test_fin_m_03_02_a_non_finalized_event_cannot_be_reopened(world: Dict[str, Any]) -> None:
    """An ended event awaiting its first approval, or one already reopened, refuses whole."""
    _ended(world, boxes=2)
    before = _unchanged_rows(world)
    denied = assert_is_error(_reopen(world), "CONFLICT")
    assert "only a finalized event" in denied["message"]
    assert ssm.derive_event_status(_stored_event(world["show_and_sells"], ENDED_EVENT)) == ssm.STATUS_ENDED
    assert _unchanged_rows(world) == before
    assert fm.finalization_rows(ENDED_EVENT) == []


# --- §5.3.1: the reason is history, not a note to discard ------------------------------


def test_reason_history_is_mandatory_and_kept_with_its_actor_and_instant(world: Dict[str, Any]) -> None:
    approved = _approved(world)
    for reason in (None, "", "   "):
        assert_is_error(_reopen(world, reason=reason, key=f"bad-reason-{reason}"), "INVALID_INPUT")
    assert fm.read_finalization(ENDED_EVENT, approved["finalization"]["finalizationId"])[fm.STATUS_ATTRIBUTE] == (
        fm.FINALIZATION_STATUS_APPROVED
    )
    answer = _ok(_reopen(world, reason=" missed sale corrected ", key="with-reason"))
    row = fm.read_finalization(ENDED_EVENT, approved["finalization"]["finalizationId"])
    assert row is not None
    assert row[fm.SUSPENSION_REASON_ATTRIBUTE] == "missed sale corrected"
    assert row[fm.SUSPENDED_BY_ATTRIBUTE] == AVERY
    assert row[fm.SUSPENDED_AT_ATTRIBUTE]
    assert answer["finalization"]["suspensionReason"] == "missed sale corrected"
    assert answer["finalization"]["suspendedByAccountId"] == AVERY


def test_the_projection_still_reconciles_with_the_approved_detail(world: Dict[str, Any]) -> None:
    """DM-AC-08: after suspension, total = sum(APPROVED credit), and that sum is zero."""
    _approved(world)
    _ok(_reopen(world))
    credit_rows = [row for row in _rows(world["show_and_sells"], fm.CREDIT_ENTITY_TYPE)]
    for total in _totals(world):
        scope = [row for row in credit_rows if row[fm.CAMPAIGN_ID_ATTRIBUTE] == total[fm.CAMPAIGN_ID_ATTRIBUTE]]
        fm.reconcile_total_with_credits(total, scope)
        assert int(total[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE]) == 0
        assert int(total[fm.VERSION_ATTRIBUTE]) == 4, "two credits applied at approval, one exact reversal at reopen"


# --- §5.3.1: the version and the state guards are the race guard -----------------------


def test_a_stale_event_version_refuses_without_touching_the_approved_version(world: Dict[str, Any]) -> None:
    approved = _approved(world)
    before = _unchanged_rows(world)
    assert_is_error(_reopen(world, version=1), "CONFLICT")
    row = fm.read_finalization(ENDED_EVENT, approved["finalization"]["finalizationId"])
    assert row[fm.STATUS_ATTRIBUTE] == fm.FINALIZATION_STATUS_APPROVED
    assert sum(int(total[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE]) for total in _totals(world)) == 6000
    assert _unchanged_rows(world) == before


def test_a_second_reopen_cannot_subtract_the_same_credit_twice(world: Dict[str, Any]) -> None:
    approved = _approved(world)
    _ok(_reopen(world))
    before = _unchanged_rows(world)
    assert_is_error(_reopen(world, key="reopen-2"), "CONFLICT")
    assert sum(int(total[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE]) for total in _totals(world)) == 0
    assert fm.read_finalization(ENDED_EVENT, approved["finalization"]["finalizationId"])[fm.STATUS_ATTRIBUTE] == (
        fm.FINALIZATION_STATUS_SUSPENDED
    )
    assert _unchanged_rows(world) == before


def test_an_identical_retry_replays_the_first_answer_without_writing_again(world: Dict[str, Any]) -> None:
    approved = _approved(world)
    version = int(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE])
    first = _ok(_reopen(world, version=version))
    before = _unchanged_rows(world)
    assert _reopen(world, version=version) == first
    assert len(fm.finalization_rows(ENDED_EVENT)) == 1
    assert len([row for row in _rows(world["show_and_sells"], fm.CREDIT_ENTITY_TYPE)]) == 2
    assert _unchanged_rows(world) == before
    assert first["finalization"]["finalizationId"] == approved["finalization"]["finalizationId"]
    assert_is_error(_reopen(world, version=version, reason="a different reason"), "INVALID_INPUT")


# --- Torn reads and the runner's second replay check -------------------------------------


def test_a_missing_scoped_total_refuses_before_any_write(world: Dict[str, Any], monkeypatch: Any) -> None:
    _approved(world)
    before = _unchanged_rows(world)
    monkeypatch.setattr(fm, "load_campaign_total", lambda *_args, **_kwargs: None)
    assert_is_error(_reopen(world, key="torn-total"), "INTERNAL_ERROR")
    assert _unchanged_rows(world) == before


def test_a_credit_that_is_no_longer_approved_is_not_subtracted(world: Dict[str, Any], monkeypatch: Any) -> None:
    _approved(world)
    credits = [dict(row) for row in _rows(world["show_and_sells"], fm.CREDIT_ENTITY_TYPE)]
    for row in credits:
        row[fm.STATUS_ATTRIBUTE] = fm.ALLOCATION_STATUS_SUSPENDED
    monkeypatch.setattr(fm, "finalization_credit_rows", lambda *_args, **_kwargs: credits)
    before = _unchanged_rows(world)
    assert_is_error(_reopen(world, key="torn-credit"), "INTERNAL_ERROR")
    assert _unchanged_rows(world) == before


def test_a_missing_approved_version_refuses_without_suspending_anything(
    world: Dict[str, Any], monkeypatch: Any
) -> None:
    _approved(world)
    monkeypatch.setattr(fm, "read_finalization", lambda *_args, **_kwargs: None)
    before = _unchanged_rows(world)
    assert_is_error(_reopen(world, key="torn-version"), "CONFLICT")
    assert _unchanged_rows(world) == before


def test_reopen_replays_the_suspended_answer_without_a_marker_payload(world: Dict[str, Any]) -> None:
    """A process that died between commit and marker back-fill still answers a retry."""
    approved = _approved(world)
    version = int(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE])
    answer = _ok(_reopen(world, version=version))
    marker = uo._show_and_sell_marker(
        caller_id=account_id("Avery"),
        operation=REOPEN_SHOW_AND_SELL_FIELD,
        scope=ENDED_EVENT,
        idempotency_key="reopen-1",
    )
    world["show_and_sells"].update_item(Key={"pk": marker.pk, "sk": marker.sk}, UpdateExpression="REMOVE resultPayload")
    assert _reopen(world, version=version) == answer
    assert answer["finalization"]["finalizationId"] == approved["finalization"]["finalizationId"]


def test_an_identical_retry_that_won_the_marker_race_returns_the_committed_id(
    world: Dict[str, Any], monkeypatch: Any
) -> None:
    """The runner's second replay check decides the answer, not this request's fresh plan."""
    approved = _approved(world)
    before = dict(_stored_event(world["show_and_sells"], ENDED_EVENT))
    version = int(before[ssm.VERSION_ATTRIBUTE])
    fid = approved["finalization"]["finalizationId"]
    standing = fm.read_finalization(ENDED_EVENT, fid)
    standing_credits = fm.finalization_credit_rows(ENDED_EVENT, fid)
    standing_totals = {str(row[fm.CAMPAIGN_ID_ATTRIBUTE]): row for row in _totals(world)}
    first = _ok(_reopen(world, version=version))
    monkeypatch.setattr(uo, "_replay", lambda *args, **kwargs: None)
    monkeypatch.setattr(fm, "read_finalization", lambda *_args, **_kwargs: standing)
    monkeypatch.setattr(fm, "finalization_credit_rows", lambda *_args, **_kwargs: standing_credits)
    monkeypatch.setattr(fm, "load_campaign_total", lambda _unit, campaign: standing_totals[campaign])
    real_load = ssm.load_show_and_sell_or_not_found

    def stale(event_id: str) -> Dict[str, Any]:
        return before if event_id == ENDED_EVENT else real_load(event_id)

    monkeypatch.setattr(ssm, "load_show_and_sell_or_not_found", stale)
    assert _reopen(world, version=version) == first


# --- AUTH-U: tenancy comes from the event's own Unit -----------------------------------


def test_a_non_admin_cannot_reopen_another_units_event(world: Dict[str, Any]) -> None:
    _approved(world)
    before = _unchanged_rows(world)
    assert_is_error(_reopen(world, caller="Bystander"), "NOT_FOUND")
    assert _stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.STATUS_ATTRIBUTE] == ssm.STATUS_FINALIZED
    assert fm.finalization_rows(ENDED_EVENT)[0][fm.STATUS_ATTRIBUTE] == fm.FINALIZATION_STATUS_APPROVED
    assert _unchanged_rows(world) == before


# --- §5.3.2: corrections made while the event is reopened are drafts ------------------


def _version_of(world: Dict[str, Any]) -> int:
    return int(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE])


def _first_sale(world: Dict[str, Any]) -> Dict[str, Any]:
    sales = _rows(world["show_and_sells"], sm.SALE_ENTITY_TYPE)
    assert len(sales) == 1, "the approved version rests on exactly one sale"
    return sales[0]


def _approved_rows(world: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    """Everything the approved version published, which a reopened draft may not rewrite."""
    return _unchanged_rows(world) | {
        kind: [dict(row) for row in _rows(world["show_and_sells"], kind)]
        for kind in (
            sm.SALE_REVISION_ENTITY_TYPE,
            fm.FINALIZATION_ENTITY_TYPE,
            fm.SALE_SNAPSHOT_ENTITY_TYPE,
            fm.WORK_SNAPSHOT_ENTITY_TYPE,
            fm.RETURN_LINE_ENTITY_TYPE,
            fm.CREDIT_ENTITY_TYPE,
        )
    }


def _assert_frozen(
    world: Dict[str, Any], before: Dict[str, List[Dict[str, Any]]], *, except_kinds: tuple[str, ...] = ()
) -> None:
    """Every row an approved version published, compared row-for-row after a draft write."""
    after = _approved_rows(world)
    for kind, rows in after.items():
        if kind in except_kinds:
            continue
        assert rows == before[kind], f"a reopened draft moved {kind} rows; §8.6 defers them to re-finalization"


def _call(field: str, payload: Dict[str, Any]) -> Any:
    return dispatch_unit_event(unit_operation_event(field, "Avery", input=payload), None)


def _receive_more(world: Dict[str, Any], *, quantity: int, key: str) -> Dict[str, Any]:
    """Stock arriving for the Unit, so a later event's claim has a funded pool behind it."""
    return _ok(
        _call(
            RECORD_RECEIPT_FIELD,
            {
                "unitCampaignId": _stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.UNIT_CAMPAIGN_ID_ATTRIBUTE],
                "productId": PRODUCT,
                "quantity": quantity,
                "idempotency": {"idempotencyKey": key},
            },
        )
    )


def _correct_sale(
    world: Dict[str, Any],
    *,
    sale_id: str,
    lines: List[Dict[str, Any]],
    revision: int = 1,
    key: str = "correct-draft",
) -> Any:
    return _call(
        uo.CORRECT_SALE_FIELD,
        {
            "showAndSellId": ENDED_EVENT,
            "saleId": sale_id,
            "reason": "the count was one box short",
            "lineItems": lines,
            "saleVersion": {"expectedVersion": revision},
            "version": {"expectedVersion": _version_of(world)},
            "idempotency": {"idempotencyKey": key},
        },
    )


def _void_sale(world: Dict[str, Any], *, sale_id: str, revision: int = 1, key: str = "void-draft") -> Any:
    return _call(
        uo.VOID_SALE_FIELD,
        {
            "showAndSellId": ENDED_EVENT,
            "saleId": sale_id,
            "reason": "the buyer never paid",
            "saleVersion": {"expectedVersion": revision},
            "version": {"expectedVersion": _version_of(world)},
            "idempotency": {"idempotencyKey": key},
        },
    )


def _confirm_work(world: Dict[str, Any], *, profile_id: str, minutes: int, key: str = "work-draft") -> Any:
    return _call(
        uo.CONFIRM_WORK_FIELD,
        {
            "showAndSellId": ENDED_EVENT,
            "work": [{"slotId": _WORK_SLOT, "profileId": profile_id, "actualMinutes": minutes}],
            "version": {"expectedVersion": _version_of(world)},
            "idempotency": {"idempotencyKey": key},
        },
    )


def _draft_rounding(world: Dict[str, Any], assignments: List[Dict[str, Any]], key: str = "rounding-draft") -> Any:
    return _call(
        uo.UPDATE_ROUNDING_DRAFT_FIELD,
        {
            "showAndSellId": ENDED_EVENT,
            "assignments": assignments,
            "version": {"expectedVersion": _version_of(world)},
            "idempotency": {"idempotencyKey": key},
        },
    )


def _assign_target(world: Dict[str, Any], items: List[Dict[str, Any]], key: str = "target-draft") -> Any:
    """``assignShowAndSellInventory`` on a reopened event: the saved allocation target."""
    return _call(
        uo.ASSIGN_SHOW_AND_SELL_INVENTORY_FIELD,
        {
            "showAndSellId": ENDED_EVENT,
            "items": items,
            "version": {"expectedVersion": _version_of(world)},
            "idempotency": {"idempotencyKey": key},
        },
    )


def _new_sale(world: Dict[str, Any], lines: List[Dict[str, Any]], key: str = "added-sale") -> Any:
    """A whole new sale entered while the event is reopened (§8.6 defers its stock half)."""
    return _create(
        event_id=ENDED_EVENT,
        version=_version_of(world),
        sale_at=ENDED_SALE_AT,
        lines=lines,
        key=key,
        buyerName=_BUYER,
    )


def _sellable_of(world: Dict[str, Any], product: str = PRODUCT) -> int:
    return inv.sellable_kernel_qty(_balance_of(world, product))


def _balance_row(world: Dict[str, Any], product: str) -> Optional[Dict[str, Any]]:
    """The Unit stock row for a product, or ``None`` when this Unit has never held it."""
    for row in _rows(world["inventory"], inv.BALANCE_ENTITY_TYPE):
        if row.get("productId") == product:
            return dict(row)
    return None


def _seed_work_slot(world: Dict[str, Any], *, capacity: int = 4) -> str:
    """The slot the seeded signups name, so a work correction addresses a real shift.

    ``capacity`` covers a fixture whose roster is wider than the one-shift-four-Scouts
    default; the slot invariants count the signups that are already on the event.
    """
    event = dict(_stored_event(world["show_and_sells"], ENDED_EVENT))
    world["show_and_sells"].put_item(
        Item=ssm.build_show_and_sell_slot_item(
            event=event,
            slot_id=_WORK_SLOT,
            start_at=ENDED_START,
            end_at=ENDED_END,
            capacity=capacity,
            active_signup_count=len(_rows(world["show_and_sells"], ssm.ENTITY_TYPE_SIGNUP)),
            version=1,
            label="Whole event",
            now_iso=ENDED_START,
        )
    )
    return _WORK_SLOT


def _approved_three_way(world: Dict[str, Any]) -> Dict[str, Any]:
    """$100 three ways: one cent is assigned by rounding, so a reopened draft has a cent to move."""
    _ended(world, boxes=20)
    for scout in (A_SCOUT, B_SCOUT, C_SCOUT):
        _seed_signup(world["show_and_sells"], ENDED_EVENT, minutes=10, profile_id=scout)
    _sell(world, boxes=20, key="pool-100-reopen")
    return _ok(_finalize(world, cash=_cash(10000), rounding=[_assign(A_SCOUT, 1)]))


def test_a_reopened_sale_correction_archives_its_revision_and_defers_every_effect(world: Dict[str, Any]) -> None:
    """§8.6: the previous revision is kept whole, and only the draft plus the event version move."""
    _approved(world)
    _ok(_reopen(world))
    sale = _first_sale(world)
    sale_id = str(sale[sm.SALE_ID_ATTRIBUTE])
    kept_line = str(cast(List[Dict[str, Any]], sale[sm.LINE_ITEMS_ATTRIBUTE])[0][sm.LINE_ITEM_ID_ATTRIBUTE])
    before = _approved_rows(world)
    version = _version_of(world)

    answer = _ok(
        _correct_sale(
            world,
            sale_id=sale_id,
            lines=[
                {"lineItemId": kept_line, "productId": PRODUCT, "immediateQty": 10, "weOweQty": 0},
                {"productId": OTHER_PRODUCT, "immediateQty": 1, "weOweQty": 0},
            ],
        )
    )

    assert answer["draftOnly"] is True
    assert answer["allocations"] == [] and answer["inventoryPositions"] == []
    assert answer["obligations"] == [], "a draft correction writes no obligation"
    assert answer["sale"][sm.REVISION_ATTRIBUTE] == 2
    assert len(answer["sale"][sm.LINE_ITEMS_ATTRIBUTE]) == 2

    revisions = _rows(world["show_and_sells"], sm.SALE_REVISION_ENTITY_TYPE)
    assert [row[sm.REVISION_ATTRIBUTE] for row in revisions] == [1], "the whole revision before this one is archived"
    assert revisions[0][sm.REASON_ATTRIBUTE] == "the count was one box short"
    assert revisions[0][sm.CORRECTED_BY_ATTRIBUTE] == AVERY
    assert sum(int(line[sm.IMMEDIATE_QTY_ATTRIBUTE]) for line in revisions[0][sm.LINE_ITEMS_ATTRIBUTE]) == 12

    event = _stored_event(world["show_and_sells"], ENDED_EVENT)
    assert event[ssm.VERSION_ATTRIBUTE] == version + 1
    assert sorted(event[ssm.PRODUCT_IDS_ATTRIBUTE]) == sorted([PRODUCT, OTHER_PRODUCT])
    assert dict(event[ssm.ALLOCATION_DRAFT_ATTRIBUTE]) == {OTHER_PRODUCT: 0}, (
        "a genuinely new product takes the zero-baseline draft entry (§8.6)"
    )

    _assert_frozen(world, before, except_kinds=(sm.SALE_ENTITY_TYPE, sm.SALE_REVISION_ENTITY_TYPE))
    after = _approved_rows(world)
    assert {row[fm.STATUS_ATTRIBUTE] for row in after[fm.CREDIT_ENTITY_TYPE]} == {fm.ALLOCATION_STATUS_SUSPENDED}
    assert sum(int(row[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE]) for row in _totals(world)) == 0


def test_a_reopened_void_keeps_the_sale_it_voids_and_hands_the_stock_back_later(world: Dict[str, Any]) -> None:
    _approved(world)
    _ok(_reopen(world))
    sale_id = str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE])
    before = _approved_rows(world)
    version = _version_of(world)

    answer = _ok(_void_sale(world, sale_id=sale_id))

    assert answer["draftOnly"] is True
    assert answer["sale"][sm.STATUS_ATTRIBUTE] == sm.SALE_STATUS_VOIDED
    assert answer["sale"][sm.REVISION_ATTRIBUTE] == 2
    assert answer["allocations"] == [] and answer["inventoryPositions"] == [] and answer["obligations"] == []
    assert [row[sm.REVISION_ATTRIBUTE] for row in _rows(world["show_and_sells"], sm.SALE_REVISION_ENTITY_TYPE)] == [1]
    assert _stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE] == version + 1
    _assert_frozen(world, before, except_kinds=(sm.SALE_ENTITY_TYPE, sm.SALE_REVISION_ENTITY_TYPE))


def test_confirming_work_while_reopened_writes_only_the_signup_and_the_version(world: Dict[str, Any]) -> None:
    """§8.6 with §3.4.3: a corrected minute count is an input to the next version, not a credit."""
    approved = _approved(world)
    _ok(_reopen(world))
    _seed_work_slot(world)
    before = _approved_rows(world)
    version = _version_of(world)

    answer = _ok(_confirm_work(world, profile_id=A_SCOUT, minutes=120))

    assert answer["preview"]["eventVersion"] == version + 1
    assert answer["preview"]["totalConfirmedMinutes"] == 240, "240 was approved; 120 + 120 is what the draft now says"
    signups = _rows(world["show_and_sells"], ssm.ENTITY_TYPE_SIGNUP)
    assert {str(row["profileId"]): int(row[ssm.ACTUAL_MINUTES_ATTRIBUTE]) for row in signups} == {
        A_SCOUT: 120,
        B_SCOUT: 120,
    }
    assert _stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE] == version + 1

    _assert_frozen(world, before, except_kinds=(sm.SALE_ENTITY_TYPE,))
    after = _approved_rows(world)
    credits = {
        str(row[fm.PROFILE_ID_ATTRIBUTE]): int(row[fm.AMOUNT_CENTS_ATTRIBUTE]) for row in after[fm.CREDIT_ENTITY_TYPE]
    }
    assert credits == {A_SCOUT: 4000, B_SCOUT: 2000}, "credit is recomputed at re-finalization, not here"
    assert sum(int(row[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE]) for row in _totals(world)) == 0
    assert fm.read_finalization(ENDED_EVENT, approved["finalization"]["finalizationId"])[fm.STATUS_ATTRIBUTE] == (
        fm.FINALIZATION_STATUS_SUSPENDED
    )


def test_a_reopened_rounding_draft_is_an_input_and_not_a_credit(world: Dict[str, Any]) -> None:
    """The cent the first version assigned to one Scout can be re-drafted without approving anything."""
    _approved_three_way(world)
    _ok(_reopen(world))
    before = _approved_rows(world)
    version = _version_of(world)

    answer = _ok(_draft_rounding(world, [_assign(B_SCOUT, 1)]))

    assert answer["wholePoolCents"] == 10000
    assert answer["unassignedCents"] == 1
    assert answer["issues"] == []
    event = _stored_event(world["show_and_sells"], ENDED_EVENT)
    assert dict(event[ssm.ROUNDING_DRAFT_ATTRIBUTE]) == {B_SCOUT: 1}
    assert int(event[ssm.VERSION_ATTRIBUTE]) == version + 1

    _assert_frozen(world, before)
    after = _approved_rows(world)
    assert len(after[fm.CREDIT_ENTITY_TYPE]) == 3
    assert sum(int(row[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE]) for row in _totals(world)) == 0


# --- §5.3.3: approving a reopened event ----------------------------------------------


def _balance_of(world: Dict[str, Any], product: str = PRODUCT) -> Dict[str, Any]:
    for row in _rows(world["inventory"], inv.BALANCE_ENTITY_TYPE):
        if row.get("productId") == product:
            return dict(row)
    raise AssertionError(f"no balance for {product}")


def _allocation_of(world: Dict[str, Any], product: str = PRODUCT) -> Dict[str, Any]:
    for row in _rows(world["inventory"], inv.ALLOCATION_ENTITY_TYPE):
        if row.get("productId") == product and row.get("showAndSellId") == ENDED_EVENT:
            return dict(row)
    raise AssertionError(f"no allocation for {ENDED_EVENT}/{product}")


def _quantities(row: Dict[str, Any]) -> tuple[int, int, int, int]:
    """``(allocated, sold, released, remaining)`` — the four numbers an allocation answers."""
    return (
        int(row[inv.ALLOCATED_QTY]),
        int(row[inv.SOLD_QTY]),
        int(row[inv.RELEASED_QTY]),
        int(row[inv.REMAINING_QTY]),
    )


def _adjustments(world: Dict[str, Any]) -> List[Dict[str, Any]]:
    return _movements(world, inv.EVENT_RE_FINALIZE_ADJUST)


def _allocation_rows(world: Dict[str, Any], product: str) -> List[Dict[str, Any]]:
    return [row for row in _rows(world["inventory"], inv.ALLOCATION_ENTITY_TYPE) if row.get("productId") == product]


def _refused(payload: Any, fragment: str, *, names: Optional[str] = None) -> Dict[str, Any]:
    """A CONFLICT that says which product and why, so a Kernel knows what to reconcile.

    The wire payload carries only ``errorCode`` and ``message`` (§329's shape), so the
    message is where a refusal has to be specific enough to act on.
    """
    denied = assert_is_error(payload, "CONFLICT")
    assert fragment in denied["message"], denied["message"]
    if names is not None:
        assert denied["message"].startswith(f"{names}:"), denied["message"]
    return denied


def _line_for(world: Dict[str, Any], finalization_id: str, product: str) -> Dict[str, Any]:
    lines = [
        row for row in fm.finalization_return_line_rows(ENDED_EVENT, finalization_id) if row["productId"] == product
    ]
    assert len(lines) == 1, f"version {finalization_id} must answer {product} exactly once"
    return lines[0]


def _sale_line_id(world: Dict[str, Any]) -> str:
    return str(cast(List[Dict[str, Any]], _first_sale(world)[sm.LINE_ITEMS_ATTRIBUTE])[0][sm.LINE_ITEM_ID_ATTRIBUTE])


def test_an_unchanged_re_finalization_supersedes_the_version_and_touches_no_stock(
    world: Dict[str, Any],
) -> None:
    """§8.7: re-approving the same answers replaces the version, and changes nothing else."""
    first = _approved(world)
    first_id = str(first["finalization"]["finalizationId"])
    balance_before = _balance_of(world)
    quantities_before = _quantities(_allocation_of(world))
    movements_before = _movements(world)
    _ok(_reopen(world))

    second = _ok(_finalize(world, cash=_cash(6000), key="approve-2"))
    second_id = str(second["finalization"]["finalizationId"])

    assert second["finalization"]["versionNumber"] == 2
    assert second["finalization"]["previousFinalizationId"] == first_id
    assert second["finalization"]["status"] == fm.FINALIZATION_STATUS_APPROVED
    assert fm.read_finalization(ENDED_EVENT, first_id)[fm.STATUS_ATTRIBUTE] == fm.FINALIZATION_STATUS_SUPERSEDED

    assert _adjustments(world) == [], "a version that changes nothing owes the ledger no adjustment"
    assert _movements(world) == movements_before
    assert _balance_of(world) == balance_before, "the balance stays at the version this approval read"
    assert _quantities(_allocation_of(world)) == quantities_before

    assert {row[fm.STATUS_ATTRIBUTE] for row in fm.finalization_credit_rows(ENDED_EVENT, first_id)} == {
        fm.ALLOCATION_STATUS_SUPERSEDED
    }
    new_credits = {
        str(row[fm.PROFILE_ID_ATTRIBUTE]): int(row[fm.AMOUNT_CENTS_ATTRIBUTE])
        for row in fm.finalization_credit_rows(ENDED_EVENT, second_id)
    }
    assert new_credits == {A_SCOUT: 4000, B_SCOUT: 2000}
    assert sum(int(row[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE]) for row in _totals(world)) == 6000, (
        "the suspended cents left the total at reopen; this version puts them back, once"
    )

    event = _stored_event(world["show_and_sells"], ENDED_EVENT)
    assert event[ssm.STATUS_ATTRIBUTE] == ssm.STATUS_FINALIZED
    assert event[ssm.APPROVED_FINALIZATION_ID_ATTRIBUTE] == second_id
    assert event[ssm.LATEST_FINALIZATION_ID_ATTRIBUTE] == second_id


def test_a_corrected_sale_moves_only_the_difference_between_the_two_versions(world: Dict[str, Any]) -> None:
    """Two boxes came back; the Unit gains two boxes, not twelve."""
    _approved(world)
    _ok(_reopen(world))
    sale_id = str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE])
    _ok(
        _correct_sale(
            world,
            sale_id=sale_id,
            lines=[{"lineItemId": _sale_line_id(world), "productId": PRODUCT, "immediateQty": 10, "weOweQty": 0}],
        )
    )
    balance_before = _balance_of(world)

    second = _ok(
        _finalize(world, returns=[_return(actual=2)], cash=_cash(5000), rounding=[_assign(A_SCOUT, 1)], key="approve-2")
    )
    second_id = str(second["finalization"]["finalizationId"])

    adjustments = _adjustments(world)
    assert len(adjustments) == 1, "one product, one net adjustment, whatever the drafts touched"
    assert int(adjustments[0][inv.KERNEL_PHYSICAL_DELTA]) == 2
    assert int(adjustments[0][inv.ASSIGNED_DELTA]) == -2
    assert adjustments[0][inv.SHOW_AND_SELL_ID_ATTRIBUTE] == ENDED_EVENT
    assert adjustments[0][inv.FINALIZATION_ID_ATTRIBUTE] == second_id

    balance = _balance_of(world)
    assert int(balance[inv.KERNEL_PHYSICAL_QTY]) == int(balance_before[inv.KERNEL_PHYSICAL_QTY]) + 2
    assert int(balance[inv.VERSION_ATTRIBUTE]) == int(balance_before[inv.VERSION_ATTRIBUTE]) + 1
    assert _quantities(_allocation_of(world)) == (12, 10, 2, 0), "the targets come from the new sale set (§8.7)"

    line = _line_for(world, second_id, PRODUCT)
    assert (line[fm.ALLOCATED_QTY_ATTRIBUTE], line[fm.EXPECTED_QTY_ATTRIBUTE], line[fm.ACTUAL_QTY_ATTRIBUTE]) == (
        12,
        2,
        2,
    )
    assert sum(int(row["amountCents"]) for row in second["scoutAllocations"]) == 5000, (
        "the money follows the corrected sale, exactly once"
    )
    assert sum(int(row[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE]) for row in _totals(world)) == 5000


def test_a_voided_sale_hands_its_stock_back_once_at_re_finalization(world: Dict[str, Any]) -> None:
    """The void wrote no reversal while reopened; this approval is where the boxes return."""
    _approved(world)
    _ok(_reopen(world))
    _ok(_void_sale(world, sale_id=str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE])))
    balance_before = _balance_of(world)

    first_id = str(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.LATEST_FINALIZATION_ID_ATTRIBUTE])
    second = _ok(_finalize(world, returns=[_return(actual=12)], cash=_cash(0), key="approve-2"))
    second_id = str(second["finalization"]["finalizationId"])

    adjustments = _adjustments(world)
    assert [(int(m[inv.KERNEL_PHYSICAL_DELTA]), int(m[inv.ASSIGNED_DELTA])) for m in adjustments] == [(12, -12)]
    assert int(_balance_of(world)[inv.KERNEL_PHYSICAL_QTY]) == int(balance_before[inv.KERNEL_PHYSICAL_QTY]) + 12
    assert _quantities(_allocation_of(world)) == (12, 0, 12, 0)

    assert fm.finalization_sale_snapshot_rows(ENDED_EVENT, second_id) == [], (
        "the new version's sale inputs are the sales that survived the void"
    )
    assert len(fm.finalization_sale_snapshot_rows(ENDED_EVENT, first_id)) == 1, "the retired version keeps its inputs"
    assert sum(int(row[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE]) for row in _totals(world)) == 0


def test_a_product_that_joined_while_reopened_carries_only_its_own_effect(world: Dict[str, Any]) -> None:
    """Its previous approved effect is zero, so its whole effect is new — and nothing else moves twice."""
    _approved(world)
    _ok(_reopen(world))
    _seed_balance(world["inventory"], OTHER_PRODUCT, physical=5)
    sale_id = str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE])
    _ok(
        _correct_sale(
            world,
            sale_id=sale_id,
            lines=[
                {"lineItemId": _sale_line_id(world), "productId": PRODUCT, "immediateQty": 11, "weOweQty": 0},
                {"productId": OTHER_PRODUCT, "immediateQty": 1, "weOweQty": 0},
            ],
        )
    )
    product_balance_before = _balance_of(world)

    second = _ok(
        _finalize(
            world,
            returns=[_return(PRODUCT, actual=1), _return(OTHER_PRODUCT, actual=0)],
            cash=_cash(6000),
            key="approve-2",
        )
    )
    second_id = str(second["finalization"]["finalizationId"])

    assert _quantities(_allocation_of(world, OTHER_PRODUCT)) == (1, 1, 0, 0)
    assert _allocation_of(world, OTHER_PRODUCT)["status"] == inv.ALLOCATION_RELEASED
    assert int(_balance_of(world, OTHER_PRODUCT)[inv.KERNEL_PHYSICAL_QTY]) == 4
    assert int(_balance_of(world)[inv.KERNEL_PHYSICAL_QTY]) == int(product_balance_before[inv.KERNEL_PHYSICAL_QTY]) + 1
    assert [
        (m["productId"], int(m[inv.KERNEL_PHYSICAL_DELTA]), int(m[inv.ASSIGNED_DELTA]))
        for m in sorted(_adjustments(world), key=lambda row: str(row["productId"]))
    ] == [(PRODUCT, 1, -1), (OTHER_PRODUCT, -1, 0)], "each product's delta is its own, never the whole event"

    line = _line_for(world, second_id, OTHER_PRODUCT)
    assert (line[fm.ALLOCATED_QTY_ATTRIBUTE], line[fm.EXPECTED_QTY_ATTRIBUTE], line[fm.ACTUAL_QTY_ATTRIBUTE]) == (
        1,
        0,
        0,
    )
    assert line[fm.VARIANCE_QTY_ATTRIBUTE] == 0


def test_a_new_product_the_unit_cannot_cover_refuses_the_whole_re_finalization(world: Dict[str, Any]) -> None:
    """The draft promised a box nobody received: a Kernel reconciles stock, stock does not go negative."""
    _approved(world)
    _ok(_reopen(world))
    sale_id = str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE])
    _ok(
        _correct_sale(
            world,
            sale_id=sale_id,
            lines=[
                {"lineItemId": _sale_line_id(world), "productId": PRODUCT, "immediateQty": 11, "weOweQty": 0},
                {"productId": OTHER_PRODUCT, "immediateQty": 1, "weOweQty": 0},
            ],
        )
    )

    error = _finalize(
        world,
        returns=[_return(PRODUCT, actual=1), _return(OTHER_PRODUCT, actual=0)],
        cash=_cash(6000),
        key="approve-2",
    )
    _refused(error, "needs 1 more", names=OTHER_PRODUCT)

    event = _stored_event(world["show_and_sells"], ENDED_EVENT)
    assert event[ssm.STATUS_ATTRIBUTE] == ssm.STATUS_REOPENED
    assert _adjustments(world) == []
    assert _allocation_rows(world, OTHER_PRODUCT) == [], "no allocation joined the table either"


def test_a_re_finalization_may_not_sell_past_the_stock_the_event_holds(world: Dict[str, Any]) -> None:
    """§5.11 still binds after a reopen: the draft can say anything, the approval cannot."""
    _approved(world)
    _ok(_reopen(world))
    _ok(
        _correct_sale(
            world,
            sale_id=str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE]),
            lines=[{"lineItemId": _sale_line_id(world), "productId": PRODUCT, "immediateQty": 13, "weOweQty": 0}],
        )
    )

    error = _finalize(
        world, returns=[_return(actual=0)], cash=_cash(6500), rounding=[_assign(A_SCOUT, 1)], key="approve-2"
    )
    _refused(error, "sell 13", names=PRODUCT)
    assert _stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.STATUS_ATTRIBUTE] == ssm.STATUS_REOPENED


def test_a_re_finalization_variance_links_the_stock_move_that_explains_it(world: Dict[str, Any]) -> None:
    """The line states the version's own arithmetic, and FIN-03 makes it name its movement."""
    _approved(world)
    _ok(_reopen(world))
    balance_before = _balance_of(world)

    second = _ok(
        _finalize(
            world,
            returns=[_return(actual=1, reason="one box was left in the trailer")],
            cash=_cash(6000),
            key="approve-2",
        )
    )
    second_id = str(second["finalization"]["finalizationId"])

    line = _line_for(world, second_id, PRODUCT)
    adjustments = _adjustments(world)
    assert line[fm.VARIANCE_QTY_ATTRIBUTE] == 1
    assert line[fm.NET_STOCK_EFFECT_QTY_ATTRIBUTE] == -11
    assert line[fm.REASON_ATTRIBUTE] == "one box was left in the trailer"
    assert line[fm.RECONCILIATION_MOVEMENT_ID_ATTRIBUTE] == adjustments[0][inv.MOVEMENT_ID_ATTRIBUTE], (
        "the return line that explains a stock change names the one adjustment that made it"
    )
    assert [(int(m[inv.KERNEL_PHYSICAL_DELTA]), int(m[inv.ASSIGNED_DELTA])) for m in adjustments] == [(1, 0)]
    assert int(_balance_of(world)[inv.KERNEL_PHYSICAL_QTY]) == int(balance_before[inv.KERNEL_PHYSICAL_QTY]) + 1


def test_a_re_finalization_stock_change_demands_the_return_line_reason(world: Dict[str, Any]) -> None:
    """FIN-03: a variance that moves stock is a stock-only adjustment, so the reason is required."""
    _approved(world)
    _ok(_reopen(world))
    denied = assert_is_error(
        _finalize(world, returns=[_return(actual=1)], cash=_cash(6000), key="approve-2"), "INVALID_INPUT"
    )
    assert "stock-only adjustment" in str(denied["message"])
    assert _stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.STATUS_ATTRIBUTE] == ssm.STATUS_REOPENED
    assert len(_rows(world["show_and_sells"], fm.FINALIZATION_ENTITY_TYPE)) == 1


def test_a_re_finalization_that_changes_nothing_needs_no_reason_and_links_nothing(world: Dict[str, Any]) -> None:
    """A re-approval that repeats the approved answers writes no adjustment and no audit link."""
    _approved(world)
    _ok(_reopen(world))
    second = _ok(_finalize(world, returns=[_return(actual=0)], cash=_cash(6000), key="approve-2"))
    line = _line_for(world, str(second["finalization"]["finalizationId"]), PRODUCT)
    assert line[fm.VARIANCE_QTY_ATTRIBUTE] == 0
    assert line[fm.REASON_ATTRIBUTE] is None
    assert line[fm.RECONCILIATION_MOVEMENT_ID_ATTRIBUTE] is None
    assert _adjustments(world) == []


def test_a_re_finalization_line_without_a_physical_move_links_no_adjustment(world: Dict[str, Any]) -> None:
    """An allocation-side change with no stock consequence is informational, not an adjustment."""
    _approved(world)
    _ok(_reopen(world))
    balance_before = _balance_of(world)
    _ok(
        _correct_sale(
            world,
            sale_id=str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE]),
            lines=[{"lineItemId": _sale_line_id(world), "productId": PRODUCT, "immediateQty": 13, "weOweQty": 0}],
        )
    )
    _ok(_assign_target(world, [{"productId": PRODUCT, "quantity": 14}], key="target-14"))
    second = _ok(
        _finalize(
            world,
            returns=[_return(actual=2)],
            cash=_cash(6500),
            rounding=[_assign(A_SCOUT, 1)],
            key="approve-2",
        )
    )
    line = _line_for(world, str(second["finalization"]["finalizationId"]), PRODUCT)
    assert (line[fm.ALLOCATED_QTY_ATTRIBUTE], line[fm.EXPECTED_QTY_ATTRIBUTE], line[fm.ACTUAL_QTY_ATTRIBUTE]) == (
        14,
        1,
        2,
    )
    assert line[fm.VARIANCE_QTY_ATTRIBUTE] == 1
    assert line[fm.RECONCILIATION_MOVEMENT_ID_ATTRIBUTE] is None
    assert [(int(m[inv.KERNEL_PHYSICAL_DELTA]), int(m[inv.ASSIGNED_DELTA])) for m in _adjustments(world)] == [(0, -1)]
    assert _balance_of(world) == balance_before


def test_a_re_finalization_that_forgets_a_product_of_the_new_version_is_refused(world: Dict[str, Any]) -> None:
    """The approval answers every product the version sells, not only the ones it always had."""
    _approved(world)
    _ok(_reopen(world))
    _ok(
        _correct_sale(
            world,
            sale_id=str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE]),
            lines=[
                {"lineItemId": _sale_line_id(world), "productId": PRODUCT, "immediateQty": 11, "weOweQty": 0},
                {"productId": OTHER_PRODUCT, "immediateQty": 1, "weOweQty": 0},
            ],
        )
    )

    denied = assert_is_error(
        _finalize(world, returns=[_return(PRODUCT, actual=1)], cash=_cash(6000), key="approve-2"), "INVALID_INPUT"
    )
    assert "must name every product of the new version" in denied["message"], denied["message"]
    assert _stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.STATUS_ATTRIBUTE] == ssm.STATUS_REOPENED
    assert _adjustments(world) == []


def test_a_product_the_drafts_stopped_selling_keeps_its_place_in_the_new_version(world: Dict[str, Any]) -> None:
    """§8.4 keeps the product listed, so the new version answers it with a zero allocation."""
    _approved(world)
    _ok(_reopen(world))
    sale_id = str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE])
    _ok(
        _correct_sale(
            world,
            sale_id=sale_id,
            key="correct-add-third",
            lines=[
                {"lineItemId": _sale_line_id(world), "productId": PRODUCT, "immediateQty": 11, "weOweQty": 0},
                {"productId": _THIRD_PRODUCT, "immediateQty": 1, "weOweQty": 0},
            ],
        )
    )
    _ok(
        _correct_sale(
            world,
            sale_id=sale_id,
            revision=2,
            key="correct-drop-third",
            lines=[{"lineItemId": _sale_line_id(world), "productId": PRODUCT, "immediateQty": 12, "weOweQty": 0}],
        )
    )
    assert sorted(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.PRODUCT_IDS_ATTRIBUTE]) == sorted(
        [PRODUCT, _THIRD_PRODUCT]
    )

    second = _ok(
        _finalize(
            world,
            returns=[_return(PRODUCT, actual=0), _return(_THIRD_PRODUCT, actual=0)],
            cash=_cash(6000),
            key="approve-2",
        )
    )

    assert _quantities(_allocation_of(world, _THIRD_PRODUCT)) == (0, 0, 0, 0)
    assert _adjustments(world) == []
    assert (_line_for(world, str(second["finalization"]["finalizationId"]), _THIRD_PRODUCT))[
        fm.ACTUAL_QTY_ATTRIBUTE
    ] == 0


def test_a_reopened_event_with_no_version_to_retire_is_refused(world: Dict[str, Any]) -> None:
    _approved(world)
    _ok(_reopen(world))
    world["show_and_sells"].update_item(
        Key=ssm.event_metadata_key(ENDED_EVENT),
        UpdateExpression=f"REMOVE #{ssm.LATEST_FINALIZATION_ID_ATTRIBUTE}",
        ExpressionAttributeNames={f"#{ssm.LATEST_FINALIZATION_ID_ATTRIBUTE}": ssm.LATEST_FINALIZATION_ID_ATTRIBUTE},
    )

    error = _finalize(world, cash=_cash(6000), key="approve-2")
    _refused(error, "no approved version to supersede")


def test_a_re_finalization_racing_itself_is_refused_by_the_suspended_version(world: Dict[str, Any]) -> None:
    """Only a reopen leaves a version SUSPENDED; anything else means this approval is not the one."""
    first = _approved(world)
    first_id = str(first["finalization"]["finalizationId"])
    _ok(_reopen(world))
    world["show_and_sells"].update_item(
        Key=fm.finalization_key(ENDED_EVENT, first_id),
        UpdateExpression=f"SET #{fm.STATUS_ATTRIBUTE} = :approved",
        ExpressionAttributeNames={f"#{fm.STATUS_ATTRIBUTE}": fm.STATUS_ATTRIBUTE},
        ExpressionAttributeValues={":approved": fm.FINALIZATION_STATUS_APPROVED},
    )

    error = _finalize(world, cash=_cash(6000), key="approve-2")
    _refused(error, "no longer suspended")


def test_reopening_and_approving_again_keeps_every_version_the_ledger_answers_with(world: Dict[str, Any]) -> None:
    """History is what §5.3.3's whole point is: two versions, their lines, their credits, all readable."""
    first = _approved(world)
    first_id = str(first["finalization"]["finalizationId"])
    _ok(_reopen(world, reason="the count came back one box short"))
    second = _ok(
        _finalize(
            world,
            returns=[_return(actual=1, reason="one box was left in the trailer")],
            cash=_cash(6000),
            key="approve-2",
        )
    )
    second_id = str(second["finalization"]["finalizationId"])
    # A third approval without a second reopen has nothing to supersede, and says so.
    third = _finalize(world, returns=[_return(actual=1)], cash=_cash(6000), key="approve-3")
    _refused(third, "only an ended or a reopened event")

    versions = sorted(
        _rows(world["show_and_sells"], fm.FINALIZATION_ENTITY_TYPE), key=lambda row: row[fm.VERSION_NUMBER_ATTRIBUTE]
    )
    assert [row[fm.STATUS_ATTRIBUTE] for row in versions] == [
        fm.FINALIZATION_STATUS_SUPERSEDED,
        fm.FINALIZATION_STATUS_APPROVED,
    ]
    assert versions[0][fm.SUSPENSION_REASON_ATTRIBUTE] == "the count came back one box short"
    assert versions[0][fm.SUSPENDED_BY_ATTRIBUTE] == AVERY
    assert versions[1][fm.VERSION_NUMBER_ATTRIBUTE] == 2
    assert versions[1][fm.PREVIOUS_FINALIZATION_ID_ATTRIBUTE] == first_id
    assert len(fm.finalization_return_line_rows(ENDED_EVENT, first_id)) == 1
    assert len(fm.finalization_return_line_rows(ENDED_EVENT, second_id)) == 1
    assert len(fm.finalization_credit_rows(ENDED_EVENT, first_id)) == 2
    assert len(fm.finalization_credit_rows(ENDED_EVENT, second_id)) == 2
    assert len(fm.finalization_sale_snapshot_rows(ENDED_EVENT, first_id)) == 1
    assert len(fm.finalization_work_snapshot_rows(ENDED_EVENT, second_id)) == 2
    assert sum(int(row[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE]) for row in _totals(world)) == 6000


# --- §5.3.4: the We Owe reconciliation the drafts deferred ---------------------------

_BUYER = "Buyer Bee"


def _approved_we_owe(world: Dict[str, Any], *, immediate: int = 8, we_owe: int = 4) -> Dict[str, Any]:
    """An approved version resting on a live We Owe obligation: 8 handed over, 4 owed.

    The pool is the same $60 the plain approved version settles, so a test that moves
    only the We Owe half can also assert the Scout money did not move.
    """
    _ended(world, boxes=immediate + we_owe, split="TIME_WORKED")
    _two_shares(world)
    _ok(
        _create(
            event_id=ENDED_EVENT,
            version=_version_of(world),
            sale_at=ENDED_SALE_AT,
            lines=[_line(PRODUCT, immediate=immediate, we_owe=we_owe)],
            key="owe-sale",
            buyerName=_BUYER,
        )
    )
    return _ok(_finalize(world, returns=[_return(actual=we_owe)], cash=_cash(6000)))


def _approved_two_line_we_owe(world: Dict[str, Any]) -> Dict[str, Any]:
    """One sale, two lines, so two obligations have to be reconciled in one commit."""
    _ended(world, boxes=12, split="TIME_WORKED")
    _two_shares(world)
    _ok(
        _create(
            event_id=ENDED_EVENT,
            version=_version_of(world),
            sale_at=ENDED_SALE_AT,
            lines=[_line(PRODUCT, immediate=5, we_owe=2), _line(PRODUCT, immediate=3, we_owe=2)],
            key="owe-sale-two",
            buyerName=_BUYER,
        )
    )
    return _ok(_finalize(world, returns=[_return(actual=4)], cash=_cash(6000)))


def _obligations(world: Dict[str, Any]) -> List[Dict[str, Any]]:
    """This event's obligations, in the order of the lines that created them."""
    return sorted(
        _rows(world["show_and_sells"], sm.WE_OWE_ENTITY_TYPE),
        key=lambda row: str(row[sm.LINE_ITEM_ID_ATTRIBUTE]),
    )


def _obligation_of(world: Dict[str, Any], line_index: int = 0) -> Dict[str, Any]:
    return _obligations(world)[line_index]


def _obligation_numbers(row: Dict[str, Any]) -> tuple[int, int, int, int, int, int, str]:
    """``(original, fulfilled, cancelled, remaining, reserved, uncovered, status)``."""
    return (
        int(row[sm.ORIGINAL_QTY_ATTRIBUTE]),
        int(row[sm.FULFILLED_QTY_ATTRIBUTE]),
        int(row[sm.CANCELLED_QTY_ATTRIBUTE]),
        int(row[sm.REMAINING_QTY_ATTRIBUTE]),
        int(row[sm.RESERVED_QTY_ATTRIBUTE]),
        int(row[sm.UNCOVERED_QTY_ATTRIBUTE]),
        str(row[sm.STATUS_ATTRIBUTE]),
    )


def _releases(world: Dict[str, Any]) -> List[Dict[str, Any]]:
    return _movements(world, inv.WE_OWE_RELEASE)


def _possession_of(world: Dict[str, Any]) -> int:
    return int(_balance_of(world)[inv.SOLD_IN_POSSESSION_QTY])


def _physical_of(world: Dict[str, Any]) -> int:
    return int(_balance_of(world)[inv.KERNEL_PHYSICAL_QTY])


def test_a_cancelled_we_owe_quantity_releases_only_the_reservation_it_no_longer_owes(
    world: Dict[str, Any],
) -> None:
    """§8.6.1 through §8.7: three units were reserved against four owed; two are now owed."""
    _approved_we_owe(world)
    sale_id = str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE])
    _seed_we_owe_state(world["show_and_sells"], world["inventory"], ENDED_EVENT, sale_id, fulfilled=1, reserved=3)
    _ok(_reopen(world))
    _ok(
        _correct_sale(
            world,
            sale_id=sale_id,
            lines=[
                {
                    "lineItemId": _sale_line_id(world),
                    "productId": PRODUCT,
                    "immediateQty": 10,
                    "weOweQty": 2,
                }
            ],
        )
    )
    obligation_before = _obligation_of(world)
    balance_before = _balance_of(world)
    possession_before = _possession_of(world)
    assert _obligation_numbers(obligation_before) == (4, 1, 0, 3, 3, 0, sm.WE_OWE_STATUS_OPEN), (
        "the draft correction rewrote the sale and nothing else"
    )

    second = _ok(_finalize(world, returns=[_return(actual=2)], cash=_cash(6000), key="approve-2"))

    after = _obligation_of(world)
    assert _obligation_numbers(after) == (4, 1, 2, 1, 1, 0, sm.WE_OWE_STATUS_OPEN)
    assert after[sm.VERSION_ATTRIBUTE] == int(obligation_before[sm.VERSION_ATTRIBUTE]) + 1
    assert sm.CLOSE_REASON_ATTRIBUTE not in after and sm.CLOSED_AT_ATTRIBUTE not in after
    releases = _releases(world)
    assert len(releases) == 1, "one obligation lost reservation, so one release record"
    assert releases[0][inv.WE_OWE_ID_ATTRIBUTE] == after[sm.WE_OWE_ID_ATTRIBUTE]
    assert int(releases[0][inv.SOLD_POSSESSION_DELTA]) == -2, "one unit stays owed and stays held"
    balance = _balance_of(world)
    assert _possession_of(world) == possession_before - 2
    assert int(balance[inv.VERSION_ATTRIBUTE]) == int(balance_before[inv.VERSION_ATTRIBUTE]) + 1, (
        "the stock difference and the freed reservation are one write, not two"
    )
    assert len(_adjustments(world)) == 1
    assert {
        str(row[fm.PROFILE_ID_ATTRIBUTE]): int(row[fm.AMOUNT_CENTS_ATTRIBUTE])
        for row in fm.finalization_credit_rows(ENDED_EVENT, str(second["finalization"]["finalizationId"]))
    } == {A_SCOUT: 4000, B_SCOUT: 2000}, "twelve units sold either way, so the pool is the pool"


def test_an_added_we_owe_line_arrives_as_its_own_supplemental_obligation(world: Dict[str, Any]) -> None:
    """§8.6.1: an increase is never a bigger number on the old obligation."""
    _approved_we_owe(world)
    sale_id = str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE])
    kept_line = _sale_line_id(world)
    _seed_we_owe_state(world["show_and_sells"], world["inventory"], ENDED_EVENT, sale_id, fulfilled=1, reserved=2)
    _ok(_reopen(world))
    _ok(
        _correct_sale(
            world,
            sale_id=sale_id,
            lines=[
                {"lineItemId": kept_line, "productId": PRODUCT, "immediateQty": 8, "weOweQty": 4},
                {"productId": PRODUCT, "immediateQty": 0, "weOweQty": 2},
            ],
        )
    )
    original_before = _obligation_of(world)

    _ok(
        _finalize(
            world,
            returns=[_return(actual=4)],
            cash=_cash(7000),
            rounding=[_assign(A_SCOUT, 1)],
            key="approve-2",
        )
    )

    rows = _obligations(world)
    assert len(rows) == 2
    original = next(row for row in rows if str(row[sm.LINE_ITEM_ID_ATTRIBUTE]) == kept_line)
    assert _obligation_numbers(original) == (4, 1, 0, 3, 2, 1, sm.WE_OWE_STATUS_OPEN)
    assert original[sm.VERSION_ATTRIBUTE] == int(original_before[sm.VERSION_ATTRIBUTE]), (
        "the line that did not change is not rewritten by the line that did"
    )
    supplemental = next(row for row in rows if str(row[sm.LINE_ITEM_ID_ATTRIBUTE]) != kept_line)
    assert _obligation_numbers(supplemental) == (2, 0, 0, 2, 0, 2, sm.WE_OWE_STATUS_OPEN), (
        "a new obligation starts unreserved: the Kernel prioritizes that separately"
    )
    assert supplemental[sm.SALE_ID_ATTRIBUTE] == sale_id
    assert supplemental[sm.BUYER_NAME_ATTRIBUTE] == _BUYER
    assert int(supplemental[sm.VALUE_CENTS_SNAPSHOT_ATTRIBUTE]) == 2 * PRICE_CENTS
    assert _releases(world) == []
    assert _adjustments(world) == [], "no immediate quantity moved, so no stock moved"


def test_a_sale_voided_while_reopened_closes_its_obligations_at_re_finalization(
    world: Dict[str, Any],
) -> None:
    """The draft void touched no obligation; this approval is where the debt and the hold end."""
    _approved_we_owe(world)
    sale_id = str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE])
    _seed_we_owe_state(world["show_and_sells"], world["inventory"], ENDED_EVENT, sale_id, reserved=3)
    _ok(_reopen(world))
    _ok(_void_sale(world, sale_id=sale_id))
    obligation_before = _obligation_of(world)
    balance_before = _balance_of(world)
    physical_before = int(balance_before[inv.KERNEL_PHYSICAL_QTY])

    second = _ok(_finalize(world, returns=[_return(actual=12)], cash=_cash(0), key="approve-2"))

    after = _obligation_of(world)
    assert _obligation_numbers(after) == (4, 0, 4, 0, 0, 0, sm.WE_OWE_STATUS_CLOSED)
    assert after[sm.CLOSE_REASON_ATTRIBUTE] == sm.WE_OWE_CLOSE_CANCELLED
    assert after[sm.CLOSED_AT_ATTRIBUTE]
    assert after[sm.VERSION_ATTRIBUTE] == int(obligation_before[sm.VERSION_ATTRIBUTE]) + 1
    assert len(_releases(world)) == 1
    assert int(_releases(world)[0][inv.SOLD_POSSESSION_DELTA]) == -3
    assert _possession_of(world) == 0
    assert _physical_of(world) == physical_before + 8, "the eight boxes that sale took come back, once"
    assert int(_balance_of(world)[inv.VERSION_ATTRIBUTE]) == int(balance_before[inv.VERSION_ATTRIBUTE]) + 1
    assert {int(row["amountCents"]) for row in second["scoutAllocations"]} == {0}, "no sale, so no pool to split"
    assert sum(int(row[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE]) for row in _totals(world)) == 0


def test_an_obligation_taken_back_to_nothing_closes_with_no_reservation_left(world: Dict[str, Any]) -> None:
    """§8.6.1's hard edge: remaining zero and reserved zero, or the write does not happen."""
    _approved_we_owe(world)
    sale_id = str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE])
    _seed_we_owe_state(world["show_and_sells"], world["inventory"], ENDED_EVENT, sale_id, fulfilled=1, reserved=3)
    _ok(_reopen(world))
    _ok(
        _correct_sale(
            world,
            sale_id=sale_id,
            lines=[
                {
                    "lineItemId": _sale_line_id(world),
                    "productId": PRODUCT,
                    "immediateQty": 11,
                    "weOweQty": 1,
                }
            ],
        )
    )

    _ok(_finalize(world, returns=[_return(actual=1)], cash=_cash(6000), key="approve-2"))

    after = _obligation_of(world)
    assert _obligation_numbers(after) == (4, 1, 3, 0, 0, 0, sm.WE_OWE_STATUS_CLOSED)
    assert after[sm.CLOSE_REASON_ATTRIBUTE] == sm.WE_OWE_CLOSE_CANCELLED
    assert after[sm.CLOSED_AT_ATTRIBUTE] == after[sm.UPDATED_AT_ATTRIBUTE]
    assert len(_releases(world)) == 1
    assert int(_releases(world)[0][inv.SOLD_POSSESSION_DELTA]) == -3
    assert _possession_of(world) == 0, "no reservation survives a remainder of zero"


def test_a_we_owe_reduction_below_a_fulfilled_quantity_refuses_the_re_finalization(
    world: Dict[str, Any],
) -> None:
    """A fulfillment that landed after the draft outranks it: the buyer still holds those units."""
    _approved_we_owe(world)
    sale_id = str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE])
    _ok(_reopen(world))
    _ok(
        _correct_sale(
            world,
            sale_id=sale_id,
            lines=[
                {
                    "lineItemId": _sale_line_id(world),
                    "productId": PRODUCT,
                    "immediateQty": 10,
                    "weOweQty": 2,
                }
            ],
        )
    )
    _seed_we_owe_state(world["show_and_sells"], world["inventory"], ENDED_EVENT, sale_id, fulfilled=3)
    obligation_before = _obligation_of(world)
    balance_before = _balance_of(world)
    movements_before = _movements(world)

    error = _finalize(world, returns=[_return(actual=2)], cash=_cash(6000), key="approve-2")
    _refused(error, "already has 3 fulfilled")

    assert _obligation_of(world)[sm.VERSION_ATTRIBUTE] == int(obligation_before[sm.VERSION_ATTRIBUTE])
    assert _balance_of(world) == balance_before
    assert _movements(world) == movements_before
    assert len(_rows(world["show_and_sells"], fm.FINALIZATION_ENTITY_TYPE)) == 1
    assert _stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.STATUS_ATTRIBUTE] == ssm.STATUS_REOPENED


def test_a_reservation_landing_mid_commit_rolls_back_the_whole_we_owe_reconciliation(
    world: Dict[str, Any], monkeypatch: Any
) -> None:
    """Two obligations, one commit: a lost version race leaves neither half written."""
    _approved_two_line_we_owe(world)
    sale_id = str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE])
    _seed_we_owe_state(world["show_and_sells"], world["inventory"], ENDED_EVENT, sale_id, line_index=0, reserved=2)
    _seed_we_owe_state(world["show_and_sells"], world["inventory"], ENDED_EVENT, sale_id, line_index=1, reserved=1)
    _ok(_reopen(world))
    line_ids = [
        str(row[sm.LINE_ITEM_ID_ATTRIBUTE])
        for row in cast(List[Dict[str, Any]], _first_sale(world)[sm.LINE_ITEMS_ATTRIBUTE])
    ]
    _ok(
        _correct_sale(
            world,
            sale_id=sale_id,
            lines=[
                {"lineItemId": line_ids[0], "productId": PRODUCT, "immediateQty": 3, "weOweQty": 1},
                {"lineItemId": line_ids[1], "productId": PRODUCT, "immediateQty": 1, "weOweQty": 1},
            ],
            key="correct-two",
        )
    )
    obligations_before = _obligations(world)
    balance_before = _balance_of(world)
    real_execute = uo.IdempotentMutationRunner.execute

    def reserve_both(runner: Any, keys: Any, plan: Any, **kwargs: Any) -> Any:
        """A Scout reserves units on both obligations after this approval read them."""
        for row, extra in zip(_obligations(world), (1, 1)):
            world["show_and_sells"].update_item(
                Key={"pk": str(row["pk"]), "sk": str(row["sk"])},
                UpdateExpression="SET #reserved = :reserved, #version = :version",
                ExpressionAttributeNames={"#reserved": sm.RESERVED_QTY_ATTRIBUTE, "#version": sm.VERSION_ATTRIBUTE},
                ExpressionAttributeValues={
                    ":reserved": int(row[sm.RESERVED_QTY_ATTRIBUTE]) + extra,
                    ":version": int(row[sm.VERSION_ATTRIBUTE]) + 1,
                },
            )
        return real_execute(runner, keys, plan, **kwargs)

    monkeypatch.setattr(uo.IdempotentMutationRunner, "execute", reserve_both)

    error = _finalize(world, returns=[_return(actual=8)], cash=_cash(3000), key="approve-2")
    assert_is_error(error, "CONFLICT")

    assert len(_rows(world["show_and_sells"], fm.FINALIZATION_ENTITY_TYPE)) == 1
    assert [int(row[sm.RESERVED_QTY_ATTRIBUTE]) for row in _obligations(world)] == [3, 2], (
        "the reservations that won the race are the rows on the table"
    )
    assert [int(row[sm.CANCELLED_QTY_ATTRIBUTE]) for row in _obligations(world)] == [0, 0], (
        "not one corrected quantity was written"
    )
    assert [
        int(row[sm.VERSION_ATTRIBUTE]) - int(before[sm.VERSION_ATTRIBUTE])
        for row, before in zip(_obligations(world), obligations_before)
    ] == [1, 1], "each row moved once: the reservation, never this approval"
    assert _releases(world) == []
    assert _adjustments(world) == []
    assert _balance_of(world) == balance_before
    assert _stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.STATUS_ATTRIBUTE] == ssm.STATUS_REOPENED


def test_a_released_reservation_with_no_stock_row_refuses_the_whole_approval(world: Dict[str, Any]) -> None:
    """A hold the Unit cannot hand back is named, not swallowed by a missing row."""
    _approved_we_owe(world)
    sale_id = str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE])
    _seed_we_owe_state(world["show_and_sells"], world["inventory"], ENDED_EVENT, sale_id, fulfilled=1, reserved=3)
    _ok(_reopen(world))
    _ok(
        _correct_sale(
            world,
            sale_id=sale_id,
            lines=[
                {
                    "lineItemId": _sale_line_id(world),
                    "productId": PRODUCT,
                    "immediateQty": 8,
                    "weOweQty": 2,
                }
            ],
        )
    )
    world["inventory"].delete_item(Key=inv.balance_key(CAMPAIGN, PRODUCT))

    error = _finalize(
        world,
        returns=[_return(actual=4)],
        cash=_cash(5000),
        rounding=[_assign(A_SCOUT, 1)],
        key="approve-2",
    )
    _refused(error, "no Unit stock row to return it to", names=PRODUCT)

    assert len(_rows(world["show_and_sells"], fm.FINALIZATION_ENTITY_TYPE)) == 1
    assert _obligation_of(world)[sm.RESERVED_QTY_ATTRIBUTE] == 3
    assert _releases(world) == []


# --- §8.10: the write budget a reopened event is priced against ----------------------


def test_a_saved_target_for_a_product_the_event_already_holds_is_the_one_that_approves(
    world: Dict[str, Any],
) -> None:
    """§8.6/§8.7: the draft target re-states the released row, the snapshot and the net delta."""
    _approved(world)
    _ok(_reopen(world))
    balance_before = _balance_of(world)
    _ok(_assign_target(world, [{"productId": PRODUCT, "quantity": 14}], key="target-14"))

    second = _ok(
        _finalize(
            world,
            returns=[_return(actual=4, reason="two more boxes came back than the first count")],
            cash=_cash(6000),
            key="approve-2",
        )
    )
    line = _line_for(world, str(second["finalization"]["finalizationId"]), PRODUCT)
    assert (line[fm.ALLOCATED_QTY_ATTRIBUTE], line[fm.EXPECTED_QTY_ATTRIBUTE], line[fm.ACTUAL_QTY_ATTRIBUTE]) == (
        14,
        2,
        4,
    )
    assert line[fm.VARIANCE_QTY_ATTRIBUTE] == 2
    assert _quantities(_allocation_of(world)) == (14, 12, 2, 0), "the released row carries the saved target"
    assert [(int(m[inv.KERNEL_PHYSICAL_DELTA]), int(m[inv.ASSIGNED_DELTA])) for m in _adjustments(world)] == [(2, -2)]
    assert int(_balance_of(world)[inv.KERNEL_PHYSICAL_QTY]) == int(balance_before[inv.KERNEL_PHYSICAL_QTY]) + 2


def test_a_listed_product_with_no_draft_and_no_allocation_answers_zero(world: Dict[str, Any]) -> None:
    """A product the version lists but never sold or assigned still gets its own zero answer."""
    _approved(world)
    _ok(_reopen(world))
    world["show_and_sells"].update_item(
        Key=ssm.event_metadata_key(ENDED_EVENT),
        UpdateExpression=f"SET #{ssm.PRODUCT_IDS_ATTRIBUTE} = :products",
        ExpressionAttributeNames={f"#{ssm.PRODUCT_IDS_ATTRIBUTE}": ssm.PRODUCT_IDS_ATTRIBUTE},
        ExpressionAttributeValues={":products": [PRODUCT, _THIRD_PRODUCT]},
    )

    second = _ok(
        _finalize(
            world,
            returns=[_return(PRODUCT, actual=0), _return(_THIRD_PRODUCT, actual=0)],
            cash=_cash(6000),
            key="approve-2",
        )
    )

    assert _quantities(_allocation_of(world, _THIRD_PRODUCT)) == (0, 0, 0, 0)
    assert (_line_for(world, str(second["finalization"]["finalizationId"]), _THIRD_PRODUCT))[
        fm.ALLOCATED_QTY_ATTRIBUTE
    ] == 0
    assert _adjustments(world) == []


def test_a_saved_target_below_what_the_drafts_sold_refuses_the_approval(world: Dict[str, Any]) -> None:
    """A saved target is a cap, not a floor: the approval cannot quietly sell past it."""
    _approved(world)
    _ok(_reopen(world))
    _ok(_assign_target(world, [{"productId": PRODUCT, "quantity": 11}], key="target-11"))

    refused = assert_is_error(
        _finalize(world, returns=[_return(actual=1)], cash=_cash(6000), key="approve-2"), "CONFLICT"
    )
    assert "sell 12" in refused["message"] and "holds 11" in refused["message"], refused["message"]
    assert _quantities(_allocation_of(world)) == (12, 12, 0, 0), "the refusal writes nothing"

    _ok(_assign_target(world, [{"productId": PRODUCT, "quantity": 12}], key="target-12"))
    second = _ok(_finalize(world, returns=[_return(actual=0)], cash=_cash(6000), key="approve-3"))
    line = _line_for(world, str(second["finalization"]["finalizationId"]), PRODUCT)
    assert (line[fm.ALLOCATED_QTY_ATTRIBUTE], line[fm.EXPECTED_QTY_ATTRIBUTE]) == (12, 0)
    assert _quantities(_allocation_of(world)) == (12, 12, 0, 0)


def test_a_zero_target_releases_the_remainder_without_taking_back_what_was_sold(
    world: Dict[str, Any],
) -> None:
    """§5.8: `allocatedQty: 0` is the release answer, not a cap below the sold quantity.

    The event sold 12 of the 14 it held. Saving zero must release the two unsold boxes
    and leave the 12 that belong to completed sales exactly where they are — refusing
    the approval because 12 > 0 would make the documented release impossible for every
    event that has already sold anything.
    """
    _ended(world, boxes=14, split="TIME_WORKED")
    _two_shares(world)
    _sell(world, boxes=12, key="reopen-sale")
    version = int(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE])
    _ok(
        _finalize(
            world,
            returns=[_return(actual=2, reason="two boxes stayed on the table")],
            cash=_cash(6000),
            version=version,
        )
    )
    assert _quantities(_allocation_of(world)) == (14, 12, 2, 0)
    _ok(_reopen(world))
    balance_before = _balance_of(world)
    _ok(_assign_target(world, [{"productId": PRODUCT, "quantity": 0}], key="target-zero"))

    second = _ok(_finalize(world, returns=[_return(actual=0)], cash=_cash(6000), key="approve-2"))
    line = _line_for(world, str(second["finalization"]["finalizationId"]), PRODUCT)
    assert (line[fm.ALLOCATED_QTY_ATTRIBUTE], line[fm.EXPECTED_QTY_ATTRIBUTE]) == (12, 0)
    assert _quantities(_allocation_of(world)) == (12, 12, 0, 0), "the unsold remainder is released"
    assert _balance_of(world) == balance_before, "physical stock does not move when an allocation is released"
    assert [(int(m[inv.KERNEL_PHYSICAL_DELTA]), int(m[inv.ASSIGNED_DELTA])) for m in _adjustments(world)] == [(0, 2)]


def test_a_zero_target_cannot_assign_new_draft_sales_past_the_published_target(
    world: Dict[str, Any],
) -> None:
    """Zero releases the unsold remainder; it does not authorize boxes nobody assigned.

    The event already sold 12 of its 14 and a draft adds a 13th sale. Saving zero must
    keep the 12 sold — not cut them — but it cannot publish an allocation of 13 on a
    published target of 12: the draft has to raise the assignment instead.
    """
    _ended(world, boxes=14, split="TIME_WORKED")
    _two_shares(world)
    _sell(world, boxes=12, key="reopen-sale")
    _ok(_assign_target(world, [{"productId": PRODUCT, "quantity": 12}], key="published-12"))
    _ok(_finalize(world, returns=[_return(actual=0)], cash=_cash(6000)))
    assert _quantities(_allocation_of(world)) == (12, 12, 0, 0)
    _ok(_reopen(world))
    sale_id = str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE])
    _ok(
        _correct_sale(
            world,
            sale_id=sale_id,
            lines=[
                {
                    "lineItemId": _sale_line_id(world),
                    "productId": PRODUCT,
                    "immediateQty": 13,
                    "weOweQty": 0,
                }
            ],
            key="one-more-box",
        )
    )
    _ok(_assign_target(world, [{"productId": PRODUCT, "quantity": 0}], key="target-zero"))

    refused = assert_is_error(
        _finalize(
            world,
            returns=[_return(actual=1)],
            cash=_cash(6500),
            rounding=[_assign(A_SCOUT, 1)],
            key="approve-2",
        ),
        "CONFLICT",
    )
    assert "sell 13" in refused["message"] and "holds 12" in refused["message"], refused["message"]
    assert _quantities(_allocation_of(world)) == (12, 12, 0, 0), "the refusal writes nothing"

    _ok(_assign_target(world, [{"productId": PRODUCT, "quantity": 13}], key="target-thirteen"))
    approved = _ok(
        _finalize(
            world,
            returns=[_return(actual=0)],
            cash=_cash(6500),
            rounding=[_assign(A_SCOUT, 1)],
            key="approve-3",
        )
    )
    line = _line_for(world, str(approved["finalization"]["finalizationId"]), PRODUCT)
    assert (line[fm.ALLOCATED_QTY_ATTRIBUTE], line[fm.EXPECTED_QTY_ATTRIBUTE]) == (13, 0)
    assert _quantities(_allocation_of(world)) == (13, 13, 0, 0)


def test_a_net_zero_change_to_the_return_and_target_is_published_on_the_new_version(
    world: Dict[str, Any],
) -> None:
    """No stock moves, but the new version must still say what the Kernel corrected.

    Allocation 14 -> 12 and return 2 -> 0 with the same 12 sold nets to zero physical
    stock. The approval can only be accepted if it publishes those inputs on a NEW
    version; keeping the old return line and target would make the corrected answers
    unreadable while reporting success.
    """
    _ended(world, boxes=14, split="TIME_WORKED")
    _two_shares(world)
    _sell(world, boxes=12, key="reopen-sale")
    first = _ok(
        _finalize(
            world,
            returns=[_return(actual=2, reason="two boxes stayed on the table")],
            cash=_cash(6000),
        )
    )
    first_id = str(first["finalization"]["finalizationId"])
    _ok(_reopen(world))
    _ok(_assign_target(world, [{"productId": PRODUCT, "quantity": 12}], key="target-12"))

    second = _ok(_finalize(world, returns=[_return(actual=0)], cash=_cash(6000), key="approve-2"))
    second_id = str(second["finalization"]["finalizationId"])
    assert second_id != first_id
    old_line = _line_for(world, first_id, PRODUCT)
    new_line = _line_for(world, second_id, PRODUCT)
    assert (old_line[fm.ALLOCATED_QTY_ATTRIBUTE], old_line[fm.ACTUAL_QTY_ATTRIBUTE]) == (14, 2)
    assert (new_line[fm.ALLOCATED_QTY_ATTRIBUTE], new_line[fm.ACTUAL_QTY_ATTRIBUTE]) == (12, 0)
    assert _quantities(_allocation_of(world)) == (12, 12, 0, 0)
    assert [(int(m[inv.KERNEL_PHYSICAL_DELTA]), int(m[inv.ASSIGNED_DELTA])) for m in _adjustments(world)] == [(0, 2)], (
        "only the released assignment moves; the return correction nets to zero physical stock"
    )


def test_an_approval_consumes_the_targets_it_published(world: Dict[str, Any]) -> None:
    """A target belongs to the version that approves it; the next reopen starts from the row.

    Without this, a second reopen would inherit the first one's saved draft and the
    Kernel's corrected sale set would be capped — or authorized — by a number that has
    been published and settled already.
    """
    _approved(world)
    _ok(_reopen(world))
    _ok(_assign_target(world, [{"productId": PRODUCT, "quantity": 14}], key="target-14"))
    _ok(_finalize(world, returns=[_return(actual=2)], cash=_cash(6000), key="approve-2"))

    published = _stored_event(world["show_and_sells"], ENDED_EVENT)
    assert ssm.ALLOCATION_DRAFT_ATTRIBUTE not in published, "the drafts were consumed by the approval"
    assert _quantities(_allocation_of(world)) == (14, 12, 2, 0)

    _ok(_reopen(world, reason="the count needs one more pass", key="reopen-2"))
    _ok(_new_sale(world, [_line(PRODUCT, immediate=3, we_owe=0)], key="third-sale"))
    refused = assert_is_error(
        _finalize(world, returns=[_return(actual=2)], cash=_cash(7500), key="approve-3"),
        "CONFLICT",
    )
    assert "sell 15" in refused["message"] and "holds 14" in refused["message"], refused["message"]


def test_a_returned_box_of_a_product_with_no_stock_row_creates_that_row(world: Dict[str, Any]) -> None:
    """§8.7: a positive net adjustment for a new product reaches ledger AND balance."""
    _approved(world)
    _ok(_reopen(world))
    assert _balance_row(world, OTHER_PRODUCT) is None
    product_balance_version = int(_balance_row(world, PRODUCT)[inv.VERSION_ATTRIBUTE])
    _ok(
        _correct_sale(
            world,
            sale_id=str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE]),
            lines=[
                {"lineItemId": _sale_line_id(world), "productId": PRODUCT, "immediateQty": 11, "weOweQty": 0},
                {"productId": OTHER_PRODUCT, "immediateQty": 1, "weOweQty": 0},
            ],
        )
    )

    second = _ok(
        _finalize(
            world,
            returns=[
                _return(PRODUCT, actual=2, reason="two boxes went back unopened"),
                _return(OTHER_PRODUCT, actual=2, reason="one box went back unopened"),
            ],
            cash=_cash(6000),
            key="approve-2",
        )
    )
    balance = _balance_row(world, OTHER_PRODUCT)
    assert balance is not None, "the adjustment wrote a ledger row the Unit balance never got"
    assert int(balance[inv.KERNEL_PHYSICAL_QTY]) == 1
    assert int(balance[inv.VERSION_ATTRIBUTE]) == 1
    assert [
        (str(m["productId"]), int(m[inv.KERNEL_PHYSICAL_DELTA]))
        for m in sorted(_adjustments(world), key=lambda row: str(row["productId"]))
    ] == [(PRODUCT, 2), (OTHER_PRODUCT, 1)]
    by_product = {str(m["productId"]): m for m in _adjustments(world)}
    assert int(by_product[OTHER_PRODUCT][inv.INVENTORY_VERSION_ATTRIBUTE]) == 1, (
        "the movement names version 1 — the row this approval created — not a version it never held"
    )
    assert int(by_product[PRODUCT][inv.INVENTORY_VERSION_ATTRIBUTE]) == product_balance_version + 1, (
        "and for an updated row it names the version that update produced"
    )
    assert _physical_of(world) == 2
    assert len(fm.finalization_return_line_rows(ENDED_EVENT, str(second["finalization"]["finalizationId"]))) == 2


def test_a_reopened_event_is_priced_with_the_re_approval_it_is_about_to_commit(world: Dict[str, Any]) -> None:
    """A reopened event is priced with the supersede writes its approval still owes."""
    _approved(world)
    estimate = uo._re_approval_credit_count(_stored_event(world["show_and_sells"], ENDED_EVENT))
    _ok(_reopen(world))
    assert estimate is None, "a FINALIZED event prices its approval as a first approval"
    assert uo._re_approval_credit_count(_stored_event(world["show_and_sells"], ENDED_EVENT)) == 2, (
        "a reopened event is priced with the version and the credits its approval retires"
    )


# --- §5.3.3 + §8.7: a freed reservation is stock a later event can keep --------------


def test_a_reservation_the_correction_frees_is_stock_a_later_event_keeps(world: Dict[str, Any]) -> None:
    """The later claim is served from sellable stock after the release, not before it."""
    from tests.unit.test_show_and_sell_finalization import LATER_EVENT, _seed_allocation, _seed_event
    from tests.unit.test_show_and_sell_sales import FUTURE_END, FUTURE_START

    _approved_we_owe(world, immediate=8, we_owe=4)
    _seed_we_owe_state(
        world["show_and_sells"],
        world["inventory"],
        ENDED_EVENT,
        str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE]),
        fulfilled=0,
        reserved=4,
    )
    _seed_event(
        world["show_and_sells"],
        LATER_EVENT,
        start_at=FUTURE_START,
        end_at=FUTURE_END,
        product_ids=[PRODUCT],
        version=1,
    )
    _seed_allocation(world["inventory"], LATER_EVENT, PRODUCT, allocated=2, start_at=FUTURE_START, end_at=FUTURE_END)
    sellable_before = _sellable_of(world)
    _ok(_reopen(world))
    _ok(
        _correct_sale(
            world,
            sale_id=str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE]),
            lines=[
                {
                    "lineItemId": _sale_line_id(world),
                    "productId": PRODUCT,
                    "immediateQty": 8,
                    "weOweQty": 2,
                }
            ],
        )
    )

    _ok(
        _finalize(world, returns=[_return(actual=4)], cash=_cash(5000), rounding=[_assign(A_SCOUT, 1)], key="approve-2")
    )

    later = [
        row for row in _rows(world["inventory"], inv.ALLOCATION_ENTITY_TYPE) if row.get("showAndSellId") == LATER_EVENT
    ]
    assert [int(row[inv.ALLOCATED_QTY]) for row in later] == [2], (
        f"the release handed {sellable_before} sellable back; the later claim must survive it"
    )
    assert _movements(world, inv.EVENT_AUTO_REDUCE) == []
    assert len(_releases(world)) == 1


def test_a_physical_loss_and_a_freed_reservation_cancel_in_one_approval(world: Dict[str, Any]) -> None:
    """Two boxes went missing and two held boxes stopped being owed: the later event is untroubled.

    The re-approval's physical count falls by two while the same approval releases a
    reservation of two and hands those boxes back to the pool. A later event is served
    from the net of those moves, so its claim is neither cut for the loss nor grown for
    the release, and both halves of the offset sit in the ledger — the net adjustment for
    the loss, the We Owe release for the hold.
    """
    from tests.unit.test_show_and_sell_finalization import LATER_EVENT, _seed_allocation, _seed_event
    from tests.unit.test_show_and_sell_sales import FUTURE_END, FUTURE_START

    _approved_we_owe(world, immediate=8, we_owe=4)
    _receive_more(world, quantity=2, key="fund-the-later-claim")
    sale_id = str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE])
    _seed_we_owe_state(
        world["show_and_sells"],
        world["inventory"],
        ENDED_EVENT,
        sale_id,
        fulfilled=0,
        reserved=4,
    )
    _seed_event(
        world["show_and_sells"],
        LATER_EVENT,
        start_at=FUTURE_START,
        end_at=FUTURE_END,
        product_ids=[PRODUCT],
        version=1,
    )
    _seed_allocation(world["inventory"], LATER_EVENT, PRODUCT, allocated=2, start_at=FUTURE_START, end_at=FUTURE_END)
    sellable_before = _sellable_of(world)
    physical_before = _physical_of(world)
    assert sellable_before == 2, "the later claim starts funded: the loss alone would cut it"
    later_version = int(_stored_event(world["show_and_sells"], LATER_EVENT)[ssm.VERSION_ATTRIBUTE])

    _ok(_reopen(world))
    _ok(
        _correct_sale(
            world,
            sale_id=sale_id,
            lines=[
                {
                    "lineItemId": _sale_line_id(world),
                    "productId": PRODUCT,
                    "immediateQty": 10,
                    "weOweQty": 2,
                }
            ],
        )
    )
    _ok(
        _finalize(
            world,
            returns=[_return(actual=2, reason="two boxes were lost in transit")],
            cash=_cash(6000),
            key="approve-2",
        )
    )

    assert [(int(m[inv.KERNEL_PHYSICAL_DELTA]), int(m[inv.ASSIGNED_DELTA])) for m in _adjustments(world)] == [
        (-2, 2)
    ], "the loss is one net adjustment; the freed hold rides the release row"
    assert len(_releases(world)) == 1
    assert int(_releases(world)[0][inv.SOLD_POSSESSION_DELTA]) == -2
    assert _physical_of(world) == physical_before - 2
    assert _possession_of(world) == 2
    assert _sellable_of(world) == sellable_before, "a loss and a release of two cancel out"
    assert _movements(world, inv.EVENT_AUTO_REDUCE) == []
    later = [row for row in _allocation_rows(world, PRODUCT) if row.get("showAndSellId") == LATER_EVENT]
    assert [int(row[inv.ALLOCATED_QTY]) for row in later] == [2]
    assert int(_stored_event(world["show_and_sells"], LATER_EVENT)[ssm.VERSION_ATTRIBUTE]) == later_version


# --- §5.3.1/§8.9: the reopen answer is stored where a later approval cannot move it --


def test_a_reopen_retry_after_the_event_was_approved_again_replays_the_reopen_answer(
    world: Dict[str, Any], monkeypatch: Any
) -> None:
    """The marker carries its answer in the suspension transaction, not in a later back-fill."""
    _approved(world)
    version = _version_of(world)
    marker = uo._show_and_sell_marker(
        caller_id=AVERY, operation=REOPEN_SHOW_AND_SELL_FIELD, scope=ENDED_EVENT, idempotency_key="reopen-1"
    )
    monkeypatch.setattr(uo.IdempotentMutationRunner, "complete_marker", lambda *args, **kwargs: None)

    answer = _ok(_reopen(world, version=version))
    staged = world["show_and_sells"].get_item(Key={"pk": marker.pk, "sk": marker.sk})["Item"]
    assert "resultPayload" in staged, "the answer rides the suspension transaction itself"

    _ok(
        _finalize(
            world,
            returns=[_return(actual=1, reason="one box was left in the trailer")],
            cash=_cash(6000),
            key="approve-2",
        )
    )
    event = _stored_event(world["show_and_sells"], ENDED_EVENT)
    assert event[ssm.STATUS_ATTRIBUTE] == ssm.STATUS_FINALIZED

    replayed = _ok(_reopen(world, version=version))
    assert replayed == answer, "a retry answers the reopen it already committed, not today's event"


# --- §5.3.2/§8.7: a sale added while reopened is validated by the approval -----------


def test_a_sale_added_while_reopened_is_validated_when_the_version_is_approved(world: Dict[str, Any]) -> None:
    """Its stock half, its zero-baseline target and its later-event effect all land at approval."""
    from tests.unit.test_show_and_sell_finalization import LATER_EVENT, _seed_allocation, _seed_event
    from tests.unit.test_show_and_sell_sales import FUTURE_END, FUTURE_START

    _approved(world)
    _ok(_reopen(world))
    _seed_balance(world["inventory"], OTHER_PRODUCT, physical=5)
    _seed_event(
        world["show_and_sells"],
        LATER_EVENT,
        start_at=FUTURE_START,
        end_at=FUTURE_END,
        product_ids=[OTHER_PRODUCT],
        version=1,
    )
    _seed_allocation(
        world["inventory"], LATER_EVENT, OTHER_PRODUCT, allocated=6, start_at=FUTURE_START, end_at=FUTURE_END
    )
    _ok(_assign_target(world, [{"productId": OTHER_PRODUCT, "quantity": 3}], key="target-other"))
    _ok(_new_sale(world, [_line(OTHER_PRODUCT, immediate=1, we_owe=0)], key="added-sale"))

    second = _ok(
        _finalize(
            world,
            returns=[_return(PRODUCT, actual=0), _return(OTHER_PRODUCT, actual=2)],
            cash=_cash(6500),
            rounding=[_assign(A_SCOUT, 1)],
            key="approve-2",
        )
    )
    second_id = str(second["finalization"]["finalizationId"])

    assert _quantities(_allocation_of(world, OTHER_PRODUCT)) == (3, 1, 2, 0), "the draft baseline is the zero baseline"
    assert int(_balance_of(world, OTHER_PRODUCT)[inv.KERNEL_PHYSICAL_QTY]) == 4
    assert _line_for(world, second_id, OTHER_PRODUCT)[fm.RECONCILIATION_MOVEMENT_ID_ATTRIBUTE] is None, (
        "no variance, so no stock-only adjustment to name"
    )
    later = [row for row in _allocation_rows(world, OTHER_PRODUCT) if row.get("showAndSellId") == LATER_EVENT]
    assert [int(row[inv.ALLOCATED_QTY]) for row in later] == [4], (
        "the box this approval took and the box the later claim never had both come out of that claim"
    )
    assert [(m["productId"], int(m[inv.ASSIGNED_DELTA])) for m in _movements(world, inv.EVENT_AUTO_REDUCE)] == [
        (OTHER_PRODUCT, -2)
    ]
    assert len(fm.finalization_sale_snapshot_rows(ENDED_EVENT, second_id)) == 2, "both sales are this version's inputs"
    assert sum(int(row["amountCents"]) for row in second["scoutAllocations"]) == 6500


def test_a_sale_added_while_reopened_cannot_sell_past_the_stock_a_new_product_holds(
    world: Dict[str, Any],
) -> None:
    """The zero-baseline target is a starting point, not permission to oversell a new product."""
    _approved(world)
    _ok(_reopen(world))
    _seed_balance(world["inventory"], OTHER_PRODUCT, physical=5)
    _ok(_new_sale(world, [_line(OTHER_PRODUCT, immediate=6, we_owe=0)], key="added-sale"))

    error = _finalize(
        world,
        returns=[_return(PRODUCT, actual=0), _return(OTHER_PRODUCT, actual=0)],
        cash=_cash(9000),
        key="approve-2",
    )
    _refused(error, "needs 6 more", names=OTHER_PRODUCT)
    assert int(_balance_of(world, OTHER_PRODUCT)[inv.KERNEL_PHYSICAL_QTY]) == 5, "the Unit's five boxes are untouched"
    assert _allocation_rows(world, OTHER_PRODUCT) == []


# --- §8.7: only the shortage a re-approval causes is a re-approval's to cut ----------


def test_a_re_approval_that_moves_no_stock_leaves_a_later_shortage_it_did_not_cause(
    world: Dict[str, Any],
) -> None:
    """A funded later claim is untouched by a zero-delta re-approval; an unfunded overage is not.

    Two later events hold claims on the same product: one funded from the two boxes the
    first approval left behind, and one holding fifteen boxes against an empty shelf with
    an over-assignment warning. The re-approval's own delta is zero, so the funded claim
    keeps both boxes and its event version never moves. The fifteen-box claim was never
    backed by stock, so the re-approval reconciles it to the shelf rather than crediting
    the missing boxes back as an already-borne shortage.
    """
    from datetime import datetime, timedelta

    from tests.unit.test_show_and_sell_finalization import LAST_EVENT, LATER_EVENT, _seed_allocation, _seed_event
    from tests.unit.test_show_and_sell_sales import FUTURE_END, FUTURE_START

    _ended(world, boxes=12, allocated=12)
    _two_shares(world)
    _sell(world, boxes=10, key="reopen-sale")
    _ok(_finalize(world, returns=[_return(actual=2)], cash=_cash(5000)))
    assert _physical_of(world) == 2
    last_start = (datetime.fromisoformat(FUTURE_START) + timedelta(hours=4)).isoformat()
    last_end = (datetime.fromisoformat(FUTURE_END) + timedelta(hours=4)).isoformat()
    for later_id, quantity, start_at, end_at in (
        (LATER_EVENT, 2, FUTURE_START, FUTURE_END),
        (LAST_EVENT, 15, last_start, last_end),
    ):
        _seed_event(
            world["show_and_sells"],
            later_id,
            start_at=start_at,
            end_at=end_at,
            product_ids=[PRODUCT],
            version=1,
        )
        _seed_allocation(world["inventory"], later_id, PRODUCT, allocated=quantity, sold=0, start_at=start_at, end_at=end_at)
    funded_before = int(_stored_event(world["show_and_sells"], LATER_EVENT)[ssm.VERSION_ATTRIBUTE])
    overage_before = int(_stored_event(world["show_and_sells"], LAST_EVENT)[ssm.VERSION_ATTRIBUTE])

    _ok(_reopen(world))
    balance_before = _balance_of(world)
    _ok(_finalize(world, returns=[_return(actual=2)], cash=_cash(5000), key="approve-2"))

    reductions = _movements(world, inv.EVENT_AUTO_REDUCE)
    assert [(m["productId"], int(m[inv.ASSIGNED_DELTA])) for m in reductions] == [(PRODUCT, -15)]
    balance_after = _balance_of(world)
    assert int(balance_after[inv.VERSION_ATTRIBUTE]) == int(balance_before[inv.VERSION_ATTRIBUTE]) + 1
    assert reductions[0][inv.INVENTORY_VERSION_ATTRIBUTE] == int(balance_after[inv.VERSION_ATTRIBUTE])
    assert (int(balance_after[inv.KERNEL_PHYSICAL_QTY]), int(balance_after[inv.SOLD_IN_POSSESSION_QTY])) == (
        int(balance_before[inv.KERNEL_PHYSICAL_QTY]),
        int(balance_before[inv.SOLD_IN_POSSESSION_QTY]),
    )
    funded = [row for row in _allocation_rows(world, PRODUCT) if row.get("showAndSellId") == LATER_EVENT]
    overage = [row for row in _allocation_rows(world, PRODUCT) if row.get("showAndSellId") == LAST_EVENT]
    assert [int(row[inv.ALLOCATED_QTY]) for row in funded] == [2]
    assert [int(row[inv.ALLOCATED_QTY]) for row in overage] == [0]
    assert int(_stored_event(world["show_and_sells"], LATER_EVENT)[ssm.VERSION_ATTRIBUTE]) == funded_before
    assert int(_stored_event(world["show_and_sells"], LAST_EVENT)[ssm.VERSION_ATTRIBUTE]) == overage_before + 1


def test_a_re_approval_refuses_to_take_stock_that_surviving_earlier_claims_still_hold(
    world: Dict[str, Any],
) -> None:
    """Six boxes on the shelf minus an earlier event's four leaves two, not six, to re-finalize with."""
    from datetime import datetime, timedelta

    from tests.unit.test_show_and_sell_finalization import LATER_EVENT, _seed_allocation, _seed_event
    from tests.unit.test_show_and_sell_sales import FUTURE_END, FUTURE_START

    current_start = (datetime.fromisoformat(ENDED_START) + timedelta(hours=1)).isoformat()
    _ended(world, boxes=10, allocated=4, start_at=current_start)
    _two_shares(world)
    _seed_event(
        world["show_and_sells"],
        "SSE#earlier",
        start_at=ENDED_START,
        end_at=current_start,
        product_ids=[PRODUCT],
        version=1,
    )
    _seed_allocation(world["inventory"], "SSE#earlier", PRODUCT, allocated=4, start_at=ENDED_START, end_at=current_start)
    _seed_event(
        world["show_and_sells"],
        LATER_EVENT,
        start_at=FUTURE_START,
        end_at=FUTURE_END,
        product_ids=[PRODUCT],
        version=1,
    )
    _seed_allocation(world["inventory"], LATER_EVENT, PRODUCT, allocated=2, start_at=FUTURE_START, end_at=FUTURE_END)
    _sell(world, boxes=4, key="earlier-held-sale")
    _ok(_finalize(world, returns=[_return(actual=0)], cash=_cash(2000)))
    assert _physical_of(world) == 6

    _ok(_reopen(world))
    _ok(_assign_target(world, [{"productId": PRODUCT, "quantity": 8}], key="target-eight"))
    refused = _finalize(world, returns=[_return(actual=0)], cash=_cash(2000), key="approve-eight")
    _refused(refused, "needs 4 more", names=PRODUCT)
    assert _physical_of(world) == 6

    _ok(_assign_target(world, [{"productId": PRODUCT, "quantity": 6}], key="target-six"))
    _ok(
        _finalize(
            world,
            returns=[_return(actual=0, reason="two boxes never made it back")],
            cash=_cash(2000),
            key="approve-six",
        )
    )
    assert _physical_of(world) == 4
    earlier_row = next(row for row in _allocation_rows(world, PRODUCT) if row.get("showAndSellId") == "SSE#earlier")
    later_row = next(row for row in _allocation_rows(world, PRODUCT) if row.get("showAndSellId") == LATER_EVENT)
    assert int(earlier_row[inv.REMAINING_QTY]) == 4
    assert int(later_row[inv.REMAINING_QTY]) == 0


def test_a_re_approval_cuts_newly_increased_later_claims_to_the_stock_after_earlier_events(
    world: Dict[str, Any],
) -> None:
    """A later claim raised while this event was reopened takes no box the earlier event still holds."""
    from datetime import datetime, timedelta

    from tests.unit.test_show_and_sell_finalization import LAST_EVENT, LATER_EVENT, _seed_allocation, _seed_event
    from tests.unit.test_show_and_sell_sales import FUTURE_END, FUTURE_START

    earlier_start = (datetime.fromisoformat(ENDED_START) - timedelta(hours=4)).isoformat()
    last_start = (datetime.fromisoformat(FUTURE_START) + timedelta(hours=5)).isoformat()
    last_end = (datetime.fromisoformat(FUTURE_END) + timedelta(hours=5)).isoformat()
    _ended(world, boxes=10, allocated=4)
    _two_shares(world)
    _seed_event(
        world["show_and_sells"],
        "SSE#earlier",
        start_at=earlier_start,
        end_at=ENDED_START,
        product_ids=[PRODUCT],
        version=1,
    )
    _seed_allocation(world["inventory"], "SSE#earlier", PRODUCT, allocated=2, start_at=earlier_start, end_at=ENDED_START)
    for later_id, quantity, start_at, end_at in (
        (LATER_EVENT, 2, FUTURE_START, FUTURE_END),
        (LAST_EVENT, 2, last_start, last_end),
    ):
        _seed_event(
            world["show_and_sells"],
            later_id,
            start_at=start_at,
            end_at=end_at,
            product_ids=[PRODUCT],
            version=1,
        )
        _seed_allocation(
            world["inventory"], later_id, PRODUCT, allocated=quantity, start_at=start_at, end_at=end_at
        )
    _sell(world, boxes=4, key="increased-later-sale")
    _ok(_finalize(world, returns=[_return(actual=0)], cash=_cash(2000)))
    assert _physical_of(world) == 6

    _ok(_reopen(world))
    for later_id, quantity in ((LATER_EVENT, 6), (LAST_EVENT, 2)):
        _ok(
            _call(
                uo.ASSIGN_SHOW_AND_SELL_INVENTORY_FIELD,
                {
                    "showAndSellId": later_id,
                    "items": [{"productId": PRODUCT, "quantity": quantity}],
                    "version": {
                        "expectedVersion": int(_stored_event(world["show_and_sells"], later_id)[ssm.VERSION_ATTRIBUTE])
                    },
                    "idempotency": {"idempotencyKey": f"raise-{later_id}"},
                },
            )
        )
    _ok(_assign_target(world, [{"productId": PRODUCT, "quantity": 6}], key="target-six"))
    second = _ok(
        _finalize(
            world,
            returns=[_return(actual=0, reason="two boxes never made it back")],
            cash=_cash(2000),
            key="approve-six",
        )
    )

    assert _physical_of(world) == 4
    claims = {
        str(row["showAndSellId"]): int(row[inv.REMAINING_QTY])
        for row in _allocation_rows(world, PRODUCT)
        if row.get("showAndSellId") != ENDED_EVENT
    }
    assert claims == {"SSE#earlier": 2, LATER_EVENT: 2, LAST_EVENT: 0}
    assert sum(claims.values()) == _physical_of(world), "no physical box is allocated to two events"
    assert sorted(int(m[inv.ASSIGNED_DELTA]) for m in _movements(world, inv.EVENT_AUTO_REDUCE)) == [-4, -2]
    assert [warning["assignedQty"] for warning in second["warnings"]] == [2, 0]


# --- FIN-03: a re-count that reverses a recorded variance is a linked adjustment ------


def test_a_recount_that_undoes_a_recorded_variance_moves_stock_back_with_a_link(world: Dict[str, Any]) -> None:
    """The first version adjusted stock for a variance; correcting that count is the mirror image.

    The new version's own variance is zero — the count is right now — but a box leaves
    the shelf to undo the adjustment the retired version made. Classified against this
    version alone it would look like an unexplained stock move; classified against the
    baseline it corrects, it is a stock-only adjustment, and FIN-03 wants its reason and
    its movement link.
    """
    _ended(world, boxes=12, split="TIME_WORKED")
    _two_shares(world)
    _sell(world, boxes=12, key="link-sale")
    first = _ok(
        _finalize(
            world,
            returns=[_return(actual=1, reason="one box never made it to the table")],
            cash=_cash(6000),
            key="approve-1",
        )
    )
    first_line = _line_for(world, str(first["finalization"]["finalizationId"]), PRODUCT)
    assert first_line[fm.VARIANCE_QTY_ATTRIBUTE] == 1, "the first version's variance moved stock"

    _ok(_reopen(world, reason="the box was on the table after all"))
    refused = assert_is_error(
        _finalize(world, returns=[_return(actual=0)], cash=_cash(6000), key="approve-2"), "INVALID_INPUT"
    )
    assert "stock-only adjustment" in refused["message"], refused["message"]

    second = _ok(
        _finalize(
            world,
            returns=[_return(actual=0, reason="the recount found the box on the table")],
            cash=_cash(6000),
            key="approve-3",
        )
    )
    line = _line_for(world, str(second["finalization"]["finalizationId"]), PRODUCT)
    adjustments = [m for m in _movements(world) if m.get("movementType") == inv.EVENT_RE_FINALIZE_ADJUST]
    assert line[fm.VARIANCE_QTY_ATTRIBUTE] == 0, "this version's own count is clean"
    assert line[fm.REASON_ATTRIBUTE] == "the recount found the box on the table"
    assert line[fm.RECONCILIATION_MOVEMENT_ID_ATTRIBUTE] in {str(m["movementId"]) for m in adjustments}
    assert [(m["productId"], int(m[inv.KERNEL_PHYSICAL_DELTA])) for m in adjustments] == [(PRODUCT, -1)]


# --- §5.18: the movement names the balance version its own write produced -------------


def test_a_re_approval_moving_stock_names_the_balance_version_that_write_produced(
    world: Dict[str, Any],
) -> None:
    """An update write produces the next version, an insert produces 1, a bare check produces none.

    The movement is the audit record of the balance row, so the version it carries has to
    be the one that row held after this write — not the one this request read, which
    points at the state before the movement, and which does not exist at all for a row
    this approval created.
    """
    _approved(world)
    _ok(_reopen(world))
    balance = _balance_row(world, PRODUCT)
    assert balance is not None
    read_version = int(balance[inv.VERSION_ATTRIBUTE])

    _ok(_assign_target(world, [{"productId": PRODUCT, "quantity": 14}], key="target-14"))
    second = _ok(_finalize(world, returns=[_return(actual=2)], cash=_cash(6000), key="approve-2"))

    adjustments = [m for m in _movements(world) if m.get("movementType") == inv.EVENT_RE_FINALIZE_ADJUST]
    assert [(m["productId"], int(m[inv.KERNEL_PHYSICAL_DELTA]), int(m[inv.ASSIGNED_DELTA])) for m in adjustments] == [
        (PRODUCT, 0, -2)
    ], "the target moved; the shelf did not"
    assert [m.get(inv.INVENTORY_VERSION_ATTRIBUTE) for m in adjustments] == [None], (
        "a version-check-only balance write has no new version to name"
    )
    assert int(_balance_row(world, PRODUCT)[inv.VERSION_ATTRIBUTE]) == read_version
    assert int(second["finalization"]["versionNumber"]) == 2


# --- §8.10: an event at the write ceiling still has a road back to APPROVED ----------


def test_a_sale_joined_while_reopened_pays_for_the_re_approval_it_brought(world: Dict[str, Any]) -> None:
    """§8.10 preflight: a draft saved under a suspended version is priced by that approval.

    Nineteen allocated products (3 + 4 each = 79), two confirmed Scouts (one work snapshot,
    one credit and one scoped total each) and two sales put this event's approval at 87
    actions, and the estimate that admitted the second sale stood at exactly 90. Reopening
    spends none of that budget on the estimate: the version row and one supersede per credit
    have been reserved since before the event was finalized, which is what keeps an admitted
    event re-finalizable. The third draft sale, which would take the re-approval to 91, is
    therefore refused while every §8.10 remedy is still in the Kernel's hands — instead of at
    an approval that can no longer fit.
    """
    products = _offer_products(world["catalogs"], _PRODUCTS_JOINED_WHILE_ENDED)
    _ended_over_products(world, products)
    _two_shares(world)
    _ok(_sell(world, boxes=1, key="joined-first"))
    _ok(_sell(world, boxes=1, key="joined-while-ended"))
    answers = [_return(product_id, actual=0 if product_id == PRODUCT else 2) for product_id in products]
    _ok(_finalize(world, returns=answers, cash=_cash(2 * PRICE_CENTS)))
    _ok(_reopen(world, reason="the pool was split wrong"))

    denied = assert_is_error(
        _create(
            event_id=ENDED_EVENT,
            version=_version_of(world),
            sale_at=ENDED_SALE_AT,
            lines=[_line(PRODUCT, immediate=1, we_owe=0)],
            key="joined-while-reopened",
        ),
        "CONFLICT",
    )
    assert "actions to finalize" in denied["message"], denied["message"]
    assert "91 actions" in denied["message"], denied["message"]
    assert _stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.STATUS_ATTRIBUTE] == ssm.STATUS_REOPENED
    assert len(_rows(world["show_and_sells"], sm.SALE_ENTITY_TYPE)) == 2, "the refused sale wrote nothing"


def test_a_boundary_event_reopens_then_recovers_by_releasing_a_later_claim(world: Dict[str, Any]) -> None:
    """Reopen never strands an approved event: the ceiling bites at approval, where a lever exists.

    This event's first approval fits under the 90-action budget, and it does so while the
    Unit is already over-claimed, so one later event's stock claim is reduced to make
    that fit. The Kernel reopens to correct its allocation, and the corrected approval no
    longer fits — it pays for the version and the five credits it retires, and it owes a
    guard to the later events whose stock the corrected allocation now takes. Nothing on
    this event is wrong, so nothing on it is given up: the Kernel releases the later
    events' claims, which is §8.10's other lever, and the same approval fits at 89.
    """
    from tests.unit.test_show_and_sell_finalization import LAST_EVENT, LATER_EVENT, _seed_allocation, _seed_event
    from tests.unit.test_show_and_sell_sales import FUTURE_END, FUTURE_START

    third_later = f"{CATALOG_ID}#prod-9"
    _ended(world, boxes=102, allocated=100)
    for index in range(_SCOUTS_AT_THE_BOUNDARY):
        _seed_signup(world["show_and_sells"], ENDED_EVENT, minutes=60, profile_id=f"PROFILE#boundary-{index}")
    for index in range(_SALES_AT_THE_BOUNDARY):
        _sell(world, boxes=1, key=f"boundary-{index}")
    _sell(world, boxes=1, we_owe=1, buyerName=_BUYER, key="boundary-owe")
    for later_id in (LATER_EVENT, third_later, LAST_EVENT):
        _seed_event(
            world["show_and_sells"],
            later_id,
            start_at=FUTURE_START,
            end_at=FUTURE_END,
            product_ids=[PRODUCT],
            version=1,
        )
        _seed_allocation(
            world["inventory"],
            later_id,
            PRODUCT,
            allocated=1,
            sold=0,
            start_at=FUTURE_START,
            end_at=FUTURE_END,
        )
    first = _ok(
        _finalize(
            world,
            returns=[_return(actual=0, reason="every box stayed in the trailer")],
            cash=_cash((_SALES_AT_THE_BOUNDARY + 2) * 500),
        )
    )
    assert [(m["productId"], int(m[inv.ASSIGNED_DELTA])) for m in _movements(world, inv.EVENT_AUTO_REDUCE)] == [
        (PRODUCT, -1)
    ], "the first approval already had to take a later event's box to fit"

    _ok(_reopen(world, reason="the allocation was one box short of what the drafts sold"))
    _ok(_assign_target(world, [{"productId": PRODUCT, "quantity": 101}], key="target-101"))
    denied = assert_is_error(
        _finalize(
            world,
            returns=[_return(actual=0, reason="every box stayed in the trailer")],
            cash=_cash((_SALES_AT_THE_BOUNDARY + 2) * 500),
            key="approve-2",
        ),
        "CONFLICT",
    )
    assert "too large" in denied["message"], denied["message"]
    assert _stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.STATUS_ATTRIBUTE] == ssm.STATUS_REOPENED
    assert [row[fm.STATUS_ATTRIBUTE] for row in _rows(world["show_and_sells"], fm.FINALIZATION_ENTITY_TYPE)] == [
        fm.FINALIZATION_STATUS_SUSPENDED
    ], "the ceiling is enforced before a single write, so the suspended version is intact"

    for later_id in (LATER_EVENT, third_later, LAST_EVENT):
        _ok(
            _call(
                uo.ASSIGN_SHOW_AND_SELL_INVENTORY_FIELD,
                {
                    "showAndSellId": later_id,
                    "items": [{"productId": PRODUCT, "quantity": 0}],
                    "version": {
                        "expectedVersion": int(_stored_event(world["show_and_sells"], later_id)[ssm.VERSION_ATTRIBUTE])
                    },
                    "idempotency": {"idempotencyKey": f"release-{later_id}"},
                },
            )
        )

    second = _ok(
        _finalize(
            world,
            returns=[_return(actual=0, reason="every box stayed in the trailer")],
            cash=_cash((_SALES_AT_THE_BOUNDARY + 2) * 500),
            key="approve-3",
        )
    )

    assert second["finalization"]["versionNumber"] == 2
    assert second["finalization"]["previousFinalizationId"] == str(first["finalization"]["finalizationId"])
    assert _quantities(_allocation_of(world)) == (101, _SALES_AT_THE_BOUNDARY + 1, 40, 0), (
        "the corrected allocation is what approves"
    )
    assert len(_rows(world["show_and_sells"], sm.SALE_ENTITY_TYPE)) == _SALES_AT_THE_BOUNDARY + 1, (
        "the road back under the ceiling cost this event none of the sales it had taken"
    )
    assert sum(int(row["amountCents"]) for row in second["scoutAllocations"]) == (_SALES_AT_THE_BOUNDARY + 2) * 500
    later = [row for row in _allocation_rows(world, PRODUCT) if row.get("showAndSellId") != ENDED_EVENT]
    assert [int(row[inv.ALLOCATED_QTY]) for row in later] == [0, 0, 0], (
        "the later claims this event no longer needs are released"
    )


# --- §8.10: a reopened event's approval is measured against the plan it really writes --


#: Sales this event takes while ENDED. §8.10's preflight prices each at the one snapshot
#: approval stages for it, so this is the count that lands the first approval on the
#: 90-action budget and leaves the next sale no room to join.
_PRODUCTS_JOINED_WHILE_ENDED = 19

#: The same arithmetic for the boundary event that recovers by releasing later claims.
#: The boundary event's order size: 60 sales and five confirmed Scouts put its first
#: approval at 85 staged actions, and its re-approval at 91 once it owes a guard to the
#: later events whose stock the corrected allocation takes.
_SALES_AT_THE_BOUNDARY = 60
_SCOUTS_AT_THE_BOUNDARY = 5

_SCOUTS_AT_THE_CEILING = 20


def _plan_sizes(world: Dict[str, Any], monkeypatch: Any) -> List[int]:
    """Record the real ``WritePlan`` size of every mutation the test runs next."""
    sizes: List[int] = []
    real_execute = uo.IdempotentMutationRunner.execute

    def measured(self: Any, keys: Any, plan: Any, **kwargs: Any) -> Any:
        sizes.append(plan.action_count)
        return real_execute(self, keys, plan, **kwargs)

    monkeypatch.setattr(uo.IdempotentMutationRunner, "execute", measured)
    return sizes


def _approval_at_the_write_ceiling(world: Dict[str, Any]) -> Dict[str, Any]:
    """The largest order §8.10 admits: one product, one mixed sale, 20 Scouts in 20 campaigns.

    One allocated product, one mixed sale with one We Owe obligation that no correction
    touches, and confirmed work for 20 Scouts each in their own Scout Campaign (so 20
    scoped total rows) is what this event's first approval writes — and what its
    re-approval writes again, plus the version and the 20 credits it retires.
    """
    from tests.unit.test_show_and_sell_sales import _seed_signup

    _ended(world, boxes=18, split="TIME_WORKED")
    for index in range(_SCOUTS_AT_THE_CEILING):
        _seed_signup(world["show_and_sells"], ENDED_EVENT, minutes=1, profile_id=f"PROFILE#ceiling-{index:02d}")
    _one_campaign_per_scout(world)
    _sell(world, boxes=9, we_owe=9, buyerName=_BUYER, key="ceiling-sale")
    return _ok(
        _finalize(
            world, returns=[_return(actual=0, reason="all eighteen boxes went out with the Scouts")], cash=_cash(9000)
        )
    )


def _one_campaign_per_scout(world: Dict[str, Any]) -> None:
    """Give every Scout on the roster their own Scout Campaign: one scoped total each."""
    signups = [row for row in _rows(world["show_and_sells"], ssm.ENTITY_TYPE_SIGNUP)]
    for index, row in enumerate(signups):
        row[ssm.CAMPAIGN_ID_ATTRIBUTE] = f"SC#ceiling-{index:02d}"
        world["show_and_sells"].put_item(Item=row)


_SCOUTS_PAST_THE_CEILING = 27


def test_an_event_too_wide_to_re_open_is_refused_while_it_is_still_editable(world: Dict[str, Any]) -> None:
    """§8.10 prices the reopen an admitted event can always be pushed into.

    Twenty-seven confirmed Scouts in twenty-seven Scout Campaigns, one allocated product,
    one mixed sale carrying one We Owe obligation: the first approval stages
    3 + 4 + 1 + 1 + 27 × 3 = 90 actions and fits. The reopen spends 57 and suspends every
    credit. The cash-only re-approval then owes the version row plus one supersede per
    credit on top of the same 90 — 117 actions, over the limit, with nothing left to
    release and no lever that is not a correction to the money or the work themselves.
    Admitting that shape is what strands the credit, so the source-admission preflight
    charges the retirement writes it can foresee, and the sale that would have made the
    event finalizable is refused before a version exists.
    """
    _ended(world, boxes=18, split="TIME_WORKED")
    for index in range(_SCOUTS_PAST_THE_CEILING):
        _seed_signup(world["show_and_sells"], ENDED_EVENT, minutes=1, profile_id=f"PROFILE#wide-{index:02d}")
    _one_campaign_per_scout(world)

    refused = _create(
        event_id=ENDED_EVENT,
        version=_version_of(world),
        sale_at=ENDED_SALE_AT,
        lines=[_line(PRODUCT, immediate=9, we_owe=9)],
        buyerName=_BUYER,
        key="over-wide-sale",
    )
    error = assert_is_error(refused, "CONFLICT")
    assert "118 actions" in error["message"], error["message"]
    assert _rows(world["show_and_sells"], sm.SALE_ENTITY_TYPE) == []
    assert _rows(world["show_and_sells"], fm.FINALIZATION_ENTITY_TYPE) == []
    event = _stored_event(world["show_and_sells"], ENDED_EVENT)
    assert ssm.derive_event_status(event) == ssm.STATUS_ENDED
    assert not event.get(ssm.LATEST_FINALIZATION_ID_ATTRIBUTE)

    # The refusal names the lever, and pulling it works: clearing confirmed work drops
    # that Scout's snapshot, credit and scoped total at once, and the twenty-Scout shape
    # that is left is the one the ceiling test re-approves in 89 actions.
    for row in [
        row
        for row in _rows(world["show_and_sells"], ssm.ENTITY_TYPE_SIGNUP)
        if row.get(ssm.SHOW_AND_SELL_ID_ATTRIBUTE) == ENDED_EVENT
    ][:7]:
        row[ssm.ACTUAL_MINUTES_ATTRIBUTE] = 0
        world["show_and_sells"].put_item(Item=row)
    _ok(_sell(world, boxes=9, we_owe=9, buyerName=_BUYER, key="wide-sale-after-clearing"))
    assert len(_rows(world["show_and_sells"], sm.SALE_ENTITY_TYPE)) == 1


_SCOUTS_IN_THE_GROWING_ORDER = 21
_WORK_CONFIRMED_BEFORE_THE_REOPEN = 18


def test_a_reopened_event_cannot_confirm_work_past_the_credit_set_its_successor_must_retire(
    world: Dict[str, Any],
) -> None:
    """§8.10 prices both credit sets a re-approval touches: the one it retires, the one it leaves.

    One allocated product, one immediate sale of eighteen boxes, twenty-one signups each in
    its own Scout Campaign, eighteen of them confirmed. The first approval fits and so does
    the re-approval after one reopen — that one stages no stock movement at all. Confirming
    the last three under the reopen publishes twenty-one credits over eighteen suspended,
    and the cash-only approval after that owes the same set plus a version row and twenty-
    one supersedes: 93 actions, no competing claim to release, and no way back that is not a
    correction to valid sales or valid work. So the estimate takes the larger of the two
    sets, and the confirmation is refused where the Kernel can still answer it.
    """
    _ended(world, boxes=18, split="TIME_WORKED")
    for index in range(_SCOUTS_IN_THE_GROWING_ORDER):
        _seed_signup(
            world["show_and_sells"],
            ENDED_EVENT,
            minutes=1 if index < _WORK_CONFIRMED_BEFORE_THE_REOPEN else 0,
            profile_id=f"PROFILE#grow-{index:02d}",
        )
    _one_campaign_per_scout(world)
    _seed_work_slot(world, capacity=_SCOUTS_IN_THE_GROWING_ORDER)
    _sell(world, boxes=18, key="grow-sale")
    _ok(_finalize(world, returns=[_return(actual=0)], cash=_cash(9000), key="grow-approve-1"))
    assert len(_rows(world["show_and_sells"], fm.CREDIT_ENTITY_TYPE)) == _WORK_CONFIRMED_BEFORE_THE_REOPEN

    _ok(_reopen(world, reason="three more Scouts turned up after the pool closed"))

    refused = _call(
        uo.CONFIRM_WORK_FIELD,
        {
            "showAndSellId": ENDED_EVENT,
            "work": [
                {"slotId": _WORK_SLOT, "profileId": f"PROFILE#grow-{index:02d}", "actualMinutes": 1}
                for index in range(_WORK_CONFIRMED_BEFORE_THE_REOPEN, _SCOUTS_IN_THE_GROWING_ORDER)
            ],
            "version": {"expectedVersion": _version_of(world)},
            "idempotency": {"idempotencyKey": "grow-the-roster"},
        },
    )
    error = assert_is_error(refused, "CONFLICT")
    assert "93 actions" in error["message"], error["message"]
    confirmed = [
        row
        for row in _rows(world["show_and_sells"], ssm.ENTITY_TYPE_SIGNUP)
        if int(row.get(ssm.ACTUAL_MINUTES_ATTRIBUTE) or 0) > 0
    ]
    assert len(confirmed) == _WORK_CONFIRMED_BEFORE_THE_REOPEN, "the refused batch wrote no work row"
    assert [row[fm.STATUS_ATTRIBUTE] for row in _rows(world["show_and_sells"], fm.FINALIZATION_ENTITY_TYPE)] == [
        fm.FINALIZATION_STATUS_SUSPENDED
    ], "and it published no version either"

    # Nothing was stranded by the refusal: the event still closes, and the credit for the
    # work that was actually confirmed comes back as version 2.
    second = _ok(_finalize(world, returns=[_return(actual=0)], cash=_cash(9000), key="grow-approve-2"))
    assert second["finalization"]["versionNumber"] == 2
    approved = [
        row
        for row in _rows(world["show_and_sells"], fm.CREDIT_ENTITY_TYPE)
        if row[fm.STATUS_ATTRIBUTE] == fm.ALLOCATION_STATUS_APPROVED
    ]
    assert len(approved) == _WORK_CONFIRMED_BEFORE_THE_REOPEN


def test_a_cash_only_correction_at_the_write_ceiling_publishes_a_second_version(
    world: Dict[str, Any], monkeypatch: Any
) -> None:
    """§8.10 measured, not estimated: the re-approval fits, so REOPEN-03 still holds.

    An approval that changes only the till count still publishes a NEW version: the
    suspended version goes SUPERSEDED with its original count readable by its own id, and
    the corrected count lands on the new one. The transaction is measured against the
    actions it really stages, so the ceiling this event sits at is the DynamoDB limit, not
    an estimate's arithmetic — 69 actions at the first approval, 43 at the reopen, and 89
    at the re-approval that retires the version and its twenty credits.
    """
    sizes = _plan_sizes(world, monkeypatch)
    first = _approval_at_the_write_ceiling(world)
    first_id = str(first["finalization"]["finalizationId"])
    first_plan = sizes[-1]
    assert first_plan <= uo.MAX_TRANSACTION_ACTIONS, "the first approval fits the real budget"
    assert first_plan == 69, "measured: 3 + 4 + 1 sale + 20 work snapshots + 20 credits + 20 totals + 1 obligation"

    _ok(_reopen(world, reason="the till was counted twice"))
    reopen_plan = sizes[-1]
    second = _ok(
        _finalize(
            world,
            returns=[_return(actual=0, reason="all eighteen boxes went out with the Scouts")],
            cash=_cash(8820, discrepancyExplanation="the till held eighteen dollars less than the sales"),
            key="approve-2",
        )
    )
    second_plan = sizes[-1]
    assert reopen_plan == 43, "the reopen suspends the version and its 20 credits, and moves no stock"

    assert second_plan <= uo.MAX_TRANSACTION_ACTIONS, (
        f"a re-approval retires {first_plan} actions' worth of work and still fits: {second_plan}"
    )
    assert second_plan > first_plan, "the second version pays for the version and credits it retires"

    second_id = str(second["finalization"]["finalizationId"])
    assert second_id != first_id, "REOPEN-03: a new approved version, not a rewritten old one"
    assert second["finalization"]["versionNumber"] == 2
    assert second["finalization"]["cash"]["actualCashCents"] == 8820

    old = fm.read_finalization(ENDED_EVENT, first_id)
    assert old is not None and old[fm.STATUS_ATTRIBUTE] == fm.FINALIZATION_STATUS_SUPERSEDED
    assert int(old[fm.CASH_ATTRIBUTE][fm.ACTUAL_CASH_CENTS_ATTRIBUTE]) == 9000, (
        "the first approval's count stays readable by its own version id"
    )
    assert int(old[fm.WHOLE_POOL_CENTS_ATTRIBUTE]) == int(second["finalization"]["wholePoolCents"])

    event = _stored_event(world["show_and_sells"], ENDED_EVENT)
    assert event[ssm.STATUS_ATTRIBUTE] == ssm.STATUS_FINALIZED
    assert event[ssm.APPROVED_FINALIZATION_ID_ATTRIBUTE] == second_id
    assert event[ssm.LATEST_FINALIZATION_ID_ATTRIBUTE] == second_id

    statuses = {
        fid: {row[fm.STATUS_ATTRIBUTE] for row in fm.finalization_credit_rows(ENDED_EVENT, fid)}
        for fid in (first_id, second_id)
    }
    assert statuses[first_id] == {fm.ALLOCATION_STATUS_SUPERSEDED}
    assert statuses[second_id] == {fm.ALLOCATION_STATUS_APPROVED}
    assert len(fm.finalization_credit_rows(ENDED_EVENT, second_id)) == _SCOUTS_AT_THE_CEILING

    totals = _totals(world)
    assert len(totals) == _SCOUTS_AT_THE_CEILING, "one Scout Campaign per Scout, one scoped total each"
    assert sum(int(row[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE]) for row in totals) == sum(
        int(row["amountCents"]) for row in second["scoutAllocations"]
    )


# --- §8.7: the event's own version pin is what loses a source race ----------------


class _StagedTransaction:
    """Run a resolver for real and keep its ``TransactWriteItems`` without committing it.

    The approval is stopped at its own DynamoDB call, so what races in the test is the
    transaction the deployed resolver would have issued — pins, marker and all — rather
    than a hand-written imitation of it.
    """

    def __init__(self, monkeypatch: Any) -> None:
        self._armed = False
        self._captured: Optional[List[Dict[str, Any]]] = None
        original = botocore.client.BaseClient._make_api_call
        harness = self

        def intercept(client: Any, operation_name: str, params: Any) -> Any:
            if harness._armed and operation_name == "TransactWriteItems":
                harness._captured = [dict(item) for item in params.get("TransactItems", [])]
                raise ClientError(
                    {
                        "Error": {
                            "Code": "TransactionCanceledException",
                            "Message": "staged for the race; nothing committed",
                        }
                    },
                    operation_name,
                )
            return original(client, operation_name, params)

        monkeypatch.setattr(botocore.client.BaseClient, "_make_api_call", intercept)

    def stage(self, turn: Any) -> List[Dict[str, Any]]:
        self._captured = None
        self._armed = True
        try:
            turn()
        finally:
            self._armed = False
        assert self._captured is not None, "the approval staged no transaction"
        return self._captured


def _staged_row_keys(plan: Sequence[Dict[str, Any]]) -> List[str]:
    """Every sort key the staged transaction names, in the order it named them."""
    keys: List[str] = []
    for item in plan:
        for shape in ("ConditionCheck", "Update", "Delete"):
            row = item.get(shape)
            if row is not None:
                keys.append(str(row["Key"]["sk"]["S"]))
                break
        else:
            keys.append(str(item["Put"]["Item"]["sk"]["S"]))
    return keys


def test_a_sale_corrected_while_the_approval_was_planned_cancels_the_publication(
    world: Dict[str, Any], monkeypatch: Any
) -> None:
    """§8.7's source-mutation invariant, tested where spending it would be invisible.

    The approval copies sale rows into immutable snapshots without pinning each sale's own
    revision: §8.7 makes the event row's version the guard, because every writer that moves
    a sale or a confirmed signup moves that version too, in the same transaction. This case
    proves the guard bites: the approval plans against one answer, a correction commits
    against the same event after that read, and the pinned event write cancels the whole
    publication — no version row, no snapshot, no credit, no total, no marker.
    """
    _approved(world)
    _ok(_reopen(world, reason="the buyer handed a box back"))
    sale_id = str(_first_sale(world)[sm.SALE_ID_ATTRIBUTE])
    staged = _StagedTransaction(monkeypatch)

    plan = staged.stage(lambda: _finalize(world, returns=[_return(actual=0)], cash=_cash(6000), key="approve-race"))
    assert not [key for key in _staged_row_keys(plan) if key.startswith("SALE#")], (
        "the plan pins the event aggregate, not each sale row it copied"
    )

    _ok(_correct_sale(world, sale_id=sale_id, lines=[_line(PRODUCT, immediate=11, we_owe=0)], key="race-correction"))

    with pytest.raises(ClientError) as caught:
        get_dynamodb_client().transact_write_items(TransactItems=[dict(item) for item in plan])
    response = caught.value.response
    assert str(response["Error"]["Code"]) == "TransactionCanceledException"
    reasons = list(response.get("CancellationReasons") or [])
    failed = [
        key
        for (key, reason) in zip(_staged_row_keys(plan), reasons)
        if "ConditionalCheckFailed" in str(reason.get("Code") or "")
    ]
    assert failed == [ssm.METADATA_SK], "the event row's version pin is the guard that lost the race"

    event = _stored_event(world["show_and_sells"], ENDED_EVENT)
    assert event[ssm.STATUS_ATTRIBUTE] == ssm.STATUS_REOPENED, "the cancelled approval left the event reopened"
    assert [row[fm.STATUS_ATTRIBUTE] for row in _rows(world["show_and_sells"], fm.FINALIZATION_ENTITY_TYPE)] == [
        fm.FINALIZATION_STATUS_SUSPENDED
    ], "the cancelled approval published no version"
    assert {
        str(row[fm.FINALIZATION_ID_ATTRIBUTE]) for row in _rows(world["show_and_sells"], fm.SALE_SNAPSHOT_ENTITY_TYPE)
    } == {str(event[ssm.LATEST_FINALIZATION_ID_ATTRIBUTE])}, "and it published no snapshot of its own"
    assert int(_first_sale(world)[sm.REVISION_ATTRIBUTE]) == 2, "the correction that won the race is the answer"
    assert len(fm.finalization_credit_rows(ENDED_EVENT, str(event[ssm.LATEST_FINALIZATION_ID_ATTRIBUTE]))) == 2, (
        "the suspended version's credit is still the only credit on the event"
    )

    # The marker rode inside the cancelled transaction, so the refused key is not stranded:
    # it re-plans against the answer that won the race and publishes.
    second = _ok(
        _finalize(
            world,
            returns=[_return(actual=1)],
            cash=_cash(5500),
            rounding=[_assign(A_SCOUT, 1)],
            key="approve-race",
        )
    )
    assert second["finalization"]["versionNumber"] == 2
    assert second["finalization"]["cash"]["actualCashCents"] == 5500
    assert _stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.STATUS_ATTRIBUTE] == ssm.STATUS_FINALIZED


def test_confirmed_work_moved_while_the_approval_was_planned_cancels_it_too(
    world: Dict[str, Any], monkeypatch: Any
) -> None:
    """The same pin carries the signup half: a confirmed row cannot move under a plan.

    Work confirmation stages its signup write and the event's ``version`` bump in one
    transaction (§8.9), so the approval's work snapshot cannot be describing minutes that
    no longer stand — and it pays no second condition per signup row for that guard.
    """
    _approved(world)
    event = _stored_event(world["show_and_sells"], ENDED_EVENT)
    _seed_slot(
        world["show_and_sells"],
        ENDED_EVENT,
        _WORK_SLOT,
        active=2,
        start_at=str(event[ssm.START_AT_ATTRIBUTE]),
        end_at=str(event[ssm.END_AT_ATTRIBUTE]),
    )
    _ok(_reopen(world, reason="one Scout's minutes were entered twice"))
    staged = _StagedTransaction(monkeypatch)

    plan = staged.stage(
        lambda: _finalize(world, returns=[_return(actual=0)], cash=_cash(6000), key="approve-work-race")
    )
    assert not [key for key in _staged_row_keys(plan) if key.startswith("SIGNUP#")], (
        "the plan pins the event aggregate, not each confirmed signup row"
    )

    _ok(_confirm_work(world, profile_id=A_SCOUT, minutes=200, key="race-work"))

    with pytest.raises(ClientError) as caught:
        get_dynamodb_client().transact_write_items(TransactItems=[dict(item) for item in plan])
    response = caught.value.response
    reasons = list(response.get("CancellationReasons") or [])
    failed = [
        key
        for (key, reason) in zip(_staged_row_keys(plan), reasons)
        if "ConditionalCheckFailed" in str(reason.get("Code") or "")
    ]
    assert str(response["Error"]["Code"]) == "TransactionCanceledException"
    assert failed == [ssm.METADATA_SK], "the event row's version pin lost this race as well"
    event = _stored_event(world["show_and_sells"], ENDED_EVENT)
    assert event[ssm.STATUS_ATTRIBUTE] == ssm.STATUS_REOPENED
    assert [row[fm.STATUS_ATTRIBUTE] for row in _rows(world["show_and_sells"], fm.FINALIZATION_ENTITY_TYPE)] == [
        fm.FINALIZATION_STATUS_SUSPENDED
    ]
    assert int(_stored_signup_minutes(world, A_SCOUT)) == 200, "the confirmation that won the race is the answer"
