"""Gate tests for the strict frontend-proof summary (scripts/emit_frontend_proof_summary.py).

The first deployed proof run shipped green while FLOW-ADMIN-06 (account
deletion) sat SKIP — both of its tests were gated behind ``RUN_ACCOUNT_DELETION``
and the strict summary gate only failed on FAIL/NO-RUN. These tests pin the
closed hole: a SKIP (or NO-RUN) verdict for a flow in ``NEVER_SKIP_FLOWS``
must fail ``--strict``, while a SKIP of any other flow must still pass (the
gate is per-flow, not global — some flows legitimately have skip-prone tests
in restricted environments).

The gate is TALLY-BASED, not verdict-based: ``_aggregate`` reduces one pass +
one skip to PASS, so a partial skip inside a NEVER_SKIP flow would sail through
a verdict-only check. The mutation tests below pin the tally rule (a partial
skip of a never-skip flow fails; of any other flow it passes and is still
recorded), the optional-flow carve-out (FLOW-AUTH-09, the honest split of the
old AUTH-04: the RUN_NATIVE_SIGNUP-gated native-signup test is optional and
its skip is recorded, never gated), ``--no-strict`` (narrowed
``FRONTEND_PROOF_SELECT`` runs downgrade the gate), the malformed-registry-
mapping gate (exit 1 before any flow is evaluated), and the EXACT matcher's
refusal to absorb neighboring tests (``test_create_unit`` must never claim
``test_create_unit_invite`` — the unanchored-substring cross-contamination
class).

Pure file + subprocess work against a synthetic JUnit XML: no browser, no
network, no AWS. The synthetic report gives every registry flow exactly one
testcase (the flow's first mapped pattern), so baseline runs have no NO-RUN
flows and the only verdict changes come from the statuses these tests set.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import xml.sax.saxutils as saxutils
from pathlib import Path

import pytest

from tests.e2e.proof_registry import FLOWS, Flow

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

    The summarizer matches flows with the registry's EXACT matcher
    (``test_pattern_matches``), so the case's node id is built the way pytest
    emits it — ``tests/e2e/<file>.py::<test>`` — from the flow's first mapped
    pattern; a module-wildcard pattern (``file.py::``) gets a synthetic test
    name appended. The classname uses the file BASENAME under the single
    ``tests.e2e`` prefix, which the matcher accepts for both basename and
    full-path registry patterns (the pattern's module part is compared at a
    path boundary, never as a substring).
    """
    pattern = flow.tests[0]
    file_part, _, name_part = pattern.partition("::")
    module = Path(file_part).name.removesuffix(".py")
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


def _write_synthetic_junit(tmp_path: Path, statuses: dict[str, str], extra_cases: list[str] = ()) -> Path:
    """Write a JUnit XML where each flow's first test carries *statuses*[flow_id].

    Flows missing from *statuses* get a passing testcase; the value ``"absent"``
    drops the flow's testcase entirely (making the flow NO-RUN). *extra_cases*
    are raw ``<testcase>`` strings appended as-is — used by the strict-gate
    mutation tests to give a flow a second testcase (the partial-skip shape a
    verdict-only gate cannot see).
    """
    cases = [_flow_junit_case(flow, statuses.get(flow.flow_id, "passed")) for flow in FLOWS]
    cases.extend(extra_cases)
    cases = [case for case in cases if case]
    xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<testsuites name="pytest" tests="{len(cases)}">'
        f'<testsuite name="pytest" tests="{len(cases)}">' + "".join(cases) + "</testsuite></testsuites>"
    )
    junit = tmp_path / "junit.xml"
    junit.write_text(xml, encoding="utf-8")
    return junit


