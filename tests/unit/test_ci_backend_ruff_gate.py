from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
STEP_NAME = "Ruff (lint and format)"


def _step_run_script() -> str:
    workflow = yaml.safe_load(CI_WORKFLOW.read_text())
    steps = [s for job in workflow["jobs"].values() for s in job["steps"]]
    matches = [s for s in steps if s.get("name") == STEP_NAME]
    assert len(matches) == 1, f"expected exactly one '{STEP_NAME}' step, found {len(matches)}"
    return str(matches[0]["run"])


def test_backend_ruff_gate_covers_scripts_and_format():
    """The backend CI job must lint src/, tests/, AND scripts/, and enforce
    `ruff format --check` over the same three directories. A step that
    covers only src/ and tests/ (or omits the format check) is the defect
    this card fixes; this assertion fails on that tree and passes once the
    gate is widened."""
    run = _step_run_script()
    assert "scripts/" in run, (
        "the Ruff gate must cover scripts/ alongside src/ and tests/ — "
        "omitting scripts/ lets unlinted/unformatted script code slip through"
    )
    assert "ruff format --check" in run, (
        "the backend job must run `ruff format --check` over src/, tests/, "
        "and scripts/ so formatting drift is caught at the gate, not just lint"
    )
    assert "src/" in run and "tests/" in run, "the format --check command must still cover src/ and tests/"


def test_backend_ruff_gate_lint_and_format_share_one_step():
    """The lint and format commands live in the same 'Ruff (lint and format)'
    step, so a single CI step enforces both. This keeps the gate from
    drifting into separate steps that could be skipped independently."""
    run = _step_run_script()
    assert run.count("ruff check") == 1 and run.count("ruff format --check") == 1, (
        "exactly one ruff check and one ruff format --check invocation in the step"
    )
