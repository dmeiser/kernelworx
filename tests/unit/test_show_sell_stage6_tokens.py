"""The board-clock wait survives a token expiry, and the refresh reaches the caller's map.

``tests/e2e/show_sell_stage6_security.py`` waits on a board's own clock while Cognito expires the
access token on its own clock. Two rules are pinned here:

1. **Propagation.** The re-minted identity lands in the CALLER's ``tokens`` map the moment it is
   minted, not only in the module's ``_TOKENS`` handle: the snapshots, the teardown and the
   post-teardown read-back all read that map LATER, and a refresh that stops at ``_TOKENS``
   leaves the teardown running on the token Cognito just rejected (round-23 blocking finding).
2. **A bound on sign-ins.** A refreshed identity that is STILL answered "Token has expired" is a
   fixture problem, not something to hammer Cognito over for the whole horizon - the wait raises
   a named error after a bounded number of re-mints.
"""

from __future__ import annotations

import pytest

from tests.e2e import show_sell_stage6_security as sec
from tests.e2e.utils import show_sell_graphql as api


def _isolate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sec, "_TOKENS", {})
    monkeypatch.setattr(sec.time, "sleep", lambda _seconds: None)


def test_an_expired_token_is_refreshed_into_the_callers_token_map(monkeypatch: pytest.MonkeyPatch) -> None:
    """The wait returns the fresh token AND writes it into the caller's map the moment it is minted."""
    _isolate(monkeypatch)
    sign_ins = 0

    def gql(token: str, _document: str, _variables: dict[str, object]) -> dict[str, object]:
        if token == "STALE":
            raise api.GraphQLError("Token has expired.", [], {})
        return {"showAndSell": {"status": "ENDED"}}

    def sign_in(_persona: str) -> str:
        nonlocal sign_ins
        sign_ins += 1
        return "FRESH"

    monkeypatch.setattr(api, "gql", gql)
    monkeypatch.setattr(sec, "lane_sign_in", sign_in)

    tokens = {"alex": "STALE"}
    returned = sec._wait_board_state("STALE", "event-1", ("ENDED",), horizon=5.0, persona="alex", tokens=tokens)

    assert returned == "FRESH"
    assert tokens["alex"] == "FRESH", "teardown reads this map later; a refresh must land in it"
    assert sec._TOKENS["alex"] == "FRESH", "the probe table resolves the actor token from _TOKENS"
    assert sign_ins == 1


def test_a_rejected_refresh_raises_after_a_bounded_number_of_sign_ins(monkeypatch: pytest.MonkeyPatch) -> None:
    """A persona whose fresh identity is still rejected is a named fixture failure, not a login loop."""
    _isolate(monkeypatch)
    sign_ins = 0

    def gql(_token: str, _document: str, _variables: dict[str, object]) -> dict[str, object]:
        raise api.GraphQLError("Token has expired.", [], {})

    def sign_in(_persona: str) -> str:
        nonlocal sign_ins
        sign_ins += 1
        return f"FRESH-{sign_ins}"

    monkeypatch.setattr(api, "gql", gql)
    monkeypatch.setattr(sec, "lane_sign_in", sign_in)

    tokens = {"alex": "STALE"}
    with pytest.raises(RuntimeError, match="after 2 re-mints"):
        sec._wait_board_state("STALE", "event-1", ("ENDED",), horizon=60.0, persona="alex", tokens=tokens)

    assert sign_ins == 2, "the wait bounded its re-mints; it did not hammer Cognito for the horizon"


def test_the_denied_table_sets_in_lane_and_aggregate_do_not_drift() -> None:
    """Amendment B coverage is only real if both copies of the nine-table list agree.

    The lane enumerates its denied-table inventory from its own constant and the scripted
    review validates coverage against its copy; if one gains or loses a table the gate
    silently changes meaning. Pin the two sets equal.
    """
    from tests.e2e import show_sell_stage6_review as review_mod

    assert sec.IAM_DENIED_TABLES == review_mod.IAM_DENIED_TABLES
    assert len(sec.IAM_DENIED_TABLES) == 9
