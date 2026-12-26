"""Data-model acceptance coverage matrix for the §9.3.3 acceptance suite.

The §9.3.3 work order asks to "Execute all data-model acceptance checks and
transaction write-plan tests, including 1/2/5/15-line sales, largest computed
sales, largest supported finalization/reopen shapes, and failure-at-every-
condition tests." The data-model acceptance checks are the ``DM-AC-NN`` list in
``SHOW_AND_SELL_DATA_MODEL.md`` §11 ("Model acceptance checks"). This module
produces the acceptance matrix that answers the release gate: every check the
specification names is demonstrated by automated test coverage, and the
transaction write-plan shapes the work order names are among them.

As in §9.3.2, the check set is *derived* from the specification -- the
``DM-AC-NN`` bullets are parsed from the data-model document on every run --
rather than typed by hand, so a check cannot be silently dropped. The coverage
mapping itself is curated: which test demonstrates which behavioral check is a
judgement call, and it is recorded in :data:`ACCEPTANCE_COVERAGE`. Its
completeness and its references are machine-checked:

- a check the specification names but the coverage table omits is a *missing*
  gap;
- a coverage row that names a test module that is not on disk is an *absent*
  gap;
- a coverage row for a check the specification no longer names is a *stale*
  gap.

An empty :func:`coverage_gaps` means the gate holds: no data-model acceptance
check is un-covered, no coverage row points at a test that does not exist, and
no stale coverage survives a specification change.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DATA_MODEL_DOC = _REPO_ROOT / "docs" / "specs" / "show_sell" / "SHOW_AND_SELL_DATA_MODEL.md"
_TESTS_DIR = _REPO_ROOT / "tests" / "unit"

# The acceptance checks are the `DM-AC-NN` bullets of §11. The id is two digits
# (DM-AC-01 .. DM-AC-20); the bullet body is the check's own words. Only this
# bullet form counts, so a passing mention in prose never invents a check.
_DM_AC_BULLET = re.compile(r"^- `(DM-AC-\d{2})`\s+(.*)$")


@dataclass(frozen=True)
class AcceptanceCheck:
    """One data-model acceptance check, as the specification words it."""

    check_id: str
    text: str


def parse_data_model_acceptance_checks(text: str) -> tuple[AcceptanceCheck, ...]:
    """The ``DM-AC-NN`` checks the data-model document declares, in order."""
    checks: list[AcceptanceCheck] = []
    for line in text.splitlines():
        match = _DM_AC_BULLET.match(line)
        if not match:
            continue
        checks.append(AcceptanceCheck(check_id=match.group(1), text=match.group(2).strip()))
    return tuple(checks)


# Curated coverage: each acceptance check -> the test modules on disk that
# demonstrate it. Which test demonstrates which behavioral check is a judgement
# call recorded here; the gate (coverage_gaps) machine-checks that the mapping
# is complete against the specification and that every module it names exists.
# DM-AC-18 is the transaction write-set check the §9.3.3 work order leans on
# (1/2/5/15-line sales, the largest computed sale, the oversized split), so its
# modules are the write-plan suites; DM-AC-06/DM-AC-13 carry the largest
# supported finalization/reopen shapes.
ACCEPTANCE_COVERAGE: dict[str, tuple[str, ...]] = {
    "DM-AC-01": (
        "test_inventory_race_matrix.py",
        "test_sales_race_matrix.py",
        "test_finalization_concurrency.py",
    ),
    "DM-AC-02": (
        "test_inventory_operations.py",
        "test_sale_write_plans.py",
        "test_return_and_cash.py",
        "test_inventory_movement_reconciliation.py",
    ),
    "DM-AC-03": (
        "test_show_and_sell_signups.py",
        "test_signup_board_matrix.py",
        "test_sales_race_matrix.py",
    ),
    "DM-AC-04": (
        "test_unit_invites.py",
        "test_redeem_profile_invite_pipeline.py",
        "test_show_sell_unit_cascade.py",
    ),
    "DM-AC-05": (
        "test_sale_write_plans.py",
        "test_show_and_sell_we_owe.py",
        "test_idempotency.py",
    ),
    "DM-AC-06": (
        "test_show_and_sell_finalization.py",
        "test_show_and_sell_reopening.py",
        "test_credit_lifecycle.py",
    ),
    "DM-AC-07": (
        "test_cash_boundary_matrix.py",
        "test_show_and_sell_rounding_draft.py",
        "test_return_and_cash.py",
    ),
    "DM-AC-08": (
        "test_show_and_sell_credit_projections.py",
        "test_show_and_sell_finalization.py",
    ),
    "DM-AC-09": (
        "test_account_reporting_role_scope.py",
        "test_show_and_sell_order_line_reporting.py",
    ),
    "DM-AC-10": (
        "test_sale_payment_models.py",
        "test_show_and_sell_sale_model.py",
        "test_unit_payment_method_qr.py",
    ),
    "DM-AC-11": (
        "test_campaign_operations.py",
        "test_show_and_sell_events.py",
        "test_deletion_cascade_campaign_verification.py",
    ),
    "DM-AC-12": (
        "test_inventory_movement_reconciliation.py",
        "test_sale_movement_reconciliation.py",
        "test_inventory_movements_query.py",
    ),
    "DM-AC-13": (
        "test_refinalization_deltas.py",
        "test_sale_correction_matrix.py",
        "test_show_and_sell_finalization.py",
    ),
    "DM-AC-14": (
        "test_show_and_sell_signups.py",
        "test_unit_campaign_operations.py",
        "test_sales_race_matrix.py",
    ),
    "DM-AC-15": (
        "test_sale_fulfillment_matrix.py",
        "test_finalization_concurrency.py",
    ),
    "DM-AC-16": (
        "test_idempotency.py",
        "test_sales_race_matrix.py",
    ),
    "DM-AC-17": (
        "test_show_and_sell_finalization_reads.py",
        "test_show_and_sell_reopened_preview.py",
        "test_show_and_sell_finalization_preview.py",
    ),
    "DM-AC-18": (
        "test_sale_write_plans.py",
        "test_finalization_write_plan_limits.py",
        "test_inventory_write_budget.py",
    ),
    "DM-AC-19": (
        "test_show_and_sell_signups.py",
        "test_campaign_operations.py",
        "test_sales_race_matrix.py",
    ),
    "DM-AC-20": (
        "test_show_and_sell_credit_projections.py",
        "test_unit_campaign_operations.py",
    ),
}


@dataclass(frozen=True)
class AcceptanceCoverageRow:
    """One acceptance check's row in the coverage matrix."""

    check: AcceptanceCheck
    modules: tuple[str, ...]
    missing_modules: tuple[str, ...]


