"""The security-fidelity proof: manifest vs. schema vs. the live suite.

Why this file exists: a security manifest is only trustworthy if something
proves it still describes reality. Three things can drift apart silently —
the manifest's operation list vs. ``schema.graphql`` (a renamed or added root
operation makes the manifest's coverage claims stale), the operation-to-
contract map vs. the manifest's operation list (an operation with no owning
contract, or a map pointing at a contract that no longer exists), and the
manifest vs. the live suite that is supposed to prove every contract and
reference every operation. This file pins all three gaps with pure checks:
the schema half parses the real SDL (via the parser in
test_security_contract_closure.py), the live half AST-scans
``tests/live_api/test_*.py`` for ``@security_contract(...)`` marks and
operation-name references.

The AST helpers are pure functions over source text so they can be unit-tested
against synthetic snippets — including the negative cases that prove a missing
contract or a missing operation actually trips the gate instead of passing
quietly — and then pointed at the real suite. The live-suite gate skips only
while no ``tests/live_api/test_*.py`` files exist at all (this worktree predates
the suite's merge); the moment any exists, every assertion below is hard.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from tests.unit.security_fidelity_manifest import (
    ALL_SCHEMA_OPERATIONS,
    CONTRACT_DESCRIPTIONS,
    OPERATION_TO_CONTRACT,
    REQUIRED_CONTRACT_IDS,
)
from tests.unit.test_security_contract_closure import parse_schema_root_fields

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_GRAPHQL = REPO_ROOT / "tofu" / "application" / "schema" / "schema.graphql"
LIVE_API_DIR = REPO_ROOT / "tests" / "live_api"

# The decorator the live suite attaches; matched by its final identifier so
# both ``from tests.live_api.client import security_contract`` and
# ``client.security_contract(...)`` spellings resolve. The full import path
# would make the scan brittle to aliasing for no security gain — the ID
# vocabulary check in the live gate is what keeps the marks honest.
SECURITY_CONTRACT_DECORATOR = "security_contract"


def extract_decorated_contracts(source: str) -> set[str]:
    """Every contract ID attached via ``@security_contract(...)`` in this source.

    Stacked decorators contribute every mark (the runtime decorator merges
    them; the AST sees all of them), multi-argument decorators contribute
    every string argument, and methods inside test classes count — pytest
    collections are functions and methods alike. Arguments that are not
    string constants (a variable, a call) contribute nothing: the gate can
    only vouch for IDs it can read statically.
    """
    tree = ast.parse(source)
    found: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call):
                continue
            func = decorator.func
            if isinstance(func, ast.Name):
                if func.id != SECURITY_CONTRACT_DECORATOR:
                    continue
            elif isinstance(func, ast.Attribute):
                # The last identifier in the chain is the name being called,
                # so matching it covers the bare import and the module-qualified
                # form alike; a lookalike decorator (@not_security_contract)
                # differs in its last identifier and is rejected.
                if func.attr != SECURITY_CONTRACT_DECORATOR:
                    continue
            else:
                continue
            for arg in decorator.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    found.add(arg.value)
    return found


def extract_referenced_operations(source: str, operations: frozenset[str]) -> set[str]:
    """Every operation name referenced in this source's string literals.

    GraphQL query/mutation bodies, parametrized tuples, and module docstrings
    are all string constants, and all count: the gate asks whether the suite
    *references* an operation (names it in a request, a parameter list, or a
    documented expectation), which is the fidelity claim the manifest makes.

    Names match only on word boundaries: ``updateCampaign`` is a prefix of
    ``updateCampaignPublicOrderSettings``, so a substring scan would count a
    settings-only suite as covering both operations and let partial coverage
    masquerade as full coverage.
    """
    if not operations:
        return set()
    pattern = re.compile(r"(?<!\w)(?:%s)(?!\w)" % "|".join(re.escape(op) for op in sorted(operations)))
    tree = ast.parse(source)
    referenced: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            for match in pattern.finditer(node.value):
                referenced.add(match.group(0))
    return referenced


def _coverage_gaps(
    contracts_attached: set[str], operations_referenced: set[str]
) -> tuple[frozenset[str], frozenset[str]]:
    """The contracts with no test and the operations no test references.

    Both halves of the live-suite gate are computed here as pure set algebra
    so the synthetic tests below can prove the gate fails on a partial suite
    with exactly the expected gaps, instead of trusting the gate's own
    assertion messages.
    """
    return (
        frozenset(REQUIRED_CONTRACT_IDS) - contracts_attached,
        ALL_SCHEMA_OPERATIONS - operations_referenced,
    )


def test_manifest_operations_match_parsed_schema_exactly() -> None:
    parsed = parse_schema_root_fields(SCHEMA_GRAPHQL.read_text())
    parsed_operations = set(parsed["Query"]) | set(parsed["Mutation"])
    missing = sorted(ALL_SCHEMA_OPERATIONS - parsed_operations)
    extra = sorted(parsed_operations - ALL_SCHEMA_OPERATIONS)
    assert not missing, f"manifest operations absent from schema.graphql: {missing}"
    assert not extra, f"schema.graphql root operations absent from the manifest: {extra}"
    assert set(OPERATION_TO_CONTRACT) == ALL_SCHEMA_OPERATIONS, (
        f"OPERATION_TO_CONTRACT must map every operation exactly once; "
        f"keys differ from ALL_SCHEMA_OPERATIONS: "
        f"unmapped={sorted(ALL_SCHEMA_OPERATIONS - set(OPERATION_TO_CONTRACT))}, "
        f"unknown={sorted(set(OPERATION_TO_CONTRACT) - ALL_SCHEMA_OPERATIONS)}"
    )


def test_manifest_contract_vocabulary_is_closed() -> None:
    unknown_contracts = sorted(
        {contract for contracts in OPERATION_TO_CONTRACT.values() for contract in contracts}
        - set(REQUIRED_CONTRACT_IDS)
    )
    assert not unknown_contracts, (
        f"OPERATION_TO_CONTRACT references contracts outside REQUIRED_CONTRACT_IDS: {unknown_contracts}"
    )
    assert set(CONTRACT_DESCRIPTIONS) == set(REQUIRED_CONTRACT_IDS), (
        f"every contract needs a description documenting its legacy provenance; "
        f"description keys differ: {sorted(set(CONTRACT_DESCRIPTIONS) ^ set(REQUIRED_CONTRACT_IDS))}"
    )


def test_extract_decorated_contracts_reads_stacked_and_multi_arg_marks() -> None:
    source = '''
from tests.live_api.client import security_contract

@security_contract("SEC-PROFILE-AUTHZ")
def test_profile_boundary() -> None:
    """A plain single mark."""

@security_contract("SEC-SHARE-ESCALATION", "SEC-REVOCATION")
@security_contract("SEC-PROFILE-AUTHZ")
def test_stacked_and_multi_arg() -> None:
    """Stacked decorators all contribute; one call may carry several IDs."""

class TestShares:
    @security_contract("SEC-CAMPAIGN-ORDER-AUTHZ")
    def test_method(self):
        """Methods inside test classes count."""

@other_decorator("SEC-NOT-COUNTED")
def test_other_decorator_ignored() -> None:
    """Only the security_contract decorator contributes marks."""
'''
    assert extract_decorated_contracts(source) == {
        "SEC-PROFILE-AUTHZ",
        "SEC-SHARE-ESCALATION",
        "SEC-REVOCATION",
        "SEC-CAMPAIGN-ORDER-AUTHZ",
    }


def test_extract_decorated_contracts_is_empty_without_marks() -> None:
    # Negative case: a suite file with no security_contract decorator at all
    # must yield nothing, so the coverage gate below fails on it rather than
    # inventing coverage.
    source = '''
def test_unmarked() -> None:
    """No contract decorator anywhere in this file."""
'''
    assert extract_decorated_contracts(source) == set()
    # A mark whose argument is not a string constant cannot be vouched for
    # statically, so it contributes nothing either.
    dynamic = '''
from tests.live_api.client import security_contract

CONTRACT = "SEC-PROFILE-AUTHZ"

@security_contract(CONTRACT)
def test_dynamic_mark() -> None:
    """A variable argument is not a statically readable ID."""
'''
    assert extract_decorated_contracts(dynamic) == set()


def test_extract_referenced_operations_reads_bodies_and_parametrized_names() -> None:
    source = '''
"""Module docstring names getProfile as the boundary under test."""

GET_PROFILE = """query GetProfile($profileId: ID!) {
  getProfile(profileId: $profileId) { profileId }
}"""

@pytest.mark.parametrize("operation", ("listMyProfiles", "getOrder"))
def test_reads(operation):
    """Parametrized operation names are references too."""
'''
    assert extract_referenced_operations(source, ALL_SCHEMA_OPERATIONS) == {"getProfile", "listMyProfiles", "getOrder"}


def test_extract_referenced_operations_rejects_lookalikes_and_absences() -> None:
    # updateCampaign is a prefix of updateCampaignPublicOrderSettings, so a
    # substring scan would count this settings-only suite as covering both;
    # the word-boundary match must keep the shorter lookalike out.
    source = '''
PUBLIC_ORDER = """mutation PublicCreateOrder($input: PublicCreateOrderInput!) {
  publicCreateOrder(input: $input) { orderId }
}"""

UPDATE_SETTINGS = """mutation UpdateSettings($input: UpdateCampaignPublicOrderSettingsInput!) {
  updateCampaignPublicOrderSettings(input: $input) { enabled }
}"""

def test_lookalikes() -> None:
    """The longer settings operation must not count as the shorter campaign mutation."""
'''
    assert extract_referenced_operations(source, ALL_SCHEMA_OPERATIONS) == {
        "publicCreateOrder",
        "updateCampaignPublicOrderSettings",
    }
    # Negative case: a file that names no operation at all yields nothing.
    assert extract_referenced_operations("def test_nothing():\n    assert True\n", ALL_SCHEMA_OPERATIONS) == set()


def test_coverage_gate_passes_only_for_a_complete_synthetic_suite() -> None:
    contract_sources = "\n".join(
        f'@security_contract("{contract_id}")\ndef test_{index}():\n    """{contract_id}"""\n'
        for index, contract_id in enumerate(REQUIRED_CONTRACT_IDS)
    )
    operation_sources = "\n".join(
        f'BODY_{index} = """mutation Op{index} {{ {operation} }}"""'
        for index, operation in enumerate(sorted(ALL_SCHEMA_OPERATIONS))
    )
    contracts = set().union(*(extract_decorated_contracts(source) for source in (contract_sources, operation_sources)))
    operations = set().union(
        *(
            extract_referenced_operations(source, ALL_SCHEMA_OPERATIONS)
            for source in (contract_sources, operation_sources)
        )
    )
    assert _coverage_gaps(contracts, operations) == (frozenset(), frozenset())


def test_coverage_gate_flags_a_missing_contract_and_a_missing_operation() -> None:
    # The same synthetic suite with one contract's decorator and one
    # operation's reference removed must produce exactly those two gaps —
    # proof that the gate fails on partial suites instead of passing quietly.
    dropped_contract = REQUIRED_CONTRACT_IDS[0]
    dropped_operation = sorted(ALL_SCHEMA_OPERATIONS)[0]
    contract_sources = "\n".join(
        f'@security_contract("{contract_id}")\ndef test_{index}():\n    """{contract_id}"""\n'
        for index, contract_id in enumerate(REQUIRED_CONTRACT_IDS)
        if contract_id != dropped_contract
    )
    operation_sources = "\n".join(
        f'BODY_{index} = """mutation Op{index} {{ {operation} }}"""'
        for index, operation in enumerate(sorted(ALL_SCHEMA_OPERATIONS))
        if operation != dropped_operation
    )
    contracts = set().union(*(extract_decorated_contracts(source) for source in (contract_sources, operation_sources)))
    operations = set().union(
        *(
            extract_referenced_operations(source, ALL_SCHEMA_OPERATIONS)
            for source in (contract_sources, operation_sources)
        )
    )
    missing_contracts, missing_operations = _coverage_gaps(contracts, operations)
    assert missing_contracts == frozenset({dropped_contract})
    assert missing_operations == frozenset({dropped_operation})


def test_live_api_suite_covers_every_contract_and_operation() -> None:
    live_files = sorted(LIVE_API_DIR.glob("test_*.py"))
    if not live_files:
        pytest.skip("live_api test files not yet merged in this worktree")

    contracts_attached: set[str] = set()
    operations_referenced: set[str] = set()
    for path in live_files:
        source = path.read_text()
        contracts_attached |= extract_decorated_contracts(source)
        operations_referenced |= extract_referenced_operations(source, ALL_SCHEMA_OPERATIONS)

    unknown_marks = sorted(contracts_attached - set(REQUIRED_CONTRACT_IDS))
    assert not unknown_marks, f"live_api tests attach contract IDs outside the manifest vocabulary: {unknown_marks}"

    missing_contracts, missing_operations = _coverage_gaps(contracts_attached, operations_referenced)
    assert not missing_contracts, (
        f"contracts with no @security_contract mark in tests/live_api: {sorted(missing_contracts)}"
    )
    assert not missing_operations, f"schema operations never referenced in tests/live_api: {sorted(missing_operations)}"
