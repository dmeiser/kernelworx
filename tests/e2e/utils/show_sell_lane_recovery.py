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
  proof names the lane, the expiry and the state it was read from, and every
  deletion is re-validated against the lease store at delete time — a run
  whose record changed between proof and delete (a late release beating the
  janitor, a quarantine, an operator override) is skipped, never deleted.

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

import time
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
    """Why one ``RUN_ID`` is provably expired and interrupted."""

    run_id: str
    lane_id: str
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


class ExpiredRunJanitor:
    """Deletes the data of provably expired, interrupted runs. On demand only."""

    def __init__(
        self,
        lease_manager: LaneLeaseManager,
        store: RunDataStore,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._manager = lease_manager
        self._store = store
        self._clock: Callable[[], float] = clock if clock is not None else time.time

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
                lease_expires_at=lease.expires_at,
                heartbeat_at=lease.heartbeat_at,
                state=LaneState.LEASED.value,
                proof=(
                    f"lease on lane {lease.lane_id} for run {lease.run_id} expired at "
                    f"{lease.expires_at} (last heartbeat {lease.heartbeat_at}); the "
                    "record is still LEASED and was never released: the run was "
                    "interrupted mid-flight"
                ),
            )
            for lease in self._manager.expired_leases()
        )

    def clean(self, proofs: Sequence[ExpiredRunProof] | None = None) -> JanitorOutcome:
        """Delete provably expired interrupted runs' data, re-validating at delete time.

        ``proofs`` may be a caller-held list: every proof is re-checked against
        the lease store at the start of this pass, so a run whose record
        changed between proof and delete — renewed, released, quarantined, or
        overridden — is skipped rather than deleted. Lease records are never
        mutated here: the janitor deletes data, and lane reclamation stays on
        the owner and operator paths.
        """
        ran_at = self._clock()
        candidates = self.prove_expired_interrupted() if proofs is None else tuple(proofs)
        still_expired = {lease.run_id for lease in self._manager.expired_leases()}
        known_runs = set(self._store.run_ids())
        deleted: list[DeletedRun] = []
        skipped: list[SkippedRun] = []
        for proof in candidates:
            if proof.run_id not in still_expired:
                skipped.append(
                    SkippedRun(
                        run_id=proof.run_id,
                        reason=(
                            f"lease no longer expired at {ran_at}: the run renewed, "
                            "released, was quarantined, or was overridden since the proof"
                        ),
                    )
                )
                continue
            if proof.run_id not in known_runs:
                skipped.append(SkippedRun(run_id=proof.run_id, reason="run holds no data in the store"))
                continue
            keys = self._store.delete_run(proof.run_id)
            deleted.append(
                DeletedRun(
                    run_id=proof.run_id,
                    lane_id=proof.lane_id,
                    lease_expires_at=proof.lease_expires_at,
                    proof=proof.proof,
                    deleted_row_keys=keys,
                )
            )
        return JanitorOutcome(ran_at=ran_at, deleted=tuple(deleted), skipped=tuple(skipped))
