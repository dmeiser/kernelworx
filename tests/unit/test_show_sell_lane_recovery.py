"""Stage 9.2.3 — quarantine recovery and the expired-run janitor, offline.

The five families the work order names — lane-unavailable,
active-canary-survival, expired-cleanup, heartbeat-race, and
no-release-on-schedule — plus the boundaries that pin the janitor's scope:
quarantined runs are not interrupted runs, and the janitor never mutates a
lease record.
"""

from __future__ import annotations

import threading

import pytest

from tests.e2e.utils.show_sell_lane_leases import (
    LaneLeaseManager,
    LaneState,
    LeaseUnavailableError,
    RetryCollisionError,
)
from tests.e2e.utils.show_sell_lane_recovery import (
    ExpiredRunJanitor,
    InMemoryRunDataStore,
    JanitorOutcome,
    retry_acquire,
    retry_exclusions,
)


class _ManualClock:
    def __init__(self, now: float = 1_735_420_800.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


RUN_A = "1735420800-a1b2c3"
RUN_B = "1735420801-b2c3d4"
RUN_CANARY = "1735420802-c3d4e5"
RUN_ALIVE = "1735420803-d4e5f6"
SCENARIO = "SS-SM-01"


class TestQuarantineAndRetryLanes:
    def test_failed_cleanup_quarantines_the_lane_and_the_retry_lands_elsewhere(self) -> None:
        clock = _ManualClock()
        mgr = LaneLeaseManager(lane_count=4, clock=clock)
        lease = mgr.acquire(RUN_A, SCENARIO, "aaaaaaaa", ttl_seconds=900.0)
        assert lease.lane_id == "L01"

        record = mgr.release(
            lease.lane_id,
            lease.owner_token,
            cleanup_ok=False,
            failure_reason="CleanupFailed: residue survived the sweep",
        )
        assert record.state == LaneState.QUARANTINED
        assert record.quarantine_reason == "CleanupFailed: residue survived the sweep"
        assert record.quarantined_run_id == RUN_A
        assert record.quarantined_scenario_id == SCENARIO

        retry = retry_acquire(mgr, RUN_A, SCENARIO, "bbbbbbbb", failed_lane_id=lease.lane_id, ttl_seconds=900.0)
        assert retry.lane_id != lease.lane_id
        assert retry.lane_id == "L02"

        after = mgr.snapshot()["lanes"]
        assert after[lease.lane_id]["state"] == LaneState.QUARANTINED.value
        assert after[retry.lane_id]["state"] == LaneState.LEASED.value
        assert after[retry.lane_id]["lease"]["run_id"] == RUN_A

    def test_retry_without_a_clean_lane_is_unavailable(self) -> None:
        clock = _ManualClock()
        mgr = LaneLeaseManager(lane_count=4, clock=clock)
        failed = mgr.acquire(RUN_A, SCENARIO, "aaaaaaaa", ttl_seconds=900.0)
        mgr.release(
            failed.lane_id,
            failed.owner_token,
            cleanup_ok=False,
            failure_reason="CleanupFailed: residue survived the sweep",
        )
        others = [
            mgr.acquire(RUN_CANARY, "SS-SM-02", "cccccccc", ttl_seconds=900.0),
            mgr.acquire(RUN_ALIVE, "SS-SM-03", "dddddddd", ttl_seconds=900.0),
            mgr.acquire(RUN_B, "SS-SM-04", "eeeeeeee", ttl_seconds=900.0),
        ]

        excluded = retry_exclusions(mgr, failed_lane_id=failed.lane_id)
        assert excluded == {"L01", "L02", "L03", "L04"}

        with pytest.raises(LeaseUnavailableError, match="no AVAILABLE lane"):
            retry_acquire(mgr, RUN_A, SCENARIO, "ffffffff", failed_lane_id=failed.lane_id)

        # Nothing moved: the quarantine holds, every other lease is intact.
        after = mgr.snapshot()["lanes"]
        assert after[failed.lane_id]["state"] == LaneState.QUARANTINED.value
        for lease in others:
            assert after[lease.lane_id]["state"] == LaneState.LEASED.value
            assert after[lease.lane_id]["lease"]["owner_token"] == lease.owner_token

    def test_retry_rejects_a_reused_attempt_id(self) -> None:
        clock = _ManualClock()
        mgr = LaneLeaseManager(lane_count=4, clock=clock)
        failed = mgr.acquire(RUN_A, SCENARIO, "aaaaaaaa", ttl_seconds=900.0)
        mgr.release(
            failed.lane_id,
            failed.owner_token,
            cleanup_ok=False,
            failure_reason="CleanupFailed: residue survived the sweep",
        )
        with pytest.raises(RetryCollisionError, match="retry collision"):
            retry_acquire(mgr, RUN_A, SCENARIO, "aaaaaaaa", failed_lane_id=failed.lane_id)


class TestExpiredRunJanitor:
    def test_expired_interrupted_run_is_cleaned(self) -> None:
        clock = _ManualClock()
        mgr = LaneLeaseManager(lane_count=4, clock=clock)
        store = InMemoryRunDataStore()
        rows = ("row:signup-1", "row:sale-2", "row:obligation-3")
        store.seed(RUN_A, rows)
        mgr.acquire(RUN_A, SCENARIO, "aaaaaaaa", ttl_seconds=900.0)
        clock.advance(901.0)

        janitor = ExpiredRunJanitor(mgr, store, clock=clock)
        proofs = janitor.prove_expired_interrupted()
        assert len(proofs) == 1
        assert proofs[0].run_id == RUN_A
        assert proofs[0].lane_id == "L01"
        assert proofs[0].state == LaneState.LEASED.value
        assert "never released" in proofs[0].proof
        assert "interrupted" in proofs[0].proof

        outcome = janitor.clean()
        assert outcome.ran_at == clock.now
        assert len(outcome.deleted) == 1
        assert outcome.deleted[0].run_id == RUN_A
        assert outcome.deleted[0].lane_id == "L01"
        assert outcome.deleted[0].deleted_row_keys == rows
        assert store.row_keys(RUN_A) == ()
        assert store.deleted_run_ids == [RUN_A]

        # The janitor deleted data, not the lane: the record is untouched.
        record = mgr.snapshot()["lanes"]["L01"]
        assert record["state"] == LaneState.LEASED.value
        assert record["version"] == 1
        assert any(lease.run_id == RUN_A for lease in mgr.expired_leases())

    def test_active_canary_survives(self) -> None:
        clock = _ManualClock()
        mgr = LaneLeaseManager(lane_count=4, clock=clock)
        store = InMemoryRunDataStore()
        canary_rows = ("row:canary-1", "row:canary-2")
        store.seed(RUN_CANARY, canary_rows)
        store.seed(RUN_A, ("row:signup-1",))
        # The canary's lease outlives the clock advance: an active run, not expired.
        canary = mgr.acquire(RUN_CANARY, "SS-SM-02", "cccccccc", ttl_seconds=1800.0)
        mgr.acquire(RUN_A, SCENARIO, "aaaaaaaa", ttl_seconds=900.0)
        clock.advance(901.0)

        outcome = ExpiredRunJanitor(mgr, store, clock=clock).clean()
        assert [run.run_id for run in outcome.deleted] == [RUN_A]
        assert outcome.skipped == ()

        # The canary's data and its lease are both untouched.
        assert store.row_keys(RUN_CANARY) == canary_rows
        assert store.deleted_run_ids == [RUN_A]
        record = mgr.snapshot()["lanes"][canary.lane_id]
        assert record["state"] == LaneState.LEASED.value
        assert record["version"] == 1
        assert all(lease.lane_id != canary.lane_id for lease in mgr.expired_leases())

    def test_heartbeat_race_a_late_release_beats_the_janitor(self) -> None:
        clock = _ManualClock()
        mgr = LaneLeaseManager(lane_count=4, clock=clock)
        store = InMemoryRunDataStore()
        rows_a = ("row:signup-1",)
        rows_b = ("row:sale-2",)
        store.seed(RUN_A, rows_a)
        store.seed(RUN_B, rows_b)
        lease_a = mgr.acquire(RUN_A, SCENARIO, "aaaaaaaa", ttl_seconds=100.0)
        lease_b = mgr.acquire(RUN_B, "SS-SM-02", "bbbbbbbb", ttl_seconds=100.0)
        clock.advance(150.0)

        janitor = ExpiredRunJanitor(mgr, store, clock=clock)
        proofs = janitor.prove_expired_interrupted()
        assert {proof.run_id for proof in proofs} == {RUN_A, RUN_B}

        # Late liveness signals: the janitor proved both runs expired, then the
        # owners surfaced — RUN_A finished its cleanup and released; RUN_B's
        # cleanup failed again and it quarantined instead.
        mgr.release(lease_a.lane_id, lease_a.owner_token, cleanup_ok=True)
        mgr.release(
            lease_b.lane_id,
            lease_b.owner_token,
            cleanup_ok=False,
            failure_reason="CleanupFailed: retry residue",
        )

        outcome = janitor.clean(proofs=proofs)
        assert outcome.deleted == ()
        assert {skipped.run_id for skipped in outcome.skipped} == {RUN_A, RUN_B}
        assert all("no longer holds an expired" in skipped.reason for skipped in outcome.skipped)

        # Both runs' data survived the stale proofs.
        assert store.row_keys(RUN_A) == rows_a
        assert store.row_keys(RUN_B) == rows_b
        assert store.deleted_run_ids == []

    def test_quarantined_run_data_is_out_of_janitor_scope(self) -> None:
        clock = _ManualClock()
        mgr = LaneLeaseManager(lane_count=4, clock=clock)
        store = InMemoryRunDataStore()
        store.seed(RUN_A, ("row:signup-1",))
        lease = mgr.acquire(RUN_A, SCENARIO, "aaaaaaaa", ttl_seconds=100.0)
        mgr.release(
            lease.lane_id,
            lease.owner_token,
            cleanup_ok=False,
            failure_reason="CleanupFailed: residue survived the sweep",
        )
        clock.advance(150.0)  # the quarantine's retained lease expires too

        janitor = ExpiredRunJanitor(mgr, store, clock=clock)
        assert janitor.prove_expired_interrupted() == ()
        outcome = janitor.clean()
        assert outcome.deleted == ()
        assert outcome.skipped == ()
        assert store.row_keys(RUN_A) == ("row:signup-1",)
        assert store.deleted_run_ids == []

    def test_janitor_never_releases_or_reschedules(self) -> None:
        clock = _ManualClock()
        mgr = LaneLeaseManager(lane_count=4, clock=clock)
        store = InMemoryRunDataStore()
        store.seed(RUN_A, ("row:signup-1",))
        store.seed(RUN_CANARY, ("row:canary-1",))
        dead = mgr.acquire(RUN_A, SCENARIO, "aaaaaaaa", ttl_seconds=100.0)
        quarantined = mgr.acquire(RUN_CANARY, "SS-SM-02", "cccccccc", ttl_seconds=100.0)
        mgr.acquire(RUN_ALIVE, "SS-SM-03", "dddddddd", ttl_seconds=900.0)
        mgr.release(
            quarantined.lane_id,
            quarantined.owner_token,
            cleanup_ok=False,
            failure_reason="CleanupFailed: residue survived the sweep",
        )
        clock.advance(150.0)  # RUN_A's lease expired; RUN_CANARY's quarantine lease did too

        janitor = ExpiredRunJanitor(mgr, store, clock=clock)
        before = mgr.snapshot()
        outcome = janitor.clean()
        assert [run.run_id for run in outcome.deleted] == [RUN_A]
        # "On a schedule" means repeated passes: the second changes nothing further.
        again = janitor.clean()
        assert again.deleted == ()

        after = mgr.snapshot()
        assert after["lanes"] == before["lanes"]
        assert after["audit"] == before["audit"]
        # The dead lane is still reported expired — the janitor did not release it.
        assert any(lease.lane_id == dead.lane_id for lease in mgr.expired_leases())
        assert store.row_keys(RUN_CANARY) == ("row:canary-1",)
        assert store.row_keys(RUN_ALIVE) == ()


class TestRunDataStore:
    def test_store_deletes_a_run_and_reports_absent_runs(self) -> None:
        store = InMemoryRunDataStore()
        assert store.run_ids() == ()
        assert store.row_keys(RUN_A) == ()
        assert store.delete_run(RUN_A) == ()
        assert store.deleted_run_ids == []

        store.seed(RUN_A, ("k1", "k2"))
        assert store.run_ids() == (RUN_A,)
        assert store.row_keys(RUN_A) == ("k1", "k2")
        assert store.delete_run(RUN_A) == ("k1", "k2")
        assert store.deleted_run_ids == [RUN_A]
        assert store.delete_run(RUN_A) == ()
        assert store.deleted_run_ids == [RUN_A]
        assert store.delete_run("never-seen") == ()
        assert store.deleted_run_ids == [RUN_A]


class TestStaleProofsAndMultiLaneRuns:
    """ocr-gate round 1: one RUN_ID spans multiple lanes, so the janitor must
    revalidate the proof's exact lease at delete time, defer run-wide deletion
    while another lane's lease is live, and delete/report a run only once."""

    def test_a_proof_from_a_released_lane_is_refused_even_when_the_run_expired_elsewhere(self) -> None:
        # Revalidation matched run_id alone, so a proof for L01 rode on L02's
        # expired lease after L01 was released. The proof pins its lane and
        # owner token: a lane that no longer holds that exact lease refuses
        # the proof, and the deletion evidence names the lane whose lease was
        # actually revalidated — not the stale proof's.
        clock = _ManualClock()
        mgr = LaneLeaseManager(lane_count=4, clock=clock)
        store = InMemoryRunDataStore()
        store.seed(RUN_A, ("row:signup-1", "row:sale-2"))
        lease_l01 = mgr.acquire(RUN_A, "SS-SM-01", "aaaaaaaa", ttl_seconds=100.0)
        lease_l02 = mgr.acquire(RUN_A, "SS-SM-02", "bbbbbbbb", ttl_seconds=100.0)
        clock.advance(150.0)  # both leases expired

        janitor = ExpiredRunJanitor(mgr, store, clock=clock)
        proofs = janitor.prove_expired_interrupted()
        assert {proof.lane_id for proof in proofs} == {"L01", "L02"}

        # L01's owner releases late; L02's lease stays expired and unreleased.
        mgr.release(lease_l01.lane_id, lease_l01.owner_token, cleanup_ok=True)

        outcome = janitor.clean(proofs=proofs)
        assert len(outcome.deleted) == 1
        assert outcome.deleted[0].run_id == RUN_A
        assert outcome.deleted[0].lane_id == "L02"  # the revalidated lane, not the stale L01 proof
        assert outcome.deleted[0].lease_expires_at == lease_l02.expires_at
        assert len(outcome.skipped) == 1
        assert "L01" in outcome.skipped[0].reason
        assert store.deleted_run_ids == [RUN_A]

    def test_a_live_lease_on_another_lane_defers_run_wide_deletion(self) -> None:
        # delete_run(run_id) wipes the whole RUN_ID, but while another lane's
        # lease is live that run's data is not all residue — the in-flight
        # rows would be destroyed. The janitor defers until every lease for
        # the run has expired or been reclaimed.
        clock = _ManualClock()
        mgr = LaneLeaseManager(lane_count=4, clock=clock)
        store = InMemoryRunDataStore()
        store.seed(RUN_A, ("row:signup-1",))
        mgr.acquire(RUN_A, "SS-SM-01", "aaaaaaaa", ttl_seconds=100.0)  # L01, will expire
        clock.advance(150.0)
        mgr.acquire(RUN_A, "SS-SM-02", "bbbbbbbb", ttl_seconds=900.0)  # L02, same run, live

        outcome = ExpiredRunJanitor(mgr, store, clock=clock).clean()
        assert outcome.deleted == ()
        assert len(outcome.skipped) == 1
        assert "still held on another lane" in outcome.skipped[0].reason
        assert store.row_keys(RUN_A) == ("row:signup-1",)  # the in-flight data survived

    def test_an_unreclaimed_quarantine_stays_protected_past_its_original_expiry(self) -> None:
        # ocr-gate round 2: a quarantined lane keeps its original lease — with
        # its original expires_at — and only override_release reclaims it;
        # expiry never returns it to AVAILABLE. Once the retained lease's
        # expiry passes, the guard must still refuse run-wide deletion while
        # the quarantine stands: those rows belong to the retry/operator path.
        clock = _ManualClock()
        mgr = LaneLeaseManager(lane_count=4, clock=clock)
        store = InMemoryRunDataStore()
        store.seed(RUN_A, ("row:signup-1", "row:quarantined-residue"))

        # L01 fails cleanup at t=50 and quarantines, keeping its lease with
        # the original expires_at (t=100).
        first = mgr.acquire(RUN_A, "SS-SM-01", "aaaaaaaa", ttl_seconds=100.0)
        clock.advance(50.0)
        mgr.release(
            first.lane_id,
            first.owner_token,
            cleanup_ok=False,
            failure_reason="CleanupFailed: residue survived the sweep",
        )

        # The retry of the same RUN_ID lands on L02 at t=50 (lease expires
        # t=150), dies, and never releases.
        mgr.acquire(RUN_A, "SS-SM-02", "bbbbbbbb", ttl_seconds=100.0)
        clock.advance(150.0)  # t=200: the quarantine's lease (t=100) and the
        # retry's lease (t=150) are both past their original expiries

        outcome = ExpiredRunJanitor(mgr, store, clock=clock).clean()
        assert outcome.deleted == ()
        assert len(outcome.skipped) == 1
        assert "still held on another lane" in outcome.skipped[0].reason
        # The quarantine stands, unreclaimed — and its residue survived the
        # pass that the old expiry-only guard would have wiped.
        assert mgr.snapshot()["lanes"]["L01"]["state"] == LaneState.QUARANTINED.value
        assert store.row_keys(RUN_A) == ("row:signup-1", "row:quarantined-residue")

    def test_duplicate_candidates_for_one_run_delete_once_and_report_once(self) -> None:
        # Two expired lanes, one RUN_ID: both candidates pass the checks, but
        # the pass tracks processed runs — one deletion, one report, and no
        # duplicate DeletedRun with empty keys.
        clock = _ManualClock()
        mgr = LaneLeaseManager(lane_count=4, clock=clock)
        store = InMemoryRunDataStore()
        store.seed(RUN_A, ("row:signup-1", "row:sale-2"))
        mgr.acquire(RUN_A, "SS-SM-01", "aaaaaaaa", ttl_seconds=100.0)  # L01
        mgr.acquire(RUN_A, "SS-SM-02", "bbbbbbbb", ttl_seconds=100.0)  # L02
        clock.advance(150.0)  # both expired

        outcome = ExpiredRunJanitor(mgr, store, clock=clock).clean()
        assert len(outcome.deleted) == 1
        assert outcome.deleted[0].deleted_row_keys == ("row:signup-1", "row:sale-2")
        assert store.deleted_run_ids == [RUN_A]  # delete_run ran exactly once
        assert len(outcome.skipped) == 1
        assert "already deleted" in outcome.skipped[0].reason

    def test_an_override_and_reacquisition_refuses_the_stale_proof(self) -> None:
        # The proof carries the owner token: after an operator override and a
        # re-acquisition, the lane holds a fresh lease — the stale proof is
        # refused even though run and lane match.
        clock = _ManualClock()
        mgr = LaneLeaseManager(lane_count=4, clock=clock)
        store = InMemoryRunDataStore()
        store.seed(RUN_A, ("row:signup-1",))
        lease = mgr.acquire(RUN_A, "SS-SM-01", "aaaaaaaa", ttl_seconds=100.0)
        clock.advance(150.0)  # expired

        proof = ExpiredRunJanitor(mgr, store, clock=clock).prove_expired_interrupted()[0]

        mgr.override_release(lease.lane_id, operator="qa-lead", reason="dead runner; lane reclaimed")
        mgr.acquire(RUN_A, "SS-SM-01", "cccccccc", ttl_seconds=100.0)  # L01 again, fresh token
        clock.advance(150.0)  # the fresh lease expired too

        outcome = ExpiredRunJanitor(mgr, store, clock=clock).clean(proofs=(proof,))
        assert outcome.deleted == ()
        assert len(outcome.skipped) == 1
        assert "L01" in outcome.skipped[0].reason
        assert store.row_keys(RUN_A) == ("row:signup-1",)


class _BlockingStore(InMemoryRunDataStore):
    """A store whose delete blocks mid-flight, so a race window can be held open."""

    def __init__(self) -> None:
        super().__init__()
        self.delete_calls: list[str] = []
        self.delete_started = threading.Event()
        self.allow_finish = threading.Event()

    def delete_run(self, run_id: str) -> tuple[str, ...]:
        self.delete_calls.append(run_id)
        self.delete_started.set()
        self.allow_finish.wait(timeout=10.0)
        return super().delete_run(run_id)


class TestJanitorClockAndPassAtomicity:
    def test_the_janitor_defaults_to_the_managers_clock(self) -> None:
        # The janitor's ran_at and the manager's now must read one time base:
        # a companion clock would straddle two bases and misjudge expiry.
        clock = _ManualClock()
        mgr = LaneLeaseManager(lane_count=4, clock=clock)
        store = InMemoryRunDataStore()
        store.seed(RUN_A, ("row:signup-1",))
        mgr.acquire(RUN_A, SCENARIO, "aaaaaaaa", ttl_seconds=900.0)
        clock.advance(901.0)

        outcome = ExpiredRunJanitor(mgr, store).clean()  # no explicit clock
        assert outcome.ran_at == clock.now
        assert len(outcome.deleted) == 1

    def test_concurrent_passes_serialize_and_the_second_skips(self) -> None:
        # The delete path spans two stores: revalidate (lease store), liveness
        # check (manager snapshot), delete (data store). The pass lock keeps
        # check-then-act atomic: a second pass cannot delete what the first
        # pass is mid-delete on, and the second skips once the run is gone.
        clock = _ManualClock()
        mgr = LaneLeaseManager(lane_count=4, clock=clock)
        store = _BlockingStore()
        store.seed(RUN_A, ("row:signup-1",))
        mgr.acquire(RUN_A, SCENARIO, "aaaaaaaa", ttl_seconds=900.0)
        clock.advance(901.0)

        janitor = ExpiredRunJanitor(mgr, store)
        outcomes: list[JanitorOutcome] = []
        outcomes_lock = threading.Lock()

        def run_pass() -> None:
            outcome = janitor.clean()
            with outcomes_lock:
                outcomes.append(outcome)

        first = threading.Thread(target=run_pass, name="janitor-first")
        first.start()
        assert store.delete_started.wait(timeout=5.0)  # the first pass is mid-delete
        second = threading.Thread(target=run_pass, name="janitor-second")
        second.start()
        second.join(timeout=0.5)
        assert second.is_alive()  # blocked on the pass lock, past neither store
        assert store.delete_calls == [RUN_A]  # the second pass has not reached delete
        store.allow_finish.set()
        first.join(timeout=5.0)
        second.join(timeout=5.0)
        assert not first.is_alive()
        assert not second.is_alive()

        deleted = [outcome for outcome in outcomes if outcome.deleted]
        skipped = [outcome for outcome in outcomes if outcome.skipped]
        assert len(deleted) == 1
        assert len(skipped) == 1
        assert "holds no data" in skipped[0].skipped[0].reason
