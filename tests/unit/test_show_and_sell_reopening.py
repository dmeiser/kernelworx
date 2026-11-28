"""Wave 6.3 — reopening an approved version (§5.3.1, FIN-M-03).

Resolver-level cases for ``reopenShowAndSell``. The approved version is produced by the
real ``finalizeShowAndSell`` mutation, so the suspended credit, the subtracted totals
and the untouched stock rows in these tests are the rows the product actually wrote at
first approval — not a fixture that happens to look like them.
"""

from __future__ import annotations

from typing import Any, Dict, List

import pytest

from src.handlers import unit_operations as uo
from src.handlers.unit_operations import REOPEN_SHOW_AND_SELL_FIELD, handle_unit_operation
from src.utils import inventory_models as inv
from src.utils import show_and_sell_finalization_models as fm
from src.utils import show_and_sell_models as ssm
from src.utils import show_and_sell_sale_models as sm
from tests.unit.show_sell_fixtures import (
    account_id,
    assert_is_error,
    seed_show_sell_fixtures,
    unit_operation_event,
)
from tests.unit.test_show_and_sell_finalization import (
    _cash,
    _ended,
    _finalize,
    _rows,
    _two_shares,
)
from tests.unit.test_show_and_sell_finalization_preview import A_SCOUT, B_SCOUT, ENDED_EVENT, _sell
from tests.unit.test_show_and_sell_sales import AVERY, _offer_products, _stored_event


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
    return handle_unit_operation(unit_operation_event(REOPEN_SHOW_AND_SELL_FIELD, caller, input=input), None)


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


def test_reopen_replays_the_suspended_answer_from_an_unbackfilled_marker(world: Dict[str, Any]) -> None:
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
    world["show_and_sells"].update_item(
        Key={"pk": marker.pk, "sk": marker.sk}, UpdateExpression="REMOVE resultPayload"
    )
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
