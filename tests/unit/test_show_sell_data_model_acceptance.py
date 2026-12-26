"""§9.3.3 data-model acceptance gate: every check covered, none stale or absent.

The §9.3.3 work order requires executing all data-model acceptance checks and
the transaction write-plan tests. This test is that gate. It builds the
acceptance matrix from the data-model specification and the curated coverage
table and asserts the acceptance properties, so a check that loses its coverage,
a coverage row that names a test module that does not exist, or stale coverage
after a specification change fails here instead of passing quietly.

The check set is derived, not hand-typed: it is parsed from
``SHOW_AND_SELL_DATA_MODEL.md`` §11 on every run, so the gate tracks the spec.
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_MODEL = REPO_ROOT / "docs" / "specs" / "show_sell" / "SHOW_AND_SELL_DATA_MODEL.md"

EXPECTED_CHECK_COUNT = 20


def _checks() -> tuple:
    from tests.e2e.utils.show_sell_data_model_acceptance import parse_data_model_acceptance_checks

    return parse_data_model_acceptance_checks(DATA_MODEL.read_text(encoding="utf-8"))


def test_the_matrix_covers_every_data_model_acceptance_check():
    from tests.e2e.utils.show_sell_data_model_acceptance import build_matrix

    checks = _checks()
    assert len(checks) == EXPECTED_CHECK_COUNT, f"expected {EXPECTED_CHECK_COUNT} §11 checks, parsed {len(checks)}"
    matrix = build_matrix(checks)
    assert len(matrix) == len(checks)
    assert {row.check.check_id for row in matrix} == {check.check_id for check in checks}


def test_no_acceptance_check_is_missing_stale_or_absent():
    from tests.e2e.utils.show_sell_data_model_acceptance import build_matrix, coverage_gaps

    matrix = build_matrix(_checks())
    assert coverage_gaps(matrix) == (), f"acceptance coverage gaps: {coverage_gaps(matrix)}"


def test_every_mapped_test_module_is_on_disk():
    from tests.e2e.utils.show_sell_data_model_acceptance import _TESTS_DIR, ACCEPTANCE_COVERAGE

    for check_id, modules in ACCEPTANCE_COVERAGE.items():
        assert modules, f"{check_id} maps no test modules"
        for module in modules:
            assert (_TESTS_DIR / module).is_file(), f"{check_id} names {module} which is not on disk"


def test_the_transaction_write_plan_shapes_are_covered():
    from tests.e2e.utils.show_sell_data_model_acceptance import ACCEPTANCE_COVERAGE

    # DM-AC-18 is the transaction write-set check the work order leans on:
    # 1/2/5/15-line sales, the largest computed sale, and the oversized split.
    assert "test_sale_write_plans.py" in ACCEPTANCE_COVERAGE["DM-AC-18"]
    assert "test_finalization_write_plan_limits.py" in ACCEPTANCE_COVERAGE["DM-AC-18"]
    # The largest supported finalization/reopen shapes ride DM-AC-06/DM-AC-13.
    assert "test_show_and_sell_reopening.py" in ACCEPTANCE_COVERAGE["DM-AC-06"]
    assert "test_refinalization_deltas.py" in ACCEPTANCE_COVERAGE["DM-AC-13"]


def test_a_dropped_coverage_is_rejected_not_passed():
    from tests.e2e.utils.show_sell_data_model_acceptance import (
        ACCEPTANCE_COVERAGE,
        build_matrix,
        coverage_gaps,
    )

    coverage = dict(ACCEPTANCE_COVERAGE)
    del coverage["DM-AC-18"]
    matrix = build_matrix(_checks(), coverage)
    gaps = coverage_gaps(matrix, coverage)
    assert any("DM-AC-18" in gap and "missing" in gap for gap in gaps), gaps


def test_a_phantom_test_module_is_rejected_not_passed():
    from tests.e2e.utils.show_sell_data_model_acceptance import (
        ACCEPTANCE_COVERAGE,
        build_matrix,
        coverage_gaps,
    )

    coverage = dict(ACCEPTANCE_COVERAGE)
    coverage["DM-AC-01"] = coverage["DM-AC-01"] + ("test_does_not_exist.py",)
    matrix = build_matrix(_checks(), coverage)
    gaps = coverage_gaps(matrix, coverage)
    assert any("DM-AC-01" in gap and "absent" in gap for gap in gaps), gaps


def test_the_matrix_is_derived_from_the_specs_not_a_typed_list():
    from tests.e2e.utils.show_sell_data_model_acceptance import (
        build_matrix,
        coverage_gaps,
        parse_data_model_acceptance_checks,
    )

    # A check the specification names but the coverage table omits must surface
    # as a gap, proving the check set comes from the document, not a list.
    augmented = (
        DATA_MODEL.read_text(encoding="utf-8") + "\n- `DM-AC-21` A probe check the coverage table does not know.\n"
    )
    checks = parse_data_model_acceptance_checks(augmented)
    assert len(checks) == EXPECTED_CHECK_COUNT + 1
    matrix = build_matrix(checks)
    gaps = coverage_gaps(matrix)
    assert any("DM-AC-21" in gap and "missing" in gap for gap in gaps), gaps
