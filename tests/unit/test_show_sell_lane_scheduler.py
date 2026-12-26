from __future__ import annotations

import gc
import threading
import weakref
from pathlib import Path
from typing import Any

import pytest

from tests.e2e.utils import show_sell_lane_scheduler as scheduler_module
from tests.e2e.utils.show_sell_lane_ids import generate_run_id
from tests.e2e.utils.show_sell_lane_leases import LaneLeaseManager, LaneState, LeaseError
from tests.e2e.utils.show_sell_lane_provisioning import (
    LANE_PERSONAS,
    LaneApiSession,
    PoolMode,
    build_lane_specs,
    generate_strong_password,
    provision_lane_pool,
)
from tests.e2e.utils.show_sell_lane_scheduler import (
    CrossLaneRequestError,
    CrossLaneRequestGuard,
    LaneScheduler,
    LaneWorkerResources,
    ScheduledScenario,
    SharedPageError,
    pytest_addoption,
    pytest_configure,
    resolve_scheduler_config,
)


class _FakeCognito:
    def admin_create_user(self, **_kwargs: Any) -> dict[str, Any]:
        return {}

    def admin_set_user_password(self, **_kwargs: Any) -> dict[str, Any]:
        return {}

    def admin_update_user_attributes(self, **_kwargs: Any) -> dict[str, Any]:
        return {}

    def admin_list_groups_for_user(self, **_kwargs: Any) -> dict[str, Any]:
        return {"Groups": []}


class _FakeContext:
    def __init__(self, label: str, *, fail_close: bool = False) -> None:
        self.label = label
        self.closed = False
        self.fail_close = fail_close
        self.listeners: dict[str, list[Any]] = {}

    def on(self, event: str, handler: Any) -> None:
        self.listeners.setdefault(event, []).append(handler)

    def emit_request(self, url: str, headers: dict[str, str] | None = None, post_data: str | None = None) -> None:
        req = type("Req", (), {"url": url, "headers": headers or {}, "post_data": post_data})()
        for handler in self.listeners.get("request", []):
            handler(req)

    def close(self) -> None:
        self.closed = True
        if self.fail_close:
            raise RuntimeError(f"disconnect closing {self.label}")


class _FakeBrowser:
    def __init__(self, label: str) -> None:
        self.label = label
        self.closed = False

    def close(self) -> None:
        self.closed = True


class _FakePage:
    def __init__(self, label: str, context: _FakeContext | None = None) -> None:
        self.label = label
        self.context = context
        self.listeners: dict[str, list[Any]] = {}

    def on(self, event: str, handler: Any) -> None:
        self.listeners.setdefault(event, []).append(handler)

    def emit_request(self, url: str, headers: dict[str, str] | None = None, post_data: str | None = None) -> None:
        req = type("Req", (), {"url": url, "headers": headers or {}, "post_data": post_data})()
        # Mirror Playwright: a page request also surfaces on the owning context's listeners.
        if self.context is not None:
            self.context.emit_request(url, headers, post_data)
        for handler in self.listeners.get("request", []):
            handler(req)


def _make_pool(
    lane_count: int = 4,
    *,
    provisioned: bool = True,
    pool_mode: PoolMode = PoolMode.PERSISTENT_DEV,
    run_id: str | None = None,
) -> Any:
    specs = build_lane_specs(lane_count=lane_count, pool_mode=pool_mode, run_id=run_id)
    credentials = {
        acct.username: generate_strong_password() for lane in specs.values() for acct in lane.accounts.values()
    }
    pool = provision_lane_pool(
        cognito_client=_FakeCognito(),
        user_pool_id="us-east-1_Pool123",
        credentials=credentials,
        lane_count=lane_count,
        pool_mode=pool_mode,
        run_id=run_id,
    )
    pool.provisioned_before_workers = provisioned
    return pool


def _api_session_factory(pool: Any, lane_id: str) -> dict[str, LaneApiSession]:
    lane = pool.lanes[lane_id]
    return {
        persona: LaneApiSession(
            lane_id=lane_id,
            persona=persona,
            username=lane.accounts[persona].username,
            token=f"tok-{lane_id}-{persona}",
            gql_fn=lambda tok, q, v: {"token": tok, "query": q, "variables": v},
        )
        for persona in LANE_PERSONAS
    }


def _fresh_context_factory(
    _browser: Any, persona: str, worker_name: str, lane_id: str
) -> tuple[_FakeContext, _FakePage]:
    ctx = _FakeContext(f"{worker_name}:{lane_id}:{persona}")
    return ctx, _FakePage(f"{worker_name}:{lane_id}:{persona}", context=ctx)


