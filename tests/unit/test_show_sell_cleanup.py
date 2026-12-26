"""§9.2.1 scenario-scoped finally cleanup: order, failure, residue, evidence, canary.

The four test families the work order names — failure-at-each-step, residue,
evidence-retention, and other-lane-canary — plus the dependency-order contract
itself and the registration guards that keep a malformed step from reaching a
lane. Everything here runs offline: the mechanism is plan, scope and verdict,
not transport.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from tests.e2e.utils import show_sell_inventory_support as stage2
from tests.e2e.utils.show_sell_cleanup import (
    CLEANUP_DOMAIN_ORDER,
    ScenarioCleanup,
    ScenarioCleanupError,
    cleanup_verdict,
    domain_rank,
    is_cleanup_domain,
    parse_cleanup_token,
    read_cleanup_record,
)
from tests.e2e.utils.show_sell_lane_ids import build_data_id

RUN_ID = "1700000000-a1b2c3"
DATA_ID = build_data_id(RUN_ID, "SS-SM-01", "L01", "deadbeef")
OTHER_DATA_ID = build_data_id("1700000001-a1b2c3", "SS-SM-02", "L02", "cafe0001")

UNIT_A = "11111111-1111-4111-8111-111111111111"
UNIT_B = "22222222-2222-4222-8222-222222222222"
FOREIGN_UNIT = "33333333-3333-4333-8333-333333333333"
CAMPAIGN_A = "44444444-4444-4444-8444-444444444444"
PROFILE_A = "55555555-5555-4555-8555-555555555555"
EVENT_A = "66666666-6666-4666-8666-666666666666"
ORDER_A = f"ORDER#{CAMPAIGN_A}#lane01"

FAILURE_DOMAINS = ("artifacts", "obligations", "sales", "signups", "events", "seller_profiles")
FAILURE_UNITS = tuple(f"{index:08d}-1111-4111-8111-{'1' * 12}" for index in range(1, 7))


def _bound_tokens() -> dict[str, list[str]]:
    return {
        "unit": [UNIT_A, UNIT_B],
        "unit-campaign": [CAMPAIGN_A],
        "profile": [PROFILE_A],
        "show-and-sell": [EVENT_A],
        "order": [ORDER_A],
    }


def _delete_from(store: dict[str, str], token: str):
    def action():
        store.pop(token, None)
        return None

    return action


def test_domain_order_is_the_work_order_enumeration():
    assert CLEANUP_DOMAIN_ORDER == (
        "artifacts",
        "obligations",
        "finalization",
        "sales",
        "signups",
        "work",
        "slots",
        "events",
        "orders",
        "custody",
        "movements",
        "on_order",
        "memberships",
        "campaigns",
        "catalogs",
        "qr_methods",
        "qr_objects",
        "invites",
        "unit_campaigns",
        "units",
        "grants",
        "seller_profiles",
    )
    assert is_cleanup_domain("movements")
    assert not is_cleanup_domain("widgets")
    assert [domain_rank(domain) for domain in CLEANUP_DOMAIN_ORDER] == list(range(len(CLEANUP_DOMAIN_ORDER)))
    with pytest.raises(ScenarioCleanupError, match="not a cleanup domain"):
        domain_rank("widgets")


def test_steps_run_in_dependency_order_whatever_the_registration_order():
    trace: list[str] = []
    cleanup = ScenarioCleanup(data_id=DATA_ID, lane_id="L01", bound_tokens=_bound_tokens())
    cleanup.register(
        domain="seller_profiles", token=f"profile={PROFILE_A}", action=lambda: trace.append("seller_profiles")
    )
    cleanup.register(domain="events", token=f"show-and-sell={EVENT_A}", action=lambda: trace.append("events"))
    cleanup.register(domain="obligations", token=f"order={ORDER_A}", action=lambda: trace.append("obligations"))
    cleanup.register(domain="qr_methods", token=f"unit={UNIT_A}", action=lambda: trace.append("qr_methods"))
    outcome = cleanup.run()
    assert trace == ["obligations", "events", "qr_methods", "seller_profiles"]
    assert [record["domain"] for record in outcome.steps] == trace
    assert outcome.verdict == stage2.CLEANUP_OBSERVED


@pytest.mark.parametrize("failing", range(len(FAILURE_DOMAINS)))
def test_failure_at_each_step_is_a_verdict_and_the_rest_still_run(tmp_path, failing):
    trace: list[str] = []
    cleanup = ScenarioCleanup(
        data_id=DATA_ID,
        lane_id="L01",
        bound_tokens={"unit": list(FAILURE_UNITS)},
        evidence_dir=tmp_path,
    )
    for index, domain in enumerate(FAILURE_DOMAINS):

        def action(index=index, domain=domain):
            trace.append(domain)
            if index == failing:
                raise RuntimeError(f"step {index} failed")
            return None

        cleanup.register(
            domain=domain,
            token=f"unit={FAILURE_UNITS[index]}",
            action=action,
            acceptance=f"§9.2.1/{domain}",
        )
    outcome = cleanup.run()
    assert trace == list(FAILURE_DOMAINS)
    failed = [record for record in outcome.steps if record["result"] == stage2.CLEANUP_FAILED]
    assert len(failed) == 1
    assert failed[0]["domain"] == FAILURE_DOMAINS[failing]
    assert f"RuntimeError: step {failing} failed" in failed[0]["error"]
    assert outcome.verdict == stage2.CLEANUP_FAILED
    record = read_cleanup_record(Path(outcome.record_path))
    assert len(record["steps"]) == len(FAILURE_DOMAINS)
    assert [step["domain"] for step in record["steps"]] == list(FAILURE_DOMAINS)
    with pytest.raises(stage2.StageTwoCleanupError):
        cleanup.assert_clean(outcome)


def test_a_blocked_step_is_a_verdict_that_strict_mode_counts():
    cleanup = ScenarioCleanup(data_id=DATA_ID, lane_id="L01", bound_tokens={"show-and-sell": [EVENT_A]})

    def blocked():
        raise stage2.CleanupBlocked("the deployed build answers no delete endpoint")

    cleanup.register(domain="events", token=f"show-and-sell={EVENT_A}", action=blocked)
    outcome = cleanup.run()
    blocked_rows = [record for record in outcome.steps if record["result"] == stage2.CLEANUP_BLOCKED]
    assert len(blocked_rows) == 1
    assert "CleanupBlocked: the deployed build answers no delete endpoint" in blocked_rows[0]["error"]
    assert cleanup_verdict([stage2.CLEANUP_BLOCKED]) == stage2.CLEANUP_OBSERVED
    assert cleanup_verdict([stage2.CLEANUP_BLOCKED], strict=True) == stage2.CLEANUP_BLOCKED
    assert cleanup_verdict([stage2.CLEANUP_FAILED, stage2.CLEANUP_BLOCKED]) == stage2.CLEANUP_FAILED


def test_residue_probe_reports_a_clean_lane(tmp_path):
    store = {f"unit={UNIT_A}": "own row", f"unit={UNIT_B}": "own row"}
    cleanup = ScenarioCleanup(
        data_id=DATA_ID,
        lane_id="L01",
        bound_tokens={"unit": [UNIT_A, UNIT_B]},
        evidence_dir=tmp_path,
        residue_probe=lambda: tuple(sorted(store)),
    )
    cleanup.register(domain="units", token=f"unit={UNIT_A}", action=_delete_from(store, f"unit={UNIT_A}"))
    cleanup.register(domain="units", token=f"unit={UNIT_B}", action=_delete_from(store, f"unit={UNIT_B}"))
    outcome = cleanup.run()
    assert store == {}
    assert outcome.residue == ()
    assert outcome.verdict == stage2.CLEANUP_OBSERVED
    assert any(
        row["result"] == stage2.CLEANUP_OBSERVED and "reads this lane back clean" in row["summary"]
        for row in outcome.rows
    )
    cleanup.assert_clean(outcome)


def test_residue_that_survives_a_failed_step_fails_the_run(tmp_path):
    store = {f"unit={UNIT_A}": "own row", f"unit={UNIT_B}": "own row"}
    cleanup = ScenarioCleanup(
        data_id=DATA_ID,
        lane_id="L01",
        bound_tokens={"unit": [UNIT_A, UNIT_B]},
        evidence_dir=tmp_path,
        residue_probe=lambda: tuple(sorted(store)),
    )
    cleanup.register(domain="units", token=f"unit={UNIT_A}", action=_delete_from(store, f"unit={UNIT_A}"))
    cleanup.register(
        domain="units", token=f"unit={UNIT_B}", action=lambda: (_ for _ in ()).throw(RuntimeError("denied"))
    )
    outcome = cleanup.run()
    assert outcome.residue == (f"unit={UNIT_B}",)
    assert outcome.verdict == stage2.CLEANUP_FAILED
    residue_rows = [row for row in outcome.rows if row["acceptance"] == "§9.2.1 residue"]
    assert len(residue_rows) == 1
    assert residue_rows[0]["result"] == stage2.CLEANUP_FAILED
    assert f"unit={UNIT_B}" in residue_rows[0]["summary"]
    with pytest.raises(stage2.StageTwoCleanupError):
        cleanup.assert_clean(outcome)


def test_a_residue_probe_that_raises_fails_closed(tmp_path):
    store = {f"unit={UNIT_A}": "own row"}
    cleanup = ScenarioCleanup(
        data_id=DATA_ID,
        lane_id="L01",
        bound_tokens={"unit": [UNIT_A]},
        evidence_dir=tmp_path,
    )
    cleanup.register(domain="units", token=f"unit={UNIT_A}", action=_delete_from(store, f"unit={UNIT_A}"))

    def bad_probe():
        raise OSError("scan denied")

    outcome = cleanup.run(residue_probe=bad_probe)
    assert outcome.residue is None
    assert "OSError" in outcome.residue_error
    assert outcome.verdict == stage2.CLEANUP_FAILED
    assert any(
        row["result"] == stage2.CLEANUP_FAILED and "residue probe failed" in row["summary"] for row in outcome.rows
    )


def test_the_cleanup_record_is_written_and_other_evidence_is_retained(tmp_path):
    evidence = tmp_path / "artifacts"
    evidence.mkdir()
    journey = evidence / "journey.json"
    journey.write_text('{"step": 1}')
    cleanup = ScenarioCleanup(
        data_id=DATA_ID,
        lane_id="L01",
        bound_tokens={"unit": [UNIT_A]},
        evidence_dir=evidence,
        now=lambda: 1700000123.0,
    )
    cleanup.register(domain="units", token=f"unit={UNIT_A}", action=lambda: None, summary="remove the lane's Unit")
    with cleanup:
        pass
    assert cleanup.outcome is not None
    record_path = evidence / "cleanup-record.json"
    assert record_path.is_file()
    record = read_cleanup_record(record_path)
    assert record["data_id"] == DATA_ID
    assert record["scenario_id"] == "SS-SM-01"
    assert record["started_at"] == datetime.fromtimestamp(1700000123.0, tz=timezone.utc).isoformat()
    assert record["verdict"] == stage2.CLEANUP_OBSERVED
    assert record["steps"][0]["domain"] == "units"
    assert record["steps"][0]["result"] == stage2.CLEANUP_OBSERVED
    assert journey.read_text() == '{"step": 1}'


def test_the_record_survives_a_scenario_that_raised(tmp_path):
    store = {f"unit={UNIT_A}": "own row"}
    cleanup = ScenarioCleanup(
        data_id=DATA_ID,
        lane_id="L01",
        bound_tokens={"unit": [UNIT_A]},
        evidence_dir=tmp_path,
    )
    cleanup.register(domain="units", token=f"unit={UNIT_A}", action=_delete_from(store, f"unit={UNIT_A}"))
    with pytest.raises(RuntimeError, match="boom"):
        with cleanup:
            raise RuntimeError("boom")
    assert store == {}
    record = read_cleanup_record(tmp_path / "cleanup-record.json")
    assert record["scenario_error"] == "RuntimeError: boom"
    assert record["verdict"] == stage2.CLEANUP_OBSERVED
    assert cleanup.outcome.record_path == str(tmp_path / "cleanup-record.json")


def test_without_an_evidence_dir_the_run_still_verdicts():
    cleanup = ScenarioCleanup(data_id=DATA_ID, lane_id="L01", bound_tokens={"unit": [UNIT_A]})
    cleanup.register(domain="units", token=f"unit={UNIT_A}", action=lambda: None)
    outcome = cleanup.run()
    assert outcome.record_path is None
    assert outcome.record_error == ""
    assert outcome.verdict == stage2.CLEANUP_OBSERVED


def test_an_empty_cleanup_is_clean():
    cleanup = ScenarioCleanup(data_id=DATA_ID, lane_id="L01")
    outcome = cleanup.run()
    assert outcome.steps == ()
    assert outcome.verdict == stage2.CLEANUP_OBSERVED
    cleanup.assert_clean(outcome)


def test_another_lanes_row_is_refused_and_survives(tmp_path):
    store = {f"unit={UNIT_A}": "own row", f"unit={FOREIGN_UNIT}": "another lane's canary"}
    cleanup = ScenarioCleanup(
        data_id=DATA_ID,
        lane_id="L01",
        bound_tokens={"unit": [UNIT_A]},
        evidence_dir=tmp_path,
    )
    cleanup.register(domain="units", token=f"unit={UNIT_A}", action=_delete_from(store, f"unit={UNIT_A}"))
    cleanup.register(domain="units", token=f"unit={FOREIGN_UNIT}", action=_delete_from(store, f"unit={FOREIGN_UNIT}"))
    outcome = cleanup.run()
    assert f"unit={FOREIGN_UNIT}" in store
    assert f"unit={UNIT_A}" not in store
    refused = [record for record in outcome.steps if "not this lane" in record["summary"]]
    assert len(refused) == 1
    assert refused[0]["result"] == stage2.CLEANUP_OBSERVED
    assert outcome.verdict == stage2.CLEANUP_OBSERVED
    record = read_cleanup_record(tmp_path / "cleanup-record.json")
    assert any("not this lane" in step["summary"] for step in record["steps"])


def test_a_moved_canary_fails_the_run():
    cleanup = ScenarioCleanup(data_id=DATA_ID, lane_id="L01", bound_tokens={"unit": [UNIT_A]})
    cleanup.register(domain="units", token=f"unit={UNIT_A}", action=lambda: None)
    outcome = cleanup.run(canary_check=lambda: False)
    assert outcome.canary == "moved"
    assert outcome.verdict == stage2.CLEANUP_FAILED
    assert any(row["result"] == stage2.CLEANUP_FAILED and "canary" in row["summary"] for row in outcome.rows)


def test_a_canary_check_that_cannot_read_fails_closed():
    cleanup = ScenarioCleanup(data_id=DATA_ID, lane_id="L01", bound_tokens={"unit": [UNIT_A]})
    cleanup.register(domain="units", token=f"unit={UNIT_A}", action=lambda: None)

    def bad_check():
        raise OSError("denied")

    outcome = cleanup.run(canary_check=bad_check)
    assert outcome.canary.startswith("unproven")
    assert outcome.verdict == stage2.CLEANUP_FAILED


def test_data_id_tokens_are_attributed_to_this_run_only():
    trace: list[str] = []
    cleanup = ScenarioCleanup(data_id=DATA_ID, lane_id="L01")
    cleanup.register(domain="artifacts", token=f"data-id={DATA_ID}", action=lambda: trace.append("own"))
    cleanup.register(domain="artifacts", token=f"data-id=Denver-{DATA_ID}", action=lambda: trace.append("city"))
    cleanup.register(domain="artifacts", token=f"data-id={OTHER_DATA_ID}", action=lambda: trace.append("foreign"))
    outcome = cleanup.run()
    assert trace == ["own", "city"]
    refused = [record for record in outcome.steps if "not this lane" in record["summary"]]
    assert len(refused) == 1


def test_token_parsing_covers_the_sweep_vocabulary():
    assert parse_cleanup_token(f"unit={UNIT_A}") == ("unit", UNIT_A)
    assert parse_cleanup_token(f"data-id={DATA_ID}") == ("data-id", DATA_ID)
    assert parse_cleanup_token(f"order={ORDER_A}") == ("order", ORDER_A)
    assert parse_cleanup_token("join-code=ABCD1234EFGH5678") == ("join-code", "ABCD1234EFGH5678")
    assert parse_cleanup_token("idem=lane-0001-marker") == ("idem", "lane-0001-marker")
    with pytest.raises(ScenarioCleanupError, match="names its kind"):
        parse_cleanup_token("unit")
    with pytest.raises(ScenarioCleanupError, match="sweep shape"):
        parse_cleanup_token("profile=not-a-uuid")


def test_registration_refuses_bad_input():
    cleanup = ScenarioCleanup(data_id=DATA_ID, lane_id="L01", bound_tokens={"unit": [UNIT_A]})
    with pytest.raises(ScenarioCleanupError, match="not a cleanup domain"):
        cleanup.register(domain="widgets", token=f"unit={UNIT_A}", action=lambda: None)
    with pytest.raises(ScenarioCleanupError, match="unknown token kind"):
        cleanup.register(domain="units", token="widget=abc", action=lambda: None)
    with pytest.raises(ScenarioCleanupError, match="sweep shape"):
        cleanup.register(domain="units", token=f"unit={UNIT_A[:-2]}", action=lambda: None)
    with pytest.raises(ScenarioCleanupError, match="callable action"):
        cleanup.register(domain="units", token=f"unit={UNIT_A}", action="delete")


def test_construction_refuses_a_bad_data_id_or_lane():
    with pytest.raises(ScenarioCleanupError, match="DATA_ID"):
        ScenarioCleanup(data_id="not-a-data-id")
    with pytest.raises(ScenarioCleanupError, match="lane id"):
        ScenarioCleanup(data_id=DATA_ID, lane_id="lane1")
    with pytest.raises(ScenarioCleanupError, match="unknown token kind"):
        ScenarioCleanup(data_id=DATA_ID, bound_tokens={"widget": ["x"]})


def test_a_bare_string_is_refused_as_bound_tokens():
    # A bare string is iterable: tuple() over it would register each character
    # as its own token, silently scoping the plan wrong.
    with pytest.raises(ScenarioCleanupError, match="not a bare string"):
        ScenarioCleanup(data_id=DATA_ID, bound_tokens={"unit": UNIT_A})


def test_display_data_id_tokens_must_carry_a_real_data_id():
    # The <City>-<DATA_ID> display name is this run's data; an arbitrary
    # hyphen-separated prefix is not, and must not parse as a data-id token.
    assert parse_cleanup_token(f"data-id=Denver-{DATA_ID}") == ("data-id", f"Denver-{DATA_ID}")
    with pytest.raises(ScenarioCleanupError, match="display name"):
        parse_cleanup_token("data-id=Foo-Bar-Baz")
    with pytest.raises(ScenarioCleanupError, match="display name"):
        parse_cleanup_token("data-id=Denver-2026-Fall")
    with pytest.raises(ScenarioCleanupError, match="display name"):
        parse_cleanup_token("data-id=Denver")


def test_a_receipt_write_failure_fails_the_run(tmp_path):
    # The rows read observed but the receipt could not be written: the run has
    # no evidence an audit reads, so assert_clean fails on the record error.
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory")
    cleanup = ScenarioCleanup(data_id=DATA_ID, lane_id="L01", evidence_dir=blocker / "evidence")
    cleanup.register(domain="units", token=f"unit={UNIT_A}", action=lambda: None)
    outcome = cleanup.run()
    assert outcome.verdict == stage2.CLEANUP_OBSERVED
    assert outcome.record_path is None
    assert outcome.record_error != ""
    with pytest.raises(stage2.StageTwoCleanupError, match="receipt could not be written"):
        cleanup.assert_clean(outcome)


def test_bind_scopes_a_row_the_runner_discovers_mid_flight():
    trace: list[str] = []
    cleanup = ScenarioCleanup(data_id=DATA_ID, lane_id="L01", bound_tokens={"unit": [UNIT_B]})
    # The runner learns a second Unit id mid-flight and binds it alongside the
    # constructor's; both are this run's rows and both are removed.
    cleanup.bind("unit", [UNIT_A])
    cleanup.register(domain="units", token=f"unit={UNIT_A}", action=lambda: trace.append("unit"))
    cleanup.register(domain="units", token=f"unit={UNIT_B}", action=lambda: trace.append("unit-b"))
    outcome = cleanup.run()
    assert trace == ["unit", "unit-b"]
    assert outcome.verdict == stage2.CLEANUP_OBSERVED


def test_bind_refuses_an_unknown_kind_or_a_bare_string():
    cleanup = ScenarioCleanup(data_id=DATA_ID, lane_id="L01")
    with pytest.raises(ScenarioCleanupError, match="unknown token kind"):
        cleanup.bind("widget", [UNIT_A])
    with pytest.raises(ScenarioCleanupError, match="not a bare string"):
        cleanup.bind("unit", UNIT_A)
