from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest

from src.handlers import deletion_cascade
from src.utils.errors import AppError, ErrorCode


def test_check_profile_orders_delegates_to_unit_auth_guard() -> None:
    campaigns = [{"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1"}]
    with (
        patch.object(deletion_cascade.unit_auth, "has_active_campaign_join_guard", return_value=True) as mock_guard,
        pytest.raises(AppError) as exc,
    ):
        deletion_cascade._check_profile_orders("PROFILE#p1", campaigns)
    mock_guard.assert_called_once_with("CAMPAIGN#c1")
    assert exc.value.error_code == ErrorCode.CONFLICT

    with (
        patch.object(deletion_cascade.unit_auth, "has_active_campaign_join_guard", return_value=False) as mock_guard,
        patch.object(deletion_cascade, "query_all_items", return_value=[]),
    ):
        deletion_cascade._check_profile_orders("PROFILE#p1", campaigns)
    mock_guard.assert_called_once_with("CAMPAIGN#c1")


def test_check_profile_custody_reconfirms_base_table() -> None:
    stale_row = {"pk": "UC#1", "sk": "CUSTODY#PROFILE#p1#p1", "profileId": "PROFILE#p1", "withScoutQty": 3}
    zero_row = {"pk": "UC#1", "sk": "CUSTODY#PROFILE#p1#p0", "profileId": "PROFILE#p1", "withScoutQty": 0}
    seen_calls: list[dict[str, Any]] = []

    def _get_zero(**kwargs: Any) -> dict[str, Any]:
        seen_calls.append(dict(kwargs))
        return {"Item": {**kwargs["Key"], "withScoutQty": 0}}

    with (
        patch.object(deletion_cascade, "query_all_items", return_value=[zero_row, stale_row]),
        patch.object(deletion_cascade.tables.unit_campaign_ledger, "get_item", side_effect=_get_zero),
    ):
        deletion_cascade._check_profile_custody("PROFILE#p1")
    assert seen_calls == [{"Key": {"pk": "UC#1", "sk": "CUSTODY#PROFILE#p1#p1"}, "ConsistentRead": True}]

    with (
        patch.object(deletion_cascade, "query_all_items", return_value=[stale_row]),
        patch.object(deletion_cascade.tables.unit_campaign_ledger, "get_item", return_value={}),
    ):
        deletion_cascade._check_profile_custody("PROFILE#p1")

    with (
        patch.object(deletion_cascade, "query_all_items", return_value=[stale_row]),
        patch.object(
            deletion_cascade.tables.unit_campaign_ledger,
            "get_item",
            return_value={"Item": {**stale_row, "withScoutQty": 2}},
        ),
        pytest.raises(AppError) as exc,
    ):
        deletion_cascade._check_profile_custody("PROFILE#p1")
    assert exc.value.error_code == ErrorCode.CONFLICT
    assert exc.value.details == {"subcode": "SCOUT_CUSTODY_NONZERO"}