class TestFourWorkerDisjointContexts:
    def test_four_workers_run_concurrently_with_isolated_clients_contexts_and_artifacts(self, tmp_path: Path) -> None:
        run_id = generate_run_id(1_735_420_800)
        pool = _make_pool(4)
        lease_mgr = LaneLeaseManager(lane_count=4)
        barrier = threading.Barrier(4, timeout=5.0)
        captured: dict[str, dict[str, Any]] = {}
        capture_lock = threading.Lock()
        opened_contexts: list[_FakeContext] = []
        opened_pages: list[_FakePage] = []
        opened_browsers: list[_FakeBrowser] = []

        def browser_factory(worker: str) -> _FakeBrowser:
            browser = _FakeBrowser(worker)
            opened_browsers.append(browser)
            return browser

        def scenario_fn(resources: LaneWorkerResources) -> str:
            barrier.wait()
            alex_ctx, alex_page = resources.open_identity_page("alex")
            morgan_ctx, morgan_page = resources.open_identity_page("morgan")
            assert alex_ctx.label.startswith(f"{resources.worker_name}:{resources.lane_id}:alex")
            with capture_lock:
                opened_contexts.extend([alex_ctx, morgan_ctx])
                opened_pages.extend([alex_page, morgan_page])
                captured[resources.context.scenario_id] = {
                    "lane_id": resources.lane_id,
                    "owner_token": resources.lease.owner_token,
                    "data_id": resources.data_id,
                    "artifact_dir": resources.artifact_dir,
                    "alex_client_id": id(resources.api_clients["alex"]),
                    "alex_token": resources.api_clients["alex"].token,
                    "alex_ctx_id": id(alex_ctx),
                    "alex_page_id": id(alex_page),
                    "morgan_ctx_id": id(morgan_ctx),
                    "morgan_page_id": id(morgan_page),
                }
            return resources.lane_id

        scheduler = LaneScheduler(
            lease_manager=lease_mgr,
            pool=pool,
            run_id=run_id,
            artifact_root=tmp_path,
            worker_count=4,
            api_session_factory=_api_session_factory,
            browser_factory=browser_factory,
            context_factory=_fresh_context_factory,
        )
        scenarios = [ScheduledScenario(f"SS-SM-{idx:02d}", scenario_fn) for idx in range(1, 5)]
        summary = scheduler.run(scenarios)

        assert summary.serial_mode is False
        assert summary.max_concurrent_workers == 4
        assert len(summary.results) == 4
        assert all(res.ok for res in summary.results)
        assert summary.distinct_lanes_used == ("L01", "L02", "L03", "L04")
        assert len(summary.distinct_artifact_dirs) == 4
        assert all(path.is_dir() for path in summary.distinct_artifact_dirs)
        assert all((path / "traces").is_dir() for path in summary.distinct_artifact_dirs)
        assert all(ctx.closed for ctx in opened_contexts)
        assert all(browser.closed for browser in opened_browsers)

        records = list(captured.values())
        assert len({r["owner_token"] for r in records}) == 4
        assert len({r["data_id"] for r in records}) == 4
        assert len({r["alex_client_id"] for r in records}) == 4
        assert len({r["alex_token"] for r in records}) == 4
        all_ctx_ids = [r["alex_ctx_id"] for r in records] + [r["morgan_ctx_id"] for r in records]
        all_page_ids = [r["alex_page_id"] for r in records] + [r["morgan_page_id"] for r in records]
        assert len(set(all_ctx_ids)) == 8
        assert len(set(all_page_ids)) == 8