def build_matrix(
    checks: tuple[AcceptanceCheck, ...],
    coverage: dict[str, tuple[str, ...]] | None = None,
) -> tuple[AcceptanceCoverageRow, ...]:
    """Build the acceptance matrix: one row per parsed check, in spec order."""
    table = ACCEPTANCE_COVERAGE if coverage is None else coverage
    rows: list[AcceptanceCoverageRow] = []
    for check in checks:
        modules = table.get(check.check_id, ())
        missing = tuple(module for module in modules if not (_TESTS_DIR / module).is_file())
        rows.append(AcceptanceCoverageRow(check=check, modules=modules, missing_modules=missing))
    return tuple(rows)


def coverage_gaps(
    matrix: tuple[AcceptanceCoverageRow, ...],
    coverage: dict[str, tuple[str, ...]] | None = None,
) -> tuple[str, ...]:
    """The missing, absent, or stale coverage, one line per gap.

    Empty means the gate holds: every check the specification names reaches at
    least one test module that is on disk, and no coverage row outlives the
    specification that produced it.
    """
    table = ACCEPTANCE_COVERAGE if coverage is None else coverage
    gaps: list[str] = []
    mapped = {row.check.check_id for row in matrix}
    for row in matrix:
        if not row.modules:
            gaps.append(f"{row.check.check_id}: no automated test coverage mapped (missing)")
        for module in row.missing_modules:
            gaps.append(f"{row.check.check_id}: coverage names {module} which is not on disk (absent)")
    for check_id in sorted(set(table) - mapped):
        gaps.append(f"{check_id}: coverage maps a check the specification no longer names (stale)")
    return tuple(gaps)


def format_matrix(matrix: tuple[AcceptanceCoverageRow, ...]) -> str:
    """A readable rendering of the matrix, for the record and for review."""
    lines = [
        f"{'check':8} {'maps':4} test modules",
        "-" * 100,
    ]
    for row in matrix:
        lines.append(f"{row.check.check_id:8} {len(row.modules):4} {', '.join(row.modules) or '-'}")
    gaps = coverage_gaps(matrix)
    lines.append("")
    lines.append(f"checks: {len(matrix)}  gaps: {len(gaps)}")
    for gap in gaps:
        lines.append(f"  GAP {gap}")
    return "\n".join(lines)
