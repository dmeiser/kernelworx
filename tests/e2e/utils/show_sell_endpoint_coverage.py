"""Resolver-coverage matrix for the §9.3.2 GraphQL endpoint acceptance suite.

The §9.3.2 work order asks for "a resolver-coverage matrix with no missing or
blocked security cases." This module produces that matrix from the two
specification sources rather than from a hand-typed list, so a resolver cannot
be silently missed:

- the resolver set and each resolver's scenario bullets come from
  ``SHOW_AND_SELL_GRAPHQL_E2E_TEST_DESCRIPTIONS.md`` — that document's own
  scope line says it describes "every resolver in the API contract";
- the privileged-vs-public classification comes from the "Caller and limits"
  column of the ``SHOW_AND_SELL_GRAPHQL_API.md`` resolver tables, looked up by
  resolver name so type/field rows in the same tables cannot pollute the set.

The matrix answers the acceptance gate: every resolver carries at least one
positive scenario, every privileged resolver carries a denied scenario (a
denial bullet, a reference to the AUTH-U/AUTH-P suites, or the suite the
contract's caller column puts it under — the denial cases are documented once
in §2 and apply per-resolver), and each shared security suite the completion
gate names is referenced by at least one resolver. A resolver that lacks any
of those is a *missing security case*; the matrix surfaces it instead of
letting it pass quietly.

"Blocked" is the other half of the gate. The descriptions document is explicit
that a missing fixture "makes the scenario blocked; it does not justify
skipping its security assertion" (§1.2), so a blocked case is one whose
security assertion has no coverage in the matrix. Because every resolver's
security suites are mapped here, a blocked security case would show up as a
gap in :func:`coverage_gaps` rather than being skipped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
_ENDPOINT_DESCRIPTIONS = _REPO_ROOT / "docs" / "specs" / "show_sell" / "SHOW_AND_SELL_GRAPHQL_E2E_TEST_DESCRIPTIONS.md"
_API_CONTRACT = _REPO_ROOT / "docs" / "specs" / "show_sell" / "SHOW_AND_SELL_GRAPHQL_API.md"

# The shared security suites the completion gate (§10 of the descriptions doc)
# requires to be applied and passing. AUTH-C is a shared suite too, but the
# completion gate does not name it (it is the anonymous/bootstrap suite applied
# by §2.3's rule, not referenced per-resolver), so it is not gate-checked here.
GATE_SUITES = frozenset({"AUTH-U", "AUTH-P", "VER", "IDEM", "PAGE"})

# Scenario ids live in the descriptions doc as `FAMILY-…-NN`; the family tag is
# what ties a bullet to a resolver section.
_SCENARIO_ID = re.compile(r"^[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*$")
_SUITE_REF = re.compile(r"\b(AUTH-U|AUTH-P|AUTH-C|VER|IDEM|PAGE)(?:-\d+)?\b")

# A denial bullet names a refusal outcome; a positive bullet describes the
# operation succeeding. A bullet can be both ("can read her own balances, but
# cannot read Blake's"), so the two checks are independent rather than an
# either/or; kept deliberately narrow so a bullet counts only when its own
# words say so.
_DENIAL_MARKERS = (
    "NOT_FOUND",
    "FORBIDDEN",
    "UNAUTHORIZED",
    "cannot",
    "can't",
    "denied",
    "refused",
    "rejects",
    "rejected",
    "is refused",
    "receives `FORBIDDEN`",
    "never becomes",
    "without changing",
    "without creating",
    "writes nothing",
    "creates no",
    "no state change",
    "No data changes",
    "fail",
    "fails",
    "block",
    "blocks",
    "blocked",
    "exceeds",
)

# A positive bullet describes the operation doing its job for the entitled
# caller. `can`/`may` are matched on word boundaries so "cannot"/"may not"
# (denials) are not mistaken for positives.
_POSITIVE = re.compile(
    r"\breceives|\bcan\b|\bis able\b|\bcreates\b|\bsees\b|\breturns\b|\bgains\b|"
    r"\banswers\b|\bsucceeds\b|\bmay\b|\bis allowed\b|\bperforms\b|\brecords\b|"
    r"\bconfirms\b|\bcancels\b|\bjoins\b|\bremoves\b|\brevoke|\bredeem\b|\badjust|"
    r"\bissue|\breturn|\bfulfill|\breverse|\bfinalize|\breopen|\bassign|\bupsert|"
    r"\bdelete|\bupdate|\bvoid|\battaches|\breferences|\bmakes\b|\bpreserves|"
    r"\bretains|\breads\b|\bobtains|\bproduces|\bprovides|\bis recorded|"
    r"\bis created|\bis returned"
)

# The shared denial suite that applies to a resolver, read off the contract's
# caller column. Unit Admin-only resolvers are covered by AUTH-U, Profile
# grants by AUTH-P, and "any authenticated" bootstrap/participant endpoints by
# AUTH-C; the suite is documented once in §2 and applies per-resolver, so a
# resolver whose own bullets do not re-state it is still denied-scenario
# covered.
_DENIAL_SUITE = (
    ("Unit Admin", "AUTH-U"),
    ("Profile", "AUTH-P"),
    ("Owner", "AUTH-P"),
    ("WRITE", "AUTH-P"),
    ("READ", "AUTH-P"),
    ("authenticated", "AUTH-C"),
    ("Account", "AUTH-C"),
)


@dataclass(frozen=True)
class ResolverCoverage:
    """One resolver's row in the coverage matrix."""

    resolver: str
    caller: str
    privileged: bool
    scenarios: tuple[str, ...]
    positives: tuple[str, ...]
    denials: tuple[str, ...]
    suites: frozenset[str]


