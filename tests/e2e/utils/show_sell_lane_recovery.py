"""Lane quarantine recovery and the expired-run janitor (Stage 9.2.3).

When a lane run's cleanup fails, the lease manager holds that lane in
QUARANTINED (Stage 9.1.2): the lane is not released for reuse, and a retry of
the same scenario must land on a different, clean lane. This module is the
policy layer around that primitive, plus the janitor that clears the data of
runs that died mid-flight:

- ``retry_exclusions`` / ``retry_acquire`` — a retry of ``(run_id,
  scenario_id)`` never reuses the failed lane or any quarantined or leased
  lane; when no clean lane remains, the retry fails with
  ``LeaseUnavailableError`` naming the exclusions rather than silently
  reusing dirty state.
- ``ExpiredRunJanitor`` — deletes run data only for ``RUN_ID``s whose lease
  is provably expired and whose run was interrupted: a ``LEASED`` record
  whose heartbeat stopped past its TTL and that was never released. Each
  proof names the lane, the expiry and the state it was read from, and pins
  the lease's owner token; every deletion re-reads the lease store
  immediately before deleting and matches the full identity — run, lane, and
  owner token — so a proof whose lease was released, overridden, re-acquired,
  or quarantined is refused even when the same ``RUN_ID`` holds another
  expired lease elsewhere (one ``RUN_ID`` spans multiple lanes). Run-wide
  deletion happens only while no other lane holds a lease for the run that
  has not expired and no other lane sits unreclaimed in ``QUARANTINED`` for
  the run: a live lease means the run's data is not all residue, and a
  quarantine's retained rows belong to the retry/operator path until an
  operator reclaims the lane. Duplicate candidates for one run delete once
  and report once.

The janitor never mutates lease records: it deletes data, and lane
reclamation stays on the owner and operator paths (``release`` /
``override_release``). It runs on demand, never on a schedule — a scheduled
janitor that released lanes would break lane ownership, which is why
``no-release-on-schedule`` is a test family and not an assumption.

Quarantined runs are out of the janitor's scope by design: a quarantined run
completed (with failed cleanup), so its residue belongs to the retry path and
the operator, not to the expired-run janitor. ``expired_leases()`` reports
``LEASED`` lanes only, so that scope is structural, not conventional.

The real-data wiring — the DynamoDB rows and artifact directories a lane run
writes — is the §9.3.1 consumer's job; this module ships the mechanism and an
in-memory store for the offline tests.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Protocol

from tests.e2e.utils.show_sell_lane_leases import (
    LaneLease,
    LaneLeaseManager,
    LaneState,
)

__all__ = [
    "DeletedRun",
    "ExpiredRunJanitor",
    "ExpiredRunProof",
    "InMemoryRunDataStore",
    "JanitorOutcome",
    "RunDataStore",
    "SkippedRun",
    "retry_acquire",
    "retry_exclusions",
]


class RunDataStore(Protocol):
    """The data a lane run writes, keyed by ``RUN_ID``.

    ``row_keys`` are opaque handles — DynamoDB key strings, artifact paths —
    that the real store (§9.3.1 wiring) resolves; the janitor only needs to
    prove a run's rows exist and delete them as a unit.
    """

    def run_ids(self) -> tuple[str, ...]: ...

    def row_keys(self, run_id: str) -> tuple[str, ...]: ...

    def delete_run(self, run_id: str) -> tuple[str, ...]: ...


class InMemoryRunDataStore:
    """Offline stand-in for the run-data store; records what was deleted."""

    def __init__(self) -> None:
        self._runs: dict[str, list[str]] = {}
        self.deleted_run_ids: list[str] = []

    def seed(self, run_id: str, row_keys: Iterable[str]) -> None:
        self._runs[run_id] = list(row_keys)

    def run_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._runs))

    def row_keys(self, run_id: str) -> tuple[str, ...]:
        return tuple(self._runs.get(run_id, ()))

    def delete_run(self, run_id: str) -> tuple[str, ...]:
        if run_id not in self._runs:
            return ()
        keys = self._runs.pop(run_id)
        self.deleted_run_ids.append(run_id)
        return tuple(keys)


def retry_exclusions(manager: LaneLeaseManager, *, failed_lane_id: str) -> frozenset[str]:
    """Lanes a retry of this run's scenario must not use.

    Every lane that is not ``AVAILABLE`` is excluded — the failed lane,
    quarantined lanes, and lanes carrying another run's lease — because a
    retry needs a clean lane: one no run currently holds and no failed
    cleanup left dirty.
    """
    lanes = manager.snapshot()["lanes"]
    busy = {lane_id for lane_id, record in lanes.items() if record["state"] != LaneState.AVAILABLE.value}
    return frozenset(busy | {failed_lane_id})


def retry_acquire(
    manager: LaneLeaseManager,
    run_id: str,
    scenario_id: str,
    attempt_id: str,
    *,
    failed_lane_id: str,
    ttl_seconds: float | None = None,
) -> LaneLease:
    """Acquire a clean lane for a retry of ``(run_id, scenario_id)``.

    The failed lane and every quarantined or leased lane are excluded, so the
    retry lands on a different clean lane than the one whose cleanup failed.
    When no clean lane remains, ``LeaseUnavailableError`` names the exclusions
    instead of reusing dirty state; reusing an attempt id raises
    ``RetryCollisionError`` from the manager.
    """
    return manager.acquire(
        run_id,
        scenario_id,
        attempt_id,
        exclude_lane_ids=retry_exclusions(manager, failed_lane_id=failed_lane_id),
        ttl_seconds=ttl_seconds,
    )


@dataclass(frozen=True)
class ExpiredRunProof:
    """Why one ``RUN_ID`` is provably expired and interrupted.

    ``owner_token`` pins the exact lease: a proof is refused at delete time
    unless the lane still holds *this* lease — a released, overridden,
    re-acquired (fresh token), or quarantined proof is all refused.
    """

    run_id: str
    lane_id: str
    owner_token: str
    lease_expires_at: float
    heartbeat_at: float
    state: str
    proof: str


@dataclass(frozen=True)
class DeletedRun:
    """Evidence of one janitor deletion: what, where, and why it was safe."""

    run_id: str
    lane_id: str
    lease_expires_at: float
    proof: str
    deleted_row_keys: tuple[str, ...]


@dataclass(frozen=True)
class SkippedRun:
    """A proven run the janitor refused to delete, and why."""

    run_id: str
    reason: str


@dataclass(frozen=True)
class JanitorOutcome:
    """One janitor pass: deletions, refusals, and when it ran."""

    ran_at: float
    deleted: tuple[DeletedRun, ...]
    skipped: tuple[SkippedRun, ...]


def _interrupted_proof_text(lease: LaneLease) -> str:
    """The proof text for a lease the manager reports as expired and unreleased."""
    return (
        f"lease on lane {lease.lane_id} for run {lease.run_id} expired at "
        f"{lease.expires_at} (last heartbeat {lease.heartbeat_at}); the "
        "record is still LEASED and was never released: the run was "
        "interrupted mid-flight"
    )


class ExpiredRunJanitor:
    """Deletes the data of provably expired, interrupted runs. On demand only."""

    def __init__(
        self,
        lease_manager: LaneLeaseManager,
        store: RunDataStore,
        *,
        clock: Callable[[], float] | None = None,
        lock: threading.RLock | None = None,
    ) -> None:
        self._manager = lease_manager
        self._store = store
        # Default to the manager's clock: the janitor's ``ran_at`` and the
        # manager's ``now`` must read one time base, or the expiry comparison
        # (``expires_at`` stamped by the manager against ``ran_at`` read here)
        # straddles two clocks and misjudges a lease as live or expired.
        self._clock: Callable[[], float] = clock if clock is not None else lease_manager.clock
        # The delete path spans two stores: the lease is re-read from the
        # manager, the liveness check reads the manager's snapshot, and the
        # rows are deleted from the data store. The lock keeps one pass's
        # revalidate-check-delete atomic; the §9.3 consumer wires one lock
        # instance across the janitor and the paths that write run data.
        self._lock: threading.RLock = lock if lock is not None else threading.RLock()

    def prove_expired_interrupted(self) -> tuple[ExpiredRunProof, ...]:
        """One proof per ``RUN_ID`` whose lease is provably expired and interrupted.

        A lease is provably expired when the manager reports it —
        ``expired_leases()`` reads ``now >= expires_at`` on a ``LEASED``
        record; interrupted means the run never released, so the record is
        still ``LEASED`` with the dead lease attached. Quarantined and
        ``AVAILABLE`` lanes are structurally out of scope.
        """
        return tuple(
            ExpiredRunProof(
                run_id=lease.run_id,
                lane_id=lease.lane_id,
                owner_token=lease.owner_token,
                lease_expires_at=lease.expires_at,
                heartbeat_at=lease.heartbeat_at,
                state=LaneState.LEASED.value,
                proof=_interrupted_proof_text(lease),
            )
            for lease in self._manager.expired_leases()
        )

    def clean(self, proofs: Sequence[ExpiredRunProof] | None = None) -> JanitorOutcome:
        """Delete provably expired interrupted runs' data, re-validating at delete time.

        ``proofs`` may be a caller-held list. Every proof is re-read from the
        lease store immediately before its deletion and matched on the full
        identity — run, lane, and owner token — so a proof whose lease was
        released, overridden, re-acquired, or quarantined is refused even when
        the same ``RUN_ID`` holds another expired lease elsewhere; one
        ``RUN_ID`` spans multiple lanes, and the run id alone is not an
        identity. A run's data is deleted only while no other lane holds a
        lease for it that has not expired: run-wide deletion while another
        lane is live (or quarantined and unreclaimed) would wipe that lane's
        in-flight or retained rows. Duplicate candidates for one run delete
        once and report once. Lease records are never mutated here: the
        janitor deletes data, and lane reclamation stays on the owner and
        operator paths.
        """
        with self._lock:
            return self._clean_pass(proofs)

    def _clean_pass(self, proofs: Sequence[ExpiredRunProof] | None) -> JanitorOutcome:
        """One pass of the delete loop, held under the pass lock.

        The lease re-read, the liveness check, and the data-store delete span
        two stores; the lock keeps a single pass's check-then-act atomic
        against another janitor pass, and against a caller that holds the
        same lock instance while writing run data.
        """
        ran_at = self._clock()
        candidates = self.prove_expired_interrupted() if proofs is None else tuple(proofs)
        known_runs = set(self._store.run_ids())
        processed: set[str] = set()
        deleted: list[DeletedRun] = []
        skipped: list[SkippedRun] = []
        for proof in candidates:
            current = self._revalidated_lease(proof)
            if current is None:
                skipped.append(
                    SkippedRun(
                        run_id=proof.run_id,
                        reason=(
                            f"lane {proof.lane_id} for run {proof.run_id} no longer holds an "
                            "expired, never-released lease at delete time: it was released, "
                            "overridden, re-acquired, or quarantined since the proof"
                        ),
                    )
                )
                continue
            if self._run_has_live_lease_elsewhere(proof.run_id, proof.lane_id, ran_at):
                skipped.append(
                    SkippedRun(
                        run_id=proof.run_id,
                        reason=(
                            f"run {proof.run_id} is still held on another lane at {ran_at} "
                            "(a live lease or an unreclaimed quarantine): run-wide deletion "
                            "would wipe that lane's in-flight or retained rows; deferred "
                            "until every other lane for the run is reclaimed or holds only "
                            "an expired lease"
                        ),
                    )
                )
                continue
            if proof.run_id in processed:
                skipped.append(
                    SkippedRun(
                        run_id=proof.run_id,
                        reason=f"run {proof.run_id}'s data was already deleted by an earlier candidate in this pass",
                    )
                )
                continue
            if proof.run_id not in known_runs:
                skipped.append(SkippedRun(run_id=proof.run_id, reason="run holds no data in the store"))
                continue
            keys = self._store.delete_run(proof.run_id)
            processed.add(proof.run_id)
            deleted.append(
                DeletedRun(
                    run_id=current.run_id,
                    lane_id=current.lane_id,
                    lease_expires_at=current.expires_at,
                    proof=_interrupted_proof_text(current),
                    deleted_row_keys=keys,
                )
            )
        return JanitorOutcome(ran_at=ran_at, deleted=tuple(deleted), skipped=tuple(skipped))

    def _revalidated_lease(self, proof: ExpiredRunProof) -> LaneLease | None:
        """The proof's lease, re-read from the manager at delete time.

        Matched on the full identity — run, lane, and owner token — so a proof
        cannot ride on a different lane's lease, and a lease that was
        released, overridden, or re-acquired (a fresh token) is refused.
        """
        for lease in self._manager.expired_leases():
            if (
                lease.run_id == proof.run_id
                and lease.lane_id == proof.lane_id
                and lease.owner_token == proof.owner_token
            ):
                return lease
        return None

    def _run_has_live_lease_elsewhere(self, run_id: str, proved_lane_id: str, now: float) -> bool:
        """True while another lane still holds this run's data under protection.

        A ``QUARANTINED`` lane keeps its original lease — with its original
        ``expires_at`` — and only ``override_release`` reclaims it: expiry
        never returns it to ``AVAILABLE``. Those retained rows belong to the
        retry/operator path, so an unreclaimed quarantine blocks run-wide
        deletion whether or not its lease's expiry has passed. A ``LEASED``
        lane blocks while its lease is live (the run is still running there);
        an expired ``LEASED`` lease is the janitor's own kind of residue and
        does not block. The janitor defers until every other lane for the run
        is reclaimed or holds only an expired lease.
        """
        for record in self._manager.snapshot()["lanes"].values():
            lease = record.get("lease")
            if not isinstance(lease, dict):
                continue
            if (
                lease.get("run_id") == run_id
                and lease.get("lane_id") != proved_lane_id
                and (record.get("state") == LaneState.QUARANTINED.value or float(lease.get("expires_at") or 0.0) > now)
            ):
                return True
        return False
