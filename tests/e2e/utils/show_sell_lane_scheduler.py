from __future__ import annotations

import json
import math
import queue
import re
import threading
import time
import urllib.parse
import weakref
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Generic, TypeVar

from tests.e2e.utils.show_sell_lane_ids import (
    DEFAULT_WORKERS,
    MAX_LANES,
    ScenarioRunContext,
    make_scenario_context,
    parse_data_id,
)
from tests.e2e.utils.show_sell_lane_leases import (
    LaneLease,
    LaneLeaseManager,
    LaneState,
    LeaseError,
    LeaseUnavailableError,
)
from tests.e2e.utils.show_sell_lane_provisioning import (
    LaneApiSession,
    LanePool,
    PoolMode,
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
    "SchedulerSummary",
    "SharedPageError",
    "pytest_addoption",
    "pytest_configure",
    "resolve_scheduler_config",
]

T = TypeVar("T")

_EMBEDDED_DATA_ID_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])(\d{10}-[0-9a-f]{6}-[A-Z0-9]+(?:-[A-Z0-9]+)*-L\d{2,}-[0-9a-f]{8})(?![A-Za-z0-9])"
)
# "_", "." and "-" are glue characters inside opaque tokens (RFC 4648 base64url JWT segments),
# so a lane token embedded in one must not be extracted as a lane reference. Fully foreign
# DATA_IDs are caught first by _EMBEDDED_DATA_ID_PATTERN; structured references such as
# "lane=L02", "/lanes/L02", "X-Lane=L02" or "#L02" still match.
_EMBEDDED_LANE_TOKEN_PATTERN = re.compile(r"(?<![A-Za-z0-9_.-])L\d{2,}(?![A-Za-z0-9_.-])")


class CrossLaneRequestError(RuntimeError): ...


class SharedPageError(RuntimeError): ...


@dataclass(frozen=True)
class LaneSchedulerConfig:
    enabled: bool = False
    worker_count: int = 1
    pool_lane_count: int = DEFAULT_WORKERS
    max_lanes: int = MAX_LANES


