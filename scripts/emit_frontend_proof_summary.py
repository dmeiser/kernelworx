#!/usr/bin/env python3
# cspell:ignore junitxml
"""Emit the per-flow PASS/FAIL proof summary from a pytest JUnit XML report.

Reads the ``--junitxml`` output of ``scripts/run_frontend_proof.sh``, maps
every testcase onto the flows in :mod:`tests.e2e.proof_registry`, and writes:

* ``<out>/summary.md``  — the human-auditable per-flow table (the artifact the
  proof matrix cites);
* ``<out>/summary.json`` — the same data for machine consumption.

Flow aggregation rules (matching uses
:func:`tests.e2e.proof_registry.test_pattern_matches` — exact ``file.py::test``
node ids, ``file.py::`` module wildcards, and ``*`` only; substrings and
prefixes never match, so one flow cannot absorb a neighbour's results):

* ``FAIL``   — any matched testcase failed or errored;
* ``SKIP``   — every matched testcase was skipped (and none failed);
* ``PASS``   — no matched testcase failed (a partial skip still aggregates
  PASS here — the strict gate catches that case per-flow, below);
* ``NO-RUN`` — no testcase matched the flow's patterns (selection gap).

Testcases that match no flow are listed under **Unmapped** so a new test can
never silently escape the matrix.  The script exits 0 on a normal run; with
``--strict`` it exits 2 when any mapped flow is FAIL or NO-RUN, **or when any
testcase is Unmapped**, **or when a flow in :data:`NEVER_SKIP_FLOWS` has any
skipped testcase** — the check is TALLY-based (``skipped > 0``), not
verdict-based: a flow that passed one test and skipped another used to
aggregate as PASS and slip through, hiding an unproven slice of a critical
flow (a deselected test, an opt-in gate, a quota-exhausted skip).  That is
the gate ``scripts/run_frontend_proof.sh`` enforces in CI.  The offline
reverse-closure guard (``tests/unit/test_frontend_proof_registry.py``) catches
the same mapping drift before a run.

A SKIP of a flow OUTSIDE :data:`NEVER_SKIP_FLOWS` does not fail the strict
gate — some flows may have legitimately skip-prone tests in restricted
environments (the opt-in FLOW-AUTH-09 native signup is the documented
case).  A flow in :data:`NEVER_SKIP_FLOWS` must instead produce COMPLETE
evidence — every mapped testcase accounted for, none skipped — in every
proof run.  The set holds the eight reported-defect flows (CONTROLS,
OVERLAP, SS-11/12/13/14, UNITS-14/15/16, INVITE-UI), the route-reachability
proof, the proof-lane world seeding (PROOF-SEED — a skipped seed silently
empties every flow built on it), the #117 placeholder replacements
(AUTH-05/06), the signup render+link proof (AUTH-04 — its gated
native-submission sibling's default skip once hid inside this row's
partial-skip PASS), and account deletion (ADMIN-06 — the first deployed
proof shipped green while both of its tests sat skipped behind a
``RUN_ACCOUNT_DELETION`` opt-in gate).  Add a flow id here only when its
tests are safe to run in every proof environment (throwaway identities, no
shared-state mutation, no quota-burning opt-in).

``--no-strict`` skips the gate entirely (the summary is still written) —
``run_frontend_proof.sh`` passes it for narrowed ``FRONTEND_PROOF_SELECT``
runs, where flows outside the selection are NO-RUN by construction.

Usage::

    uv run python scripts/emit_frontend_proof_summary.py \
        --junit test-results/proof/junit.xml --out test-results/proof --strict
"""

from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

# Make the repo root importable so tests.e2e.proof_registry resolves (the same
# pattern scripts/capture-screenshots.py uses).
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tests.e2e.proof_registry import FLOWS, test_pattern_matches, validate_test_patterns  # noqa: E402

_FLOW_STATUSES = ("PASS", "FAIL", "SKIP", "NO-RUN")

