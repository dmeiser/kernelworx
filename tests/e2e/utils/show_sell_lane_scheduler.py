from __future__ import annotations

import re
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Generic, TypeVar

from tests.e2e.utils.show_sell_lane_ids import (
    DEFAULT_WORKERS,
    LANE_ID_PATTERN,
    MAX_LANES,
    ScenarioRunContext,
    make_scenario_context,
    parse_data_id,
)
from tests.e2e.utils.show_sell_lane_leases import (
    LaneLease,
    LaneLeaseManager,
    LeaseError,
)
from tests.e2e.utils.show_sell_lane_provisioning import (
    LaneApiSession,
    LanePool,
)

__all__ = [
    "DEFAULT_WORKERS",
    "MAX_LANES",
    "CrossLaneRequestError",
    "CrossLaneRequestGuard",
    "LaneScheduler",
    "LaneSchedulerConfig",
    "LaneWorkerResources",
    "ScheduledScenario",
    "ScenarioResult",
    "SharedPageError",
    "pytest_addoption",
    "pytest_configure",
    "resolve_scheduler_config",
]

T = TypeVar("T")


class CrossLaneRequestError(RuntimeError): ...


class SharedPageError(RuntimeError): ...


@dataclass(frozen=True)
class LaneSchedulerConfig:
    enabled: bool = False
    worker_count: int = 1
    max_lanes: int = MAX_LANES


class CrossLaneRequestGuard:
    def __init__(
        self,
        *,
        lane_id: str,
        data_id: str,
        allowed_emails: frozenset[str],
        all_pool_emails: frozenset[str],
    ) -> None:
        self.lane_id = lane_id
        self.data_id = data_id
        self.allowed_emails = allowed_emails
        self.all_pool_emails = all_pool_emails
        self.checked_requests: list[str] = []

    def check(self, payload_text: str) -> None:
        self.checked_requests.append(payload_text)
        for token in _extract_data_ids(payload_text):
            if token != self.data_id:
                raise CrossLaneRequestError(
                    f"lane {self.lane_id} attempted request carrying foreign DATA_ID {token!r} "
                    f"(expected {self.data_id!r})"
                )
        for email in self.all_pool_emails:
            if email not in self.allowed_emails and email in payload_text:
                raise CrossLaneRequestError(
                    f"lane {self.lane_id} attempted request referencing foreign lane identity {email!r}"
                )
        for token in _extract_lane_tokens(payload_text):
            if token != self.lane_id:
                raise CrossLaneRequestError(
                    f"lane {self.lane_id} attempted request targeting foreign lane token {token!r}"
                )


_EMBEDDED_DATA_ID_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])(\d{10}-[0-9a-f]{6}-[A-Z0-9]+(?:-[A-Z0-9]+)*-L\d{2,}-[0-9a-f]{8})(?![A-Za-z0-9-])"
)


def _extract_data_ids(text: str) -> tuple[str, ...]:
    found: list[str] = []
    for match in _EMBEDDED_DATA_ID_PATTERN.finditer(text):
        try:
            parsed = parse_data_id(match.group(1))
        except ValueError:
            continue
        found.append(parsed.data_id)
    return tuple(found)


def _extract_lane_tokens(text: str) -> tuple[str, ...]:
    found: list[str] = []
    for raw in text.replace('"', " ").replace("'", " ").replace("/", " ").replace("=", " ").split():
        cleaned = raw.strip(".,;:()[]{}")
        if LANE_ID_PATTERN.fullmatch(cleaned):
            found.append(cleaned)
    return tuple(found)


