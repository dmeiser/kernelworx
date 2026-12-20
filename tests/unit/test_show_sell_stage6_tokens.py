from __future__ import annotations

import pytest

from tests.e2e import show_sell_stage6_security as sec
from tests.e2e.utils import show_sell_graphql as api


def _isolate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sec, "_TOKENS", {})
    monkeypatch.setattr(sec.time, "sleep", lambda _seconds: None)


def test_an_expired_token_is_refreshed_into_the_callers_token_map(monkeypatch: pytest.MonkeyPatch) -> None:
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
    from tests.e2e import show_sell_stage6_review as review_mod

    assert sec.IAM_DENIED_TABLES == review_mod.IAM_DENIED_TABLES
    assert len(sec.IAM_DENIED_TABLES) == 9


def _amendment_ctx() -> dict[str, object]:
    return {
        "dataId": "w190sec-test",
        "unitCampaignId": "uc-1",
        "profileId": "PROFILE#p-main",
        "scoutCampaignId": "CAMPAIGN#c-main",
        "membership2": {"profileId": "PROFILE#p-second", "scoutCampaignId": "CAMPAIGN#c-second"},
        "membershipWave": {"profileId": "PROFILE#p-wave", "scoutCampaignId": "CAMPAIGN#c-wave"},
        "order": {"orderId": "ORDER#camp-1#suffix", "fulfillmentId": "FULFILL#f-1"},
    }


def test_the_denied_inventory_names_written_tables_with_stored_keys() -> None:
    denied, _retained = sec.amendment_b_inventories(_amendment_ctx(), ["evt-1", "evt-2"])
    by_table = {entry["table"]: entry for entry in denied}
    assert set(by_table) == set(sec.IAM_DENIED_TABLES)
    assert by_table["inventory"]["written"] and by_table["inventory"]["keyPrefixes"] == ["UNIT_CAMPAIGN#uc-1"]
    assert by_table["order-fulfillments"]["written"]
    assert by_table["order-fulfillments"]["keyPrefixes"] == ["ORDER#camp-1#suffix"], (
        "order ids already carry the ORDER# prefix; fulfillment_partition_key is idempotent and so is this"
    )
    assert by_table["show-and-sells"]["keyPrefixes"] == ["SHOW_AND_SELL#evt-1", "SHOW_AND_SELL#evt-2"]
    assert by_table["user-profiles"]["keyPrefixes"] == ["PROFILE#p-main", "PROFILE#p-second", "PROFILE#p-wave"]
    assert all(not key.startswith("PROFILE#PROFILE#") for key in by_table["user-profiles"]["keyPrefixes"])
    assert all(not key.startswith("CAMPAIGN#CAMPAIGN#") for key in by_table["user-campaigns"]["keyPrefixes"])
    unwritten = [name for name in ("scout-credit", "tokens", "we-owe")]
    assert all(not by_table[name]["written"] and by_table[name]["keyPrefixes"] == [] for name in unwritten)


def test_the_retained_inventory_only_names_rows_the_sweep_actually_keeps() -> None:
    _denied, retained = sec.amendment_b_inventories(_amendment_ctx(), ["evt-1"])
    assert len(retained) == 3
    joined = "\n".join(retained)
    assert "UNIT_CAMPAIGN#uc-1/MEMBERSHIP#PROFILE#p-main" in joined, (
        "sweep_tokens deliberately sends no profile= token: the main roster row stands too"
    )
    assert "UNIT_CAMPAIGN#uc-1/MEMBERSHIP#PROFILE#p-second" in joined
    assert "UNIT_CAMPAIGN#uc-1/MEMBERSHIP#PROFILE#p-wave" in joined
    assert "unit-campaigns table" in joined and "user-campaigns table" not in joined
    assert "idempotency" not in joined.lower(), "IDEM# rows go to _rule_marker - never listed as retained"


def test_a_written_table_losing_its_keys_trips_the_gate(tmp_path=None) -> None:
    ctx = _amendment_ctx()
    ctx["order"] = {"orderId": None, "fulfillmentId": "FULFILL#x"}
    denied, _retained = sec.amendment_b_inventories(ctx, ["evt-1"])
    gate = any(entry.get("written") and not entry.get("keyPrefixes") for entry in denied)
    assert gate, "the lane-exit/aggregate predicate must fire on a written table without keys"


def test_the_limits_and_preflight_partitions_are_enumerated() -> None:
    ctx = _amendment_ctx()
    ctx["limitsUnitCampaignId"] = "uc-2"
    ctx["preflightUnitCampaignId"] = "uc-3"
    ctx["limitsScoutCampaign"] = {"campaignId": "CAMPAIGN#c-limits", "profileId": "PROFILE#p-blake"}
    ctx["limitsScoutCampaign2"] = {"campaignId": "CAMPAIGN#c-limits2", "profileId": "PROFILE#p-morgan"}
    ctx["outsider"] = {"unitCampaignId": "uc-out"}
    denied, retained = sec.amendment_b_inventories(ctx, ["evt-1"])
    by_table = {entry["table"]: entry for entry in denied}
    assert by_table["inventory"]["keyPrefixes"] == [
        "UNIT_CAMPAIGN#uc-1",
        "UNIT_CAMPAIGN#uc-2",
        "UNIT_CAMPAIGN#uc-3",
    ], "the outsider's Unit Campaign holds no stock rows this attempt wrote - it is not enumerated there"
    assert "CAMPAIGN#c-limits2" in by_table["user-campaigns"]["keyPrefixes"]
    joined = "\n".join(retained)
    assert "UNIT_CAMPAIGN#uc-2/MEMBERSHIP#PROFILE#p-blake" in joined
    assert "UNIT_CAMPAIGN#uc-2/MEMBERSHIP#PROFILE#p-morgan" in joined


def test_we_owe_rows_are_audited_into_the_show_and_sells_partition_not_the_table() -> None:
    ctx = _amendment_ctx()
    ctx["waveReal"] = {"weOweId": "550e8400-e29b-41d4-a716-446655440000"}
    denied, _retained = sec.amendment_b_inventories(ctx, ["evt-1"])
    by_table = {entry["table"]: entry for entry in denied}
    assert by_table["we-owe"]["written"] is False
    assert by_table["we-owe"]["keyPrefixes"] == []
    assert "WE_OWE#<weOweId> sort keys inside the SHOW_AND_SELL partition" in by_table["we-owe"].get("note", "")
    assert by_table["show-and-sells"]["keyPrefixes"] == ["SHOW_AND_SELL#evt-1"], (
        "the event partition is where the obligation row stands - named by that entry"
    )
    assert by_table["scout-credit"]["written"] is False
    assert "CREDIT# rows inside the SHOW_AND_SELL partition" in by_table["scout-credit"].get("note", "")