#: Flows whose evidence is critical enough that ANY skipped testcase must
#: fail the strict gate (NO-RUN and FAIL already fail globally).  The check
#: reads ``tally.skipped``, not the row verdict — see the module docstring.
#: Entry criteria: tests with no opt-in gate + the headline matrix claim.  Skip-prone or
#: opt-in flows (FLOW-AUTH-09) stay OUT by design.
NEVER_SKIP_FLOWS: frozenset[str] = frozenset(
    {
        "FLOW-ADMIN-06",  # account deletion — the SKIP-passes-proof incident
        "FLOW-AUTH-04",  # signup render+link proof — the gated native-submission sibling's default skip once hid inside this row's partial-skip PASS
        "FLOW-CONTROLS",  # reported defect: overlapping inventory actions
        "FLOW-OVERLAP",  # reported defect: inventory action overlap (geometry)
        "FLOW-INVITE-UI",  # reported defect: broken Write/Generate Invite controls
        "FLOW-SS-11",  # reported defect: no Add Slot on ACTIVE events
        "FLOW-SS-12",  # reported defect: overlapping event-card datetime labels
        "FLOW-SS-13",  # reported defect: overlapping event-header window
        "FLOW-SS-14",  # reported defect: can't cancel a show and sell (ACTIVE-event cancellation)
        "FLOW-UNITS-14",  # reported defect: /join dead-end without a campaign
        "FLOW-UNITS-15",  # reported defect: missing unit-join QR
        "FLOW-UNITS-16",  # reported defect: no Unit Campaign option on Accept Invite
        "FLOW-PROOF-ROUTES",  # the reachability proof must visit all 22 routes
        "FLOW-PROOF-SEED",  # the controls/overlap lanes' world seeding — a skipped seed empties every flow built on it
        "FLOW-AUTH-05",  # #117 placeholder replacement (request half)
        "FLOW-AUTH-06",  # #117 placeholder replacement (password change)
    }
)


@dataclass
class TestResult:
    """One JUnit testcase mapped back to a pytest node id."""

    node_id: str  # "tests/e2e/test_smoke_auth.py::test_login_success"
    display: str  # with the pytest parameter suffix, e.g. "[chromium]"
    status: str  # "passed" | "failed" | "errored" | "skipped"
    time_s: float


def _strip_param(name: str) -> tuple[str, str]:
    """Split ``test_x[chromium]`` into ``(test_x, "[chromium]")``."""
    if name.endswith("]") and "[" in name:
        base, _, param = name.partition("[")
        return base, f"[{param}"
    return name, ""


def _parse_junit(junit_path: Path) -> list[TestResult]:
    """Parse a pytest JUnit XML report into :class:`TestResult` records."""
    tree = ET.parse(junit_path)
    results: list[TestResult] = []
    for testcase in tree.iter("testcase"):
        classname = testcase.get("classname", "")
        raw_name = testcase.get("name", "")
        # classname "tests.e2e.test_smoke_auth" -> "tests/e2e/test_smoke_auth.py"
        module_path = classname.replace(".", "/") + ".py" if classname else ""
        base, param = _strip_param(raw_name)
        node_id = f"{module_path}::{base}" if module_path else base
        if testcase.find("failure") is not None:
            status = "failed"
        elif testcase.find("error") is not None:
            status = "errored"
        elif testcase.find("skipped") is not None:
            status = "skipped"
        else:
            status = "passed"
        time_s = float(testcase.get("time", "0") or 0)
        results.append(TestResult(node_id=node_id, display=f"{node_id}{param}", status=status, time_s=time_s))
    return results


def _map_results(results: list[TestResult]) -> tuple[dict[str, list[TestResult]], list[TestResult]]:
    """Assign results to flows; return ``(per-flow results, unmapped results)``.

    A testcase may belong to several flows (FLOW-AUTH-01 and FLOW-AUTH-07
    both map ``test_login_success``); matching itself is exact — see
    :func:`tests.e2e.proof_registry.test_pattern_matches`.
    """
    per_flow: dict[str, list[TestResult]] = {flow.flow_id: [] for flow in FLOWS}
    unmapped: list[TestResult] = []
    for result in results:
        matched = False
        for flow in FLOWS:
            if any(test_pattern_matches(pattern, result.node_id) for pattern in flow.tests):
                per_flow[flow.flow_id].append(result)
                matched = True
        if not matched:
            unmapped.append(result)
    return per_flow, unmapped


def _aggregate(results: list[TestResult]) -> str:
    """Reduce one flow's results to its overall status."""
    if not results:
        return "NO-RUN"
    if any(r.status in ("failed", "errored") for r in results):
        return "FAIL"
    if all(r.status == "skipped" for r in results):
        return "SKIP"
    return "PASS"