@dataclass
class LaneWorkerResources:
    worker_name: str
    lease: LaneLease
    context: ScenarioRunContext
    api_clients: dict[str, LaneApiSession]
    artifact_dir: Path
    request_guard: CrossLaneRequestGuard
    _browser: Any = field(default=None, repr=False)
    _context_factory: Callable[[Any, str, str], tuple[Any, Any]] | None = field(default=None, repr=False)
    _browser_contexts: dict[str, Any] = field(default_factory=dict, repr=False)
    _browser_pages: dict[str, Any] = field(default_factory=dict, repr=False)
    _seen_context_ids: set[int] = field(default_factory=set, repr=False)
    _seen_page_ids: set[int] = field(default_factory=set, repr=False)
    closed: bool = False

    def __post_init__(self) -> None:
        self.artifact_dir.mkdir(parents=True, exist_ok=True)
        (self.artifact_dir / "traces").mkdir(exist_ok=True)
        (self.artifact_dir / "screenshots").mkdir(exist_ok=True)
        (self.artifact_dir / "downloads").mkdir(exist_ok=True)

    @property
    def lane_id(self) -> str:
        return self.lease.lane_id

    @property
    def data_id(self) -> str:
        return self.context.data_id

    @property
    def browser_contexts(self) -> dict[str, Any]:
        return dict(self._browser_contexts)

    @property
    def browser_pages(self) -> dict[str, Any]:
        return dict(self._browser_pages)

    def open_identity_page(self, persona: str) -> tuple[Any, Any]:
        if persona in self._browser_pages:
            return self._browser_contexts[persona], self._browser_pages[persona]
        if self._context_factory is None:
            raise SharedPageError(f"no browser context factory configured for worker {self.worker_name}")
        ctx, page = self._context_factory(self._browser, persona, self.worker_name)
        if id(ctx) in self._seen_context_ids:
            raise SharedPageError(
                f"identity {persona!r} on lane {self.lane_id} received an already-used BrowserContext"
            )
        if id(page) in self._seen_page_ids:
            raise SharedPageError(f"identity {persona!r} on lane {self.lane_id} received a shared Page object")
        self._seen_context_ids.add(id(ctx))
        self._seen_page_ids.add(id(page))
        self._browser_contexts[persona] = ctx
        self._browser_pages[persona] = page
        return ctx, page

    def check_request(self, payload_text: str) -> None:
        self.request_guard.check(payload_text)

    def close(self) -> None:
        if self.closed:
            return
        for ctx in reversed(list(self._browser_contexts.values())):
            close_fn = getattr(ctx, "close", None)
            if callable(close_fn):
                close_fn()
        self.closed = True


@dataclass(frozen=True)
class ScheduledScenario(Generic[T]):
    scenario_id: str
    fn: Callable[[LaneWorkerResources], T]
    max_retries: int = 0


@dataclass(frozen=True)
class ScenarioResult(Generic[T]):
    scenario_id: str
    run_id: str
    lane_id: str
    attempt_id: str
    data_id: str
    artifact_dir: Path
    ok: bool
    cleanup_ok: bool
    worker_name: str
    attempts: int
    quarantined: bool
    value: T | None = None
    error: str = ""


@dataclass(frozen=True)
class SchedulerSummary:
    results: tuple[ScenarioResult[Any], ...]
    max_concurrent_workers: int
    distinct_lanes_used: tuple[str, ...]
    distinct_artifact_dirs: tuple[Path, ...]
    quarantined_lanes: tuple[str, ...]
    serial_mode: bool


def _validate_worker_count(worker_count: int) -> None:
    if isinstance(worker_count, bool) or not isinstance(worker_count, int):
        raise LeaseError(f"worker_count must be an int, got {worker_count!r}")
    if not 1 <= worker_count <= MAX_LANES:
        raise LeaseError(f"worker_count must be between 1 and {MAX_LANES}, got {worker_count}")


