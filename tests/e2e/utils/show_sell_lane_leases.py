from __future__ import annotations

import fcntl
import json
import math
import os
import secrets
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from tests.e2e.utils.show_sell_lane_ids import (
    DEFAULT_WORKERS,
    MAX_LANES,
    format_lane_id,
)

__all__ = [
    "DEFAULT_LEASE_TTL_SECONDS",
    "DEFAULT_WORKERS",
    "MAX_LANES",
    "AuditEntry",
    "FileLeaseStore",
    "InMemoryLeaseStore",
    "LaneLease",
    "LaneLeaseManager",
    "LaneRecord",
    "LaneState",
    "LeaseError",
    "LeaseStore",
    "LeaseUnavailableError",
    "RetryCollisionError",
]

DEFAULT_LEASE_TTL_SECONDS = 900.0


class LaneState(StrEnum):
    AVAILABLE = "AVAILABLE"
    LEASED = "LEASED"
    QUARANTINED = "QUARANTINED"


class LeaseError(RuntimeError): ...


class LeaseUnavailableError(LeaseError): ...


class RetryCollisionError(LeaseError): ...


@dataclass(frozen=True)
class LaneLease:
    lane_id: str
    lane_index: int
    owner_token: str
    run_id: str
    scenario_id: str
    attempt_id: str
    acquired_at: float
    heartbeat_at: float
    expires_at: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> LaneLease:
        return cls(
            lane_id=str(data["lane_id"]),
            lane_index=int(data["lane_index"]),
            owner_token=str(data["owner_token"]),
            run_id=str(data["run_id"]),
            scenario_id=str(data["scenario_id"]),
            attempt_id=str(data["attempt_id"]),
            acquired_at=float(data["acquired_at"]),
            heartbeat_at=float(data["heartbeat_at"]),
            expires_at=float(data["expires_at"]),
        )


@dataclass(frozen=True)
class LaneRecord:
    lane_id: str
    lane_index: int
    state: LaneState
    lease: LaneLease | None = None
    quarantine_reason: str = ""
    quarantined_at: float | None = None
    quarantined_run_id: str = ""
    quarantined_scenario_id: str = ""
    quarantined_attempt_id: str = ""
    version: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "lane_id": self.lane_id,
            "lane_index": self.lane_index,
            "state": self.state.value,
            "lease": self.lease.to_dict() if self.lease is not None else None,
            "quarantine_reason": self.quarantine_reason,
            "quarantined_at": self.quarantined_at,
            "quarantined_run_id": self.quarantined_run_id,
            "quarantined_scenario_id": self.quarantined_scenario_id,
            "quarantined_attempt_id": self.quarantined_attempt_id,
            "version": self.version,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> LaneRecord:
        lease_raw = data.get("lease")
        return cls(
            lane_id=str(data["lane_id"]),
            lane_index=int(data["lane_index"]),
            state=LaneState(str(data["state"])),
            lease=LaneLease.from_dict(lease_raw) if isinstance(lease_raw, Mapping) else None,
            quarantine_reason=str(data.get("quarantine_reason", "")),
            quarantined_at=float(data["quarantined_at"]) if data.get("quarantined_at") is not None else None,
            quarantined_run_id=str(data.get("quarantined_run_id", "")),
            quarantined_scenario_id=str(data.get("quarantined_scenario_id", "")),
            quarantined_attempt_id=str(data.get("quarantined_attempt_id", "")),
            version=int(data.get("version", 0)),
        )


@dataclass(frozen=True)
class AuditEntry:
    action: str
    lane_id: str
    at: float
    operator: str = ""
    reason: str = ""
    prior_state: str = ""
    prior_run_id: str = ""
    prior_scenario_id: str = ""
    prior_attempt_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AuditEntry:
        return cls(
            action=str(data["action"]),
            lane_id=str(data["lane_id"]),
            at=float(data["at"]),
            operator=str(data.get("operator", "")),
            reason=str(data.get("reason", "")),
            prior_state=str(data.get("prior_state", "")),
            prior_run_id=str(data.get("prior_run_id", "")),
            prior_scenario_id=str(data.get("prior_scenario_id", "")),
            prior_attempt_id=str(data.get("prior_attempt_id", "")),
        )


