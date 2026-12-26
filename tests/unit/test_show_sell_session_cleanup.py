"""Stage 9.2.4 — opt-in bypass of global session cleanup, offline.

The four families the work order names — marked-no-global-cleanup,
unmarked-legacy-once, active-canary, and strict-failure — plus the
all-or-nothing boundary: a mixed or empty session keeps the legacy serial
cleanup, and the strict-mode error policy is untouched by the bypass.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.e2e.utils.show_sell_session_cleanup import (
    LANE_AWARE_MARKER,
    STRICT_ENV_VAR,
    CleanupAction,
    GlobalCleanupGate,
    handle_cleanup_error,
    run_global_cleanup,
)


class _FakeItem:
    """A pytest test item stand-in: the gate reads its closest marker."""

    def __init__(self, *, lane_aware: bool = False) -> None:
        self._lane_aware = lane_aware

    def get_closest_marker(self, name: str) -> object | None:
        if name == LANE_AWARE_MARKER and self._lane_aware:
            return object()
        return None


class _Recorder:
    """Cleanup actions that record which ran, in order."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def action(self, name: str) -> CleanupAction:
        def run() -> None:
            self.calls.append(name)

        return CleanupAction(name=name, message=f"{name} failed", run=run)

    def failing(self, name: str) -> CleanupAction:
        def run() -> None:
            raise RuntimeError(f"{name} exploded")

        return CleanupAction(name=name, message=f"{name} failed", run=run)


class _SmokeUserPool:
    """Stand-in for the Cognito pool the global signup sweep deletes from.

    Mirrors ``_cleanup_unconfirmed_smoke_users``: users whose email starts
    with ``smoke+`` and are not confirmed get deleted. An *active* canary is
    another lane's in-flight, unconfirmed signup — exactly what the sweep
    would destroy if a lane run let it run.
    """

    def __init__(self, users: dict[str, bool]) -> None:
        self.users = dict(users)

    def sweep(self) -> None:
        for email, confirmed in list(self.users.items()):
            if email.startswith("smoke+") and not confirmed:
                del self.users[email]

    def action(self) -> CleanupAction:
        return CleanupAction(name="signup-cleanup", message="signup cleanup failed", run=self.sweep)


class TestMarkedSuiteBypassesGlobalCleanup:
    def test_marked_lane_aware_suite_skips_global_cleanup(self) -> None:
        gate = GlobalCleanupGate([_FakeItem(lane_aware=True), _FakeItem(lane_aware=True), _FakeItem(lane_aware=True)])
        assert gate.is_lane_aware_suite()
        assert not gate.should_run_global_cleanup()

        recorder = _Recorder()
        outcome = run_global_cleanup(
            (recorder.action("typescript-cleanup"), recorder.action("signup-cleanup")),
            gate=gate,
        )
        assert outcome.ran is False
        assert outcome.bypassed is True
        assert outcome.actions_attempted == ()
        assert recorder.calls == []  # nothing ran: the sweep never touched shared state

    def test_empty_session_keeps_legacy_cleanup(self) -> None:
        # An empty collection is not a lane-aware suite: the conservative
        # default is the legacy pass, harmless with no tests to protect.
        gate = GlobalCleanupGate([])
        assert not gate.is_lane_aware_suite()
        assert gate.should_run_global_cleanup()


class TestUnmarkedLegacyOnce:
    def test_unmarked_suite_runs_legacy_cleanup_once_in_order(self) -> None:
        gate = GlobalCleanupGate([_FakeItem(), _FakeItem(), _FakeItem()])
        assert not gate.is_lane_aware_suite()
        assert gate.should_run_global_cleanup()

        recorder = _Recorder()
        outcome = run_global_cleanup(
            (recorder.action("typescript-cleanup"), recorder.action("signup-cleanup")),
            gate=gate,
        )
        assert outcome.ran is True
        assert outcome.bypassed is False
        assert outcome.actions_attempted == ("typescript-cleanup", "signup-cleanup")
        # Exactly once, serially, in order — the legacy session cleanup, preserved.
        assert recorder.calls == ["typescript-cleanup", "signup-cleanup"]
        assert all(recorder.calls.count(name) == 1 for name in ("typescript-cleanup", "signup-cleanup"))

    def test_mixed_session_keeps_legacy_cleanup(self) -> None:
        # The bypass is all-or-nothing: one unmarked test in the session and
        # the legacy cleanup runs for everyone — a marked suite never strands
        # the unmarked tests that share its session.
        gate = GlobalCleanupGate([_FakeItem(lane_aware=True), _FakeItem(), _FakeItem(lane_aware=True)])
        assert not gate.is_lane_aware_suite()
        assert gate.should_run_global_cleanup()

        recorder = _Recorder()
        outcome = run_global_cleanup((recorder.action("typescript-cleanup"),), gate=gate)
        assert outcome.ran is True
        assert recorder.calls == ["typescript-cleanup"]


