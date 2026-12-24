from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from tests.e2e.utils.show_sell_lane_leases import (
    DEFAULT_WORKERS,
    MAX_LANES,
    FileLeaseStore,
    LaneLeaseManager,
    LaneState,
    LeaseError,
    LeaseUnavailableError,
    RetryCollisionError,
)


class _ManualClock:
    def __init__(self, now: float = 1_735_420_800.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class TestDefaultsAndBounds:
    def test_default_four_workers_and_bounded_max(self) -> None:
        mgr = LaneLeaseManager()
        assert mgr.lane_count == DEFAULT_WORKERS == 4

        max_mgr = LaneLeaseManager(lane_count=MAX_LANES)
        assert max_mgr.lane_count == MAX_LANES == 16

        for bad in (0, -1, MAX_LANES + 1):
            with pytest.raises(LeaseError, match="lane_count must be between"):
                LaneLeaseManager(lane_count=bad)

        for bad_ttl in (0, -5.0, float("nan"), float("inf"), float("-inf"), True, "60"):
            with pytest.raises(LeaseError, match="finite positive number"):
                LaneLeaseManager(default_ttl_seconds=bad_ttl)  # type: ignore[arg-type]

        mismatched = LaneLeaseManager(lane_count=2)
        with pytest.raises(LeaseError, match="does not match manager lane_count"):
            LaneLeaseManager(store=mismatched._store, lane_count=4)


class TestCompetingAcquisition:
    def test_eight_threads_competing_for_four_lanes_get_disjoint_leases(self) -> None:
        mgr = LaneLeaseManager(lane_count=4)
        barrier = threading.Barrier(8)
        acquired = []
        rejected = []
        lock = threading.Lock()

        def worker(idx: int) -> None:
            barrier.wait()
            try:
                lease = mgr.acquire("1735420800-a1b2c3", f"SS-SM-{idx:02d}", f"{idx:08x}")
            except LeaseUnavailableError as exc:
                with lock:
                    rejected.append(exc)
                return
            with lock:
                acquired.append(lease)

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(worker, range(8)))

        assert len(acquired) == 4
        assert len(rejected) == 4
        assert len({lease.lane_id for lease in acquired}) == 4
        assert len({lease.owner_token for lease in acquired}) == 4

    def test_file_lease_store_prevents_competing_acquisition_across_instances(self, tmp_path: Path) -> None:
        state_file = tmp_path / "lanes.json"
        store_a = FileLeaseStore(state_file, lane_count=2)
        store_b = FileLeaseStore(state_file, lane_count=2)
        mgr_a = LaneLeaseManager(store=store_a, lane_count=2)
        mgr_b = LaneLeaseManager(store=store_b, lane_count=2)

        lease1 = mgr_a.acquire("1735420800-a1b2c3", "SS-SM-01", "11111111")
        lease2 = mgr_b.acquire("1735420800-a1b2c3", "SS-SM-02", "22222222")
        assert lease1.lane_id != lease2.lane_id

        with pytest.raises(LeaseUnavailableError):
            mgr_a.acquire("1735420800-a1b2c3", "SS-SM-03", "33333333")

        mgr_b.release(lease2.lane_id, lease2.owner_token, cleanup_ok=True)
        lease3 = mgr_a.acquire("1735420800-a1b2c3", "SS-SM-03", "33333333")
        assert lease3.lane_id == lease2.lane_id


class TestHeartbeatAndExpiry:
    def test_renew_extends_lease_and_rejects_wrong_token_or_expired_lease(self) -> None:
        clock = _ManualClock()
        mgr = LaneLeaseManager(lane_count=1, default_ttl_seconds=60.0, clock=clock)
        lease = mgr.acquire("1735420800-a1b2c3", "SS-SM-01", "aaaaaaaa")
        assert lease.expires_at == clock.now + 60.0

        clock.advance(45.0)
        renewed = mgr.renew(lease.lane_id, lease.owner_token)
        assert renewed.heartbeat_at == clock.now
        assert renewed.expires_at == clock.now + 60.0

        with pytest.raises(LeaseError, match="owner token mismatch"):
            mgr.renew(lease.lane_id, "wrong-token")

        clock.advance(60.0)
        expired = mgr.expired_leases()
        assert len(expired) == 1
        assert expired[0].lane_id == lease.lane_id

        with pytest.raises(LeaseError, match="expired"):
            mgr.renew(lease.lane_id, lease.owner_token)

        with pytest.raises(LeaseUnavailableError):
            mgr.acquire("1735420800-a1b2c3", "SS-SM-02", "bbbbbbbb")