class TestNoSharedPageAndCrossLaneGuard:
    def test_reusing_page_or_context_across_identities_or_workers_raises_shared_page_error(
        self, tmp_path: Path
    ) -> None:
        shared_ctx = _FakeContext("shared")
        shared_page = _FakePage("shared")

        def bad_page_factory(
            _browser: Any, persona: str, _worker: str, _lane_id: str
        ) -> tuple[_FakeContext, _FakePage]:
            return _FakeContext(persona), shared_page

        def bad_ctx_factory(_browser: Any, persona: str, _worker: str, _lane_id: str) -> tuple[_FakeContext, _FakePage]:
            return shared_ctx, _FakePage(persona)

        for label, factory, expected in (
            ("shared-page", bad_page_factory, "shared Page"),
            ("shared-ctx", bad_ctx_factory, "already-used BrowserContext"),
        ):
            pool = _make_pool(1)
            scheduler = LaneScheduler(
                lease_manager=LaneLeaseManager(lane_count=1),
                pool=pool,
                run_id=generate_run_id(1_735_420_800),
                artifact_root=tmp_path / label,
                worker_count=1,
                context_factory=factory,
            )

            def scenario_fn(resources: LaneWorkerResources) -> None:
                resources.open_identity_page("alex")
                resources.open_identity_page("casey")

            summary = scheduler.run([ScheduledScenario("SS-SM-01", scenario_fn)])
            assert summary.results[0].ok is False
            assert expected in summary.results[0].error
            assert "SharedPageError" in summary.results[0].error

        # Cross-worker sharing is also rejected by the scheduler-wide identity registry.
        cross_ctx = _FakeContext("cross")
        cross_page = _FakePage("cross")
        cross_barrier = threading.Barrier(2, timeout=5.0)
        pool2 = _make_pool(2)
        scheduler2 = LaneScheduler(
            lease_manager=LaneLeaseManager(lane_count=2),
            pool=pool2,
            run_id=generate_run_id(1_735_420_800),
            artifact_root=tmp_path / "cross-worker",
            worker_count=2,
            context_factory=lambda _b, _p, _w, _l: (cross_ctx, cross_page),
        )

        def concurrent_open(resources: LaneWorkerResources) -> None:
            cross_barrier.wait()
            try:
                resources.open_identity_page("alex")
            except SharedPageError:
                cross_barrier.abort()
                raise
            try:
                cross_barrier.wait()
            except threading.BrokenBarrierError:
                pass

        summary2 = scheduler2.run(
            [
                ScheduledScenario("SS-SM-01", concurrent_open),
                ScheduledScenario("SS-SM-02", concurrent_open),
            ]
        )
        assert any(not res.ok and "SharedPageError" in res.error for res in summary2.results)

    def test_cross_lane_request_guard_enforced_on_api_clients_and_browser_requests(self, tmp_path: Path) -> None:
        pool = _make_pool(2)
        run_id = generate_run_id(1_735_420_800)
        foreign_data_id = f"{run_id}-SS-SM-02-L02-99990000"

        scheduler = LaneScheduler(
            lease_manager=LaneLeaseManager(lane_count=2),
            pool=pool,
            run_id=run_id,
            artifact_root=tmp_path,
            worker_count=1,
            api_session_factory=_api_session_factory,
            context_factory=_fresh_context_factory,
        )

        def scenario_fn(resources: LaneWorkerResources) -> None:
            resources.check_request(f"Smoke Pack 3149 {resources.data_id} by ss-lane-01-alex@example.com")
            with pytest.raises(CrossLaneRequestError, match="foreign DATA_ID"):
                resources.check_request(f'{{"dataId":"{foreign_data_id}"}}')
            with pytest.raises(CrossLaneRequestError, match="foreign DATA_ID"):
                resources.check_request(f'{{"city":"Denver-{foreign_data_id}"}}')
            with pytest.raises(CrossLaneRequestError, match="foreign DATA_ID"):
                resources.check_request(f'{{"idempotencyKey":"stage3-{foreign_data_id}-createUnit-unit"}}')
            with pytest.raises(CrossLaneRequestError, match="foreign lane identity"):
                resources.check_request("invite ss-lane-02-morgan@example.com")
            with pytest.raises(CrossLaneRequestError, match="foreign lane token"):
                resources.check_request("header X-Lane=L02")
            for url in ("/lanes/L02?tab=slots", "/lanes?lane=L02&tab=slots", "/lanes#L02"):
                with pytest.raises(CrossLaneRequestError, match="foreign lane token"):
                    resources.check_request(url)

            # Real API client transport is wrapped automatically.
            with pytest.raises(CrossLaneRequestError, match="foreign DATA_ID"):
                resources.api_clients["alex"].query(
                    "mutation Test($input: TestInput!) { ok }",
                    {"input": {"idempotencyKey": f"stage3-{foreign_data_id}-createUnit-unit"}},
                )

            # Real browser request listener is attached automatically.
            _ctx, page = resources.open_identity_page("alex")
            with pytest.raises(CrossLaneRequestError, match="foreign lane token"):
                page.emit_request("https://dev.kernelworx.app/lanes?lane=L02&tab=slots")

        summary = scheduler.run([ScheduledScenario("SS-SM-01", scenario_fn)])
        assert summary.results[0].ok is False
        assert "CrossLaneRequestError" in summary.results[0].error

    def _pool_guard(self, pool: Any, run_id: str) -> CrossLaneRequestGuard:
        return CrossLaneRequestGuard(
            lane_id="L01",
            data_id=f"{run_id}-SS-SM-01-L01-11111111",
            allowed_emails=frozenset({"ss-lane-01-alex@example.com"}),
            all_pool_emails=frozenset(
                account.username for lane in pool.lanes.values() for account in lane.accounts.values()
            ),
        )

    def test_guard_blocks_uppercase_and_url_encoded_foreign_emails(self) -> None:
        guard = self._pool_guard(_make_pool(2), generate_run_id(1_735_420_800))
        with pytest.raises(CrossLaneRequestError, match="foreign lane identity"):
            guard.check('{"targetAccountEmail": "SS-LANE-02-ALEX@EXAMPLE.COM"}')
        with pytest.raises(CrossLaneRequestError, match="foreign lane identity"):
            guard.check("https://dev.kernelworx.app/invite?email=ss-lane-02-alex%40example.com")
        # The lane's own identity in any casing stays allowed.
        guard.check('{"targetAccountEmail": "SS-LANE-01-ALEX@EXAMPLE.COM"}')

    def test_guard_allows_opaque_auth_tokens_with_lane_shape(self) -> None:
        guard = self._pool_guard(_make_pool(2), generate_run_id(1_735_420_800))
        # base64url JWT segments glue with "_", "." and "-"; the embedded L02 is not a lane reference.
        guard.check('https://api.example/graphql {"Authorization": "Bearer eyJ.foo_L02_bar.sig"} {}')
        guard.check('https://api.example/graphql {"Authorization": "Bearer eyJ.foo-L02-bar.sig"} {}')
        # A genuine lane reference is still caught.
        with pytest.raises(CrossLaneRequestError, match="foreign lane token"):
            guard.check("header X-Lane=L02")

    def test_identity_page_request_is_checked_once(self, tmp_path: Path) -> None:
        scheduler = LaneScheduler(
            lease_manager=LaneLeaseManager(lane_count=1),
            pool=_make_pool(1),
            run_id=generate_run_id(1_735_420_800),
            artifact_root=tmp_path,
            worker_count=1,
            api_session_factory=_api_session_factory,
            context_factory=_fresh_context_factory,
        )

        def scenario_fn(resources: LaneWorkerResources) -> None:
            _ctx, page = resources.open_identity_page("alex")
            page.emit_request("https://dev.kernelworx.app/lanes?tab=slots")
            assert len(resources.request_guard.checked_requests) == 1

        summary = scheduler.run([ScheduledScenario("SS-SM-01", scenario_fn)])
        assert summary.results[0].ok is True


