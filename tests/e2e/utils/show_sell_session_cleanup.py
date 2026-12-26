"""Opt-in bypass of global session cleanup for lane-aware e2e suites (Stage 9.2.4).

The e2e session's global cleanup — ``global_setup`` / ``global_cleanup`` in
``tests/e2e/conftest.py`` — sweeps shared state before and after every suite:
the TypeScript integration fixtures, and every unconfirmed ``smoke+`` Cognito
user. A lane run must not do that sweep: the smoke-user sweep deletes the
in-flight signups of *other* lanes, which is exactly the cross-run damage the
lane leases exist to prevent.

A suite opts in by marking its tests ``@pytest.mark.lane_aware``: when every
collected test of a session carries the marker, the session is a lane-aware
suite and the global cleanup is bypassed — the suite's own scenario-scoped
cleanup (``show_sell_cleanup.py``) already removes what it wrote, attributed
by its own typed tokens. The bypass is all-or-nothing per session: a mixed or
unmarked session keeps the legacy serial cleanup exactly as it ran before.
The strict-mode error policy (``E2E_FAIL_ON_CLEANUP_ERROR``) is untouched by
the bypass: a cleanup error that occurs is still fatal in CI, exactly as it
was before the bypass existed.
"""

from __future__ import annotations

import os
import warnings
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

__all__ = [
    "LANE_AWARE_MARKER",
    "STRICT_ENV_VAR",
    "CleanupAction",
    "CleanupOutcome",
    "GlobalCleanupGate",
    "handle_cleanup_error",
    "run_global_cleanup",
]

LANE_AWARE_MARKER = "lane_aware"
STRICT_ENV_VAR = "E2E_FAIL_ON_CLEANUP_ERROR"
_STRICT_TRUTHY = ("1", "true", "yes")


class GlobalCleanupGate:
    """Decides once per session whether the global session cleanup runs.

    Bypassed only when the session collected at least one test and every
    collected test carries the ``lane_aware`` marker — a marked lane-aware
    suite opting in. A mixed, unmarked, or empty session keeps the legacy
    serial cleanup: the bypass is never a partial default.
    """

    def __init__(self, items: Iterable[Any]) -> None:
        # Items are pytest test items; the gate reads their closest marker,
        # so a module- or class-level marker covers the whole suite.
        self._items = tuple(items)

    def is_lane_aware_suite(self) -> bool:
        if not self._items:
            return False
        return all(item.get_closest_marker(LANE_AWARE_MARKER) is not None for item in self._items)

    def should_run_global_cleanup(self) -> bool:
        return not self.is_lane_aware_suite()


@dataclass(frozen=True)
class CleanupAction:
    """One named global-cleanup step: what runs, and how its failure reads."""

    name: str
    message: str
    run: Callable[[], None]


@dataclass(frozen=True)
class CleanupOutcome:
    """What one global-cleanup pass did — or refused to do."""

    ran: bool
    bypassed: bool
    actions_attempted: tuple[str, ...]


def handle_cleanup_error(message: str, exc: Exception) -> None:
    """The strict-mode error policy for cleanup failures, unchanged from conftest.

    ``E2E_FAIL_ON_CLEANUP_ERROR`` set to ``1``/``true``/``yes`` (CI's setting)
    makes a cleanup failure fatal; otherwise it is a warning. The lane-aware
    bypass does not touch this policy: an error that occurs is handled exactly
    as it was before the bypass existed.
    """
    # Trim before matching: a padded value (" 1 ", "true \n") is still the
    # operator's strict setting, and an untrimmed match would silently demote
    # a fatal cleanup error to a warning.
    strict = os.getenv(STRICT_ENV_VAR, "").strip().lower() in _STRICT_TRUTHY
    formatted = f"{message}: {exc}"
    if strict:
        raise RuntimeError(formatted) from exc
    warnings.warn(formatted, stacklevel=2)


def run_global_cleanup(actions: Iterable[CleanupAction], *, gate: GlobalCleanupGate) -> CleanupOutcome:
    """Run the global cleanup pass, or bypass it for a lane-aware suite.

    ``actions`` run in order, each routed through ``handle_cleanup_error``:
    in strict mode (CI) a failing action is fatal and aborts the pass, as it
    always was; otherwise the failure is a warning and the next action still
    runs. A bypassed session runs nothing at all — the outcome says so — so
    the bypass can never swallow an error: an error that occurs is handled by
    the same policy, on the same paths, as before.
    """
    if gate.should_run_global_cleanup():
        attempted: list[str] = []
        for action in actions:
            try:
                action.run()
            except Exception as exc:
                handle_cleanup_error(action.message, exc)
            attempted.append(action.name)
        return CleanupOutcome(ran=True, bypassed=False, actions_attempted=tuple(attempted))
    return CleanupOutcome(ran=False, bypassed=True, actions_attempted=())