class TestRetryCollisionAndQuarantine:
    def test_duplicate_attempt_id_raises_retry_collision_even_after_release(self) -> None:
        mgr = LaneLeaseManager(lane_count=2)
        lease = mgr.acquire("1735420800-a1b2c3", "SS-SM-05", "12345678")
        mgr.release(lease.lane_id, lease.owner_token, cleanup_ok=True)

        with pytest.raises(RetryCollisionError, match="retry collision"):
            mgr.acquire("1735420800-a1b2c3", "SS-SM-05", "12345678")

        retry_lease = mgr.acquire("1735420800-a1b2c3", "SS-SM-05", "87654321")
        assert retry_lease.attempt_id == "87654321"

    def test_pipe_separator_in_ids_does_not_collide_attempt_keys(self) -> None:
        mgr = LaneLeaseManager(lane_count=2)
        first = mgr.acquire("run|a", "b", "c")
        second = mgr.acquire("run", "a|b", "c")
        assert first.lane_id != second.lane_id

    def test_failed_cleanup_moves_lane_to_quarantined_and_never_releases(self) -> None:
        clock = _ManualClock()
        mgr = LaneLeaseManager(lane_count=2, default_ttl_seconds=30.0, clock=clock)
        lease = mgr.acquire("1735420800-a1b2c3", "SS-SM-07", "1111aaaa")

        with pytest.raises(LeaseError, match="owner token mismatch"):
            mgr.release(lease.lane_id, "not-the-owner", cleanup_ok=False, failure_reason="bad actor")

        record = mgr.release(lease.lane_id, lease.owner_token, cleanup_ok=False, failure_reason="residue left")
        assert record.state == LaneState.QUARANTINED
        assert record.quarantine_reason == "residue left"
        # FIX-AC-10: quarantined lane retains its active lease for owner tracking.
        assert record.lease is not None
        assert record.lease.owner_token == lease.owner_token
        assert [rec.lane_id for rec in mgr.quarantined_lanes()] == [lease.lane_id]

        # Owner can still renew while holding the quarantined lane (before expiry).
        clock.advance(10.0)
        renewed_q = mgr.renew(lease.lane_id, lease.owner_token)
        assert renewed_q.heartbeat_at == clock.now

        clock.advance(10_000.0)
        retry = mgr.acquire(
            "1735420800-a1b2c3",
            "SS-SM-07",
            "2222bbbb",
            preferred_lane_id=lease.lane_id,
        )
        assert retry.lane_id != lease.lane_id

        mgr.release(retry.lane_id, retry.owner_token, cleanup_ok=False, failure_reason="second failure")
        with pytest.raises(LeaseUnavailableError):
            mgr.acquire("1735420800-a1b2c3", "SS-SM-08", "3333cccc")

        # Once deletion is verified, the owner token can release its quarantined lane.
        with pytest.raises(LeaseError, match="owner token mismatch"):
            mgr.release(retry.lane_id, "wrong-token", cleanup_ok=True)
        released = mgr.release(retry.lane_id, retry.owner_token, cleanup_ok=True)
        assert released.state == LaneState.AVAILABLE
        assert released.lease is None


class TestOverride:
    def test_override_clears_quarantine_with_audit_and_guards_active_lease(self) -> None:
        clock = _ManualClock()
        mgr = LaneLeaseManager(lane_count=1, default_ttl_seconds=60.0, clock=clock)
        lease = mgr.acquire("1735420800-a1b2c3", "SS-SM-09", "aaaaaaaa")

        with pytest.raises(LeaseError, match="operator must be a non-empty"):
            mgr.override_release(lease.lane_id, operator="", reason="manual clear")
        with pytest.raises(LeaseError, match="reason must be a non-empty"):
            mgr.override_release(lease.lane_id, operator="ops", reason="   ")
        with pytest.raises(LeaseError, match="without force=True"):
            mgr.override_release(lease.lane_id, operator="ops", reason="early steal")

        cleared = mgr.override_release(lease.lane_id, operator="ops", reason="stuck worker", force=True)
        assert cleared.state == LaneState.AVAILABLE
        with pytest.raises(LeaseError, match="state is AVAILABLE"):
            mgr.renew(lease.lane_id, lease.owner_token)

        next_lease = mgr.acquire("1735420800-a1b2c3", "SS-SM-09", "bbbbbbbb")
        mgr.quarantine(next_lease.lane_id, next_lease.owner_token, "cleanup threw")
        restored = mgr.override_release(next_lease.lane_id, operator="ops", reason="verified clean in database")
        assert restored.state == LaneState.AVAILABLE

        snap = mgr.snapshot()
        acquires = [entry for entry in snap["audit"] if entry["action"] == "ACQUIRE"]
        assert acquires[0]["prior_state"] == "AVAILABLE"
        assert acquires[0]["prior_run_id"] == ""
        assert acquires[0]["prior_scenario_id"] == ""
        assert acquires[0]["prior_attempt_id"] == ""
        overrides = [entry for entry in snap["audit"] if entry["action"] == "OVERRIDE_RELEASE"]
        assert len(overrides) == 2
        assert overrides[0]["prior_state"] == "LEASED"
        assert overrides[1]["prior_state"] == "QUARANTINED"
        assert overrides[1]["operator"] == "ops"
        assert overrides[1]["reason"] == "verified clean in database"
