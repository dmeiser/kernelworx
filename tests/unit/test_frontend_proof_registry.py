"""Drift guard for the frontend proof registry (docs/FRONTEND_HAPPY_PATH_PROOF.md).

The proof matrix is only auditable if its route inventory matches the shipped
router.  This guard parses the real ``path="..."`` declarations out of
``frontend/src/AuthedRoutes.tsx``, ``frontend/src/App.tsx``, and
``frontend/src/pages/CampaignLayout.tsx`` and fails in BOTH directions when
``tests/e2e/proof_registry.py`` diverges:

* a route shipped without a matrix row (new feature, unproven surface);
* a matrix row for a route that no longer exists (stale proof claim).

It also enforces the registry's internal contract: unique flow ids, valid
statuses, every flow carrying at least one test mapping unless it is marked
blocked-with-notes, every ``new`` flow pointing at a ``test_proof_*`` file
(this lane's own tests — plus the six explicitly authorized remediation
smoke files, self-validating against staleness), every mapped test node
resolving to a real test function under the EXACT matcher semantics (a
renamed test must not silently become a NO-RUN flow; a prefix mapping must
not silently absorb its neighbors), every test mapping a well-formed
matcher, ``Route.covered_by`` agreeing with ``Flow.routes`` in BOTH
DIRECTIONS with no bogus flow-id tokens, every real route (except the
catch-all) claimed by at least one NON-reachability flow, every mapped test
smoke-marked, and REVERSE CLOSURE: every ``@pytest.mark.smoke`` e2e test must
be claimed by at least one flow, so no smoke test can escape the matrix (the
summarizer's ``--strict`` mode enforces the same rule on live run output).

Pure data + file parsing: no browser, no network, no AWS.  Runs in the CI
unit job (``pytest tests/unit``).
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from tests.e2e.proof_registry import (
    ALL_ROUTES,
    AUTHED_ROUTES,
    CATCH_ALL_ROUTE,
    FLOWS,
    GLOBAL_WILDCARD,
    NESTED_CAMPAIGN_ROUTES,
    PUBLIC_ROUTES,
    REACHABILITY_PROOF_ROUTES,
    VALID_STATUSES,
    Flow,
    validate_test_patterns,
)

# Aliased: an imported name starting with ``test_`` would be collected by
# pytest as a test of this module (and error — it takes arguments).
from tests.e2e.proof_registry import test_pattern_matches as node_matches_pattern  # noqa: E402

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_AUTHED_ROUTES_TSX = _REPO_ROOT / "frontend" / "src" / "AuthedRoutes.tsx"
_APP_TSX = _REPO_ROOT / "frontend" / "src" / "App.tsx"
_CAMPAIGN_LAYOUT_TSX = _REPO_ROOT / "frontend" / "src" / "pages" / "CampaignLayout.tsx"

#: The CampaignLayout route prefix its nested ``path=`` declarations hang under.
_CAMPAIGN_LAYOUT_PREFIX = "/scouts/:profileId/campaigns/:campaignId"

_PATH_DECLARATION = re.compile(r'path="([^"]+)"')


def _parse_paths(tsx_path: Path) -> set[str]:
    """Return every ``path="..."`` literal declared in a TSX router file."""
    assert tsx_path.is_file(), f"Missing router source: {tsx_path}"
    return set(_PATH_DECLARATION.findall(tsx_path.read_text(encoding="utf-8")))


def _top_level_router_paths() -> set[str]:
    """The absolute paths AuthedRoutes.tsx + App.tsx declare (deduplicated)."""
    return _parse_paths(_AUTHED_ROUTES_TSX) | _parse_paths(_APP_TSX)


class TestRouteInventoryMatchesRouter:
    """The registry's route rows and the shipped router agree exactly."""

    def test_every_shipped_route_has_a_matrix_row(self) -> None:
        """No route ships without coverage documentation."""
        shipped = _top_level_router_paths() - {"*"}
        documented = {route.path for route in AUTHED_ROUTES} | {route.path for route in PUBLIC_ROUTES}
        missing = shipped - documented
        assert not missing, (
            f"Routes shipped without a proof-matrix row: {sorted(missing)}. "
            "Add them to tests/e2e/proof_registry.py and docs/FRONTEND_HAPPY_PATH_PROOF.md."
        )

    def test_every_matrix_row_matches_a_shipped_route(self) -> None:
        """No matrix row cites a route the router no longer declares."""
        shipped = _top_level_router_paths()
        documented = {route.path for route in AUTHED_ROUTES} | {route.path for route in PUBLIC_ROUTES}
        stale = documented - shipped
        assert not stale, (
            f"Proof-matrix rows for routes that no longer exist: {sorted(stale)}. "
            "Remove them from tests/e2e/proof_registry.py and the doc."
        )

    def test_catch_all_is_documented(self) -> None:
        """The ``*`` redirect route is represented in the registry."""
        assert "*" in _top_level_router_paths(), "The router files no longer declare a catch-all"
        assert CATCH_ALL_ROUTE.path == "*"

    def test_nested_campaign_routes_match_campaign_layout(self) -> None:
        """The nested CampaignLayout rows match its relative ``path=`` declarations."""
        nested_shipped = _parse_paths(_CAMPAIGN_LAYOUT_TSX) - {"/", "*"}
        nested_documented = {route.path.removeprefix(f"{_CAMPAIGN_LAYOUT_PREFIX}/") for route in NESTED_CAMPAIGN_ROUTES}
        assert nested_shipped == nested_documented, (
            f"CampaignLayout nested routes drifted from the registry: "
            f"shipped={sorted(nested_shipped)} documented={sorted(nested_documented)}"
        )