class TestLaneAffinityResilienceAndHeartbeat:
    def test_fixed_workers_keep_lane_affinity_across_queued_scenarios(self, tmp_path: Path) -> None:
        pool = _make_pool(4)
        scheduler = LaneScheduler(
            lease_manager=LaneLeaseManager(lane_count=4),
            pool=pool,
            run_id=generate_run_id(1_735_420_800),
            artifact_root=tmp_path,
            worker_count=4,
        )
        scenarios = [ScheduledScenario(f"SS-SM-{idx:02d}", lambda r: r.lane_id) for idx in range(1, 9)]
        summary = scheduler.run(scenarios)
        assert all(res.ok for res in summary.results)
        worker_lanes: dict[str, set[str]] = {}
        for res in summary.results:
            worker_lanes.setdefault(res.worker_name, set()).add(res.lane_id)
        assert all(len(lanes) == 1 for lanes in worker_lanes.values())

    def test_acquire_exhaustion_on_retry_does_not_abort_sibling_scenarios(self, tmp_path: Path) -> None:
        pool = _make_pool(1)
        lease_mgr = LaneLeaseManager(lane_count=1)
        scheduler = LaneScheduler(
            lease_manager=lease_mgr,
            pool=pool,
            run_id=generate_run_id(1_735_420_800),
            artifact_root=tmp_path,
            worker_count=1,
            cleanup_fn=lambda _r: False,
        )
        summary = scheduler.run(
            [
                ScheduledScenario("SS-SM-01", lambda _r: "ok", max_retries=1),
                ScheduledScenario("SS-SM-02", lambda _r: "never"),
            ]
        )
        assert len(summary.results) == 2
        assert summary.results[0].ok is False
        assert summary.results[0].quarantined is True
        assert summary.results[0].attempts == 1
        assert "CleanupFailed" in summary.results[0].error
        assert "RetryAcquireFailed" in summary.results[0].error
        assert summary.results[1].ok is False
        assert summary.results[1].lane_id == ""
        assert summary.results[1].attempts == 0
        assert "LeaseUnavailableError" in summary.results[1].error

    def test_transient_lease_contention_waits_and_succeeds(self, tmp_path: Path) -> None:
        pool = _make_pool(1)
        lease_mgr = LaneLeaseManager(lane_count=1)
        blocker = lease_mgr.acquire("1735420800-a1b2c3", "SS-BLOCKER", "00001111")

        def release_soon() -> None:
            threading.Event().wait(0.05)
            lease_mgr.release(blocker.lane_id, blocker.owner_token, cleanup_ok=True)

        releaser = threading.Thread(target=release_soon)
        releaser.start()
        try:
            scheduler = LaneScheduler(
                lease_manager=lease_mgr,
                pool=pool,
                run_id=generate_run_id(1_735_420_800),
                artifact_root=tmp_path,
                worker_count=1,
                acquire_timeout_seconds=1.0,
                acquire_poll_seconds=0.01,
            )
            summary = scheduler.run([ScheduledScenario("SS-SM-01", lambda r: r.lane_id)])
        finally:
            releaser.join(timeout=2.0)

        assert summary.results[0].ok is True
        assert summary.results[0].lane_id == "L01"

    def test_worker_thread_exception_preserves_sibling_results(self, tmp_path: Path) -> None:
        pool = _make_pool(2)
        scheduler = LaneScheduler(
            lease_manager=LaneLeaseManager(lane_count=2),
            pool=pool,
            run_id=generate_run_id(1_735_420_800),
            artifact_root=tmp_path,
            worker_count=2,
        )
        summary = scheduler.run(
            [
                ScheduledScenario("invalid lowercase id", lambda _r: "boom"),
                ScheduledScenario("SS-SM-02", lambda _r: "good"),
            ]
        )
        assert len(summary.results) == 2
        assert summary.results[0].ok is False
        assert "LaneIdError" in summary.results[0].error
        assert summary.results[1].ok is True
        assert summary.results[1].value == "good"

    def test_shared_page_failure_closes_fresh_context_and_registry_releases_refs(self, tmp_path: Path) -> None:
        shared_page = _FakePage("shared")
        created_contexts: list[_FakeContext] = []

        def factory(_b: Any, persona: str, _w: str, _l: str) -> tuple[_FakeContext, _FakePage]:
            ctx = _FakeContext(persona)
            created_contexts.append(ctx)
            return ctx, shared_page

        scheduler = LaneScheduler(
            lease_manager=LaneLeaseManager(lane_count=1),
            pool=_make_pool(1),
            run_id=generate_run_id(1_735_420_800),
            artifact_root=tmp_path,
            worker_count=1,
            context_factory=factory,
        )

        def scenario_fn(resources: LaneWorkerResources) -> None:
            resources.open_identity_page("alex")
            resources.open_identity_page("casey")

        summary = scheduler.run([ScheduledScenario("SS-SM-01", scenario_fn)])
        assert summary.results[0].ok is False
        assert "SharedPageError" in summary.results[0].error
        assert len(created_contexts) == 2
        assert all(ctx.closed for ctx in created_contexts)

        # Weakref registry releases closed contexts/pages after references drop.
        ctx_ref = weakref.ref(created_contexts[0])
        created_contexts.clear()
        gc.collect()
        assert ctx_ref() is None

    def test_guard_violation_during_cleanup_fails_and_quarantines(self, tmp_path: Path) -> None:
        run_id = generate_run_id(1_735_420_800)
        pool = _make_pool(1)

        def cleanup_emits_foreign(resources: LaneWorkerResources) -> bool:
            _ctx, page = resources.open_identity_page("alex")
            try:
                page.emit_request(f"https://dev.kernelworx.app/lanes?lane=L02&run={run_id}")
            except CrossLaneRequestError:
                pass
            return True

        scheduler = LaneScheduler(
            lease_manager=LaneLeaseManager(lane_count=1),
            pool=pool,
            run_id=run_id,
            artifact_root=tmp_path,
            worker_count=1,
            context_factory=_fresh_context_factory,
            cleanup_fn=cleanup_emits_foreign,
        )
        summary = scheduler.run([ScheduledScenario("SS-SM-01", lambda _r: "ok")])
        assert summary.results[0].ok is False
        assert summary.results[0].quarantined is True
        assert "CrossLaneRequestError" in summary.results[0].error

    def test_scenario_time_violation_with_clean_cleanup_does_not_quarantine(self, tmp_path: Path) -> None:
        run_id = generate_run_id(1_735_420_800)
        pool = _make_pool(1)
        lease_mgr = LaneLeaseManager(lane_count=1)

        def scenario_emits_foreign(resources: LaneWorkerResources) -> None:
            _ctx, page = resources.open_identity_page("alex")
            try:
                page.emit_request("https://dev.kernelworx.app/lanes?lane=L02&tab=slots")
            except CrossLaneRequestError:
                pass

        def clean_cleanup(resources: LaneWorkerResources) -> bool:
            return True

        scheduler = LaneScheduler(
            lease_manager=lease_mgr,
            pool=pool,
            run_id=run_id,
            artifact_root=tmp_path,
            worker_count=1,
            context_factory=_fresh_context_factory,
            cleanup_fn=clean_cleanup,
        )
        summary = scheduler.run([ScheduledScenario("SS-SM-01", scenario_emits_foreign)])
        assert summary.results[0].ok is False
        assert summary.results[0].cleanup_ok is True
        assert summary.results[0].quarantined is False
        assert "CrossLaneRequestError" in summary.results[0].error
        # The lane returns to the pool: a later scenario is not starved by it.
        assert lease_mgr.snapshot()["lanes"]["L01"]["state"] == LaneState.AVAILABLE.value

        followup = LaneScheduler(
            lease_manager=lease_mgr,
            pool=pool,
            run_id=run_id,
            artifact_root=tmp_path,
            worker_count=1,
            context_factory=_fresh_context_factory,
        )
        followup_summary = followup.run([ScheduledScenario("SS-SM-02", lambda _r: "still healthy")])
        assert followup_summary.results[0].ok is True
        assert followup_summary.results[0].lane_id == "L01"

    def test_cleanup_time_violation_is_reported_after_scenario_time_one(self, tmp_path: Path) -> None:
        run_id = generate_run_id(1_735_420_800)
        pool = _make_pool(1)
        foreign_data_id = f"{run_id}-SS-SM-02-L02-99990000"

        def scenario_emits_foreign(resources: LaneWorkerResources) -> None:
            _ctx, page = resources.open_identity_page("alex")
            try:
                page.emit_request("https://dev.kernelworx.app/lanes?lane=L02&tab=slots")
            except CrossLaneRequestError:
                pass

        def cleanup_emits_foreign_data_id(resources: LaneWorkerResources) -> bool:
            try:
                resources.check_request(f'{{"dataId":"{foreign_data_id}"}}')
            except CrossLaneRequestError:
                pass
            return True

        scheduler = LaneScheduler(
            lease_manager=LaneLeaseManager(lane_count=1),
            pool=pool,
            run_id=run_id,
            artifact_root=tmp_path,
            worker_count=1,
            context_factory=_fresh_context_factory,
            cleanup_fn=cleanup_emits_foreign_data_id,
        )
        summary = scheduler.run([ScheduledScenario("SS-SM-01", scenario_emits_foreign)])
        result = summary.results[0]
        assert result.ok is False
        assert result.cleanup_ok is False
        assert result.quarantined is True
        # Both violations are reported: the scenario-time one first, the cleanup-time one appended.
        assert result.error.count("CrossLaneRequestError") == 2
        assert result.error.index("foreign lane token") < result.error.index("foreign DATA_ID")

    def test_async_violation_after_scenario_return_fails_and_is_reported(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        run_id = generate_run_id(1_735_420_800)
        pool = _make_pool(1)
        lease_mgr = LaneLeaseManager(lane_count=1)
        foreign_data_id = f"{run_id}-SS-SM-02-L02-99990000"
        go = threading.Event()
        done = threading.Event()

        def scenario_spawns_helper(resources: LaneWorkerResources) -> None:
            def helper() -> None:
                if go.wait(10):
                    try:
                        resources.check_request(f'{{"dataId":"{foreign_data_id}"}}')
                    except CrossLaneRequestError:
                        pass
                    done.set()

            thread = threading.Thread(target=helper, name="ss-async-violation-helper", daemon=True)
            thread.start()

        original_stop = scheduler_module._LeaseHeartbeat.stop

        def gated_stop(self: Any) -> None:
            go.set()
            done.wait(10)
            original_stop(self)

        # The barrier: the helper's forbidden request lands after the scenario check
        # (which sees an empty list, ok=True) but before heartbeat.stop() returns,
        # so it is inside the window the cleanup baseline used to swallow.
        monkeypatch.setattr(scheduler_module._LeaseHeartbeat, "stop", gated_stop)
        scheduler = LaneScheduler(
            lease_manager=lease_mgr,
            pool=pool,
            run_id=run_id,
            artifact_root=tmp_path,
            worker_count=1,
            context_factory=_fresh_context_factory,
            cleanup_fn=lambda _resources: True,
        )
        summary = scheduler.run([ScheduledScenario("SS-SM-01", scenario_spawns_helper)])
        assert done.is_set()
        assert summary.results[0].ok is False
        assert "CrossLaneRequestError" in summary.results[0].error
        # Scenario-time policy: the lane is not quarantined and returns to the pool.
        assert summary.results[0].cleanup_ok is True
        assert summary.results[0].quarantined is False
        assert lease_mgr.snapshot()["lanes"]["L01"]["state"] == LaneState.AVAILABLE.value

    def test_non_guard_exception_after_violation_keeps_both_in_error(self, tmp_path: Path) -> None:
        run_id = generate_run_id(1_735_420_800)
        pool = _make_pool(1)
        lease_mgr = LaneLeaseManager(lane_count=1)

        def scenario_violates_then_raises(resources: LaneWorkerResources) -> None:
            _ctx, page = resources.open_identity_page("alex")
            try:
                page.emit_request("https://dev.kernelworx.app/lanes?lane=L02&tab=slots")
            except CrossLaneRequestError:
                pass
            raise RuntimeError("boom")

        def clean_cleanup(resources: LaneWorkerResources) -> bool:
            return True

        scheduler = LaneScheduler(
            lease_manager=lease_mgr,
            pool=pool,
            run_id=run_id,
            artifact_root=tmp_path,
            worker_count=1,
            context_factory=_fresh_context_factory,
            cleanup_fn=clean_cleanup,
        )
        summary = scheduler.run([ScheduledScenario("SS-SM-01", scenario_violates_then_raises)])
        result = summary.results[0]
        assert result.ok is False
        # The non-guard exception is reported, and the caught guard violation is not lost.
        assert "RuntimeError: boom" in result.error
        assert "CrossLaneRequestError" in result.error
        assert "foreign lane token" in result.error
        assert result.cleanup_ok is True
        assert result.quarantined is False
        assert lease_mgr.snapshot()["lanes"]["L01"]["state"] == LaneState.AVAILABLE.value

    def test_browser_closed_when_resource_construction_fails(self, tmp_path: Path) -> None:
        blocker_file = tmp_path / "not-a-directory"
        blocker_file.write_text("file", encoding="utf-8")
        browsers: list[_FakeBrowser] = []

        def browser_factory(worker: str) -> _FakeBrowser:
            browser = _FakeBrowser(worker)
            browsers.append(browser)
            return browser

        scheduler = LaneScheduler(
            lease_manager=LaneLeaseManager(lane_count=1),
            pool=_make_pool(1),
            run_id=generate_run_id(1_735_420_800),
            artifact_root=blocker_file,
            worker_count=1,
            browser_factory=browser_factory,
        )
        summary = scheduler.run([ScheduledScenario("SS-SM-01", lambda _r: "ok")])
        assert summary.results[0].ok is False
        assert summary.results[0].quarantined is True
        assert "SetupFailedWithoutCleanup" in summary.results[0].error
        assert len(browsers) == 1
        assert browsers[0].closed is True

    def test_invalid_heartbeat_interval_rejected(self, tmp_path: Path) -> None:
        for bad_interval in (0, -1.0, float("nan"), float("inf"), True, "fast"):
            with pytest.raises(LeaseError, match="heartbeat_interval_seconds must be a finite positive"):
                LaneScheduler(
                    lease_manager=LaneLeaseManager(lane_count=1),
                    pool=_make_pool(1),
                    run_id=generate_run_id(1_735_420_800),
                    artifact_root=tmp_path,
                    worker_count=1,
                    heartbeat_interval_seconds=bad_interval,  # type: ignore[arg-type]
                )

    def test_close_error_closes_remaining_contexts_and_still_releases_lane(self, tmp_path: Path) -> None:
        pool = _make_pool(1)
        lease_mgr = LaneLeaseManager(lane_count=1)
        contexts: list[_FakeContext] = []

        def ctx_factory(_b: Any, persona: str, _w: str, _l: str) -> tuple[_FakeContext, _FakePage]:
            ctx = _FakeContext(persona, fail_close=(persona == "alex"))
            contexts.append(ctx)
            return ctx, _FakePage(persona)

        scheduler = LaneScheduler(
            lease_manager=lease_mgr,
            pool=pool,
            run_id=generate_run_id(1_735_420_800),
            artifact_root=tmp_path,
            worker_count=1,
            context_factory=ctx_factory,
        )

        def scenario_fn(resources: LaneWorkerResources) -> None:
            resources.open_identity_page("alex")
            resources.open_identity_page("casey")

        summary = scheduler.run([ScheduledScenario("SS-SM-01", scenario_fn)])
        assert all(ctx.closed for ctx in contexts)
        assert summary.results[0].ok is False
        assert summary.results[0].quarantined is True
        assert "ResourceCloseError" in summary.results[0].error
        assert lease_mgr.quarantined_lanes()[0].lane_id == "L01"

    def test_setup_failure_quarantines_lane_instead_of_releasing_available(self, tmp_path: Path) -> None:
        pool = _make_pool(1)
        lease_mgr = LaneLeaseManager(lane_count=1)

        def exploding_sessions(_pool: Any, _lane_id: str) -> dict[str, LaneApiSession]:
            raise RuntimeError("Cognito timeout during setup")

        scheduler = LaneScheduler(
            lease_manager=lease_mgr,
            pool=pool,
            run_id=generate_run_id(1_735_420_800),
            artifact_root=tmp_path,
            worker_count=1,
            api_session_factory=exploding_sessions,
        )
        summary = scheduler.run([ScheduledScenario("SS-SM-01", lambda _r: "ok")])
        assert summary.results[0].ok is False
        assert summary.results[0].cleanup_ok is False
        assert summary.results[0].quarantined is True
        assert "SetupFailedWithoutCleanup" in summary.results[0].error
        assert lease_mgr.snapshot()["lanes"]["L01"]["state"] == LaneState.QUARANTINED.value

    def test_heartbeat_renews_lease_and_quarantines_on_lost_ownership(self, tmp_path: Path) -> None:
        pool = _make_pool(1)
        lease_mgr = LaneLeaseManager(lane_count=1, default_ttl_seconds=60.0)
        scheduler = LaneScheduler(
            lease_manager=lease_mgr,
            pool=pool,
            run_id=generate_run_id(1_735_420_800),
            artifact_root=tmp_path,
            worker_count=1,
            heartbeat_interval_seconds=0.02,
        )

        def slow_scenario(_res: LaneWorkerResources) -> str:
            threading.Event().wait(0.08)
            return "done"

        summary = scheduler.run([ScheduledScenario("SS-SM-01", slow_scenario)])
        assert summary.results[0].ok is True
        renews = [entry for entry in lease_mgr.snapshot()["audit"] if entry["action"] == "RENEW"]
        assert len(renews) >= 1

        # Lost ownership during heartbeat marks attempt failed and quarantined.
        lease_mgr2 = LaneLeaseManager(lane_count=1, default_ttl_seconds=60.0)
        scheduler2 = LaneScheduler(
            lease_manager=lease_mgr2,
            pool=_make_pool(1),
            run_id=generate_run_id(1_735_420_800),
            artifact_root=tmp_path / "lost-hb",
            worker_count=1,
            heartbeat_interval_seconds=0.02,
        )

        def steal_during_run(resources: LaneWorkerResources) -> str:
            lease_mgr2.override_release(resources.lane_id, operator="ops", reason="simulate steal", force=True)
            threading.Event().wait(0.08)
            return "done"

        summary2 = scheduler2.run([ScheduledScenario("SS-SM-01", steal_during_run)])
        assert summary2.results[0].ok is False
        assert "HeartbeatFailed" in summary2.results[0].error
        assert summary2.results[0].quarantined is True

    def test_mismatched_pool_lanes_or_ephemeral_run_id_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(LeaseError, match="do not match provisioned pool lanes"):
            LaneScheduler(
                lease_manager=LaneLeaseManager(lane_count=4),
                pool=_make_pool(2),
                run_id=generate_run_id(1_735_420_800),
                artifact_root=tmp_path,
                worker_count=2,
            )

        run_a = generate_run_id(1_735_420_800)
        run_b = generate_run_id(1_735_420_801)
        eph_pool = _make_pool(2, pool_mode=PoolMode.EPHEMERAL, run_id=run_a)
        with pytest.raises(LeaseError, match="does not match scheduler run_id"):
            LaneScheduler(
                lease_manager=LaneLeaseManager(lane_count=2),
                pool=eph_pool,
                run_id=run_b,
                artifact_root=tmp_path,
                worker_count=2,
            )


class TestLegacySerialBehaviorAndQuarantine:
    def test_legacy_serial_mode_preserves_order_and_single_worker(self, tmp_path: Path) -> None:
        order: list[str] = []
        pool = _make_pool(4)
        scheduler = LaneScheduler(
            lease_manager=LaneLeaseManager(lane_count=4),
            pool=pool,
            run_id=generate_run_id(1_735_420_800),
            artifact_root=tmp_path,
            worker_count=4,
            enabled=False,
        )
        scenarios = [
            ScheduledScenario(
                f"SS-SM-{idx:02d}",
                lambda _res, name=f"SS-SM-{idx:02d}": order.append(name) or name,
            )
            for idx in range(1, 5)
        ]
        summary = scheduler.run(scenarios)
        assert summary.serial_mode is True
        assert summary.max_concurrent_workers == 1
        assert order == ["SS-SM-01", "SS-SM-02", "SS-SM-03", "SS-SM-04"]

    def test_failed_cleanup_quarantines_lane_and_retries_on_different_clean_lane(self, tmp_path: Path) -> None:
        pool = _make_pool(2)
        lease_mgr = LaneLeaseManager(lane_count=2)
        seen_lanes: list[str] = []
        cleanup_calls = [0]

        def cleanup_fn(_res: LaneWorkerResources) -> bool:
            cleanup_calls[0] += 1
            return cleanup_calls[0] > 1

        scheduler = LaneScheduler(
            lease_manager=lease_mgr,
            pool=pool,
            run_id=generate_run_id(1_735_420_800),
            artifact_root=tmp_path,
            worker_count=1,
            cleanup_fn=cleanup_fn,
        )

        def scenario_fn(resources: LaneWorkerResources) -> str:
            seen_lanes.append(resources.lane_id)
            return resources.lane_id

        summary = scheduler.run([ScheduledScenario("SS-SM-05", scenario_fn, max_retries=1)])
        assert len(seen_lanes) == 2
        assert seen_lanes[0] != seen_lanes[1]
        assert summary.results[0].ok is True
        assert summary.results[0].attempts == 2
        assert summary.quarantined_lanes == (seen_lanes[0],)
        snap = lease_mgr.snapshot()
        assert snap["lanes"][seen_lanes[0]]["state"] == LaneState.QUARANTINED.value

    def test_scheduler_refuses_not_provisioned_pool_and_validates_pytest_option(self, tmp_path: Path) -> None:
        not_provisioned = _make_pool(2, provisioned=False)
        with pytest.raises(RuntimeError, match="must be provisioned before starting"):
            LaneScheduler(
                lease_manager=LaneLeaseManager(lane_count=2),
                pool=not_provisioned,
                run_id=generate_run_id(1_735_420_800),
                artifact_root=tmp_path,
                worker_count=2,
            )

        assert resolve_scheduler_config(None).enabled is False
        assert resolve_scheduler_config(None).worker_count == 1
        assert resolve_scheduler_config(None).pool_lane_count == 4
        assert resolve_scheduler_config(2).enabled is True
        assert resolve_scheduler_config(2).worker_count == 2
        assert resolve_scheduler_config(2).pool_lane_count == 4
        assert resolve_scheduler_config(4).enabled is True
        assert resolve_scheduler_config(4).worker_count == 4
        assert resolve_scheduler_config(4).pool_lane_count == 4
        assert resolve_scheduler_config(6).pool_lane_count == 6
        with pytest.raises(RuntimeError, match="worker_count must be between"):
            resolve_scheduler_config(99)
        with pytest.raises(LeaseError, match="pool_lane_count"):
            resolve_scheduler_config(4, pool_lane_count=2)

        class _FakeGroup:
            def __init__(self) -> None:
                self.options: dict[str, dict[str, Any]] = {}

            def addoption(self, name: str, **kwargs: Any) -> None:
                self.options[name] = kwargs

        class _FakeParser:
            def __init__(self) -> None:
                self.group = _FakeGroup()

            def getgroup(self, _name: str, _desc: str) -> _FakeGroup:
                return self.group

        class _FakeConfig:
            def __init__(self, value: int | None) -> None:
                self.value = value
                self._ss_lane_config: Any = None

            def getoption(self, _name: str, default: Any = None) -> Any:
                return default if self.value is None else self.value

        parser = _FakeParser()
        pytest_addoption(parser)
        assert "--ss-lanes" in parser.group.options
        assert parser.group.options["--ss-lanes"]["default"] is None

        default_cfg = _FakeConfig(None)
        pytest_configure(default_cfg)
        assert default_cfg._ss_lane_config.enabled is False

        opt_in_cfg = _FakeConfig(4)
        pytest_configure(opt_in_cfg)
        assert opt_in_cfg._ss_lane_config.enabled is True
        assert opt_in_cfg._ss_lane_config.worker_count == 4

        # Verify tests/e2e/conftest.py registers the hooks and fixtures for pytest discovery.
        from tests.e2e import conftest as e2e_conftest

        assert callable(e2e_conftest.pytest_addoption)
        assert callable(e2e_conftest.pytest_configure)
        assert callable(e2e_conftest.ss_lane_config)
        assert callable(e2e_conftest.ss_lane_lease_manager)