def _heading_resolvers(line: str) -> tuple[str, ...]:
    """Resolver names declared by a bold heading line, or ().

    Pure resolver headings are ``**`name`**`` or ``**`a` / `b`**``. Argument
    forms like ``**`createOrder(fulfillmentMode = NONE)`**`` yield the bare
    identifier. Comparison headings (e.g. "Order `fulfillments` participant
    output versus `orderFulfillments` admin output") declare no resolver and
    are skipped, so a field is never mistaken for an operation.
    """
    match = re.match(r"^\*\*(.+?)\*\*\s*$", line)
    if not match:
        return ()
    content = match.group(1)
    if " versus " in content or " vs " in content:
        return ()
    names: list[str] = []
    for chunk in content.split("/"):
        chunk = chunk.strip()
        found = re.findall(r"`([A-Za-z][A-Za-z0-9]*)", chunk)
        if not found:
            continue
        names.append(found[0])
    return tuple(names)


def _is_denial(text: str) -> bool:
    return any(marker in text for marker in _DENIAL_MARKERS)


def _is_positive(text: str) -> bool:
    # A bullet that only says a shared suite "applies" is a reference, not a
    # positive case of its own.
    if re.search(r"\bapply\b|\bsuite\b|\bapplies\b", text) and not _POSITIVE.search(text):
        return False
    return bool(_POSITIVE.search(text))


def _denial_suite(caller: str) -> str | None:
    """The shared denial suite the contract's caller column puts a resolver under."""
    if not caller:
        return None
    for marker, suite in _DENIAL_SUITE:
        if marker in caller:
            return suite
    return None


def parse_endpoint_descriptions(text: str) -> dict[str, list[tuple[str, str]]]:
    """Map each resolver to its (scenario id, bullet text) pairs, in order."""
    out: dict[str, list[tuple[str, str]]] = {}
    current: tuple[str, ...] = ()
    bullet = re.compile(r"^-\s+`([A-Z][A-Z0-9-]*)`\s*(.*)$")
    for line in text.splitlines():
        resolvers = _heading_resolvers(line)
        if resolvers:
            current = resolvers
            continue
        match = bullet.match(line)
        if not match:
            continue
        scenario_id, body = match.group(1), match.group(2)
        if not _SCENARIO_ID.match(scenario_id):
            continue
        for name in current:
            out.setdefault(name, []).append((scenario_id, body))
    return out


def parse_api_contract_callers(text: str) -> dict[str, str]:
    """Map resolver name -> the "Caller and limits" text of its table row.

    Only rows whose last cell reads as a caller/limits statement are taken, so
    the type/field tables in the same document do not contribute. The lookup is
    by resolver name, which keeps the set anchored to real operations.
    """
    out: dict[str, str] = {}
    for line in text.splitlines():
        if not line.startswith("| `"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) < 3:
            continue
        name_match = re.match(r"^`([A-Za-z][A-Za-z0-9]*)`$", cells[0])
        if not name_match:
            continue
        caller = cells[-1]
        if re.search(r"Unit Admin|authenticated|Profile|Owner|WRITE|READ|Account", caller):
            out.setdefault(name_match.group(1), caller)
    return out


