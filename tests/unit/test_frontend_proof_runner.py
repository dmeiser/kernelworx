"""Offline guards for scripts/run_frontend_proof.sh (no docker, no browser).

The CI ``shellcheck`` job (pinned koalaman/shellcheck image) parses the runner
in docker; these guards cover the same ground locally and in the plain unit job
where docker is unavailable, and pin the runner's behavioral contracts that
the proof matrix and docs/FRONTEND_HAPPY_PATH_PROOF.md rely on:

* **syntax** — ``bash -n`` must accept the script (a syntax break would fail
  every proof run at parse time, before any test executes);
* **videos off by default** — VP8 encoding on every passing test costs minutes
  per run; ``E2E_PROOF_VIDEO`` is the opt-in to retain-on-failure;
* **strict vs narrowed** — a FULL run (the default selection, or the default
  spelled out explicitly as ``-m smoke``) enforces ``--strict`` (the expanded
  never-skip gate); any other explicit ``FRONTEND_PROOF_SELECT`` — a file
  path, a ``-k``/``-m`` narrowing — downgrades to ``--no-strict`` (flows
  outside the selection are NO-RUN by construction);
* **selection shape** — a flag selection collects from the suite root
  ``tests/e2e/``; a file-path selection runs exactly the named files (the
  suite root is NOT prepended, so a file-path selection can never silently
  union with the whole suite).

The strictness/selection-shape contracts are pinned BEHAVIORALLY: the real
script runs against a fake ``uv`` on PATH that records every invocation's
argv, so a regression in target construction or gate selection fails here
without a browser, network, or AWS.

Pure subprocess + file parsing: no browser, no network, no AWS.
"""

# cspell:ignore junitxml
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_RUNNER = _REPO_ROOT / "scripts" / "run_frontend_proof.sh"

#: Separator the fake ``uv`` writes between argv entries (octal 037 = US,
#: POSIX-portable in printf format strings).
_ARGV_SEP = "\037"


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
    assert '"--video=$VIDEO_MODE"' in text, "the runner must pass the resolved video mode to pytest"


def test_narrowed_detection_and_suite_root_prepending_structure() -> None:
    """Static structure of the two selection decisions (the behavioral
    ``test_*_selection_*`` tests below pin the resulting argv)."""
    text = _RUNNER.read_text(encoding="utf-8")
    narrowed = re.search(
        r'if \[ -n "\$\{FRONTEND_PROOF_SELECT:-\}" \] && \[ "\$SELECT" != "\$DEFAULT_SELECT" \]; then\n\s+NARROWED=1',
        text,
    )
    assert narrowed, (
        "the runner must treat any explicit selection OTHER than the default "
        "(-m smoke) as narrowed — the default spelled out explicitly stays full/strict"
    )
    assert re.search(r'case "\$SELECT" in\n\s+-\*\) PYTEST_ARGS\+=\(tests/e2e/\) ;;\nesac', text), (
        "only a flag selection (-m/-k/...) may collect from the tests/e2e/ suite root"
    )
    assert 'uv run pytest "${PYTEST_ARGS[@]}"' in text, "the runner must invoke pytest through the built argv array"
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


# ---------------------------------------------------------------------------
# Behavioral selection matrix: the REAL script against a fake `uv`.
#
# The fake records every invocation's argv (one \037-separated line per call)
# and succeeds without doing anything, so these tests pin the exact pytest
# targets and summarizer gate the runner builds for each FRONTEND_PROOF_SELECT
# shape — default, explicit default, file paths, custom flags — with no
# browser, network, or AWS involved.
# ---------------------------------------------------------------------------

_FAKE_UV = """#!/usr/bin/env bash
# Test double for `uv`: record this invocation's argv (one \037-separated
# line per call) into $FAKE_UV_LOG, then succeed without doing anything.
{
  printf '%s' "$1"
  shift
  for arg in "$@"; do
    printf '\\037%s' "$arg"
  done
  printf '\\n'
} >> "${FAKE_UV_LOG:?FAKE_UV_LOG not set}"
exit 0
"""


