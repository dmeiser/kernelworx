"""Stage 6 catalog teardown removes the lane's Unit Campaign before deleteCatalog.

``deleteCatalog`` refuses while ``catalogId-index`` answers a Unit Campaign.
The journey and the limits/preflight security lanes therefore sweep their own
Unit Campaign metadata row first, then retry only the eventual-consistency
refusal until the GSI reflects the removal.
"""

from __future__ import annotations

import inspect
from typing import Any

import pytest

from tests.e2e import show_sell_stage6_journey as journey
from tests.e2e import show_sell_stage6_security as sec
from tests.e2e.utils import show_sell_graphql as api


def test_delete_catalog_after_sweep_retries_only_the_in_use_window(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sec.time, "sleep", lambda _seconds: None)
    calls = 0

    def flaky_gql(_token: str, _doc: str, _vars: dict[str, Any]) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        if calls < 3:
            # The code rides in exc.codes, not in str(exc) (AppSync puts it in errorType).
            raise api.GraphQLError("Cannot delete catalog: 1 Unit Campaign(s) are referencing it.", ["CatalogInUse"], {})
        return {"deleteCatalog": True}

    monkeypatch.setattr(sec.api, "gql", flaky_gql)
    assert sec._delete_catalog_after_sweep("token", "CATALOG#c1") == "deleted"
    assert calls == 3

    # A codeless legacy/shared-campaign refusal carries the same message text but is never retried.
    legacy_refusal_calls = 0

    def legacy_refusal(_token: str, _doc: str, _vars: dict[str, Any]) -> dict[str, Any]:
        nonlocal legacy_refusal_calls
        legacy_refusal_calls += 1
        raise api.GraphQLError("Cannot delete catalog: 1 or more legacy campaigns are referencing it.", [""], {})

    monkeypatch.setattr(sec.api, "gql", legacy_refusal)
    with pytest.raises(api.GraphQLError, match="legacy campaigns"):
        sec._delete_catalog_after_sweep("token", "CATALOG#c1")
    assert legacy_refusal_calls == 1

    def hard_failure(_token: str, _doc: str, _vars: dict[str, Any]) -> dict[str, Any]:
        raise api.GraphQLError("FORBIDDEN: not the owner", ["FORBIDDEN"], {})

    monkeypatch.setattr(sec.api, "gql", hard_failure)
    with pytest.raises(api.GraphQLError, match="FORBIDDEN"):
        sec._delete_catalog_after_sweep("token", "CATALOG#c1")


def test_stage6_teardown_sweeps_the_unit_campaign_before_deleting_the_catalog() -> None:
    for teardown in (sec.limits_teardown, sec.preflight_teardown):
        source = inspect.getsource(teardown)
        assert source.index("stage2.fixture_sweep(") < source.index("_delete_catalog_after_sweep("), (
            f"{teardown.__name__} must sweep the lane's Unit Campaign before deleteCatalog"
        )

    walk_source = inspect.getsource(journey.Journey.teardown)
    assert walk_source.index("stage2.fixture_sweep(") < walk_source.index("self._delete_catalog"), (
        "the Stage 6 walk must sweep its Unit Campaign before CATALOG-TEARDOWN-01"
    )