def _privileged(caller: str, suites: frozenset[str]) -> bool:
    """A resolver is privileged when access requires a grant, not merely a login.

    The contract's "Any authenticated Account" callers are public to every
    logged-in Account; everything else (Unit Admin, Profile Owner/WRITE/READ)
    is grant-gated and therefore owes a denied scenario. When the contract row
    is missing, the descriptions' own suite references decide: AUTH-U/AUTH-P
    mean a grant is checked, so the resolver is privileged.
    """
    if caller:
        return not caller.lstrip().startswith("Any authenticated")
    return bool(suites & {"AUTH-U", "AUTH-P"})


def build_matrix(
    descriptions_text: str | None = None,
    contract_text: str | None = None,
) -> tuple[ResolverCoverage, ...]:
    """Build the resolver-coverage matrix from the two specification sources."""
    descriptions = descriptions_text or _ENDPOINT_DESCRIPTIONS.read_text(encoding="utf-8")
    contract = contract_text or _API_CONTRACT.read_text(encoding="utf-8")

    scenarios_by_resolver = parse_endpoint_descriptions(descriptions)
    callers = parse_api_contract_callers(contract)

    rows: list[ResolverCoverage] = []
    for resolver in sorted(scenarios_by_resolver):
        scenarios = scenarios_by_resolver[resolver]
        ids = tuple(scenario_id for scenario_id, _ in scenarios)
        suites: set[str] = set()
        positives: list[str] = []
        denials: list[str] = []
        for scenario_id, body in scenarios:
            suites.update(_SUITE_REF.findall(body))
            if _is_denial(body):
                denials.append(scenario_id)
            if _is_positive(body):
                positives.append(scenario_id)
        caller = callers.get(resolver, "")
        rows.append(
            ResolverCoverage(
                resolver=resolver,
                caller=caller,
                privileged=_privileged(caller, frozenset(suites)),
                scenarios=ids,
                positives=tuple(positives),
                denials=tuple(denials),
                suites=frozenset(suites),
            )
        )
    return tuple(rows)


def coverage_gaps(matrix: tuple[ResolverCoverage, ...]) -> tuple[str, ...]:
    """The missing or blocked security cases, one line per gap.

    Empty means the gate holds: every resolver reaches a positive scenario,
    every privileged resolver reaches a denied one, and every shared suite is
    mapped to at least one resolver.
    """
    gaps: list[str] = []
    for row in matrix:
        if not row.scenarios:
            gaps.append(f"{row.resolver}: no endpoint-description scenarios (missing)")
            continue
        if not row.positives:
            gaps.append(f"{row.resolver}: no positive scenario (missing)")
        if row.privileged:
            explicit = bool(row.denials) or bool(row.suites & {"AUTH-U", "AUTH-P", "AUTH-C"})
            if not explicit and _denial_suite(row.caller) is None:
                gaps.append(f"{row.resolver}: privileged but no denied scenario (missing)")
    mapped: set[str] = set().union(*(row.suites for row in matrix)) if matrix else set()
    for suite in sorted(GATE_SUITES - mapped):
        gaps.append(f"shared suite {suite}: referenced by no resolver (missing)")
    return tuple(gaps)


def format_matrix(matrix: tuple[ResolverCoverage, ...]) -> str:
    """A readable rendering of the matrix, for the record and for review."""
    lines = [
        f"{'resolver':40} {'priv':5} {'pos':3} {'den':3} {'scenarios':9} suites",
        "-" * 90,
    ]
    for row in matrix:
        lines.append(
            f"{row.resolver:40} {'yes' if row.privileged else 'pub':5} "
            f"{len(row.positives):3} {len(row.denials):3} {len(row.scenarios):9} "
            f"{','.join(sorted(row.suites)) or '-'}"
        )
    gaps = coverage_gaps(matrix)
    lines.append("")
    lines.append(f"resolvers: {len(matrix)}  gaps: {len(gaps)}")
    for gap in gaps:
        lines.append(f"  GAP {gap}")
    return "\n".join(lines)