class LaneScheduler:
    def __init__(
        self,
        *,
        lease_manager: LaneLeaseManager,
        pool: LanePool,
        run_id: str,
        artifact_root: Path,
        worker_count: int = DEFAULT_WORKERS,
        enabled: bool = True,
        api_session_factory: Callable[[LanePool, str], dict[str, LaneApiSession]] | None = None,
        browser_factory: Callable[[str], Any] | None = None,
        context_factory: Callable[[Any, str, str], tuple[Any, Any]] | None = None,
        cleanup_fn: Callable[[LaneWorkerResources], bool] | None = None,
    ) -> None:
        _validate_worker_count(worker_count)
        if worker_count > lease_manager.lane_count:
            raise LeaseError(f"worker_count ({worker_count}) exceeds lease pool capacity ({lease_manager.lane_count})")
        if not pool.provisioned_before_workers:
            raise LeaseError("lane pool must be provisioned before starting scheduler workers")
        self._lease_manager = lease_manager
        self._pool = pool
        self._run_id = run_id
        self._artifact_root = Path(artifact_root)
        self._worker_count = worker_count
        self._enabled = enabled
        self._api_session_factory = api_session_factory
        self._browser_factory = browser_factory
        self._context_factory = context_factory
        self._cleanup_fn = cleanup_fn
        self._all_pool_emails = frozenset(pool.all_usernames())

    def _build_resources(
        self,
        *,
        worker_name: str,
        lease: LaneLease,
        context: ScenarioRunContext,
    ) -> LaneWorkerResources:
        lane = self._pool.lanes[lease.lane_id]
        allowed_emails = frozenset(acct.username for acct in lane.accounts.values())
        guard = CrossLaneRequestGuard(
            lane_id=lease.lane_id,
            data_id=context.data_id,
            allowed_emails=allowed_emails,
            all_pool_emails=self._all_pool_emails,
        )
        api_clients = (
            self._api_session_factory(self._pool, lease.lane_id) if self._api_session_factory is not None else {}
        )
        browser = self._browser_factory(worker_name) if self._browser_factory is not None else None
        artifact_dir = self._artifact_root / self._run_id / lease.lane_id / context.scenario_id / context.attempt_id
        return LaneWorkerResources(
            worker_name=worker_name,
            lease=lease,
            context=context,
            api_clients=api_clients,
            artifact_dir=artifact_dir,
            request_guard=guard,
            _browser=browser,
            _context_factory=self._context_factory,
        )

    def _execute_one(
        self,
        scenario: ScheduledScenario[Any],
        *,
        worker_name: str,
        active_counter: list[int],
        max_active: list[int],
        counter_lock: threading.Lock,
    ) -> ScenarioResult[Any]:
        excluded: set[str] = set()
        last_result: ScenarioResult[Any] | None = None
        total_attempts = max(1, scenario.max_retries + 1)

        for attempt_no in range(1, total_attempts + 1):
            provisional = make_scenario_context(
                run_id=self._run_id,
                scenario_id=scenario.scenario_id,
                lane_index=1,
                max_lanes=self._lease_manager.lane_count,
            )
            lease = self._lease_manager.acquire(
                self._run_id,
                scenario.scenario_id,
                provisional.attempt_id,
                exclude_lane_ids=excluded,
            )
            context = make_scenario_context(
                run_id=self._run_id,
                scenario_id=scenario.scenario_id,
                lane_index=lease.lane_index,
                attempt_id=lease.attempt_id,
                t0=provisional.t0,
                max_lanes=self._lease_manager.lane_count,
            )
            resolved_worker = worker_name or threading.current_thread().name
            resources: LaneWorkerResources | None = None
            ok = False
            value: Any = None
            error_text = ""
            cleanup_ok = True
            quarantined = False

            with counter_lock:
                active_counter[0] += 1
                if active_counter[0] > max_active[0]:
                    max_active[0] = active_counter[0]
            try:
                resources = self._build_resources(worker_name=resolved_worker, lease=lease, context=context)
                value = scenario.fn(resources)
                ok = True
            except Exception as exc:  # noqa: BLE001
                error_text = f"{type(exc).__name__}: {exc}"
            finally:
                try:
                    if resources is not None and self._cleanup_fn is not None:
                        cleanup_ok = bool(self._cleanup_fn(resources))
                except Exception as exc:  # noqa: BLE001
                    cleanup_ok = False
                    if not error_text:
                        error_text = f"CleanupError: {exc}"
                finally:
                    if resources is not None:
                        resources.close()
                    record = self._lease_manager.release(
                        lease.lane_id,
                        lease.owner_token,
                        cleanup_ok=cleanup_ok,
                        failure_reason=error_text if not cleanup_ok else "",
                    )
                    quarantined = record.state.value == "QUARANTINED"
                    if quarantined:
                        excluded.add(lease.lane_id)
                    with counter_lock:
                        active_counter[0] -= 1

            artifact_dir = (
                resources.artifact_dir
                if resources is not None
                else self._artifact_root / self._run_id / lease.lane_id / context.scenario_id / context.attempt_id
            )
            last_result = ScenarioResult(
                scenario_id=scenario.scenario_id,
                run_id=self._run_id,
                lane_id=lease.lane_id,
                attempt_id=context.attempt_id,
                data_id=context.data_id,
                artifact_dir=artifact_dir,
                ok=ok and cleanup_ok,
                cleanup_ok=cleanup_ok,
                worker_name=resolved_worker,
                attempts=attempt_no,
                quarantined=quarantined,
                value=value,
                error=error_text,
            )
            if last_result.ok:
                return last_result

        assert last_result is not None
        return last_result

    def run(self, scenarios: Sequence[ScheduledScenario[Any]]) -> SchedulerSummary:
        active_counter = [0]
        max_active = [0]
        counter_lock = threading.Lock()
        serial_mode = (not self._enabled) or self._worker_count == 1

        results: list[ScenarioResult[Any]] = []
        if serial_mode:
            for scenario in scenarios:
                results.append(
                    self._execute_one(
                        scenario,
                        worker_name="serial",
                        active_counter=active_counter,
                        max_active=max_active,
                        counter_lock=counter_lock,
                    )
                )
        else:
            indexed_results: dict[int, ScenarioResult[Any]] = {}
            with ThreadPoolExecutor(max_workers=self._worker_count, thread_name_prefix="ss-lane") as executor:
                future_map = {
                    executor.submit(
                        self._execute_one,
                        scenario,
                        worker_name="",
                        active_counter=active_counter,
                        max_active=max_active,
                        counter_lock=counter_lock,
                    ): idx
                    for idx, scenario in enumerate(scenarios)
                }
                for future in as_completed(future_map):
                    idx = future_map[future]
                    indexed_results[idx] = future.result()
            results = [indexed_results[idx] for idx in range(len(scenarios))]

        distinct_lanes = tuple(sorted({res.lane_id for res in results}))
        distinct_dirs = tuple(sorted({res.artifact_dir for res in results}))
        quarantined = tuple(rec.lane_id for rec in self._lease_manager.quarantined_lanes())
        return SchedulerSummary(
            results=tuple(results),
            max_concurrent_workers=max_active[0],
            distinct_lanes_used=distinct_lanes,
            distinct_artifact_dirs=distinct_dirs,
            quarantined_lanes=quarantined,
            serial_mode=serial_mode,
        )


def resolve_scheduler_config(ss_lanes: int | None) -> LaneSchedulerConfig:
    if ss_lanes is None:
        return LaneSchedulerConfig(enabled=False, worker_count=1, max_lanes=MAX_LANES)
    _validate_worker_count(ss_lanes)
    return LaneSchedulerConfig(enabled=True, worker_count=ss_lanes, max_lanes=MAX_LANES)


def pytest_addoption(parser: Any) -> None:
    group = parser.getgroup("show-sell-lanes", "Show & Sell parallel lane scheduling (opt-in)")
    group.addoption(
        "--ss-lanes",
        action="store",
        type=int,
        default=None,
        help="Opt-in worker count for Show & Sell lane-aware parallel execution (1..16; default: legacy serial).",
    )


def pytest_configure(config: Any) -> None:
    raw = config.getoption("--ss-lanes", default=None)
    config._ss_lane_config = resolve_scheduler_config(raw)
