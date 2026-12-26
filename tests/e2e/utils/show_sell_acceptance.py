"""The §9.3.1 acceptance scheduling harness: the seventeen named scenarios
across the initial four lanes (WORK-194).

The smoke test plan (``SHOW_AND_SELL_SMOKE_TEST_PLAN.md`` §1.2, §4, §6) names
seventeen acceptance scenarios — ``SS-SM-01`` through ``SS-SM-11`` browser
walkthroughs and ``SS-API-01`` through ``SS-API-06`` live-GraphQL checks —
that must run as independent scenarios, each on its own leased lane with a
fresh ``DATA_ID``, each reaching its persisted/audit expectations before
cleanup, each retaining its traces and artifacts, and each returning its
lane only after its own cleanup completes.

This module is that scheduling mechanism. It does not carry the scenario
bodies: the §9.3.2–§9.3.4 execution orders and the live QA run supply them
as runners against the deployed stack. What ships here is the contract the
runners are held to and the proof the run enforces it:

- **The registry.** ``ACCEPTANCE_SCENARIO_IDS`` is the seventeen IDs, in
  plan order, validated at import. A plan missing one runner — or carrying
  one the plan never named — is refused before a lane is leased.
- **The audit contract.** A scenario reaches its expectations when it
  returns a ``ScenarioAudit`` naming every expectation it observed; an
  empty, mismatched, or absent audit fails the scenario. The lane still
  returns clean when its cleanup passed: a scenario that asserted nothing
  dirtied nothing.
- **Cleanup before the lane returns.** Each attempt's rows are registered
  into a ``ScenarioCleanup`` (Stage 9.2) as the runner writes them — the
  runner binds each product-assigned id it writes (``cleanup.bind``) so the
  step is scoped to this run — and the scheduler's cleanup hook runs it and
  asserts the receipt before the lease is released, so a failed cleanup
  quarantines the lane instead of returning it.
- **Retained artifacts.** Every executed attempt writes an
  ``acceptance-record.json`` into its own artifact directory at the write
  site — the inventory a QA audit reads back, never rebuilt by reading
  code. A scheduled scenario with no record fails the run.
- **Independence.** Every attempt runs under a fresh ``DATA_ID``; the
  summary proves each scenario ran under its own, with no sharing.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tests.e2e.utils.show_sell_cleanup import ScenarioCleanup
from tests.e2e.utils.show_sell_lane_ids import (
    DEFAULT_WORKERS,
    SCENARIO_ID_PATTERN,
    generate_run_id,
    parse_data_id,
)
from tests.e2e.utils.show_sell_lane_leases import LaneLeaseManager
from tests.e2e.utils.show_sell_lane_provisioning import LanePool
from tests.e2e.utils.show_sell_lane_scheduler import (
    LaneScheduler,
    LaneWorkerResources,
    ScheduledScenario,
    SchedulerSummary,
)

__all__ = [
    "ACCEPTANCE_SCENARIO_IDS",
    "AcceptanceAudit",
    "AcceptanceAuditIncomplete",
    "AcceptanceContractError",
    "AcceptancePlan",
    "AcceptanceRecordRecorder",
    "AcceptanceRunSummary",
    "AcceptanceScenarioRow",
    "SCENARIO_SOURCES",
    "ScenarioExpectation",
    "build_acceptance_plan",
    "run_acceptance_suite",
    "summarize_run",
]

_SSM_IDS: tuple[str, ...] = tuple(f"SS-SM-{index:02d}" for index in range(1, 12))
_API_IDS: tuple[str, ...] = tuple(f"SS-API-{index:02d}" for index in range(1, 7))

# The seventeen acceptance scenarios, in plan order: the eleven browser
# walkthroughs (§5) then the six live-GraphQL checks (§6).
ACCEPTANCE_SCENARIO_IDS: tuple[str, ...] = _SSM_IDS + _API_IDS

# Traceability: every scheduled scenario names its smoke-plan section.
SCENARIO_SOURCES: Mapping[str, str] = {
    **{sid: f"SHOW_AND_SELL_SMOKE_TEST_PLAN.md §5 {sid}" for sid in _SSM_IDS},
    **{sid: f"SHOW_AND_SELL_SMOKE_TEST_PLAN.md §6 {sid}" for sid in _API_IDS},
}

_EXPECTATION_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")

_RECORD_SCHEMA = "show-sell-acceptance-record/1"
_RECORD_NAME = "acceptance-record.json"


class AcceptanceContractError(ValueError): ...


class AcceptanceAuditIncomplete(AcceptanceContractError): ...


@dataclass(frozen=True)
class ScenarioExpectation:
    """One persisted/audit expectation a scenario observed, with its evidence."""

    name: str
    observed: str

    def __post_init__(self) -> None:
        if _EXPECTATION_NAME_PATTERN.fullmatch(self.name) is None:
            raise AcceptanceContractError(
                f"expectation {self.name!r}: a name must be lower_snake_case, e.g. unit_ids_persisted"
            )
        if not self.observed.strip():
            raise AcceptanceContractError(f"expectation {self.name!r}: an observed value is required")


@dataclass(frozen=True)
class AcceptanceAudit:
    """A scenario's reached expectations: the persisted/audit contract's receipt.

    A scenario reaches its expectations by returning an audit that names at
    least one expectation, each with a non-empty observed value. The audit is
    checked against the scheduled scenario id before the attempt counts as
    delivered.
    """

    scenario_id: str
    expectations: tuple[ScenarioExpectation, ...]

    @property
    def complete(self) -> bool:
        return bool(self.expectations)

    def as_payload(self) -> dict[str, Any]:
        return {
            "complete": self.complete,
            "expectations": [{"name": item.name, "observed": item.observed} for item in self.expectations],
        }


def _validate_registry() -> None:
    if len(ACCEPTANCE_SCENARIO_IDS) != 17:
        raise AcceptanceContractError(f"the registry holds {len(ACCEPTANCE_SCENARIO_IDS)} scenarios; §9.3.1 names 17")
    seen: set[str] = set()
    for sid in ACCEPTANCE_SCENARIO_IDS:
        if SCENARIO_ID_PATTERN.fullmatch(sid) is None:
            raise AcceptanceContractError(f"scenario id {sid!r} does not match the SCENARIO_ID vocabulary")
        if sid in seen:
            raise AcceptanceContractError(f"duplicate scenario id in the registry: {sid}")
        seen.add(sid)
    if set(SCENARIO_SOURCES) != seen:
        raise AcceptanceContractError("SCENARIO_SOURCES does not cover exactly the registered scenarios")


_validate_registry()


class _AttemptCleanupRegistry:
    """The per-attempt cleanup plans, keyed by the attempt's unique DATA_ID."""

    def __init__(self) -> None:
        self._plans: dict[str, ScenarioCleanup] = {}
        self._lock = threading.Lock()

    def put(self, data_id: str, cleanup: ScenarioCleanup) -> None:
        with self._lock:
            self._plans[data_id] = cleanup

    def pop(self, data_id: str) -> ScenarioCleanup | None:
        with self._lock:
            return self._plans.pop(data_id, None)


