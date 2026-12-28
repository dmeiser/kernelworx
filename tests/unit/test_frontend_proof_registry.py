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
blocked-with-notes, and every ``new`` flow pointing at a ``test_proof_*`` file
(this lane's own tests) so status and evidence can never drift apart.

Pure data + file parsing: no browser, no network, no AWS.  Runs in the CI
unit job (``pytest tests/unit``).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.e2e.proof_registry import (
    ALL_ROUTES,
    AUTHED_ROUTES,
    CATCH_ALL_ROUTE,
    FLOWS,
    NESTED_CAMPAIGN_ROUTES,
    PUBLIC_ROUTES,
    VALID_STATUSES,
    Flow,
)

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

    def test_new_flows_point_at_proof_lane_tests(self) -> None:
        """``new`` status is reserved for this lane's test_proof_* files."""
        wrong = [
            flow.flow_id
            for flow in FLOWS
            if flow.status == "new" and not all("test_proof_" in test for test in flow.tests)
        ]
        assert not wrong, f"'new' flows not backed by test_proof_* files: {wrong}"

    def test_flow_routes_exist_in_the_inventory(self) -> None:
        """Every route a flow cites is a documented route (no typos)."""
        known = {route.path for route in ALL_ROUTES}
        unknown: list[tuple[str, str]] = []
        for flow in FLOWS:
            for route in flow.routes:
                if route not in known:
                    unknown.append((flow.flow_id, route))
        assert not unknown, f"Flows citing undocumented routes: {unknown}"

    def test_every_route_is_covered_by_at_least_one_flow(self) -> None:
        """No route ships without a flow that claims it (coverage completeness)."""
        claimed: set[str] = set()
        for flow in FLOWS:
            claimed.update(flow.routes)
        uncovered = sorted(route.path for route in ALL_ROUTES if route.path not in claimed)
        assert not uncovered, f"Routes no flow claims: {uncovered}"

    @pytest.mark.parametrize("flow", FLOWS, ids=lambda flow: flow.flow_id)
    def test_flow_fields_are_well_formed(self, flow: Flow) -> None:
        """Titles/domains are non-empty and tests are node-id substrings."""
        assert flow.title.strip(), f"{flow.flow_id}: empty title"
        assert flow.domain.strip(), f"{flow.flow_id}: empty domain"
        for test in flow.tests:
            assert "::" in test or test.endswith(".py"), f"{flow.flow_id}: test mapping {test!r} is not a node id"