class TestRegistryInternalContract:
    """The flow registry is internally consistent."""

    def test_flow_ids_are_unique(self) -> None:
        """Two flows never share an id (the summarizer keys on it)."""
        ids = [flow.flow_id for flow in FLOWS]
        duplicates = sorted({flow_id for flow_id in ids if ids.count(flow_id) > 1})
        assert not duplicates, f"Duplicate flow ids: {duplicates}"

    def test_statuses_are_valid(self) -> None:
        """Every flow carries a known proof status."""
        invalid = [flow.flow_id for flow in FLOWS if flow.status not in VALID_STATUSES]
        assert not invalid, f"Flows with invalid status: {invalid}"

    def test_every_flow_has_evidence_or_a_blocked_reason(self) -> None:
        """A flow maps to tests, or is explicitly blocked with a recorded reason."""
        broken = [
            flow.flow_id
            for flow in FLOWS
            if not flow.tests
            or (flow.status == "blocked" and not flow.notes)
            or (flow.status != "blocked" and not flow.tests)
        ]
        assert not broken, f"Flows without test mappings or blocked notes: {broken}"

    # Parent-authorized remediation smoke files (lane-4 follow-up). The
    # sibling fix lanes landed real browser tests for the same defect
    # classes this lane's proof tests target; mapping them into the matrix
    # lets the strongest remediation evidence drive the per-flow verdicts,
    # so ``new`` flows may also be backed by these files — and ONLY these.
    # Every entry must exist and must be cited by at least one ``new`` flow
    # (stale entries fail).
    REMEDIATION_SMOKE_FILES: frozenset[str] = frozenset(
        {
            "test_smoke_forgot_pwd.py",  # FLOW-AUTH-05: #117 placeholder replacement (request half)
            "test_smoke_pass_change.py",  # FLOW-AUTH-06: throwaway-user password change
            "test_smoke_unit_campaign_join.py",  # lane-2 unit-join create path / QR / invite mode (9671278f)
            "test_smoke_ui_remediation.py",  # lane-1 layout + §4.3 slot-gating remediation (80a03669)
            "test_smoke_sharing.py",  # share-controls regression test (592803ad)
            "test_smoke_show_sell_cancellation.py",  # cancellation remediation: FLOW-SS-14 (ACTIVE-event cancel proof)
        }
    )

    @staticmethod
    def _mapped_file(test: str) -> str:
        """The file part of a registry test mapping (``file.py::name`` -> ``file.py``)."""
        return test.partition("::")[0]

    def test_new_flows_point_at_proof_lane_tests(self) -> None:
        """``new`` status is reserved for this lane's tests (or the authorized remediation files)."""
        wrong = [
            (flow.flow_id, test)
            for flow in FLOWS
            if flow.status == "new"
            for test in flow.tests
            if "test_proof_" not in test and self._mapped_file(test) not in self.REMEDIATION_SMOKE_FILES
        ]
        assert not wrong, f"'new' flows not backed by this lane's tests: {wrong}"

    def test_remediation_allowlist_entries_stay_valid(self) -> None:
        """Every authorized remediation file exists and a ``new`` flow cites it."""
        cited_by_new = {
            self._mapped_file(test)
            for flow in FLOWS
            if flow.status == "new"
            for test in flow.tests
            if self._mapped_file(test) in self.REMEDIATION_SMOKE_FILES
        }
        for rel_path in sorted(self.REMEDIATION_SMOKE_FILES):
            resolved = _REPO_ROOT / "tests" / "e2e" / rel_path
            assert resolved.is_file(), f"Authorized remediation file no longer exists: {rel_path}"
            assert rel_path in cited_by_new, (
                f"Stale remediation-allowlist entry {rel_path}: no 'new' flow cites it anymore"
            )

    def test_every_smoke_test_maps_to_a_flow(self) -> None:
        """Reverse closure: every ``@pytest.mark.smoke`` e2e test is claimed by ≥1 flow.

        Matching uses the same exact predicate as the summarizer
        (:func:`tests.e2e.proof_registry.test_pattern_matches`), so module
        wildcards count and prefixes never absorb.  A smoke test that escapes
        the matrix fails here — and under ``--strict`` the summarizer also
        fails the run on any Unmapped testcase, so drift is caught offline AND
        in the live proof run.
        """
        e2e_dir = _REPO_ROOT / "tests" / "e2e"
        unmapped: list[str] = []
        for path in sorted(e2e_dir.rglob("test_*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef) or not node.name.startswith("test_"):
                    continue
                markers = [ast.unparse(dec) for dec in node.decorator_list]
                if not any("smoke" in marker for marker in markers):
                    continue
                node_id = f"{path.relative_to(_REPO_ROOT).as_posix()}::{node.name}"
                if not any(node_matches_pattern(pattern, node_id) for flow in FLOWS for pattern in flow.tests):
                    unmapped.append(node_id)
        assert not unmapped, f"Smoke tests no flow claims (map them in proof_registry.py): {unmapped}"

    def test_every_test_mapping_is_a_well_formed_matcher(self) -> None:
        """Every registry mapping is one of the three accepted matcher forms.

        ``file.py::test_name`` (exact), ``file.py::`` (module wildcard), or
        ``*``.  Substrings, prefixes, and parameter-suffixed patterns are
        rejected: the summarizer exits 1 on the same validation, so a typo'd
        mapping can never hide as a silent NO-RUN flow.
        """
        problems = validate_test_patterns()
        assert not problems, f"Malformed registry test mappings: {problems}"

    def test_mapping_malformed_detection_is_live(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Mutation check: the validator actually rejects the known-bad forms.

        Guards against the validator rotting into a no-op: each broken form
        below must be flagged, and the well-formed forms must not be.
        """
        good = Flow(
            "FLOW-X",
            "t",
            "d",
            ("/",),
            ("test_smoke_auth.py::test_login_success", "test_smoke_auth.py::", "*"),
            "proven",
        )
        bad_forms = [
            ("no_boundary", "test_smoke_auth.py"),  # bare file, no :: boundary
            ("no_extension", "test_smoke_auth::test_x"),  # module not .py
            ("param_suffix", "test_smoke_auth.py::test_x[chromium]"),  # parameter suffix
            ("empty_module", "::test_x"),  # no module part
        ]
        for _label, pattern in bad_forms:
            broken = Flow("FLOW-BAD", "t", "d", ("/",), (pattern,), "proven")
            monkeypatch.setattr("tests.e2e.proof_registry.FLOWS", (good, broken))
            problems = validate_test_patterns()
            assert problems, f"validator accepted malformed pattern {pattern!r} ({_label})"
            assert any("FLOW-BAD" in problem for problem in problems)
        monkeypatch.setattr("tests.e2e.proof_registry.FLOWS", (good,))
        assert validate_test_patterns() == []

    def test_exact_matcher_never_absorbs_neighbors(self) -> None:
        """The cross-contamination class this lane closed, pinned as a mutation test.

        ``test_create_unit`` must claim ONLY ``test_create_unit`` — not
        ``test_create_unit_invite`` / ``test_create_unit_campaign_and_join_code``
        (the unanchored substring matching let FLOW-UNITS-02 absorb them).
        Module wildcards and the global wildcard still match everything they
        are supposed to, and a malformed pattern never matches.
        """
        match = node_matches_pattern
        exact = "tests/e2e/test_smoke_unit_onboarding.py::test_create_unit"
        # Pattern module part is a basename; the node id carries the path.
        exact_pattern = "test_smoke_unit_onboarding.py::test_create_unit"
        assert match(exact_pattern, exact)
        assert match(exact_pattern, "tests/e2e/test_smoke_unit_onboarding.py::test_create_unit[x]")  # param stripped
        assert not match(exact_pattern, "tests/e2e/test_smoke_unit_onboarding.py::test_create_unit_invite")
        assert not match(
            exact_pattern, "tests/e2e/test_smoke_unit_onboarding.py::test_create_unit_campaign_and_join_code"
        )
        assert not match(
            exact_pattern, "tests/e2e/test_smoke_order.py::test_create_order_without_phone"
        )  # cross-module
        assert not match(
            "test_smoke_unit_onboarding.py::test_create_unit",
            "tests/other/test_smoke_unit_onboardingX.py::test_create_unit",
        )
        wildcard = "test_smoke_auth.py::"
        assert match(wildcard, "tests/e2e/test_smoke_auth.py::test_anything")
        assert not match(wildcard, "tests/e2e/test_smoke_auth_boundary.py::test_x")
        assert match(GLOBAL_WILDCARD, "anything.py::test_x")
        assert not match("bogus", "tests/e2e/test_smoke_auth.py::test_login_success")  # malformed never matches

    def test_every_mapped_test_is_smoke_marked(self) -> None:
        """Every resolved mapping points at a ``@pytest.mark.smoke`` test.

        The proof run selects ``-m smoke``; a mapped test without the marker
        would be a permanent NO-RUN slice of its flow (and, for a
        NEVER_SKIP_FLOWS flow, a permanent strict-gate failure).  Module
        wildcards are checked test-by-test: every test in the file must carry
        the marker.
        """
        unmarked: list[tuple[str, str, str]] = []
        for flow in FLOWS:
            for test in flow.tests:
                if test == GLOBAL_WILDCARD:
                    continue
                file_part, _, name = test.partition("::")
                file_path = _REPO_ROOT / "tests" / "e2e" / file_part
                if not file_path.is_file():
                    continue  # test_mapped_test_nodes_exist reports dead files
                tree = ast.parse(file_path.read_text(encoding="utf-8"))
                for node in ast.walk(tree):
                    if not isinstance(node, ast.FunctionDef) or not node.name.startswith("test_"):
                        continue
                    if name and node.name != name:
                        continue
                    markers = [ast.unparse(dec) for dec in node.decorator_list]
                    if not any("smoke" in marker for marker in markers):
                        unmarked.append((flow.flow_id, test, node.name))
        assert not unmarked, f"Mapped tests without @pytest.mark.smoke: {unmarked}"

    def test_mapped_test_nodes_exist(self) -> None:
        """Every flow mapping resolves to a real test (no dead or renamed mappings).

        File-level mappings (``file.py::``) require the file to exist; specific
        names require a ``test_`` function of EXACTLY that name in that file.
        Matching is exact, so a prefix that several real tests extend
        (``..._actionable`` -> ``..._actionable_desktop``/``_mobile``) is now a
        DEAD mapping — enumerate the variants explicitly. A renamed test would
        otherwise turn its flow into a permanent NO-RUN in every proof run —
        this is the offline gate that catches it.
        """
        broken: list[tuple[str, str]] = []
        for flow in FLOWS:
            for test in flow.tests:
                if test == GLOBAL_WILDCARD:
                    continue
                path_part, _, name = test.partition("::")
                file_path = _REPO_ROOT / "tests" / "e2e" / path_part
                if not file_path.is_file():
                    broken.append((flow.flow_id, test))
                    continue
                if not name:
                    continue  # file-level mapping; existence already verified
                tree = ast.parse(file_path.read_text(encoding="utf-8"))
                names = {
                    node.name
                    for node in ast.walk(tree)
                    if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
                }
                if name not in names:
                    broken.append((flow.flow_id, test))
        assert not broken, f"Flow mappings that do not resolve to a real test: {broken}"

    def test_flow_routes_exist_in_the_inventory(self) -> None:
        """Every route a flow cites is a documented route (no typos)."""
        known = {route.path for route in ALL_ROUTES}
        unknown: list[tuple[str, str]] = []
        for flow in FLOWS:
            for route in flow.routes:
                if route not in known:
                    unknown.append((flow.flow_id, route))
        assert not unknown, f"Flows citing undocumented routes: {unknown}"

    def test_every_real_route_has_a_non_reachability_claimant(self) -> None:
        """Coverage completeness: every route except the catch-all is claimed by
        at least one NON-reachability flow.

        Reachability (FLOW-PROOF-ROUTES) is the weakest claim in the matrix —
        it proves a route renders, not that its happy path works — so it may
        never be a route's only claimant.  The catch-all ``*`` is exempt: its
        only real behaviour is the redirect to ``/``, which the reachability
        file proves and no business flow owns.
        """
        uncovered = sorted(
            route.path
            for route in ALL_ROUTES
            if route.path != CATCH_ALL_ROUTE.path
            and not any(flow.flow_id != "FLOW-PROOF-ROUTES" and route.path in flow.routes for flow in FLOWS)
        )
        assert not uncovered, f"Routes with no non-reachability claimant: {uncovered}"

    def test_reachability_flow_claims_only_visited_routes(self) -> None:
        """FLOW-PROOF-ROUTES lists exactly the routes the reachability file visits.

        The flow may not claim a route ``test_proof_route_reachability.py``
        never navigates to (the false-proof class): its route set is exactly
        :data:`REACHABILITY_PROOF_ROUTES`, every entry is a real shipped
        route, and no other route is claimed by it.
        """
        flow = next(f for f in FLOWS if f.flow_id == "FLOW-PROOF-ROUTES")
        known = {route.path for route in ALL_ROUTES}
        assert set(flow.routes) == set(REACHABILITY_PROOF_ROUTES), (
            "FLOW-PROOF-ROUTES must claim exactly REACHABILITY_PROOF_ROUTES — "
            "the routes test_proof_route_reachability.py actually visits"
        )
        assert len(REACHABILITY_PROOF_ROUTES) == len(set(REACHABILITY_PROOF_ROUTES)), "duplicate route in the set"
        assert set(REACHABILITY_PROOF_ROUTES) <= known, (
            f"reachability routes not in the inventory: {set(REACHABILITY_PROOF_ROUTES) - known}"
        )
        assert set(flow.routes) <= known

    def test_covered_by_tokens_are_real_flow_ids(self) -> None:
        """No ``Route.covered_by`` token names a flow that does not exist.

        The known-bogus class (FLOW-INVENTORY / FLOW-UNIT-CAMPAIGN / FLOW-SS /
        FLOW-ORDERS — prefix-shaped ids no flow ever carried) failed silently
        because nothing validated the tokens; this is that validation.
        """
        flow_ids = {flow.flow_id for flow in FLOWS}
        bogus = [
            (route.path, token)
            for route in ALL_ROUTES
            for token in (part.strip() for part in route.covered_by.split(","))
            if token and token != "—" and token not in flow_ids
        ]
        assert not bogus, f"covered_by tokens that are not real flow ids: {bogus}"

    def test_covered_by_matches_flow_routes_in_both_directions(self) -> None:
        """``Route.covered_by`` is generated data: it must equal the exact set of
        flows whose ``routes`` cite the path, in both directions.

        Outward (token -> flow): every token names a flow that claims the
        route.  Inward (flow -> token): every flow claiming the route is
        listed.  A stale token (the flow stopped citing the route) or a
        missing one (a new flow started citing it) fails here, so the doc's
        route table can never drift from the flow matrix.
        """
        mismatches: list[tuple[str, list[str], list[str]]] = []
        for route in ALL_ROUTES:
            tokens = sorted(
                part.strip() for part in route.covered_by.split(",") if part.strip() and part.strip() != "—"
            )
            claimants = sorted(flow.flow_id for flow in FLOWS if route.path in flow.routes)
            if tokens != claimants:
                mismatches.append((route.path, tokens, claimants))
        assert not mismatches, f"covered_by / Flow.routes two-way drift: {mismatches}"

    @pytest.mark.parametrize("flow", FLOWS, ids=lambda flow: flow.flow_id)
    def test_flow_fields_are_well_formed(self, flow: Flow) -> None:
        """Titles/domains are non-empty and tests are well-formed node-id matchers."""
        assert flow.title.strip(), f"{flow.flow_id}: empty title"
        assert flow.domain.strip(), f"{flow.flow_id}: empty domain"
        for test in flow.tests:
            assert test == GLOBAL_WILDCARD or "::" in test, f"{flow.flow_id}: test mapping {test!r} is not a node id"


class TestDocAppendixDrift:
    """docs/FRONTEND_HAPPY_PATH_PROOF.md Appendix A must match the registry.

    The doc claims its flow matrix is *generated* from the registry and never
    hand-maintained against it; without a generator script committed, that
    claim rots silently (a flow added to the registry, a status changed, a
    test mapping renamed — the doc keeps the old table). These assertions are
    the drift gate: the generated appendix is re-parsed here and compared to
    the registry row-for-row, in both directions, plus the §8 count rows.
    """

    _DOC = _REPO_ROOT / "docs" / "FRONTEND_HAPPY_PATH_PROOF.md"

    @staticmethod
    def _appendix_rows() -> dict[str, dict[str, object]]:
        """Parse Appendix A's table into {flow_id: {domain, title, status, tests, notes}}."""
        text = TestDocAppendixDrift._DOC.read_text(encoding="utf-8")
        start = text.index("## Appendix A")
        end = text.index("## Appendix B", start)
        section = text[start:end]
        rows: dict[str, dict[str, object]] = {}
        for line in section.splitlines():
            if not line.startswith("| `FLOW-"):
                continue
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            assert len(cells) == 6, f"Appendix A row has {len(cells)} cells, expected 6: {line[:80]}"
            flow_id = cells[0].strip("`")
            status = cells[3].strip("*")
            tests = [t.strip().strip("`") for t in cells[4].split("<br>")]
            rows[flow_id] = {"domain": cells[1], "title": cells[2], "status": status, "tests": tests, "notes": cells[5]}
        return rows

    def test_appendix_a_covers_every_registry_flow_exactly(self) -> None:
        """Row-for-row equality: same flows, same order-independent content."""
        rows = self._appendix_rows()
        registry_ids = {flow.flow_id for flow in FLOWS}
        assert set(rows) == registry_ids, (
            f"Appendix A / registry flow-id drift — doc-only: {sorted(set(rows) - registry_ids)}, "
            f"registry-only: {sorted(registry_ids - set(rows))}"
        )
        mismatches: list[tuple[str, str]] = []
        for flow in FLOWS:
            row = rows[flow.flow_id]
            for field, expected in (
                ("domain", flow.domain),
                ("title", flow.title),
                ("status", flow.status),
                ("tests", list(flow.tests)),
                ("notes", flow.notes),
            ):
                if row[field] != expected:
                    mismatches.append((flow.flow_id, f"{field}: doc={row[field]!r} registry={expected!r}"))
        assert not mismatches, f"Appendix A rows drifted from the registry (regenerate the table): {mismatches}"

    def test_appendix_a_status_vocabulary_is_the_registry_vocabulary(self) -> None:
        """Every status rendered in the doc is a valid registry status."""
        rows = self._appendix_rows()
        unknown = sorted({row["status"] for row in rows.values()} - set(VALID_STATUSES))
        assert not unknown, f"Appendix A uses statuses the registry does not define: {unknown}"

    def test_section_8_counts_match_the_registry(self) -> None:
        """The §8 coverage-total rows are pinned to registry-derived counts."""
        text = self._DOC.read_text(encoding="utf-8")
        expected = {
            r"Flows in registry": len(FLOWS),
            r"— proven \([^)]*\)": sum(1 for f in FLOWS if f.status == "proven"),
            r"— new \([^)]*\)": sum(1 for f in FLOWS if f.status == "new"),
            r"— optional[^|]*": sum(1 for f in FLOWS if f.status == "optional"),
            r"— blocked \([^)]*\)": sum(1 for f in FLOWS if f.status == "blocked"),
            r"Flow→test mappings": sum(len(f.tests) for f in FLOWS),
        }
        for pattern, want in expected.items():
            match = re.search(rf"\| {pattern} \| (\d+)", text)
            assert match, f"§8 row matching {pattern!r} not found in the doc"
            assert int(match.group(1)) == want, f"§8 row {pattern!r}: doc says {match.group(1)}, registry says {want}"
        route_match = re.search(r"\| Routes inventoried / with a browser proof test \| (\d+) / (\d+) \|", text)
        assert route_match, "§8 route-count row not found"
        assert (int(route_match.group(1)), int(route_match.group(2))) == (len(ALL_ROUTES), len(ALL_ROUTES))