class AcceptanceRecordRecorder:
    """The write-site inventory of what this run retained: one record per attempt.

    Every executed attempt writes its record as it finishes — at the write
    site, never rebuilt by reading code later — and the run summary checks
    the inventory against the scheduled scenarios: a scenario with no record
    retained never ran to a reportable state, and the run fails.
    """

    def __init__(self) -> None:
        self._written: list[tuple[str, Path]] = []
        self._lock = threading.Lock()

    def record(
        self,
        *,
        scenario_id: str,
        run_id: str,
        lane_id: str,
        attempt_id: str,
        data_id: str,
        artifact_dir: Path,
        audit: AcceptanceAudit | None,
        error: str,
    ) -> Path:
        payload: dict[str, Any] = {
            "schema": _RECORD_SCHEMA,
            "scenario_id": scenario_id,
            "run_id": run_id,
            "lane_id": lane_id,
            "attempt_id": attempt_id,
            "data_id": data_id,
            "artifact_dir": str(artifact_dir),
            "audit": None if audit is None else audit.as_payload(),
            "error": error,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        target = Path(artifact_dir) / _RECORD_NAME
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        with self._lock:
            self._written.append((scenario_id, target))
        return target

    def written(self) -> tuple[tuple[str, Path], ...]:
        with self._lock:
            return tuple(self._written)

    def missing(self, expected: Sequence[str]) -> tuple[str, ...]:
        recorded = {scenario_id for scenario_id, _ in self.written()}
        return tuple(sid for sid in expected if sid not in recorded)


@dataclass(frozen=True)
class AcceptancePlan:
    """The scheduled scenarios plus the hooks that hold them to the contract."""

    scenarios: tuple[ScheduledScenario[AcceptanceAudit], ...]
    cleanup_fn: Callable[[LaneWorkerResources], bool]
    recorder: AcceptanceRecordRecorder


ScenarioRunner = Callable[[LaneWorkerResources, ScenarioCleanup], AcceptanceAudit]


def _verify_audit(scenario_id: str, audit: object) -> None:
    if not isinstance(audit, AcceptanceAudit):
        raise AcceptanceAuditIncomplete(f"scenario {scenario_id}: no audit returned; expectations unreached")
    if audit.scenario_id != scenario_id:
        raise AcceptanceAuditIncomplete(
            f"scenario {scenario_id}: audit carries scenario_id {audit.scenario_id!r}; the attempt is not this scenario's"
        )
    if not audit.complete:
        raise AcceptanceAuditIncomplete(f"scenario {scenario_id}: audit names no expectation; nothing was proven")


def build_acceptance_plan(
    runners: Mapping[str, ScenarioRunner],
    *,
    max_retries: int = 0,
    canary_check_factory: Callable[[LaneWorkerResources], Callable[[], bool]] | None = None,
    residue_probe_factory: Callable[[LaneWorkerResources], Callable[[], Sequence[str]]] | None = None,
) -> AcceptancePlan:
    """Schedule the seventeen named scenarios, each held to the acceptance contract.

    ``runners`` maps a scenario id to the body that runs it: it receives the
    attempt's lane resources and the attempt's ``ScenarioCleanup`` (rows are
    registered into it as they are written) and returns the
    ``AcceptanceAudit`` of the expectations it reached. Every registered
    scenario must have exactly one runner; a missing or unknown runner is
    refused before any lane is leased.
    """
    missing = tuple(sid for sid in ACCEPTANCE_SCENARIO_IDS if sid not in runners)
    unknown = tuple(sid for sid in runners if sid not in set(ACCEPTANCE_SCENARIO_IDS))
    if missing:
        raise AcceptanceContractError(f"no runner for scheduled scenarios: {', '.join(missing)}")
    if unknown:
        raise AcceptanceContractError(f"runners the plan never names: {', '.join(unknown)}")
    if isinstance(max_retries, bool) or not isinstance(max_retries, int) or max_retries < 0:
        raise AcceptanceContractError(f"max_retries must be a non-negative int, got {max_retries!r}")
    for sid, runner in runners.items():
        if not callable(runner):
            raise AcceptanceContractError(f"runner for {sid!r} is not callable")

    registry = _AttemptCleanupRegistry()
    recorder = AcceptanceRecordRecorder()
    scheduled: list[ScheduledScenario[AcceptanceAudit]] = []
    for sid in ACCEPTANCE_SCENARIO_IDS:
        runner = runners[sid]

        def scenario_fn(
            resources: LaneWorkerResources, *, sid: str = sid, runner: ScenarioRunner = runner
        ) -> AcceptanceAudit:
            cleanup = ScenarioCleanup(
                data_id=resources.data_id,
                lane_id=resources.lane_id,
                evidence_dir=resources.artifact_dir,
                canary_check=canary_check_factory(resources) if canary_check_factory is not None else None,
                residue_probe=residue_probe_factory(resources) if residue_probe_factory is not None else None,
            )
            registry.put(resources.data_id, cleanup)
            audit: AcceptanceAudit | None = None
            error = ""
            try:
                audit = runner(resources, cleanup)
                _verify_audit(sid, audit)
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                raise
            finally:
                recorder.record(
                    scenario_id=sid,
                    run_id=resources.context.run_id,
                    lane_id=resources.lane_id,
                    attempt_id=resources.context.attempt_id,
                    data_id=resources.data_id,
                    artifact_dir=resources.artifact_dir,
                    audit=audit,
                    error=error,
                )
            assert audit is not None
            return audit

        scheduled.append(ScheduledScenario(sid, scenario_fn, max_retries))

    def cleanup_fn(resources: LaneWorkerResources) -> bool:
        cleanup = registry.pop(resources.data_id)
        if cleanup is None:
            # The attempt never reached cleanup registration: its lane state
            # is unproven, so the lease fails closed rather than return.
            return False
        outcome = cleanup.run()
        # The receipt is part of the verdict: rows observed but no receipt
        # written (record_error) fails here, and the scheduler quarantines.
        cleanup.assert_clean(outcome)
        return True

    return AcceptancePlan(scenarios=tuple(scheduled), cleanup_fn=cleanup_fn, recorder=recorder)


@dataclass(frozen=True)
class AcceptanceScenarioRow:
    """One scheduled scenario's delivered-or-not report, joined from the run."""

    scenario_id: str
    data_id: str
    lane_id: str
    attempt_id: str
    ok: bool
    cleanup_ok: bool
    attempts: int
    quarantined: bool
    audit_complete: bool | None
    record_path: str | None
    record_identity_matches: bool
    error: str


@dataclass(frozen=True)
class AcceptanceRunSummary:
    """The run's verdict: every named scenario scheduled, proven, and clean.

    ``passed`` holds only when every one of the seventeen scenarios ran,
    reached its expectations, retained a matching record, and returned its
    lane after a clean cleanup — with no quarantine and no shared DATA_ID.
    ``records`` is the run's write-site inventory: every record this run
    wrote, handed in with the verdict, never rebuilt by reading code later.
    """

    rows: tuple[AcceptanceScenarioRow, ...]
    problems: tuple[str, ...]
    passed: bool
    missing_records: tuple[str, ...]
    records: tuple[tuple[str, Path], ...]
    distinct_lanes_used: tuple[str, ...]
    quarantined_lanes: tuple[str, ...]
    max_concurrent_workers: int
    serial_mode: bool

    def failures(self) -> tuple[str, ...]:
        return tuple(row.scenario_id for row in self.rows if not row.ok)


def _read_record(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError, OSError:
        return None


def summarize_run(summary: SchedulerSummary, recorder: AcceptanceRecordRecorder) -> AcceptanceRunSummary:
    """Join the scheduler's results with the retained records into one verdict."""
    problems: list[str] = []
    rows: list[AcceptanceScenarioRow] = []
    seen_data_ids: set[str] = set()

    for result in summary.results:
        record_path = result.artifact_dir / _RECORD_NAME
        record = _read_record(record_path)
        identity_matches = record is not None and all(
            record.get(key) == value
            for key, value in (
                ("scenario_id", result.scenario_id),
                ("data_id", result.data_id),
                ("attempt_id", result.attempt_id),
            )
        )
        audit = record.get("audit") if record is not None else None
        rows.append(
            AcceptanceScenarioRow(
                scenario_id=result.scenario_id,
                data_id=result.data_id,
                lane_id=result.lane_id,
                attempt_id=result.attempt_id,
                ok=result.ok,
                cleanup_ok=result.cleanup_ok,
                attempts=result.attempts,
                quarantined=result.quarantined,
                audit_complete=None if audit is None else bool(audit.get("complete")),
                record_path=str(record_path) if record is not None else None,
                record_identity_matches=identity_matches,
                error=result.error,
            )
        )
        if not result.ok:
            problems.append(f"{result.scenario_id}: scenario failed: {result.error}")
        if result.quarantined:
            problems.append(f"{result.scenario_id}: its lane was quarantined; the run is not clean")
        if record is None:
            problems.append(f"{result.scenario_id}: no acceptance record retained in {record_path}")
        elif not identity_matches:
            problems.append(f"{result.scenario_id}: the retained record does not match the attempt's identity")
        if result.data_id:
            if result.data_id in seen_data_ids:
                problems.append(f"{result.scenario_id}: DATA_ID {result.data_id!r} is shared with another scenario")
            else:
                seen_data_ids.add(result.data_id)
            try:
                parsed = parse_data_id(result.data_id)
            except ValueError:
                problems.append(f"{result.scenario_id}: DATA_ID {result.data_id!r} does not parse")
            else:
                if parsed.scenario_id != result.scenario_id:
                    problems.append(
                        f"{result.scenario_id}: ran under DATA_ID for scenario {parsed.scenario_id!r}; not independent"
                    )

    missing = recorder.missing(ACCEPTANCE_SCENARIO_IDS)
    for sid in missing:
        problems.append(f"{sid}: never ran to a reportable state; no record retained")
    if len(rows) != len(ACCEPTANCE_SCENARIO_IDS):
        problems.append(f"the run reported {len(rows)} results; §9.3.1 schedules {len(ACCEPTANCE_SCENARIO_IDS)}")

    return AcceptanceRunSummary(
        rows=tuple(rows),
        problems=tuple(problems),
        passed=not problems and not summary.quarantined_lanes,
        missing_records=missing,
        records=recorder.written(),
        distinct_lanes_used=summary.distinct_lanes_used,
        quarantined_lanes=summary.quarantined_lanes,
        max_concurrent_workers=summary.max_concurrent_workers,
        serial_mode=summary.serial_mode,
    )


def run_acceptance_suite(
    *,
    lease_manager: LaneLeaseManager,
    pool: LanePool,
    artifact_root: str | Path,
    runners: Mapping[str, ScenarioRunner],
    run_id: str | None = None,
    worker_count: int = DEFAULT_WORKERS,
    max_retries: int = 0,
    canary_check_factory: Callable[[LaneWorkerResources], Callable[[], bool]] | None = None,
    residue_probe_factory: Callable[[LaneWorkerResources], Callable[[], Sequence[str]]] | None = None,
) -> AcceptanceRunSummary:
    """Run the seventeen named scenarios across the initial four lanes.

    The suite starts at four workers — the plan's initial four lanes — and
    the worker count stays configurable, to be raised only on measured
    evidence. Every scenario is scheduled as an independent fresh-``DATA_ID``
    attempt; the cleanup hook returns each lane only after its own cleanup
    passed, and the summary is the run's verdict.
    """
    plan = build_acceptance_plan(
        runners,
        max_retries=max_retries,
        canary_check_factory=canary_check_factory,
        residue_probe_factory=residue_probe_factory,
    )
    scheduler = LaneScheduler(
        lease_manager=lease_manager,
        pool=pool,
        run_id=run_id if run_id is not None else generate_run_id(),
        artifact_root=Path(artifact_root),
        worker_count=worker_count,
        cleanup_fn=plan.cleanup_fn,
    )
    return summarize_run(scheduler.run(plan.scenarios), plan.recorder)