def _run_summary(junit: Path, tmp_path: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    out_dir = tmp_path / "out"
    return subprocess.run(
        [sys.executable, str(_SUMMARY_SCRIPT), "--junit", str(junit), "--out", str(out_dir), *extra],
        capture_output=True,
        text=True,
        check=False,
    )


def _run_strict(junit: Path, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    return _run_summary(junit, tmp_path, "--strict")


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
    # The gate is tally-based: the violation reports the skip count, not a verdict
    # string, so a partial skip (1 pass + 1 skip) is caught by the same rule.
    assert "1/1 skipped" in result.stderr


def test_strict_gate_fails_when_admin_deletion_did_not_run(tmp_path: Path) -> None:
    """A selection gap for FLOW-ADMIN-06 (NO-RUN) also fails — both verdicts are pinned."""
    junit = _write_synthetic_junit(tmp_path, {ADMIN_DELETION_FLOW: "absent"})
    result = _run_strict(junit, tmp_path)
    assert result.returncode == 2, f"NO-RUN of {ADMIN_DELETION_FLOW} must fail the strict gate"
    assert ADMIN_DELETION_FLOW in result.stderr


AUTH_SIGNUP_FLOW = "FLOW-AUTH-04"  # signup render+link proof
PROOF_SEED_FLOW = "FLOW-PROOF-SEED"  # controls/overlap lanes' world seeding


@pytest.mark.parametrize("flow_id", [AUTH_SIGNUP_FLOW, PROOF_SEED_FLOW])
def test_strict_gate_fails_when_critical_proof_flows_skipped(flow_id: str, tmp_path: Path) -> None:
    """FLOW-AUTH-04 (signup render+link) and FLOW-PROOF-SEED (world seeding) are
    part of the never-skip contract: a SKIP there must fail ``--strict``.

    AUTH-04: its gated native-submission sibling (FLOW-AUTH-09) used to ride
    the same row, and the sibling's default skip hid inside the row's
    partial-skip PASS — the honest split only stays honest if AUTH-04's own
    tests never skip.  PROOF-SEED: a skipped seed silently empties every flow
    built on the seeded world; the gate must name the seed as the root cause
    instead of leaving only the downstream failures to point at it.
    """
    junit = _write_synthetic_junit(tmp_path, {flow_id: "skipped"})
    result = _run_strict(junit, tmp_path)
    assert result.returncode == 2, f"SKIP of {flow_id} must fail the strict gate"
    assert flow_id in result.stderr, "the violation message must name the skipped flow"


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


# ---------------------------------------------------------------------------
# Strict-gate mutations: the tally-based NEVER_SKIP rule, the optional-flow
# carve-out, --no-strict, the malformed-mapping gate, and the exact matcher's
# refusal to absorb neighboring tests.
# ---------------------------------------------------------------------------

_PROOF_ROUTES = "FLOW-PROOF-ROUTES"
_SHARE_FLOW = "FLOW-SHARE-01"  # a non-never-skip flow with two mapped tests
_OPTIONAL_SIGNUP_FLOW = "FLOW-AUTH-09"  # optional: RUN_NATIVE_SIGNUP-gated native signup


def _case(classname: str, name: str, *, skipped: bool = False) -> str:
    child = '<skipped message="synthetic skip"/>' if skipped else ""
    return f'<testcase classname="{classname}" name="{name}" time="0.1">{child}</testcase>'


def _summary_json(tmp_path: Path) -> dict:
    return json.loads((tmp_path / "out" / "summary.json").read_text(encoding="utf-8"))


def _flow_row(summary: dict, flow_id: str) -> dict:
    return next(row for row in summary["flows"] if row["flow_id"] == flow_id)


def test_never_skip_set_is_the_full_pinned_list() -> None:
    """The gate set is pinned exactly — widening or narrowing it is a decision.

    The set is the never-skip contract: CONTROLS/OVERLAP/SS-11..14/UNITS-14..16/
    INVITE-UI (the reported defects), PROOF-ROUTES (the reachability proof),
    PROOF-SEED (the seeded proof world), AUTH-04 (signup render+link — the
    row whose gated sibling's skip once hid in a partial-skip PASS),
    AUTH-05/06 (#117 placeholder replacement), and ADMIN-06 (the incident).
    """
    assert _SUMMARY.NEVER_SKIP_FLOWS == frozenset(
        {
            "FLOW-ADMIN-06",
            "FLOW-AUTH-04",
            "FLOW-CONTROLS",
            "FLOW-OVERLAP",
            "FLOW-INVITE-UI",
            "FLOW-SS-11",
            "FLOW-SS-12",
            "FLOW-SS-13",
            "FLOW-SS-14",
            "FLOW-UNITS-14",
            "FLOW-UNITS-15",
            "FLOW-UNITS-16",
            "FLOW-PROOF-ROUTES",
            "FLOW-PROOF-SEED",
            "FLOW-AUTH-05",
            "FLOW-AUTH-06",
        }
    ), "NEVER_SKIP_FLOWS changed — this is a contract decision; update the doc + docs/FRONTEND_HAPPY_PATH_PROOF.md too"


def test_never_skip_partial_skip_fails_the_gate(tmp_path: Path) -> None:
    """The tally rule: one pass + one skip in a NEVER_SKIP flow aggregates PASS
    (``_aggregate`` ignores a partial skip) but must still fail ``--strict``.

    A verdict-only gate saw PASS here and shipped green over an unproven slice;
    the skip tally is the only signal that catches it.
    """
    extra = [
        _case("tests.e2e.test_proof_route_reachability", "test_proof_base_url_configured"),
        _case("tests.e2e.test_proof_route_reachability", "test_proof_home_renders", skipped=True),
    ]
    junit = _write_synthetic_junit(tmp_path, {_PROOF_ROUTES: "absent"}, extra_cases=extra)
    result = _run_strict(junit, tmp_path)
    assert result.returncode == 2, f"a partial skip of {_PROOF_ROUTES} must fail; stderr: {result.stderr}"
    assert _PROOF_ROUTES in result.stderr
    assert "never-skip" in result.stderr
    assert "1/2 skipped" in result.stderr


def test_partial_skip_of_a_non_never_skip_flow_passes_and_is_recorded(tmp_path: Path) -> None:
    """The same partial shape outside the never-skip set passes — and is recorded.

    The gate is per-flow, not global: FLOW-SHARE-01 legitimately has
    skip-prone tests in restricted environments, so its skip stays visible in
    the summary (tally) without failing the run.
    """
    extra = [
        _case("tests.e2e.test_smoke_sharing", "test_create_invite"),
        _case("tests.e2e.test_smoke_sharing", "test_accept_share", skipped=True),
    ]
    junit = _write_synthetic_junit(tmp_path, {_SHARE_FLOW: "absent"}, extra_cases=extra)
    result = _run_strict(junit, tmp_path)
    assert result.returncode == 0, f"a partial skip of {_SHARE_FLOW} must pass; stderr: {result.stderr}"
    row = _flow_row(_summary_json(tmp_path), _SHARE_FLOW)
    assert row["tally"]["skipped"] == 1
    assert row["tally"]["total"] == 2
    assert row["status"] == "PASS", "a partial skip aggregates PASS — the tally is what records it"


def test_optional_native_signup_flow_skip_passes_and_is_recorded(tmp_path: Path) -> None:
    """FLOW-AUTH-09 is optional by construction and its skip never gates.

    The native-signup test sits behind ``RUN_NATIVE_SIGNUP`` (a real account is
    created), so in ordinary proof runs it skips; the honest split of the old
    AUTH-04 keeps render+link gating (AUTH-04) while the signup submission is
    recorded, not required.
    """
    junit = _write_synthetic_junit(tmp_path, {_OPTIONAL_SIGNUP_FLOW: "skipped"})
    result = _run_strict(junit, tmp_path)
    assert result.returncode == 0, f"a skip of the optional {_OPTIONAL_SIGNUP_FLOW} must pass; stderr: {result.stderr}"
    row = _flow_row(_summary_json(tmp_path), _OPTIONAL_SIGNUP_FLOW)
    assert row["tally"]["skipped"] == 1
    assert row["proof_status"] == "optional"


def test_no_strict_downgrades_the_never_skip_gate(tmp_path: Path) -> None:
    """``--no-strict`` (narrowed FRONTEND_PROOF_SELECT runs) skips the gate entirely."""
    junit = _write_synthetic_junit(tmp_path, {ADMIN_DELETION_FLOW: "skipped"})
    result = _run_summary(junit, tmp_path, "--no-strict")
    assert result.returncode == 0, f"--no-strict must downgrade the gate; stderr: {result.stderr}"
    assert (tmp_path / "out" / "summary.md").is_file(), "the summary is still written under --no-strict"


def test_strict_and_no_strict_are_mutually_exclusive(tmp_path: Path) -> None:
    junit = _write_synthetic_junit(tmp_path, {})
    result = _run_summary(junit, tmp_path, "--strict", "--no-strict")
    assert result.returncode == 2
    assert "mutually exclusive" in result.stderr


def test_malformed_registry_mapping_exits_one_before_mapping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A typo'd registry pattern fails loudly (exit 1) instead of hiding as NO-RUN.

    The validator runs before any flow is evaluated, so a malformed mapping can
    never masquerade as a missing test in a green run.
    """
    junit = _write_synthetic_junit(tmp_path, {})
    bad = Flow("FLOW-BAD", "t", "d", ("/",), ("test_smoke_auth.py::test_x[chromium]",), "proven")
    monkeypatch.setattr("tests.e2e.proof_registry.FLOWS", (bad,))
    monkeypatch.setattr(
        sys, "argv", ["emit_frontend_proof_summary.py", "--junit", str(junit), "--out", str(tmp_path / "out")]
    )
    assert _SUMMARY.main() == 1
    assert "INVALID registry test mapping" in capsys.readouterr().err


def _write_single_node_junit(tmp_path: Path, classname: str, name: str) -> Path:
    xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<testsuites name="pytest" tests="1">'
        '<testsuite name="pytest" tests="1">'
        f'<testcase classname="{classname}" name="{name}" time="0.1"/>'
        "</testsuite></testsuites>"
    )
    junit = tmp_path / "junit.xml"
    junit.write_text(xml, encoding="utf-8")
    return junit


def test_exact_matcher_does_not_absorb_unit_create_neighbors(tmp_path: Path) -> None:
    """The cross-contamination class, pinned: a run containing ONLY
    ``test_create_unit_invite`` maps to FLOW-UNITS-04 and leaves FLOW-UNITS-02
    NO-RUN — the old substring matcher let ``test_create_unit`` absorb
    ``..._invite`` and ``..._campaign_and_join_code``.
    """
    junit = _write_single_node_junit(tmp_path, "tests.e2e.test_smoke_unit_onboarding", "test_create_unit_invite")
    result = _run_summary(junit, tmp_path)  # no --strict: every other flow is NO-RUN by design
    assert result.returncode == 0
    summary = _summary_json(tmp_path)
    assert _flow_row(summary, "FLOW-UNITS-04")["tally"]["total"] == 1
    assert _flow_row(summary, "FLOW-UNITS-02")["status"] == "NO-RUN"
    assert _flow_row(summary, "FLOW-UNITS-02")["tally"]["total"] == 0


def test_exact_matcher_maps_create_unit_to_its_own_flow_only(tmp_path: Path) -> None:
    """The mirror: ``test_create_unit`` claims FLOW-UNITS-02 and nothing else."""
    junit = _write_single_node_junit(tmp_path, "tests.e2e.test_smoke_unit_onboarding", "test_create_unit")
    result = _run_summary(junit, tmp_path)
    assert result.returncode == 0
    summary = _summary_json(tmp_path)
    assert _flow_row(summary, "FLOW-UNITS-02")["tally"]["total"] == 1
    assert _flow_row(summary, "FLOW-UNITS-04")["status"] == "NO-RUN"
