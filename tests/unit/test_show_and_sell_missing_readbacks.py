from __future__ import annotations

from typing import Any, Dict

import pytest

from src.handlers import unit_common as uc
from src.handlers.show_and_sell_operations import (
    CONFIRM_WORK_FIELD,
    FINALIZE_SHOW_AND_SELL_FIELD,
    REOPEN_SHOW_AND_SELL_FIELD,
)
from src.utils import show_and_sell_finalization_models as fm
from src.utils import show_and_sell_models as ssm
from tests.unit.show_sell_fixtures import (
    account_id,
    assert_is_error,
    seed_show_sell_fixtures,
)
from tests.unit.test_show_and_sell_finalization import (
    _cash,
    _ended,
    _finalize,
    _ok,
)
from tests.unit.test_show_and_sell_finalization_preview import ENDED_EVENT
from tests.unit.test_show_and_sell_reopening import _reopen
from tests.unit.test_show_and_sell_sales import (
    _offer_products,
    _stored_event,
)
from tests.unit.test_show_and_sell_signups import (
    EVENT,
    _confirm,
    _seed_slot,
)
from tests.unit.test_show_and_sell_signups import (
    _seed_event as _seed_work_event,
)
from tests.unit.test_show_and_sell_signups import (
    _seed_signup as _seed_work_signup,
)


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
    _seed_work_event(show_and_sells_table)
    _seed_slot(show_and_sells_table)
    return {
        "show_and_sells": show_and_sells_table,
        "inventory": inventory_table,
        "catalogs": catalogs_table,
        "units": units_table,
        "unit_campaigns": unit_campaigns_table,
    }


def _strip_marker_payload(table: Any, *, operation: str, scope: str, key: str) -> None:
    marker = uc.show_and_sell_marker(
        caller_id=account_id("Avery"), operation=operation, scope=scope, idempotency_key=key
    )
    table.update_item(Key={"pk": marker.pk, "sk": marker.sk}, UpdateExpression="REMOVE resultPayload")


def test_a_work_confirmation_retry_fails_closed_when_a_committed_signup_row_is_missing(
    world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    table = world["show_and_sells"]
    _seed_work_signup(table)
    _seed_work_event(table, status=ssm.STATUS_REOPENED)
    _ok(_confirm("Avery", key="work-replay-miss"))
    _strip_marker_payload(table, operation=CONFIRM_WORK_FIELD, scope=EVENT, key="work-replay-miss")

    monkeypatch.setattr(ssm, "event_signup_rows", lambda *_args, **_kwargs: [])
    failure = assert_is_error(_confirm("Avery", key="work-replay-miss"), "INTERNAL_ERROR")
    assert failure["message"] == "the confirmed Show & Sell signup could not be loaded"


def test_a_finalization_retry_fails_closed_when_the_approved_version_row_is_missing(
    world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _ended(world, boxes=0, allocation=False)
    version = int(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE])
    _ok(_finalize(world, returns=[], cash=_cash(0), version=version, key="fin-replay-miss"))
    _strip_marker_payload(
        world["show_and_sells"], operation=FINALIZE_SHOW_AND_SELL_FIELD, scope=ENDED_EVENT, key="fin-replay-miss"
    )

    monkeypatch.setattr(fm, "read_finalization", lambda *_args, **_kwargs: None)
    failure = assert_is_error(
        _finalize(world, returns=[], cash=_cash(0), version=version, key="fin-replay-miss"), "INTERNAL_ERROR"
    )
    assert failure["message"] == "the approved finalization is missing after its commit"


def test_a_reopen_retry_fails_closed_when_the_suspended_version_row_is_missing(
    world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _ended(world, boxes=0, allocation=False)
    _ok(_finalize(world, returns=[], cash=_cash(0), key="fin-before-reopen-replay-miss"))
    version = int(_stored_event(world["show_and_sells"], ENDED_EVENT)[ssm.VERSION_ATTRIBUTE])
    _ok(_reopen(world, version=version, key="reopen-replay-miss"))
    _strip_marker_payload(
        world["show_and_sells"], operation=REOPEN_SHOW_AND_SELL_FIELD, scope=ENDED_EVENT, key="reopen-replay-miss"
    )

    monkeypatch.setattr(fm, "read_finalization", lambda *_args, **_kwargs: None)
    failure = assert_is_error(_reopen(world, version=version, key="reopen-replay-miss"), "INTERNAL_ERROR")
    assert failure["message"] == "the suspended finalization is missing after its commit"
