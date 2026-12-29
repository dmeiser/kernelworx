"""Offline guards for scripts/run_frontend_proof.sh (no docker, no browser).

The CI ``shellcheck`` job (pinned koalaman/shellcheck image) parses the runner
in docker; these guards cover the same ground locally and in the plain unit job
where docker is unavailable, and pin the runner's three behavioral contracts
that the proof matrix and docs/FRONTEND_HAPPY_PATH_PROOF.md rely on:

* **syntax** — ``bash -n`` must accept the script (a syntax break would fail
  every proof run at parse time, before any test executes);
* **videos off by default** — VP8 encoding on every passing test costs minutes
  per run; ``E2E_PROOF_VIDEO`` is the opt-in to retain-on-failure;
* **strict vs narrowed** — a full run enforces ``--strict`` (the expanded
  never-skip gate), a ``FRONTEND_PROOF_SELECT`` run downgrades to
  ``--no-strict`` (flows outside the selection are NO-RUN by construction).

Pure subprocess + file parsing: no browser, no network, no AWS.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_RUNNER = _REPO_ROOT / "scripts" / "run_frontend_proof.sh"


def test_runner_exists_and_is_executable() -> None:
    assert _RUNNER.is_file(), f"missing proof runner: {_RUNNER}"
    assert _RUNNER.stat().st_mode & 0o111, (
        "the proof runner must be executable (make test-e2e-proof invokes it directly)"
    )


def test_runner_passes_bash_syntax_check() -> None:
    """``bash -n`` accepts the script — the cheapest possible parse-time gate."""
    bash = shutil.which("bash")
    assert bash, "bash is required to parse-check the proof runner"
    result = subprocess.run([bash, "-n", str(_RUNNER)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, f"bash -n rejected scripts/run_frontend_proof.sh:\n{result.stderr}"


def test_runner_ends_with_a_newline() -> None:
    """A missing trailing newline makes the last line a shell syntax error in
    some shells and a git diff wart in all of them."""
    content = _RUNNER.read_bytes()
    assert content.endswith(b"\n"), "scripts/run_frontend_proof.sh must end with a newline"
    assert not content.endswith(b"\n\n"), "no trailing blank line"


def test_videos_are_off_by_default_and_env_gated() -> None:
    """VP8 video is opt-in: unset/empty E2E_PROOF_VIDEO -> ``--video=off``."""
    text = _RUNNER.read_text(encoding="utf-8")
    assert 'VIDEO_MODE="off"' in text, "the runner must default to no video"
    # The opt-in case statement maps truthy values to retain-on-failure only.
    assert re.search(r'^case "\$\(printf.*E2E_PROOF_VIDEO.*\)" in$', text, re.MULTILINE), (
        "no E2E_PROOF_VIDEO case statement found"
    )
    assert re.search(r'^\s*1 \| on \| true \| yes\) VIDEO_MODE="retain-on-failure" ;;$', text, re.MULTILINE), (
        "E2E_PROOF_VIDEO opt-in must resolve to retain-on-failure"
    )
    assert '--video="$VIDEO_MODE"' in text, "the runner must pass the resolved video mode to pytest"


def test_strict_gate_is_strict_for_full_runs_and_no_strict_for_narrowed() -> None:
    """FRONTEND_PROOF_SELECT set => --no-strict; unset => --strict."""
    text = _RUNNER.read_text(encoding="utf-8")
    narrowed = re.search(r'if \[ -n "\$\{FRONTEND_PROOF_SELECT:-\}" \]; then\n\s+NARROWED=1', text)
    assert narrowed, "the runner must detect a narrowed selection via FRONTEND_PROOF_SELECT"
    assert re.search(r'if \[ "\$NARROWED" -eq 1 \]; then\n\s+SUMMARY_ARGS\+=\(--no-strict\)', text), (
        "a narrowed run must pass --no-strict to the summarizer"
    )
    assert re.search(r"else\n\s+SUMMARY_ARGS\+=\(--strict\)", text), "a full run must pass --strict"


@pytest.mark.parametrize(
    "artifact",
    ["junit.xml", "summary.md", "summary.json", "pytest.log"],
)
def test_runner_cleans_stale_artifacts_before_running(artifact: str) -> None:
    """Every run starts from a clean root: stale evidence can never pass itself
    off as this run's (the rm -f list must name each per-run artifact)."""
    text = _RUNNER.read_text(encoding="utf-8")
    assert re.search(rf'rm -f [^\n]*"\$OUT/{re.escape(artifact)}"', text), f"the runner does not clean stale {artifact}"
    assert 'rm -rf "$OUT/artifacts" "$OUT/test-results"' in text, "the runner does not clean stale artifact dirs"