def _render_markdown(per_flow_summary: list[dict], unmapped: list[TestResult], junit_path: Path) -> str:
    """Render the per-flow summary table as Markdown."""
    counts = {status: 0 for status in _FLOW_STATUSES}
    for row in per_flow_summary:
        counts[row["status"]] += 1
    lines = [
        "# Frontend Proof Run Summary",
        "",
        f"JUnit report: `{junit_path}`",
        "",
        f"**Flows:** {len(per_flow_summary)} — "
        + ", ".join(f"{counts[status]} {status.lower()}" for status in _FLOW_STATUSES),
        "",
        "| Flow | Domain | Title | Status | Tests (pass/fail/skip/total) | Notes |",
        "|---|---|---|---|---|---|",
    ]
    for row in per_flow_summary:
        tally = row["tally"]
        lines.append(
            f"| {row['flow_id']} | {row['domain']} | {row['title']} | **{row['status']}** | "
            f"{tally['passed']}/{tally['failed']}/{tally['skipped']}/{tally['total']} | {row['notes']} |"
        )
    lines.append("")
    if unmapped:
        lines.append("## Unmapped testcases (no flow claims them — matrix gap)")
        lines.append("")
        for result in unmapped:
            lines.append(f"- `{result.display}` — {result.status}")
        lines.append("")
    else:
        lines.append("## Unmapped testcases")
        lines.append("")
        lines.append("None — every testcase mapped to a flow.")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    """Parse arguments, map results, write summary.md/json, print the table."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--junit", required=True, type=Path, help="pytest --junitxml report path")
    parser.add_argument("--out", required=True, type=Path, help="artifact directory for summary.md/json")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="exit 2 on FAIL/NO-RUN flows, Unmapped testcases, or any skipped testcase in a NEVER_SKIP_FLOWS flow",
    )
    parser.add_argument(
        "--no-strict",
        action="store_true",
        help="skip the strict gate entirely (narrowed FRONTEND_PROOF_SELECT runs); the summary is still written",
    )
    args = parser.parse_args()
    if args.strict and args.no_strict:
        parser.error("--strict and --no-strict are mutually exclusive")

    if not args.junit.is_file():
        print(f"[proof-summary] JUnit report not found: {args.junit}", file=sys.stderr)
        return 1

    # Fail loudly on a malformed registry mapping BEFORE mapping anything: a
    # typo'd pattern would otherwise hide as a confusing NO-RUN flow.
    pattern_problems = validate_test_patterns()
    if pattern_problems:
        for problem in pattern_problems:
            print(f"[proof-summary] INVALID registry test mapping: {problem}", file=sys.stderr)
        return 1

    results = _parse_junit(args.junit)
    per_flow, unmapped = _map_results(results)

    rows = []
    for flow in FLOWS:
        flow_results = per_flow[flow.flow_id]
        status = _aggregate(flow_results)
        rows.append(
            {
                "flow_id": flow.flow_id,
                "domain": flow.domain,
                "title": flow.title,
                "proof_status": flow.status,
                "status": status,
                "tally": {
                    "passed": sum(1 for r in flow_results if r.status == "passed"),
                    "failed": sum(1 for r in flow_results if r.status in ("failed", "errored")),
                    "skipped": sum(1 for r in flow_results if r.status == "skipped"),
                    "total": len(flow_results),
                },
                "notes": flow.notes,
                "tests": [r.display for r in flow_results],
            }
        )

    args.out.mkdir(parents=True, exist_ok=True)
    markdown = _render_markdown(rows, unmapped, args.junit)
    (args.out / "summary.md").write_text(markdown, encoding="utf-8")
    (args.out / "summary.json").write_text(
        json.dumps({"flows": rows, "unmapped": [r.display for r in unmapped]}, indent=2, sort_keys=False),
        encoding="utf-8",
    )
    print(markdown)

    if args.strict:
        offenders = [row for row in rows if row["status"] in ("FAIL", "NO-RUN")]
        # Tally-based, not verdict-based: a partial skip (one pass + one
        # skip) aggregates as PASS and must still fail here — a never-skip
        # flow owes a COMPLETE run, every testcase accounted for.
        skipped_critical = [row for row in rows if row["flow_id"] in NEVER_SKIP_FLOWS and row["tally"]["skipped"] > 0]
        if offenders or skipped_critical or unmapped:
            parts = []
            if offenders:
                parts.append(
                    f"{len(offenders)} flow(s) FAIL or NO-RUN: "
                    + ", ".join(f"{row['flow_id']}({row['status']})" for row in offenders)
                )
            if skipped_critical:
                parts.append(
                    f"{len(skipped_critical)} never-skip flow(s) skipped at least one testcase — their tests "
                    "must ALL run (a partial skip hides an unproven slice): "
                    + ", ".join(
                        f"{row['flow_id']}({row['tally']['skipped']}/{row['tally']['total']} skipped)"
                        for row in skipped_critical
                    )
                )
            if unmapped:
                shown = ", ".join(r.display for r in unmapped[:10])
                more = f" (+{len(unmapped) - 10} more)" if len(unmapped) > 10 else ""
                parts.append(
                    f"{len(unmapped)} unmapped testcase(s) — every smoke test must map to a flow: {shown}{more}"
                )
            print("[proof-summary] STRICT: " + " | ".join(parts), file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
