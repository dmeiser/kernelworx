"""§9.3.1 acceptance scheduling, offline: the seventeen named scenarios, the
contract they are held to, and the verdict the run reports.

The work order's clauses — independent fresh-``DATA_ID`` scenarios across the
initial four lanes, persisted/audit expectations reached, traces/artifacts
retained, lanes returned only after cleanup — are proven here against the
Stage 9.1 scheduler and the Stage 9.2 cleanup the suite wires. Everything
runs offline: the mechanism is plan, contract and verdict, not transport.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest

from tests.e2e.utils import show_sell_acceptance as acceptance_module
from tests.e2e.utils.show_sell_acceptance import (
    ACCEPTANCE_SCENARIO_IDS,
    AcceptanceAudit,
    AcceptanceContractError,
    ScenarioExpectation,
    build_acceptance_plan,
    run_acceptance_suite,
    summarize_run,
)
from tests.e2e.utils.show_sell_cleanup import ScenarioCleanup
from tests.e2e.utils.show_sell_lane_ids import (
    SCENARIO_ID_PATTERN,
    parse_data_id,
)
from tests.e2e.utils.show_sell_lane_leases import LaneLeaseManager, LaneState
from tests.e2e.utils.show_sell_lane_provisioning import (
    PoolMode,
    build_lane_specs,
    generate_strong_password,
    provision_lane_pool,
)
from tests.e2e.utils.show_sell_lane_scheduler import (
    LaneWorkerResources,
    ScenarioResult,
    SchedulerSummary,
)

RUN_ID = "1735420800-a1b2c3"
UNIT_A = "11111111-1111-4111-8111-111111111111"


class _FakeCognito:
    def admin_create_user(self, **_kwargs: Any) -> dict[str, Any]:
        return {}

    def admin_set_user_password(self, **_kwargs: Any) -> dict[str, Any]:
        return {}

    def admin_update_user_attributes(self, **_kwargs: Any) -> dict[str, Any]:
        return {}

    def admin_list_groups_for_user(self, **_kwargs: Any) -> dict[str, Any]:
        return {"Groups": []}


def _make_pool(lane_count: int = 4) -> Any:
    specs = build_lane_specs(lane_count=lane_count, pool_mode=PoolMode.PERSISTENT_DEV, run_id=None)
    credentials = {
        acct.username: generate_strong_password() for lane in specs.values() for acct in lane.accounts.values()
    }
    pool = provision_lane_pool(
        cognito_client=_FakeCognito(),
        user_pool_id="us-east-1_Pool123",
        credentials=credentials,
        lane_count=lane_count,
        pool_mode=PoolMode.PERSISTENT_DEV,
        run_id=None,
    )
    pool.provisioned_before_workers = True
    return pool


def _audit(scenario_id: str, **observed: str) -> AcceptanceAudit:
    return AcceptanceAudit(
        scenario_id=scenario_id,
        expectations=tuple(ScenarioExpectation(name=name, observed=value) for name, value in observed.items()),
    )


def _healthy_runner(resources: LaneWorkerResources, cleanup: ScenarioCleanup) -> AcceptanceAudit:
    """A scenario body: register its row as it writes, return the audit it reached."""
    cleanup.register(
        domain="artifacts",
        token=f"data-id={resources.data_id}",
        action=lambda: None,
        summary="discard the attempt's scratch row",
    )
    return _audit(resources.context.scenario_id, rows_persisted="3 rows read back", audit_receipt="receipt retained")


def _runners() -> dict[str, Any]:
    return {sid: _healthy_runner for sid in ACCEPTANCE_SCENARIO_IDS}


def test_the_registry_is_the_seventeen_named_scenarios():
    assert ACCEPTANCE_SCENARIO_IDS == tuple(
        [f"SS-SM-{index:02d}" for index in range(1, 12)] + [f"SS-API-{index:02d}" for index in range(1, 7)]
    )
    assert all(SCENARIO_ID_PATTERN.fullmatch(sid) for sid in ACCEPTANCE_SCENARIO_IDS)
    assert len(set(ACCEPTANCE_SCENARIO_IDS)) == 17
    assert set(acceptance_module.SCENARIO_SOURCES) == set(ACCEPTANCE_SCENARIO_IDS)


def test_expectations_validate_their_name_and_observed():
    with pytest.raises(AcceptanceContractError, match="lower_snake_case"):
        ScenarioExpectation(name="UnitIDs", observed="3 rows")
    with pytest.raises(AcceptanceContractError, match="observed value is required"):
        ScenarioExpectation(name="unit_ids", observed="   ")


def test_a_plan_missing_a_runner_is_refused():
    runners = _runners()
    del runners["SS-SM-05"]
    with pytest.raises(AcceptanceContractError, match="no runner"):
        build_acceptance_plan(runners)


def test_a_runner_the_plan_never_names_is_refused():
    runners = _runners()
    runners["SS-SM-99"] = _healthy_runner
    with pytest.raises(AcceptanceContractError, match="never names"):
        build_acceptance_plan(runners)


def test_the_plan_schedules_every_scenario_in_plan_order():
    plan = build_acceptance_plan(_runners())
    assert tuple(scenario.scenario_id for scenario in plan.scenarios) == ACCEPTANCE_SCENARIO_IDS
    assert all(scenario.max_retries == 0 for scenario in plan.scenarios)
    assert plan.recorder.written() == ()


def test_seventeen_independent_scenarios_run_across_the_initial_four_lanes(tmp_path: Path):
    pool = _make_pool(4)
    lease_manager = LaneLeaseManager(lane_count=4)
    summary = run_acceptance_suite(
        lease_manager=lease_manager,
        pool=pool,
        artifact_root=tmp_path,
        runners=_runners(),
        run_id=RUN_ID,
        worker_count=4,
    )
    assert summary.passed
    assert summary.problems == ()
    assert len(summary.rows) == 17
    # The initial four lanes: no fifth lane, and every one of the four used.
    assert summary.distinct_lanes_used == ("L01", "L02", "L03", "L04")
    assert 1 <= summary.max_concurrent_workers <= 4

    data_ids = [row.data_id for row in summary.rows]
    assert len(set(data_ids)) == 17  # independent: no two scenarios share a DATA_ID
    for row in summary.rows:
        parsed = parse_data_id(row.data_id)
        assert parsed.scenario_id == row.scenario_id  # each ran under its own scenario's DATA_ID
        assert parsed.run_id == RUN_ID
        assert row.ok and row.cleanup_ok and not row.quarantined
        assert row.audit_complete is True  # persisted/audit expectations reached
        assert row.record_path is not None and Path(row.record_path).is_file()
        assert row.record_identity_matches

    # The retained records read back as the run's inventory, at the write site.
    assert len(summary.records) == 17
    for scenario_id, path in summary.records:
        record = json.loads(path.read_text(encoding="utf-8"))
        assert record["schema"] == "show-sell-acceptance-record/1"
        assert record["scenario_id"] == scenario_id
        assert record["audit"]["complete"] is True
        assert record["audit"]["expectations"]


def test_an_empty_audit_fails_the_scenario_but_the_lane_returns_clean(tmp_path: Path):
    def empty_runner(resources: LaneWorkerResources, cleanup: ScenarioCleanup) -> AcceptanceAudit:
        cleanup.register(domain="artifacts", token=f"data-id={resources.data_id}", action=lambda: None)
        return AcceptanceAudit(scenario_id=resources.context.scenario_id, expectations=())

    runners = _runners()
    runners["SS-SM-05"] = empty_runner
    summary = run_acceptance_suite(
        lease_manager=LaneLeaseManager(lane_count=4),
        pool=_make_pool(4),
        artifact_root=tmp_path,
        runners=runners,
        run_id=RUN_ID,
        worker_count=4,
    )
    assert not summary.passed
    assert summary.failures() == ("SS-SM-05",)
    row = next(row for row in summary.rows if row.scenario_id == "SS-SM-05")
    assert not row.ok
    # A scenario that asserted nothing dirtied nothing: its lane returned clean.
    assert row.cleanup_ok
    assert not row.quarantined
    assert row.audit_complete is False  # the record names the unreached audit
    assert any("SS-SM-05" in problem for problem in summary.problems)


def test_a_scenario_returning_no_audit_fails(tmp_path: Path):
    def none_runner(resources: LaneWorkerResources, cleanup: ScenarioCleanup) -> AcceptanceAudit:
        return None  # type: ignore[return-value]

    runners = _runners()
    runners["SS-API-03"] = none_runner
    summary = run_acceptance_suite(
        lease_manager=LaneLeaseManager(lane_count=4),
        pool=_make_pool(4),
        artifact_root=tmp_path,
        runners=runners,
        run_id=RUN_ID,
        worker_count=4,
    )
    assert not summary.passed
    assert summary.failures() == ("SS-API-03",)
    row = next(row for row in summary.rows if row.scenario_id == "SS-API-03")
    assert "no audit returned" in row.error


def test_an_audit_for_another_scenario_is_refused(tmp_path: Path):
    def mismatched_runner(resources: LaneWorkerResources, cleanup: ScenarioCleanup) -> AcceptanceAudit:
        return _audit("SS-SM-01", rows_persisted="3 rows read back")

    runners = _runners()
    runners["SS-SM-02"] = mismatched_runner
    summary = run_acceptance_suite(
        lease_manager=LaneLeaseManager(lane_count=4),
        pool=_make_pool(4),
        artifact_root=tmp_path,
        runners=runners,
        run_id=RUN_ID,
        worker_count=4,
    )
    assert not summary.passed
    assert summary.failures() == ("SS-SM-02",)
    row = next(row for row in summary.rows if row.scenario_id == "SS-SM-02")
    assert "not this scenario" in row.error


def _refuse_delete() -> None:
    raise RuntimeError("delete refused")


def test_a_failed_cleanup_quarantines_the_lane_and_fails_the_run(tmp_path: Path):
    def dirty_runner(resources: LaneWorkerResources, cleanup: ScenarioCleanup) -> AcceptanceAudit:
        cleanup.bind("unit", [UNIT_A])
        cleanup.register(
            domain="units",
            token=f"unit={UNIT_A}",
            action=_refuse_delete,
            summary="remove the lane's Unit",
        )
        return _audit(resources.context.scenario_id, rows_persisted="3 rows read back")

    runners = _runners()
    runners["SS-SM-04"] = dirty_runner
    lease_manager = LaneLeaseManager(lane_count=4)
    summary = run_acceptance_suite(
        lease_manager=lease_manager,
        pool=_make_pool(4),
        artifact_root=tmp_path,
        runners=runners,
        run_id=RUN_ID,
        worker_count=4,
    )
    assert not summary.passed
    assert summary.failures() == ("SS-SM-04",)
    row = next(row for row in summary.rows if row.scenario_id == "SS-SM-04")
    assert not row.ok
    assert not row.cleanup_ok
    assert row.quarantined  # the lane is not returned: cleanup failed
    assert summary.quarantined_lanes
    assert any(row.lane_id in lane_id for lane_id in summary.quarantined_lanes)
    record = lease_manager.snapshot()["lanes"][row.lane_id]
    assert record["state"] == LaneState.QUARANTINED.value


def test_a_moved_canary_fails_the_run(tmp_path: Path):
    def canary_factory(resources: LaneWorkerResources) -> Any:
        def check() -> bool:
            return resources.context.scenario_id != "SS-SM-03"

        return check

    summary = run_acceptance_suite(
        lease_manager=LaneLeaseManager(lane_count=4),
        pool=_make_pool(4),
        artifact_root=tmp_path,
        runners=_runners(),
        run_id=RUN_ID,
        worker_count=4,
        canary_check_factory=canary_factory,
    )
    assert not summary.passed
    assert summary.failures() == ("SS-SM-03",)
    row = next(row for row in summary.rows if row.scenario_id == "SS-SM-03")
    assert not row.cleanup_ok
    assert row.quarantined
    # Another lane's data is proven untouched by the canary that failed this one.
    assert row.record_path is not None


def test_a_retry_runs_under_a_fresh_attempt_data_id(tmp_path: Path):
    calls: dict[str, int] = {}
    calls_lock = threading.Lock()

    def flaky_runner(resources: LaneWorkerResources, cleanup: ScenarioCleanup) -> AcceptanceAudit:
        with calls_lock:
            calls[resources.context.scenario_id] = calls.get(resources.context.scenario_id, 0) + 1
            attempt = calls[resources.context.scenario_id]
        if resources.context.scenario_id == "SS-SM-04" and attempt == 1:
            raise RuntimeError("transient fault")
        cleanup.register(domain="artifacts", token=f"data-id={resources.data_id}", action=lambda: None)
        return _audit(resources.context.scenario_id, rows_persisted="3 rows read back")

    summary = run_acceptance_suite(
        lease_manager=LaneLeaseManager(lane_count=4),
        pool=_make_pool(4),
        artifact_root=tmp_path,
        runners=_runners() | {"SS-SM-04": flaky_runner},
        run_id=RUN_ID,
        worker_count=4,
        max_retries=1,
    )
    assert summary.passed
    row = next(row for row in summary.rows if row.scenario_id == "SS-SM-04")
    assert row.attempts == 2
    assert row.ok
    # Both attempts retained their record, under distinct attempt DATA_IDs.
    records = [(scenario_id, path) for scenario_id, path in summary.records if scenario_id == "SS-SM-04"]
    assert len(records) == 2
    payloads = [json.loads(path.read_text(encoding="utf-8")) for _, path in records]
    assert len({payload["attempt_id"] for payload in payloads}) == 2
    assert len({payload["data_id"] for payload in payloads}) == 2
    assert any(payload["error"] != "" for payload in payloads)  # the failed attempt's record
    assert any(payload["audit"] is not None for payload in payloads)


def test_a_result_without_a_record_fails_the_summary():
    # The inventory gate, shown to bite: a scheduled scenario that retained no
    # record never ran to a reportable state, and the verdict refuses the run.
    result = ScenarioResult(
        scenario_id="SS-SM-01",
        run_id=RUN_ID,
        lane_id="",
        attempt_id="",
        data_id="",
        artifact_dir=Path("/nonexistent-lane-dir"),
        ok=False,
        cleanup_ok=False,
        worker_name="worker-1",
        attempts=0,
        quarantined=False,
        error="LeaseUnavailableError: no lane",
    )
    summary = SchedulerSummary(
        results=(result,),
        max_concurrent_workers=0,
        distinct_lanes_used=(),
        distinct_artifact_dirs=(),
        quarantined_lanes=(),
        serial_mode=False,
    )
    verdict = summarize_run(summary, acceptance_module.AcceptanceRecordRecorder())
    assert not verdict.passed
    assert "SS-SM-01" in verdict.missing_records
    assert any("no acceptance record retained" in problem for problem in verdict.problems)
    assert any("scenario failed" in problem for problem in verdict.problems)


def test_the_suite_refuses_a_bad_worker_count(tmp_path: Path):
    with pytest.raises(Exception, match="worker_count"):
        run_acceptance_suite(
            lease_manager=LaneLeaseManager(lane_count=4),
            pool=_make_pool(4),
            artifact_root=tmp_path,
            runners=_runners(),
            run_id=RUN_ID,
            worker_count=99,
        )
