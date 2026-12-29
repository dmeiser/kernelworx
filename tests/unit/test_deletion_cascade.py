from __future__ import annotations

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