class _SharedIdentityRegistry:
    """Thread-safe weakref registry tracking live BrowserContext and Page objects across all workers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._contexts: dict[int, tuple[weakref.ref[object], str]] = {}
        self._pages: dict[int, tuple[weakref.ref[object], str]] = {}

    @staticmethod
    def _prune(bucket: dict[int, tuple[weakref.ref[object], str]]) -> None:
        dead_keys = [key for key, (ref, _owner) in bucket.items() if ref() is None]
        for key in dead_keys:
            bucket.pop(key, None)

    def register(self, ctx: object, page: object, owner: str) -> None:
        with self._lock:
            self._prune(self._contexts)
            self._prune(self._pages)
            existing_ctx = self._contexts.get(id(ctx))
            if existing_ctx is not None and existing_ctx[0]() is ctx:
                raise SharedPageError(
                    f"identity {owner} received an already-used BrowserContext owned by {existing_ctx[1]}"
                )
            existing_page = self._pages.get(id(page))
            if existing_page is not None and existing_page[0]() is page:
                raise SharedPageError(f"identity {owner} received a shared Page object owned by {existing_page[1]}")
            self._contexts[id(ctx)] = (weakref.ref(ctx), owner)
            self._pages[id(page)] = (weakref.ref(page), owner)

    def unregister(self, ctx: object, page: object | None = None) -> None:
        with self._lock:
            entry = self._contexts.get(id(ctx))
            if entry is not None and entry[0]() is ctx:
                self._contexts.pop(id(ctx), None)
            if page is not None:
                page_entry = self._pages.get(id(page))
                if page_entry is not None and page_entry[0]() is page:
                    self._pages.pop(id(page), None)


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
        self._allowed_emails_lower = frozenset(email.lower() for email in allowed_emails)
        self.checked_requests: list[str] = []
        self.violations: list[CrossLaneRequestError] = []
        self._lock = threading.Lock()

    def check(self, payload_text: str) -> None:
        with self._lock:
            self.checked_requests.append(payload_text)
        try:
            for token in _extract_data_ids(payload_text):
                if token != self.data_id:
                    raise CrossLaneRequestError(
                        f"lane {self.lane_id} attempted request carrying foreign DATA_ID {token!r} "
                        f"(expected {self.data_id!r})"
                    )
            decoded = urllib.parse.unquote(payload_text)
            for email in self.all_pool_emails:
                if email.lower() not in self._allowed_emails_lower and (
                    email.lower() in payload_text.lower() or email.lower() in decoded.lower()
                ):
                    raise CrossLaneRequestError(
                        f"lane {self.lane_id} attempted request referencing foreign lane identity {email!r}"
                    )
            for token in _extract_lane_tokens(payload_text):
                if token != self.lane_id:
                    raise CrossLaneRequestError(
                        f"lane {self.lane_id} attempted request targeting foreign lane token {token!r}"
                    )
        except CrossLaneRequestError as exc:
            with self._lock:
                self.violations.append(exc)
            raise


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
    return tuple(_EMBEDDED_LANE_TOKEN_PATTERN.findall(text))


def _wrap_api_session(session: LaneApiSession, guard: CrossLaneRequestGuard) -> LaneApiSession:
    inner_gql = session._gql_fn

    def guarded_gql(token: str, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        payload_text = f"{query} {json.dumps(variables or {}, default=str)}"
        guard.check(payload_text)
        return inner_gql(token, query, variables)

    return LaneApiSession(
        lane_id=session.lane_id,
        persona=session.persona,
        username=session.username,
        token=session.token,
        gql_fn=guarded_gql,
    )


def _attach_browser_request_guard(target: Any, guard: CrossLaneRequestGuard) -> None:
    on_fn = getattr(target, "on", None)
    if not callable(on_fn):
        return

    def _on_request(request: Any) -> None:
        url = str(getattr(request, "url", "") or "")
        headers = getattr(request, "headers", None)
        post_data = getattr(request, "post_data", None)
        payload = f"{url} {json.dumps(headers or {}, default=str)} {post_data or ''}"
        guard.check(payload)

    on_fn("request", _on_request)


def _safe_close_object(obj: Any) -> None:
    close_fn = getattr(obj, "close", None)
    if callable(close_fn):
        try:
            close_fn()
        except Exception:
            pass


@dataclass
class LaneWorkerResources:
    worker_name: str
    lease: LaneLease
    context: ScenarioRunContext
    api_clients: dict[str, LaneApiSession]
    artifact_dir: Path
    request_guard: CrossLaneRequestGuard
    _browser: Any = field(default=None, repr=False)
    _owns_browser: bool = field(default=False, repr=False)
    _context_factory: Callable[[Any, str, str, str], tuple[Any, Any]] | None = field(default=None, repr=False)
    _identity_registry: _SharedIdentityRegistry = field(default_factory=_SharedIdentityRegistry, repr=False)
    _browser_contexts: dict[str, Any] = field(default_factory=dict, repr=False)
    _browser_pages: dict[str, Any] = field(default_factory=dict, repr=False)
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
        ctx, page = self._context_factory(self._browser, persona, self.worker_name, self.lane_id)
        owner = f"{self.lane_id}/{self.data_id}/{persona}"
        tracked_ctx_ids = {id(existing) for existing in self._browser_contexts.values()}
        registered = False
        try:
            self._identity_registry.register(ctx, page, owner)
            registered = True
            # The context-level listener fires for every request from every page in the context;
            # attaching to the page as well would check each request twice.
            _attach_browser_request_guard(ctx, self.request_guard)
        except Exception as exc:
            if registered:
                self._identity_registry.unregister(ctx, page)
            # Only close ctx when it is a fresh untracked context (not one already owned by another persona/worker).
            if id(ctx) not in tracked_ctx_ids and (registered or "BrowserContext" not in str(exc)):
                _safe_close_object(ctx)
            raise
        self._browser_contexts[persona] = ctx
        self._browser_pages[persona] = page
        return ctx, page

    def check_request(self, payload_text: str) -> None:
        self.request_guard.check(payload_text)

    def close(self) -> None:
        if self.closed:
            return
        errors: list[str] = []
        for persona, ctx in reversed(list(self._browser_contexts.items())):
            page = self._browser_pages.get(persona)
            self._identity_registry.unregister(ctx, page)
            close_fn = getattr(ctx, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception as exc:
                    errors.append(f"context[{persona}]: {type(exc).__name__}: {exc}")
        if self._owns_browser and self._browser is not None:
            browser_close = getattr(self._browser, "close", None)
            if callable(browser_close):
                try:
                    browser_close()
                except Exception as exc:
                    errors.append(f"browser: {type(exc).__name__}: {exc}")
        self.closed = True
        if errors:
            raise RuntimeError("failed to close worker resources: " + "; ".join(errors))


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


def _validate_positive_finite(name: str, value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise LeaseError(f"{name} must be a finite positive number, got {value!r}")
    return float(value)


def _validate_non_negative_finite(name: str, value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise LeaseError(f"{name} must be a finite non-negative number, got {value!r}")
    return float(value)


class _LeaseHeartbeat:
    def __init__(
        self,
        lease_manager: LaneLeaseManager,
        lease: LaneLease,
        interval_seconds: float,
    ) -> None:
        self._lease_manager = lease_manager
        self._lease = lease
        self._interval = interval_seconds
        self._stop = threading.Event()
        self._error: Exception | None = None
        self._lock = threading.Lock()
        self._thread = threading.Thread(
            target=self._run,
            name=f"ss-heartbeat-{lease.lane_id}",
            daemon=True,
        )

    @property
    def error(self) -> Exception | None:
        with self._lock:
            return self._error

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5.0)

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self._lease_manager.renew(self._lease.lane_id, self._lease.owner_token)
            except Exception as exc:
                with self._lock:
                    self._error = exc
                self._stop.set()
                return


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
        heartbeat_interval_seconds: float | None = None,
        acquire_timeout_seconds: float = 2.0,
        acquire_poll_seconds: float = 0.02,
        api_session_factory: Callable[[LanePool, str], dict[str, LaneApiSession]] | None = None,
        browser_factory: Callable[[str], Any] | None = None,
        context_factory: Callable[[Any, str, str, str], tuple[Any, Any]] | None = None,
        cleanup_fn: Callable[[LaneWorkerResources], bool] | None = None,
    ) -> None:
        _validate_worker_count(worker_count)
        lease_ids = set(lease_manager.lane_ids())
        pool_ids = set(pool.lanes.keys())
        if lease_ids != pool_ids:
            raise LeaseError(
                f"lease pool lanes {sorted(lease_ids)} do not match provisioned pool lanes {sorted(pool_ids)}"
            )
        if worker_count > len(lease_ids):
            raise LeaseError(f"worker_count ({worker_count}) exceeds lease pool capacity ({len(lease_ids)})")
        if not pool.provisioned_before_workers:
            raise LeaseError("lane pool must be provisioned before starting scheduler workers")
        if pool.pool_mode == PoolMode.EPHEMERAL and pool.run_id != run_id:
            raise LeaseError(f"ephemeral lane pool run_id {pool.run_id!r} does not match scheduler run_id {run_id!r}")
        self._lease_manager = lease_manager
        self._pool = pool
        self._run_id = run_id
        self._artifact_root = Path(artifact_root)
        self._worker_count = worker_count
        self._enabled = enabled
        if heartbeat_interval_seconds is None:
            self._heartbeat_interval_seconds = min(lease_manager.default_ttl_seconds / 3.0, 60.0)
        else:
            self._heartbeat_interval_seconds = _validate_positive_finite(
                "heartbeat_interval_seconds", heartbeat_interval_seconds
            )
        self._acquire_timeout_seconds = _validate_non_negative_finite(
            "acquire_timeout_seconds", acquire_timeout_seconds
        )
        self._acquire_poll_seconds = _validate_positive_finite("acquire_poll_seconds", acquire_poll_seconds)
        self._api_session_factory = api_session_factory
        self._browser_factory = browser_factory
        self._context_factory = context_factory
        self._cleanup_fn = cleanup_fn
        self._all_pool_emails = frozenset(pool.all_usernames())
        self._identity_registry = _SharedIdentityRegistry()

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
        raw_clients = (
            self._api_session_factory(self._pool, lease.lane_id) if self._api_session_factory is not None else {}
        )
        api_clients = {persona: _wrap_api_session(session, guard) for persona, session in raw_clients.items()}
        artifact_dir = self._artifact_root / self._run_id / lease.lane_id / context.scenario_id / context.attempt_id
        browser = self._browser_factory(worker_name) if self._browser_factory is not None else None
        try:
            return LaneWorkerResources(
                worker_name=worker_name,
                lease=lease,
                context=context,
                api_clients=api_clients,
                artifact_dir=artifact_dir,
                request_guard=guard,
                _browser=browser,
                _owns_browser=browser is not None,
                _context_factory=self._context_factory,
                _identity_registry=self._identity_registry,
            )
        except Exception:
            if browser is not None:
                _safe_close_object(browser)
            raise

    def _has_available_or_leased_lane(self, excluded: set[str]) -> bool:
        lanes = self._lease_manager.snapshot()["lanes"]
        return any(
            lane_id not in excluded and rec["state"] in (LaneState.AVAILABLE.value, LaneState.LEASED.value)
            for lane_id, rec in lanes.items()
        )

    def _acquire_with_backoff(
        self,
        *,
        scenario_id: str,
        attempt_id: str,
        preferred_lane_id: str | None,
        excluded: set[str],
    ) -> LaneLease:
        deadline = time.monotonic() + self._acquire_timeout_seconds
        while True:
            acquire_preferred = preferred_lane_id if preferred_lane_id not in excluded else None
            try:
                return self._lease_manager.acquire(
                    self._run_id,
                    scenario_id,
                    attempt_id,
                    preferred_lane_id=acquire_preferred,
                    exclude_lane_ids=excluded,
                )
            except LeaseUnavailableError:
                if not self._has_available_or_leased_lane(excluded):
                    raise
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise
                time.sleep(min(self._acquire_poll_seconds, remaining))

    def _append_error(self, existing: str, addition: str) -> str:
        return f"{existing}; {addition}" if existing else addition

    def _execute_one(
        self,
        scenario: ScheduledScenario[Any],
        *,
        worker_name: str,
        preferred_lane_id: str | None,
        active_counter: list[int],
        max_active: list[int],
        counter_lock: threading.Lock,
    ) -> tuple[ScenarioResult[Any], str | None]:
        excluded: set[str] = set()
        last_result: ScenarioResult[Any] | None = None
        bound_lane_id = preferred_lane_id
        total_attempts = max(1, scenario.max_retries + 1)
        executed_attempts = 0

        for _attempt_no in range(1, total_attempts + 1):
            provisional = make_scenario_context(
                run_id=self._run_id,
                scenario_id=scenario.scenario_id,
                lane_index=1,
                max_lanes=self._lease_manager.lane_count,
            )
            try:
                lease = self._acquire_with_backoff(
                    scenario_id=scenario.scenario_id,
                    attempt_id=provisional.attempt_id,
                    preferred_lane_id=bound_lane_id,
                    excluded=excluded,
                )
            except LeaseError as exc:
                acquire_error = f"{type(exc).__name__}: {exc}"
                if last_result is not None:
                    return (
                        ScenarioResult(
                            scenario_id=last_result.scenario_id,
                            run_id=last_result.run_id,
                            lane_id=last_result.lane_id,
                            attempt_id=last_result.attempt_id,
                            data_id=last_result.data_id,
                            artifact_dir=last_result.artifact_dir,
                            ok=False,
                            cleanup_ok=last_result.cleanup_ok,
                            worker_name=last_result.worker_name,
                            attempts=executed_attempts,
                            quarantined=last_result.quarantined,
                            value=last_result.value,
                            error=self._append_error(last_result.error, f"RetryAcquireFailed: {acquire_error}"),
                        ),
                        None,
                    )
                fallback_dir = self._artifact_root / self._run_id / "unassigned" / scenario.scenario_id
                return (
                    ScenarioResult(
                        scenario_id=scenario.scenario_id,
                        run_id=self._run_id,
                        lane_id="",
                        attempt_id=provisional.attempt_id,
                        data_id="",
                        artifact_dir=fallback_dir,
                        ok=False,
                        cleanup_ok=False,
                        worker_name=worker_name,
                        attempts=executed_attempts,
                        quarantined=False,
                        error=acquire_error,
                    ),
                    bound_lane_id,
                )

            executed_attempts += 1
            bound_lane_id = lease.lane_id
            context = make_scenario_context(
                run_id=self._run_id,
                scenario_id=scenario.scenario_id,
                lane_index=lease.lane_index,
                attempt_id=lease.attempt_id,
                t0=provisional.t0,
                max_lanes=self._lease_manager.lane_count,
            )
            resources: LaneWorkerResources | None = None
            heartbeat = _LeaseHeartbeat(self._lease_manager, lease, self._heartbeat_interval_seconds)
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
                heartbeat.start()
                try:
                    resources = self._build_resources(worker_name=worker_name, lease=lease, context=context)
                    value = scenario.fn(resources)
                    if resources.request_guard.violations:
                        raise resources.request_guard.violations[0]
                    ok = True
                except Exception as exc:
                    error_text = self._append_error(error_text, f"{type(exc).__name__}: {exc}")
                finally:
                    heartbeat.stop()
                    hb_error = heartbeat.error
                    if hb_error is not None:
                        ok = False
                        cleanup_ok = False
                        error_text = self._append_error(
                            error_text, f"HeartbeatFailed: {type(hb_error).__name__}: {hb_error}"
                        )

                    if resources is None:
                        cleanup_ok = False
                        error_text = self._append_error(
                            error_text,
                            f"SetupFailedWithoutCleanup: lane {lease.lane_id} setup failed before resources completed",
                        )
                    else:
                        # Reconcile every violation recorded up to cleanup entry. The scenario
                        # check above reports only violations[0], and only when the scenario
                        # returns normally: an async callback landing after it, or a non-guard
                        # exception that skipped it, would otherwise vanish from ok/error while
                        # the lane is released as healthy. These fail the scenario but do not
                        # quarantine a lane whose cleanup succeeds; only violations added after
                        # this snapshot drive cleanup-failure handling.
                        scenario_violations = resources.request_guard.violations[:]
                        violations_before_cleanup = len(scenario_violations)
                        for violation in scenario_violations:
                            violation_text = f"{type(violation).__name__}: {violation}"
                            ok = False
                            if violation_text not in error_text:
                                error_text = self._append_error(error_text, violation_text)
                        if self._cleanup_fn is not None:
                            try:
                                cleanup_ok = bool(self._cleanup_fn(resources)) and cleanup_ok
                            except Exception as exc:
                                cleanup_ok = False
                                error_text = self._append_error(error_text, f"CleanupError: {exc}")
                            else:
                                if not cleanup_ok and not error_text:
                                    error_text = f"CleanupFailed: cleanup_fn returned False for lane {lease.lane_id}"
                        try:
                            resources.close()
                        except Exception as exc:
                            cleanup_ok = False
                            error_text = self._append_error(error_text, f"ResourceCloseError: {exc}")

                        # Re-check guard violations emitted asynchronously during cleanup or teardown.
                        new_violations = resources.request_guard.violations[violations_before_cleanup:]
                        for violation in new_violations:
                            violation_text = f"{type(violation).__name__}: {violation}"
                            ok = False
                            cleanup_ok = False
                            if violation_text not in error_text:
                                error_text = self._append_error(error_text, violation_text)

                    try:
                        record = self._lease_manager.release(
                            lease.lane_id,
                            lease.owner_token,
                            cleanup_ok=cleanup_ok,
                            failure_reason=error_text if not cleanup_ok else "",
                        )
                        quarantined = record.state.value == "QUARANTINED"
                    except Exception as exc:
                        cleanup_ok = False
                        quarantined = True
                        error_text = self._append_error(error_text, f"ReleaseError: {type(exc).__name__}: {exc}")

                    if quarantined:
                        excluded.add(lease.lane_id)
                        bound_lane_id = None
            finally:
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
                worker_name=worker_name,
                attempts=executed_attempts,
                quarantined=quarantined,
                value=value,
                error=error_text,
            )
            if last_result.ok:
                return last_result, bound_lane_id

        assert last_result is not None
        return last_result, bound_lane_id

    def run(self, scenarios: Sequence[ScheduledScenario[Any]]) -> SchedulerSummary:
        active_counter = [0]
        max_active = [0]
        counter_lock = threading.Lock()
        serial_mode = (not self._enabled) or self._worker_count == 1

        results: list[ScenarioResult[Any]] = []
        if serial_mode:
            preferred_lane_id: str | None = None
            for scenario in scenarios:
                result, preferred_lane_id = self._execute_one(
                    scenario,
                    worker_name="serial",
                    preferred_lane_id=preferred_lane_id,
                    active_counter=active_counter,
                    max_active=max_active,
                    counter_lock=counter_lock,
                )
                results.append(result)
        else:
            work_queue: queue.Queue[tuple[int, ScheduledScenario[Any]]] = queue.Queue()
            for idx, scenario in enumerate(scenarios):
                work_queue.put((idx, scenario))
            indexed_results: dict[int, ScenarioResult[Any]] = {}
            worker_errors: dict[int, Exception] = {}
            results_lock = threading.Lock()
            lane_ids = self._lease_manager.lane_ids()

            def _worker_loop(worker_idx: int) -> None:
                worker_name = f"worker-{worker_idx + 1}"
                bound_lane_id: str | None = lane_ids[worker_idx] if worker_idx < len(lane_ids) else None
                while True:
                    try:
                        idx, scenario = work_queue.get(block=False)
                    except queue.Empty:
                        return
                    try:
                        result, bound_lane_id = self._execute_one(
                            scenario,
                            worker_name=worker_name,
                            preferred_lane_id=bound_lane_id,
                            active_counter=active_counter,
                            max_active=max_active,
                            counter_lock=counter_lock,
                        )
                    except Exception as exc:
                        with results_lock:
                            worker_errors[idx] = exc
                    else:
                        with results_lock:
                            indexed_results[idx] = result
                    finally:
                        work_queue.task_done()

            threads = [
                threading.Thread(target=_worker_loop, args=(i,), name=f"ss-lane-worker-{i + 1}")
                for i in range(self._worker_count)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

            for idx, scenario in enumerate(scenarios):
                if idx in indexed_results:
                    results.append(indexed_results[idx])
                elif idx in worker_errors:
                    exc = worker_errors[idx]
                    fallback_dir = self._artifact_root / self._run_id / "unassigned" / scenario.scenario_id
                    results.append(
                        ScenarioResult(
                            scenario_id=scenario.scenario_id,
                            run_id=self._run_id,
                            lane_id="",
                            attempt_id="",
                            data_id="",
                            artifact_dir=fallback_dir,
                            ok=False,
                            cleanup_ok=False,
                            worker_name="worker-error",
                            attempts=0,
                            quarantined=False,
                            error=f"{type(exc).__name__}: {exc}",
                        )
                    )

        distinct_lanes = tuple(sorted({res.lane_id for res in results if res.lane_id}))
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


def resolve_scheduler_config(ss_lanes: int | None, *, pool_lane_count: int | None = None) -> LaneSchedulerConfig:
    if ss_lanes is None:
        return LaneSchedulerConfig(enabled=False, worker_count=1, pool_lane_count=DEFAULT_WORKERS, max_lanes=MAX_LANES)
    _validate_worker_count(ss_lanes)
    resolved_pool = max(DEFAULT_WORKERS, ss_lanes) if pool_lane_count is None else pool_lane_count
    _validate_worker_count(resolved_pool)
    if resolved_pool < ss_lanes:
        raise LeaseError(f"pool_lane_count ({resolved_pool}) must be >= worker_count ({ss_lanes})")
    return LaneSchedulerConfig(
        enabled=True,
        worker_count=ss_lanes,
        pool_lane_count=resolved_pool,
        max_lanes=MAX_LANES,
    )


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
