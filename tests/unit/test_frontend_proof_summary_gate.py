"""Gate tests for the strict frontend-proof summary (scripts/emit_frontend_proof_summary.py).

The first deployed proof run shipped green while FLOW-ADMIN-06 (account
deletion) sat SKIP — both of its tests were gated behind ``RUN_ACCOUNT_DELETION``
and the strict summary gate only failed on FAIL/NO-RUN. These tests pin the
closed hole: a SKIP (or NO-RUN) verdict for a flow in ``NEVER_SKIP_FLOWS``
must fail ``--strict``, while a SKIP of any other flow must still pass (the
gate is per-flow, not global — some flows legitimately have skip-prone tests
in restricted environments).

Pure file + subprocess work against a synthetic JUnit XML: no browser, no
network, no AWS. The synthetic report gives every registry flow exactly one
testcase (the flow's first mapped pattern), so baseline runs have no NO-RUN
flows and the only verdict changes come from the statuses these tests set.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import xml.sax.saxutils as saxutils
from pathlib import Path

import pytest

from tests.e2e.proof_registry import FLOWS

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_SUMMARY_SCRIPT = _REPO_ROOT / "scripts" / "emit_frontend_proof_summary.py"


def _load_summary_module():
    """Import scripts/emit_frontend_proof_summary.py (not a package) by path."""
    spec = importlib.util.spec_from_file_location("emit_frontend_proof_summary", _SUMMARY_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Register BEFORE exec_module: py3.14 dataclasses resolve the defining
    # module via sys.modules[cls.__module__], which is None for unregistered
    # modules (the script defines @dataclass classes). A failed exec_module
    # aborts collection anyway, so no cleanup is needed here.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_SUMMARY = _load_summary_module()


def _flow_junit_case(flow, status: str) -> str:
    """One synthetic JUnit testcase for *flow* carrying *status*.

    The summarizer matches flows by substring (``pattern in node_id``), so the
    case's node id is built from the flow's first mapped pattern itself; a
    file-level pattern (``file.py::``) gets a synthetic test name appended.
    """
    pattern = flow.tests[0]
    file_part, _, name_part = pattern.partition("::")
    module = file_part.removesuffix(".py").replace("/", ".")
    name = name_part or "test_synthetic_proof"
    classname = f"tests.e2e.{module}"
    if status == "passed":
        child = ""
    elif status == "skipped":
        child = '<skipped message="synthetic skip"/>'
    elif status == "failed":
        child = '<failure message="synthetic failure"/>'
    else:  # "absent" — the flow gets no testcase at all (NO-RUN)
        child = None
    if child is None:
        return ""
    return f'<testcase classname="{classname}" name="{saxutils.escape(name)}" time="0.1">{child}</testcase>'


def _write_synthetic_junit(tmp_path: Path, statuses: dict[str, str]) -> Path:
    """Write a JUnit XML where each flow's first test carries *statuses*[flow_id].

    Flows missing from *statuses* get a passing testcase; the value ``"absent"``
    drops the flow's testcase entirely (making the flow NO-RUN).
    """
    cases = [_flow_junit_case(flow, statuses.get(flow.flow_id, "passed")) for flow in FLOWS]
    cases = [case for case in cases if case]
    xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<testsuites name="pytest" tests="{len(cases)}">'
        f'<testsuite name="pytest" tests="{len(cases)}">' + "".join(cases) + "</testsuite></testsuites>"
    )
    junit = tmp_path / "junit.xml"
    junit.write_text(xml, encoding="utf-8")
    return junit


def _run_strict(junit: Path, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    out_dir = tmp_path / "out"
    return subprocess.run(
        [sys.executable, str(_SUMMARY_SCRIPT), "--junit", str(junit), "--out", str(out_dir), "--strict"],
        capture_output=True,
        text=True,
        check=False,
    )


ADMIN_DELETION_FLOW = "FLOW-ADMIN-06"
SETTINGS_FLOW = "FLOW-SETTINGS"  # a non-critical flow with a mapped test


def test_never_skip_set_pins_the_account_deletion_flow() -> None:
    """The gate set exists, names FLOW-ADMIN-06, and every id resolves in the registry."""
    assert ADMIN_DELETION_FLOW in _SUMMARY.NEVER_SKIP_FLOWS, (
        "FLOW-ADMIN-06 (account deletion) must stay in NEVER_SKIP_FLOWS — the first "
        "deployed proof shipped green with both of its tests skipped"
    )
    known = {flow.flow_id for flow in FLOWS}
    unknown = sorted(_SUMMARY.NEVER_SKIP_FLOWS - known)
    assert not unknown, f"NEVER_SKIP_FLOWS names flows that no longer exist: {unknown}"


def test_strict_gate_passes_when_every_flow_passes(tmp_path: Path) -> None:
    """Baseline: a fully green synthetic run exits 0 (no NO-RUN/FAIL/SKIP/Unmapped)."""
    result = _run_strict(_write_synthetic_junit(tmp_path, {}), tmp_path)
    assert result.returncode == 0, f"baseline strict run must pass; stderr: {result.stderr}"


def test_strict_gate_fails_when_admin_deletion_skipped(tmp_path: Path) -> None:
    """The regression this gate closes: a SKIP of FLOW-ADMIN-06 must fail --strict."""
    junit = _write_synthetic_junit(tmp_path, {ADMIN_DELETION_FLOW: "skipped"})
    result = _run_strict(junit, tmp_path)
    assert result.returncode == 2, f"SKIP of {ADMIN_DELETION_FLOW} must fail the strict gate"
    assert ADMIN_DELETION_FLOW in result.stderr, "the violation message must name the skipped flow"
    assert "SKIP" in result.stderr


def test_strict_gate_fails_when_admin_deletion_did_not_run(tmp_path: Path) -> None:
    """A selection gap for FLOW-ADMIN-06 (NO-RUN) also fails — both verdicts are pinned."""
    junit = _write_synthetic_junit(tmp_path, {ADMIN_DELETION_FLOW: "absent"})
    result = _run_strict(junit, tmp_path)
    assert result.returncode == 2, f"NO-RUN of {ADMIN_DELETION_FLOW} must fail the strict gate"
    assert ADMIN_DELETION_FLOW in result.stderr


def test_strict_gate_does_not_punish_skips_of_other_flows(tmp_path: Path) -> None:
    """The gate is per-flow: a SKIP outside NEVER_SKIP_FLOWS still exits 0."""
    junit = _write_synthetic_junit(tmp_path, {SETTINGS_FLOW: "skipped"})
    result = _run_strict(junit, tmp_path)
    assert result.returncode == 0, (
        f"a SKIP of a non-critical flow ({SETTINGS_FLOW}) must not fail the strict gate; stderr: {result.stderr}"
    )


def test_strict_gate_fails_on_admin_deletion_failure_too(tmp_path: Path) -> None:
    """A FAIL verdict for FLOW-ADMIN-06 fails as before (the gate only adds SKIP)."""
    junit = _write_synthetic_junit(tmp_path, {ADMIN_DELETION_FLOW: "failed"})
    result = _run_strict(junit, tmp_path)
    assert result.returncode == 2
    assert ADMIN_DELETION_FLOW in result.stderr


@pytest.mark.parametrize("flow", FLOWS, ids=lambda flow: flow.flow_id)
def test_every_mapped_flow_can_emit_a_passing_case(flow) -> None:
    """Sanity for the synthetic harness: each flow's first pattern yields a case.

    If a flow ever maps zero tests, the synthetic report cannot represent it
    and this test fails loudly instead of silently skewing the baselines above.
    """
    assert flow.tests, f"{flow.flow_id} maps no tests; the synthetic gate harness needs one pattern per flow"
    case = _flow_junit_case(flow, "passed")
    assert case, f"{flow.flow_id} produced no JUnit case"