class LeaseStore(Protocol):
    def mutate(
        self,
        fn: Callable[[dict[str, LaneRecord], list[AuditEntry], set[str]], Any],
    ) -> Any: ...

    def read(self) -> tuple[dict[str, LaneRecord], list[AuditEntry]]: ...


def _initial_records(lane_count: int) -> dict[str, LaneRecord]:
    return {
        format_lane_id(idx, max_lanes=lane_count): LaneRecord(
            lane_id=format_lane_id(idx, max_lanes=lane_count),
            lane_index=idx,
            state=LaneState.AVAILABLE,
        )
        for idx in range(1, lane_count + 1)
    }


def _validate_lane_count(lane_count: int) -> None:
    if isinstance(lane_count, bool) or not isinstance(lane_count, int):
        raise LeaseError(f"lane_count must be an int, got {lane_count!r}")
    if not 1 <= lane_count <= MAX_LANES:
        raise LeaseError(f"lane_count must be between 1 and {MAX_LANES}, got {lane_count}")


def _validate_ttl(ttl_seconds: float) -> None:
    if (
        isinstance(ttl_seconds, bool)
        or not isinstance(ttl_seconds, (int, float))
        or not math.isfinite(ttl_seconds)
        or ttl_seconds <= 0
    ):
        raise LeaseError(f"ttl_seconds must be a finite positive number, got {ttl_seconds!r}")


class InMemoryLeaseStore:
    def __init__(self, lane_count: int = DEFAULT_WORKERS) -> None:
        _validate_lane_count(lane_count)
        self._lock = threading.Lock()
        self._records: dict[str, LaneRecord] = _initial_records(lane_count)
        self._audit: list[AuditEntry] = []
        self._seen_attempts: set[str] = set()

    def mutate(
        self,
        fn: Callable[[dict[str, LaneRecord], list[AuditEntry], set[str]], Any],
    ) -> Any:
        with self._lock:
            return fn(self._records, self._audit, self._seen_attempts)

    def read(self) -> tuple[dict[str, LaneRecord], list[AuditEntry]]:
        with self._lock:
            return dict(self._records), list(self._audit)