class TestActiveCanary:
    def test_active_canary_survives_the_bypassed_session(self) -> None:
        # The hazard the bypass exists for: the global signup sweep deletes
        # every unconfirmed smoke+ user — including another lane's in-flight
        # signups. A marked lane-aware suite bypasses the sweep, so the
        # active canary is never touched.
        canary = "smoke+lane-canary@example.com"
        pool = _SmokeUserPool({canary: False, "owner@example.com": True})

        gate = GlobalCleanupGate([_FakeItem(lane_aware=True)])
        outcome = run_global_cleanup((pool.action(),), gate=gate)
        assert outcome.bypassed is True
        assert canary in pool.users  # the active canary survived
        assert "owner@example.com" in pool.users

        # Control: the same pool under the legacy gate — the sweep runs and
        # deletes the in-flight canary. This is the damage the bypass prevents.
        legacy_pool = _SmokeUserPool({canary: False, "owner@example.com": True})
        legacy_gate = GlobalCleanupGate([_FakeItem()])
        run_global_cleanup((legacy_pool.action(),), gate=legacy_gate)
        assert canary not in legacy_pool.users
        assert "owner@example.com" in legacy_pool.users


class TestStrictCleanupErrors:
    def test_strict_mode_makes_cleanup_errors_fatal(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for value in ("1", "true", "YES", "True"):
            monkeypatch.setenv(STRICT_ENV_VAR, value)
            with pytest.raises(RuntimeError, match="cleanup exploded: boom"):
                handle_cleanup_error("cleanup exploded", ValueError("boom"))

    def test_a_padded_strict_value_still_fails_closed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # A padded value is still the operator's strict setting: an untrimmed
        # match would silently demote a fatal cleanup error to a warning.
        for value in (" 1 ", "true\n", "\tyes"):
            monkeypatch.setenv(STRICT_ENV_VAR, value)
            with pytest.raises(RuntimeError, match="cleanup exploded: boom"):
                handle_cleanup_error("cleanup exploded", ValueError("boom"))

    def test_non_strict_mode_warns_instead_of_raising(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Unset (the default), empty, and false-y values all warn, never raise.
        monkeypatch.delenv(STRICT_ENV_VAR, raising=False)
        with pytest.warns(UserWarning, match="cleanup exploded: boom"):
            handle_cleanup_error("cleanup exploded", ValueError("boom"))

        for value in ("0", "no"):
            monkeypatch.setenv(STRICT_ENV_VAR, value)
            with pytest.warns(UserWarning, match="cleanup exploded: boom"):
                handle_cleanup_error("cleanup exploded", ValueError("boom"))

    def test_strict_failure_aborts_the_pass(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Strict CI cleanup errors are preserved through the executor: a
        # failing action is fatal and the pass stops, as it always was.
        monkeypatch.setenv(STRICT_ENV_VAR, "1")
        recorder = _Recorder()
        gate = GlobalCleanupGate([_FakeItem()])
        actions = (recorder.failing("typescript-cleanup"), recorder.action("signup-cleanup"))
        with pytest.raises(RuntimeError, match="typescript-cleanup failed: typescript-cleanup exploded"):
            run_global_cleanup(actions, gate=gate)
        assert recorder.calls == []  # the pass aborted; nothing after the failure ran

    def test_non_strict_failure_warns_and_continues(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # A normal run: the failure is a warning and the next action still
        # runs — the legacy tolerance, preserved.
        monkeypatch.setenv(STRICT_ENV_VAR, "0")
        recorder = _Recorder()
        gate = GlobalCleanupGate([_FakeItem()])
        with pytest.warns(UserWarning, match="typescript-cleanup failed:"):
            outcome = run_global_cleanup(
                (recorder.failing("typescript-cleanup"), recorder.action("signup-cleanup")),
                gate=gate,
            )
        assert outcome.ran is True
        assert outcome.actions_attempted == ("typescript-cleanup", "signup-cleanup")
        assert recorder.calls == ["signup-cleanup"]  # the second action still ran


_CONFTEST = Path(__file__).resolve().parents[1] / "e2e" / "conftest.py"


def _fixture_function(name: str) -> ast.FunctionDef:
    """The conftest fixture function named ``name``, parsed from source."""
    tree = ast.parse(_CONFTEST.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"tests/e2e/conftest.py defines no {name!r} fixture")


def _yield_lines(func: ast.FunctionDef) -> list[int]:
    return [node.lineno for node in ast.walk(func) if isinstance(node, (ast.Yield, ast.YieldFrom))]


def _run_global_cleanup_lines(func: ast.FunctionDef) -> list[int]:
    return [
        node.lineno
        for node in ast.walk(func)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "run_global_cleanup"
    ]


class TestConftestFixtureOrdering:
    """The gate decides *whether* the global cleanup runs; the fixture shape
    decides *when*. ocr-gate round 1 caught a ``global_cleanup`` whose yield
    had moved before the post sweep — the "post" cleanup would then run during
    setup and nothing would clean the rows the tests wrote. These source-level
    guards pin both fixtures' phase order."""

    def test_global_setup_sweeps_before_the_yield(self) -> None:
        # Setup-phase cleanup must run before the tests: yield last.
        func = _fixture_function("global_setup")
        cleanup_lines = _run_global_cleanup_lines(func)
        assert cleanup_lines, "global_setup must run the global cleanup pass"
        assert max(cleanup_lines) < min(_yield_lines(func))

    def test_global_cleanup_sweeps_after_the_yield(self) -> None:
        # Post-suite cleanup must run after the tests — the legacy fixture's
        # shape: yield first, then the "post" sweep.
        func = _fixture_function("global_cleanup")
        cleanup_lines = _run_global_cleanup_lines(func)
        assert cleanup_lines, "global_cleanup must run the global cleanup pass"
        assert max(cleanup_lines) > min(_yield_lines(func))
