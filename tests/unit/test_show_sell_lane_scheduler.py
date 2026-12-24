from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest

from tests.e2e.utils.show_sell_lane_ids import generate_run_id
from tests.e2e.utils.show_sell_lane_leases import LaneLeaseManager, LaneState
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
    LaneScheduler,
    LaneWorkerResources,
    ScheduledScenario,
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
    def __init__(self, label: str) -> None:
        self.label = label
        self.closed = False

    def close(self) -> None:
        self.closed = True


class _FakePage:
    def __init__(self, label: str) -> None:
        self.label = label


def _make_pool(lane_count: int = 4, *, provisioned: bool = True) -> Any:
    specs = build_lane_specs(lane_count=lane_count, pool_mode=PoolMode.PERSISTENT_DEV)
    credentials = {
        acct.username: generate_strong_password() for lane in specs.values() for acct in lane.accounts.values()
    }
    pool = provision_lane_pool(
        cognito_client=_FakeCognito(),
        user_pool_id="us-east-1_Pool123",
        credentials=credentials,
        lane_count=lane_count,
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


def _fresh_context_factory(_browser: Any, persona: str, worker_name: str) -> tuple[_FakeContext, _FakePage]:
    return _FakeContext(f"{worker_name}:{persona}"), _FakePage(f"{worker_name}:{persona}")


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

        def scenario_fn(resources: LaneWorkerResources) -> str:
            barrier.wait()
            alex_ctx, alex_page = resources.open_identity_page("alex")
            morgan_ctx, morgan_page = resources.open_identity_page("morgan")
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
            browser_factory=lambda worker: {"browser": worker},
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
    def test_reusing_page_or_context_across_identities_raises_shared_page_error(self, tmp_path: Path) -> None:
        shared_ctx = _FakeContext("shared")
        shared_page = _FakePage("shared")

        def bad_page_factory(_browser: Any, persona: str, _worker: str) -> tuple[_FakeContext, _FakePage]:
            return _FakeContext(persona), shared_page

        def bad_ctx_factory(_browser: Any, persona: str, _worker: str) -> tuple[_FakeContext, _FakePage]:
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

    def test_cross_lane_request_guard_blocks_foreign_data_id_lane_and_email(self, tmp_path: Path) -> None:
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
        )

        def scenario_fn(resources: LaneWorkerResources) -> None:
            resources.check_request(f"Smoke Pack 3149 {resources.data_id} by ss-lane-01-alex@example.com")
            with pytest.raises(CrossLaneRequestError, match="foreign DATA_ID"):
                resources.check_request(f'{{"dataId":"{foreign_data_id}"}}')
            with pytest.raises(CrossLaneRequestError, match="foreign DATA_ID"):
                resources.check_request(f'{{"city":"Denver-{foreign_data_id}"}}')
            with pytest.raises(CrossLaneRequestError, match="foreign lane identity"):
                resources.check_request("invite ss-lane-02-morgan@example.com")
            with pytest.raises(CrossLaneRequestError, match="foreign lane token"):
                resources.check_request("header X-Lane=L02")

        summary = scheduler.run([ScheduledScenario("SS-SM-01", scenario_fn)])
        assert summary.results[0].ok is True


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
        assert resolve_scheduler_config(4).enabled is True
        assert resolve_scheduler_config(4).worker_count == 4
        with pytest.raises(RuntimeError, match="worker_count must be between"):
            resolve_scheduler_config(99)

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
