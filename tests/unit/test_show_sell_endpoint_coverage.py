"""§9.3.2 resolver-coverage gate: no missing or blocked security cases.

The §9.3.2 work order requires "a resolver-coverage matrix with no missing or
blocked security cases." This test is that gate. It builds the matrix from the
two specification sources and asserts the acceptance properties, so a resolver
that loses its positive scenario, a privileged resolver that loses its denied
scenario, or a shared suite that stops being exercised fails here instead of
passing quietly.

The matrix is derived, not hand-typed: it is rebuilt from
``SHOW_AND_SELL_GRAPHQL_E2E_TEST_DESCRIPTIONS.md`` and
``SHOW_AND_SELL_GRAPHQL_API.md`` on every run, so the gate tracks the specs.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DESCRIPTIONS = REPO_ROOT / "docs" / "specs" / "show_sell" / "SHOW_AND_SELL_GRAPHQL_E2E_TEST_DESCRIPTIONS.md"
API_CONTRACT = REPO_ROOT / "docs" / "specs" / "show_sell" / "SHOW_AND_SELL_GRAPHQL_API.md"

# The completion gate (§10 of the descriptions doc) names these five shared
# suites; each must be exercised by at least one resolver.
GATE_SUITES = {"AUTH-U", "AUTH-P", "VER", "IDEM", "PAGE"}


def _declared_resolvers() -> set[str]:
    """Independently extract the resolvers the descriptions doc declares.

    Written separately from the builder's parser on purpose: this is the
    cross-check that catches a parser regression (an empty or partial matrix)
    rather than trusting the builder to agree with itself.
    """
    names: set[str] = set()
    for line in DESCRIPTIONS.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^\*\*(.+?)\*\*\s*$", line)
        if not match:
            continue
        content = match.group(1)
        if " versus " in content or " vs " in content:
            continue
        for chunk in content.split("/"):
            found = re.findall(r"`([A-Za-z][A-Za-z0-9]*)", chunk.strip())
            if found:
                names.add(found[0])
    return names


def test_the_matrix_covers_every_resolver_the_descriptions_declare():
    from tests.e2e.utils.show_sell_endpoint_coverage import build_matrix

    matrix = build_matrix(
        DESCRIPTIONS.read_text(encoding="utf-8"),
        API_CONTRACT.read_text(encoding="utf-8"),
    )
    declared = _declared_resolvers()
    covered = {row.resolver for row in matrix}
    assert covered == declared, f"matrix drift: missing={sorted(declared - covered)} extra={sorted(covered - declared)}"
    assert matrix, "the matrix must not be empty"


def test_no_security_case_is_missing_or_blocked():
    # The §9.3.2 gate itself: an empty gap list is the whole acceptance.
    from tests.e2e.utils.show_sell_endpoint_coverage import build_matrix, coverage_gaps

    matrix = build_matrix(
        DESCRIPTIONS.read_text(encoding="utf-8"),
        API_CONTRACT.read_text(encoding="utf-8"),
    )
    assert coverage_gaps(matrix) == (), f"missing/blocked security cases: {coverage_gaps(matrix)}"


def test_every_resolver_reaches_a_positive_scenario():
    from tests.e2e.utils.show_sell_endpoint_coverage import build_matrix

    matrix = build_matrix(
        DESCRIPTIONS.read_text(encoding="utf-8"),
        API_CONTRACT.read_text(encoding="utf-8"),
    )
    without_positive = [row.resolver for row in matrix if not row.positives]
    assert without_positive == [], f"resolvers with no positive scenario: {without_positive}"


def test_every_privileged_resolver_reaches_a_denied_scenario():
    from tests.e2e.utils.show_sell_endpoint_coverage import build_matrix

    matrix = build_matrix(
        DESCRIPTIONS.read_text(encoding="utf-8"),
        API_CONTRACT.read_text(encoding="utf-8"),
    )
    # A privileged resolver is denied-scenario covered by an explicit denial
    # bullet, a reference to a denial suite, or the suite the contract's caller
    # column puts it under.
    from tests.e2e.utils.show_sell_endpoint_coverage import _denial_suite

    uncovered = [
        row.resolver
        for row in matrix
        if row.privileged
        and not row.denials
        and not (row.suites & {"AUTH-U", "AUTH-P", "AUTH-C"})
        and _denial_suite(row.caller) is None
    ]
    assert uncovered == [], f"privileged resolvers with no denied scenario: {uncovered}"


def test_every_completion_gate_suite_is_exercised():
    from tests.e2e.utils.show_sell_endpoint_coverage import build_matrix

    matrix = build_matrix(
        DESCRIPTIONS.read_text(encoding="utf-8"),
        API_CONTRACT.read_text(encoding="utf-8"),
    )
    mapped = set().union(*(row.suites for row in matrix))
    assert GATE_SUITES <= mapped, f"completion-gate suites not exercised: {sorted(GATE_SUITES - mapped)}"


def test_a_dropped_coverage_is_rejected_not_passed():
    # Break-proof: the gate must fail when a resolver loses its positive
    # scenario or a privileged resolver loses its denial coverage. A matrix
    # that quietly passes a hole is worse than no matrix. The suite-level
    # check is matrix-wide, so each case is keyed on its own resolver row.
    from tests.e2e.utils.show_sell_endpoint_coverage import ResolverCoverage, coverage_gaps

    healthy = ResolverCoverage(
        resolver="recordInventoryReceipt",
        caller="Unit Admin",
        privileged=True,
        scenarios=("INV-M-01-01", "INV-M-01-02"),
        positives=("INV-M-01-01",),
        denials=("INV-M-01-02",),
        suites=frozenset({"AUTH-U", "IDEM"}),
    )
    assert not any("recordInventoryReceipt" in gap for gap in coverage_gaps((healthy,)))

    # Positive scenario dropped -> the gap the gate exists to catch.
    no_positive = ResolverCoverage(
        resolver="recordInventoryReceipt",
        caller="Unit Admin",
        privileged=True,
        scenarios=("INV-M-01-02",),
        positives=(),
        denials=("INV-M-01-02",),
        suites=frozenset({"AUTH-U", "IDEM"}),
    )
    assert any("recordInventoryReceipt: no positive scenario" in gap for gap in coverage_gaps((no_positive,)))

    # Privileged resolver with no denial coverage -> also caught. The contract
    # row is missing, so there is no implicit AUTH-U suite to lean on.
    no_denial = ResolverCoverage(
        resolver="recordInventoryReceipt",
        caller="",
        privileged=True,
        scenarios=("INV-M-01-01",),
        positives=("INV-M-01-01",),
        denials=(),
        suites=frozenset(),
    )
    assert any(
        "recordInventoryReceipt: privileged but no denied scenario" in gap for gap in coverage_gaps((no_denial,))
    )


def test_the_matrix_is_derived_from_the_specs_not_a_typed_list():
    # The matrix must track the specs: feeding it a descriptions doc with a new
    # resolver heading makes that resolver appear, so the gate cannot silently
    # keep passing against a stale hand-built list.
    from tests.e2e.utils.show_sell_endpoint_coverage import build_matrix, coverage_gaps

    augmented = (
        DESCRIPTIONS.read_text(encoding="utf-8")
        + "\n\n**`probeResolverForGateTest`**\n\n- `PROBE-01-01` `AUTH-U` suite applies.\n"
    )
    matrix = build_matrix(augmented, API_CONTRACT.read_text(encoding="utf-8"))
    assert "probeResolverForGateTest" in {row.resolver for row in matrix}
    # A heading whose only bullet is a suite reference has no positive case of
    # its own; the gate says so rather than passing the hole.
    assert any("probeResolverForGateTest" in gap for gap in coverage_gaps(matrix))