def _run_runner(selection: str | None, tmp_path: Path) -> tuple[list[list[str]], int]:
    """Run the real runner with ``selection`` (None = unset) against the fake
    ``uv``; return (recorded invocations as argv lists, exit code)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    fake_uv = bin_dir / "uv"
    fake_uv.write_text(_FAKE_UV)
    fake_uv.chmod(0o755)
    log = tmp_path / "uv-invocations.log"
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "FAKE_UV_LOG": str(log),
        "E2E_PROOF_OUT": str(tmp_path / "proof"),
        # Determinism: neither variable may leak in from the outer environment.
        "E2E_PROOF_VIDEO": "",
    }
    env.pop("FRONTEND_PROOF_SELECT", None)
    if selection is not None:
        env["FRONTEND_PROOF_SELECT"] = selection
    result = subprocess.run(["bash", str(_RUNNER)], cwd=tmp_path, env=env, capture_output=True, text=True, check=False)
    invocations = [line.split(_ARGV_SEP) for line in log.read_text().splitlines()] if log.exists() else []
    return invocations, result.returncode


def _invocation(invocations: list[list[str]], *prefix: str) -> list[str]:
    matches = [argv for argv in invocations if argv[: len(prefix)] == list(prefix)]
    assert len(matches) == 1, f"expected exactly one invocation starting {prefix!r}, got {invocations!r}"
    return matches[0]


def test_default_selection_is_full_strict_and_collects_from_the_suite_root(tmp_path: Path) -> None:
    """FRONTEND_PROOF_SELECT unset: the smoke-marked suite under --strict."""
    invocations, returncode = _run_runner(None, tmp_path)
    assert returncode == 0, "the fake-uv run must exit 0"
    pytest_argv = _invocation(invocations, "run", "pytest")
    assert pytest_argv[2:7] == [
        "tests/e2e/",
        "-m",
        "smoke",
        "-v",
        "--junitxml" + "=" + str(tmp_path / "proof" / "junit.xml"),
    ]
    summary_argv = _invocation(invocations, "run", "python", "scripts/emit_frontend_proof_summary.py")
    assert "--strict" in summary_argv and "--no-strict" not in summary_argv


def test_explicit_default_selection_stays_full_strict(tmp_path: Path) -> None:
    """FRONTEND_PROOF_SELECT="-m smoke" spelled out == the default: --strict.

    The smoke-marked suite IS the matrix, so an explicit full selection must
    not silently downgrade the gate (the docs' "or with an explicit selection"
    example relies on it).
    """
    invocations, returncode = _run_runner("-m smoke", tmp_path)
    assert returncode == 0
    pytest_argv = _invocation(invocations, "run", "pytest")
    assert pytest_argv[2:5] == ["tests/e2e/", "-m", "smoke"]
    summary_argv = _invocation(invocations, "run", "python", "scripts/emit_frontend_proof_summary.py")
    assert "--strict" in summary_argv and "--no-strict" not in summary_argv


def test_file_selection_runs_only_the_named_files_and_no_strict(tmp_path: Path) -> None:
    """A file-path FRONTEND_PROOF_SELECT runs EXACTLY those files.

    The regression this pins: the runner used to pass ``tests/e2e/ $SELECT``
    unconditionally, so a file-path selection silently collected the whole
    suite alongside the named files — the "narrowed" run collected every test
    and the --no-strict downgrade masked it. The suite root must NOT be
    prepended to a file selection.
    """
    selection = "tests/e2e/test_proof_controls_actionable.py tests/e2e/test_proof_layout_no_overlap.py"
    invocations, returncode = _run_runner(selection, tmp_path)
    assert returncode == 0
    pytest_argv = _invocation(invocations, "run", "pytest")
    targets = pytest_argv[2 : len(pytest_argv)]
    # The exact named files, in order — and nothing else as a bare target.
    assert targets[:2] == ["tests/e2e/test_proof_controls_actionable.py", "tests/e2e/test_proof_layout_no_overlap.py"]
    assert "tests/e2e/" not in targets, "the suite root must not be prepended to a file-path selection (union!)"
    assert all(target.startswith("tests/e2e/") for target in targets[2:] if not target.startswith("-")), (
        f"unexpected bare target in {targets!r}"
    )
    summary_argv = _invocation(invocations, "run", "python", "scripts/emit_frontend_proof_summary.py")
    assert "--no-strict" in summary_argv and "--strict" not in summary_argv


def test_custom_flag_selection_prepends_the_suite_root_and_no_strict(tmp_path: Path) -> None:
    """A custom flag selection (-k proof) collects from tests/e2e/ but is
    narrowed by definition: --no-strict (flows outside the selection are
    NO-RUN by construction)."""
    invocations, returncode = _run_runner("-k proof", tmp_path)
    assert returncode == 0
    pytest_argv = _invocation(invocations, "run", "pytest")
    assert pytest_argv[2:5] == ["tests/e2e/", "-k", "proof"]
    summary_argv = _invocation(invocations, "run", "python", "scripts/emit_frontend_proof_summary.py")
    assert "--no-strict" in summary_argv and "--strict" not in summary_argv