class FileLeaseStore:
    def __init__(self, path: Path, lane_count: int = DEFAULT_WORKERS) -> None:
        _validate_lane_count(lane_count)
        self._path = Path(path)
        self._lock_path = self._path.with_suffix(self._path.suffix + ".lock")
        self._lane_count = lane_count
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._thread_lock = threading.Lock()
        self._ensure_initialized()

    @property
    def path(self) -> Path:
        return self._path

    def _ensure_initialized(self) -> None:
        with self._thread_lock, self._lock_path.open("a+", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                if not self._path.exists():
                    self._write_state(_initial_records(self._lane_count), [], set())
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def _load_state(self) -> tuple[dict[str, LaneRecord], list[AuditEntry], set[str]]:
        raw = json.loads(self._path.read_text(encoding="utf-8"))
        records = {key: LaneRecord.from_dict(value) for key, value in raw.get("records", {}).items()}
        audit = [AuditEntry.from_dict(item) for item in raw.get("audit", [])]
        attempts = set(raw.get("seen_attempts", []))
        return records, audit, attempts

    def _write_state(
        self,
        records: dict[str, LaneRecord],
        audit: list[AuditEntry],
        seen_attempts: set[str],
    ) -> None:
        payload = {
            "records": {key: value.to_dict() for key, value in sorted(records.items())},
            "audit": [entry.to_dict() for entry in audit],
            "seen_attempts": sorted(seen_attempts),
        }
        tmp_path = self._path.with_name(f".{self._path.name}.{secrets.token_hex(8)}.tmp")
        tmp_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_path, self._path)

    def mutate(
        self,
        fn: Callable[[dict[str, LaneRecord], list[AuditEntry], set[str]], Any],
    ) -> Any:
        with self._thread_lock, self._lock_path.open("a+", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                records, audit, seen_attempts = self._load_state()
                result = fn(records, audit, seen_attempts)
                self._write_state(records, audit, seen_attempts)
                return result
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def read(self) -> tuple[dict[str, LaneRecord], list[AuditEntry]]:
        with self._thread_lock, self._lock_path.open("a+", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_SH)
            try:
                records, audit, _ = self._load_state()
                return records, audit
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _attempt_key(run_id: str, scenario_id: str, attempt_id: str) -> str:
    # Length-prefixed segments: an ID containing the "|" separator cannot shift another
    # field and collide with a different (run_id, scenario_id, attempt_id) tuple.
    return f"{len(run_id)}:{run_id}|{len(scenario_id)}:{scenario_id}|{len(attempt_id)}:{attempt_id}"


def _require_non_empty(name: str, value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise LeaseError(f"{name} must be a non-empty string")
    return cleaned


class LaneLeaseManager:
    def __init__(
        self,
        store: LeaseStore | None = None,
        *,
        lane_count: int = DEFAULT_WORKERS,
        default_ttl_seconds: float = DEFAULT_LEASE_TTL_SECONDS,
        clock: Callable[[], float] | None = None,
    ) -> None:
        _validate_lane_count(lane_count)
        _validate_ttl(default_ttl_seconds)
        self._lane_count = lane_count
        self._default_ttl_seconds = default_ttl_seconds
        self._clock: Callable[[], float] = time.time if clock is None else clock
        self._store: LeaseStore = InMemoryLeaseStore(lane_count) if store is None else store
        records, _ = self._store.read()
        if len(records) != lane_count:
            raise LeaseError(
                f"lease store lane count ({len(records)}) does not match manager lane_count ({lane_count})"
            )

    @property
    def lane_count(self) -> int:
        return self._lane_count

    def lane_ids(self) -> tuple[str, ...]:
        records, _ = self._store.read()
        return tuple(sorted(records.keys(), key=lambda key: records[key].lane_index))

    @property
    def default_ttl_seconds(self) -> float:
        return self._default_ttl_seconds

    @property
    def clock(self) -> Callable[[], float]:
        """The manager's clock, so a companion (the janitor) reads the same time base.

        Lease expiry is stamped on this clock; a companion that stamped its own
        would compare two time bases and misjudge a lease as live or expired.
        """
        return self._clock

    def acquire(
        self,
        run_id: str,
        scenario_id: str,
        attempt_id: str,
        *,
        preferred_lane_id: str | None = None,
        exclude_lane_ids: Iterable[str] = (),
        ttl_seconds: float | None = None,
    ) -> LaneLease:
        run_id = _require_non_empty("run_id", run_id)
        scenario_id = _require_non_empty("scenario_id", scenario_id)
        attempt_id = _require_non_empty("attempt_id", attempt_id)
        ttl = self._default_ttl_seconds if ttl_seconds is None else ttl_seconds
        _validate_ttl(ttl)
        excluded = set(exclude_lane_ids)
        attempt_token = _attempt_key(run_id, scenario_id, attempt_id)

        def _op(
            records: dict[str, LaneRecord],
            audit: list[AuditEntry],
            seen_attempts: set[str],
        ) -> LaneLease:
            if attempt_token in seen_attempts:
                raise RetryCollisionError(
                    f"retry collision: attempt {attempt_id!r} was already used for ({run_id}, {scenario_id})"
                )
            for rec in records.values():
                if (
                    rec.state == LaneState.LEASED
                    and rec.lease is not None
                    and rec.lease.run_id == run_id
                    and rec.lease.scenario_id == scenario_id
                    and rec.lease.attempt_id == attempt_id
                ):
                    raise RetryCollisionError(
                        f"retry collision: ({run_id}, {scenario_id}, {attempt_id}) is already leased on {rec.lane_id}"
                    )

            ordered_ids = sorted(records.keys(), key=lambda key: records[key].lane_index)
            if preferred_lane_id is not None:
                if preferred_lane_id not in records:
                    raise LeaseError(f"unknown preferred lane {preferred_lane_id!r}")
                ordered_ids = [preferred_lane_id, *[lid for lid in ordered_ids if lid != preferred_lane_id]]

            chosen: LaneRecord | None = None
            for lid in ordered_ids:
                if lid in excluded:
                    continue
                rec = records[lid]
                if rec.state == LaneState.AVAILABLE:
                    chosen = rec
                    break

            if chosen is None:
                raise LeaseUnavailableError(
                    f"no AVAILABLE lane for ({run_id}, {scenario_id}, {attempt_id}); excluded={sorted(excluded)}"
                )

            now = self._clock()
            lease = LaneLease(
                lane_id=chosen.lane_id,
                lane_index=chosen.lane_index,
                owner_token=secrets.token_hex(16),
                run_id=run_id,
                scenario_id=scenario_id,
                attempt_id=attempt_id,
                acquired_at=now,
                heartbeat_at=now,
                expires_at=now + ttl,
            )
            records[chosen.lane_id] = LaneRecord(
                lane_id=chosen.lane_id,
                lane_index=chosen.lane_index,
                state=LaneState.LEASED,
                lease=lease,
                version=chosen.version + 1,
            )
            seen_attempts.add(attempt_token)
            audit.append(
                AuditEntry(
                    action="ACQUIRE",
                    lane_id=chosen.lane_id,
                    at=now,
                    prior_state=chosen.state.value,
                )
            )
            return lease

        return self._store.mutate(_op)

    def renew(
        self,
        lane_id: str,
        owner_token: str,
        *,
        ttl_seconds: float | None = None,
    ) -> LaneLease:
        ttl = self._default_ttl_seconds if ttl_seconds is None else ttl_seconds
        _validate_ttl(ttl)

        def _op(
            records: dict[str, LaneRecord],
            audit: list[AuditEntry],
            _seen_attempts: set[str],
        ) -> LaneLease:
            rec = records.get(lane_id)
            if rec is None:
                raise LeaseError(f"unknown lane {lane_id!r}")
            if rec.state not in (LaneState.LEASED, LaneState.QUARANTINED) or rec.lease is None:
                raise LeaseError(f"cannot renew lane {lane_id!r}: state is {rec.state.value}")
            if not secrets.compare_digest(rec.lease.owner_token, owner_token):
                raise LeaseError(f"owner token mismatch on lane {lane_id!r}")
            now = self._clock()
            if now >= rec.lease.expires_at:
                raise LeaseError(f"lease on lane {lane_id!r} expired at {rec.lease.expires_at}")
            renewed = LaneLease(
                lane_id=rec.lease.lane_id,
                lane_index=rec.lease.lane_index,
                owner_token=rec.lease.owner_token,
                run_id=rec.lease.run_id,
                scenario_id=rec.lease.scenario_id,
                attempt_id=rec.lease.attempt_id,
                acquired_at=rec.lease.acquired_at,
                heartbeat_at=now,
                expires_at=now + ttl,
            )
            records[lane_id] = LaneRecord(
                lane_id=rec.lane_id,
                lane_index=rec.lane_index,
                state=rec.state,
                lease=renewed,
                quarantine_reason=rec.quarantine_reason,
                quarantined_at=rec.quarantined_at,
                quarantined_run_id=rec.quarantined_run_id,
                quarantined_scenario_id=rec.quarantined_scenario_id,
                quarantined_attempt_id=rec.quarantined_attempt_id,
                version=rec.version + 1,
            )
            audit.append(
                AuditEntry(
                    action="RENEW",
                    lane_id=lane_id,
                    at=now,
                    prior_state=rec.state.value,
                    prior_run_id=renewed.run_id,
                    prior_scenario_id=renewed.scenario_id,
                    prior_attempt_id=renewed.attempt_id,
                )
            )
            return renewed

        return self._store.mutate(_op)

    def release(
        self,
        lane_id: str,
        owner_token: str,
        *,
        cleanup_ok: bool,
        failure_reason: str = "",
    ) -> LaneRecord:
        def _op(
            records: dict[str, LaneRecord],
            audit: list[AuditEntry],
            _seen_attempts: set[str],
        ) -> LaneRecord:
            rec = records.get(lane_id)
            if rec is None:
                raise LeaseError(f"unknown lane {lane_id!r}")
            if rec.state not in (LaneState.LEASED, LaneState.QUARANTINED) or rec.lease is None:
                raise LeaseError(f"cannot release lane {lane_id!r}: state is {rec.state.value}")
            if not secrets.compare_digest(rec.lease.owner_token, owner_token):
                raise LeaseError(f"owner token mismatch on lane {lane_id!r}")
            now = self._clock()
            lease = rec.lease
            if not cleanup_ok:
                reason = failure_reason.strip() or "cleanup failed; lane held in QUARANTINED state"
                updated = LaneRecord(
                    lane_id=rec.lane_id,
                    lane_index=rec.lane_index,
                    state=LaneState.QUARANTINED,
                    # Retain the active lease so the lane stays leased and quarantined per FIX-AC-10.
                    lease=lease,
                    quarantine_reason=reason,
                    quarantined_at=now,
                    quarantined_run_id=lease.run_id,
                    quarantined_scenario_id=lease.scenario_id,
                    quarantined_attempt_id=lease.attempt_id,
                    version=rec.version + 1,
                )
                records[lane_id] = updated
                audit.append(
                    AuditEntry(
                        action="QUARANTINE",
                        lane_id=lane_id,
                        at=now,
                        reason=reason,
                        prior_state=rec.state.value,
                        prior_run_id=lease.run_id,
                        prior_scenario_id=lease.scenario_id,
                        prior_attempt_id=lease.attempt_id,
                    )
                )
                return updated

            updated = LaneRecord(
                lane_id=rec.lane_id,
                lane_index=rec.lane_index,
                state=LaneState.AVAILABLE,
                lease=None,
                version=rec.version + 1,
            )
            records[lane_id] = updated
            audit.append(
                AuditEntry(
                    action="RELEASE",
                    lane_id=lane_id,
                    at=now,
                    prior_state=rec.state.value,
                    prior_run_id=lease.run_id,
                    prior_scenario_id=lease.scenario_id,
                    prior_attempt_id=lease.attempt_id,
                )
            )
            return updated

        return self._store.mutate(_op)

    def quarantine(self, lane_id: str, owner_token: str, reason: str) -> LaneRecord:
        cleaned_reason = _require_non_empty("reason", reason)
        return self.release(lane_id, owner_token, cleanup_ok=False, failure_reason=cleaned_reason)

    def override_release(
        self,
        lane_id: str,
        *,
        operator: str,
        reason: str,
        force: bool = False,
    ) -> LaneRecord:
        operator = _require_non_empty("operator", operator)
        reason = _require_non_empty("reason", reason)

        def _op(
            records: dict[str, LaneRecord],
            audit: list[AuditEntry],
            _seen_attempts: set[str],
        ) -> LaneRecord:
            rec = records.get(lane_id)
            if rec is None:
                raise LeaseError(f"unknown lane {lane_id!r}")
            now = self._clock()
            if rec.state == LaneState.LEASED and rec.lease is not None:
                is_expired = now >= rec.lease.expires_at
                if not is_expired and not force:
                    raise LeaseError(f"cannot override active unexpired lease on lane {lane_id!r} without force=True")
                prior_run_id = rec.lease.run_id
                prior_scenario_id = rec.lease.scenario_id
                prior_attempt_id = rec.lease.attempt_id
            elif rec.state == LaneState.QUARANTINED:
                prior_run_id = rec.quarantined_run_id
                prior_scenario_id = rec.quarantined_scenario_id
                prior_attempt_id = rec.quarantined_attempt_id
            else:
                prior_run_id = ""
                prior_scenario_id = ""
                prior_attempt_id = ""

            updated = LaneRecord(
                lane_id=rec.lane_id,
                lane_index=rec.lane_index,
                state=LaneState.AVAILABLE,
                lease=None,
                version=rec.version + 1,
            )
            records[lane_id] = updated
            audit.append(
                AuditEntry(
                    action="OVERRIDE_RELEASE",
                    lane_id=lane_id,
                    at=now,
                    operator=operator,
                    reason=reason,
                    prior_state=rec.state.value,
                    prior_run_id=prior_run_id,
                    prior_scenario_id=prior_scenario_id,
                    prior_attempt_id=prior_attempt_id,
                )
            )
            return updated

        return self._store.mutate(_op)

    def expired_leases(self) -> tuple[LaneLease, ...]:
        records, _ = self._store.read()
        now = self._clock()
        return tuple(
            rec.lease
            for rec in sorted(records.values(), key=lambda r: r.lane_index)
            if rec.state == LaneState.LEASED and rec.lease is not None and now >= rec.lease.expires_at
        )

    def quarantined_lanes(self) -> tuple[LaneRecord, ...]:
        records, _ = self._store.read()
        return tuple(
            rec for rec in sorted(records.values(), key=lambda r: r.lane_index) if rec.state == LaneState.QUARANTINED
        )

    def snapshot(self) -> dict[str, Any]:
        records, audit = self._store.read()
        return {
            "lanes": {key: rec.to_dict() for key, rec in sorted(records.items())},
            "audit": [entry.to_dict() for entry in audit],
        }
