from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
STEP_NAME = "Ruff (lint and format)"


def _step_run_script() -> str:
    workflow = yaml.safe_load(CI_WORKFLOW.read_text())
    steps = workflow["jobs"]["backend"]["steps"]
    matches = [s for s in steps if s.get("name") == STEP_NAME]
    assert len(matches) == 1, f"expected exactly one '{STEP_NAME}' step, found {len(matches)}"
    return str(matches[0]["run"])


def _commands_by_prefix(prefix: str) -> list[str]:
    return [line.strip() for line in _step_run_script().splitlines() if line.strip().startswith(prefix)]


def test_backend_ruff_gate_covers_scripts_and_format() -> None:
    expected_dirs = ("src/", "tests/", "scripts/")
    check_cmds = _commands_by_prefix("uv run ruff check")
    format_cmds = _commands_by_prefix("uv run ruff format --check")

    assert len(check_cmds) == 1, f"expected exactly one ruff check command, found {check_cmds}"
    assert len(format_cmds) == 1, f"expected exactly one ruff format --check command, found {format_cmds}"

    for directory in expected_dirs:
        assert directory in check_cmds[0].split(), f"{directory} missing from ruff check command: {check_cmds[0]}"
        assert directory in format_cmds[0].split(), (
            f"{directory} missing from ruff format --check command: {format_cmds[0]}"
        )
