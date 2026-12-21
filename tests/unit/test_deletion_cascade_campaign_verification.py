from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest

from src.handlers.deletion_cascade import delete_user_campaigns
from src.utils.errors import AppError, ErrorCode

PROFILE_ID = "PROFILE#owner-1"


def _campaign(campaign_id: str) -> Dict[str, Any]:
    return {"profileId": PROFILE_ID, "campaignId": campaign_id}


def _malformed_campaign() -> Dict[str, Any]:
    return {"profileId": PROFILE_ID, "campaignName": "Season 1"}


def _run(query_pages: List[Dict[str, Any]], log: MagicMock) -> Any:
    with (
        patch("src.handlers.deletion_cascade.tables") as mock_tables,
        patch("src.utils.unit_deletion.tables") as mock_unit_tables,
        patch("src.utils.unit_campaign_models.tables") as mock_uc_tables,
        patch("src.utils.show_and_sell_models.tables") as mock_ss_tables,
        patch("src.utils.show_and_sell_finalization_models.tables") as mock_finalization_tables,
        patch("src.handlers.campaign_operations.tables") as mock_campaign_tables,
    ):
        mock_tables.campaigns.query.side_effect = query_pages
        mock_tables.campaigns.meta.client.batch_write_item.return_value = {"UnprocessedItems": {}}
        mock_unit_tables.unit_campaigns.query.return_value = {"Items": []}
        mock_unit_tables.unit_campaigns.scan.return_value = {"Items": []}
        mock_unit_tables.inventory.query.return_value = {"Items": []}
        mock_unit_tables.show_and_sells.scan.return_value = {"Items": []}
        mock_finalization_tables.show_and_sells.query.return_value = {"Items": []}
        mock_finalization_tables.show_and_sells.scan.return_value = {"Items": []}
        mock_uc_tables.unit_campaigns.get_item.return_value = {}
        mock_uc_tables.unit_campaigns.query.return_value = {"Items": []}
        mock_uc_tables.unit_campaigns.scan.return_value = {"Items": []}
        mock_ss_tables.unit_campaigns.query.return_value = {"Items": []}
        mock_campaign_tables.order_fulfillments.query.return_value = {"Items": []}
        result = delete_user_campaigns([{"profileId": PROFILE_ID}], log)
        return result, mock_tables, mock_unit_tables


class TestCampaignDeleteVerification:
    def test_filter_empties_keys_but_rows_remain_fails_verification(self) -> None:
        log = MagicMock()

        with pytest.raises(AppError) as excinfo:
            _run([{"Items": [_malformed_campaign()]}, {"Items": [_malformed_campaign()]}], log)

        assert excinfo.value.error_code == ErrorCode.INTERNAL_ERROR
        assert str(excinfo.value) == "Failed to delete campaign"
        log.error.assert_called_once_with(
            "Campaign still present after delete verification",
            profile_id=PROFILE_ID,
            campaign_id=None,
        )

    def test_skipped_row_fails_verification_even_when_other_campaigns_deleted(self) -> None:
        log = MagicMock()

        with pytest.raises(AppError) as excinfo:
            _run(
                [
                    {"Items": [_campaign("CAMPAIGN#owner-1"), _malformed_campaign()]},
                    {"Items": [_malformed_campaign()]},
                ],
                log,
            )

        assert excinfo.value.error_code == ErrorCode.INTERNAL_ERROR

    def test_persisted_campaign_fails_verification(self) -> None:
        log = MagicMock()

        with pytest.raises(AppError) as excinfo:
            _run([{"Items": [_campaign("CAMPAIGN#owner-1")]}, {"Items": [_campaign("CAMPAIGN#owner-1")]}], log)

        assert excinfo.value.error_code == ErrorCode.INTERNAL_ERROR
        assert str(excinfo.value) == "Failed to delete campaign"
        log.error.assert_called_once_with(
            "Campaign still present after delete verification",
            profile_id=PROFILE_ID,
            campaign_id="CAMPAIGN#owner-1",
        )

    def test_positive_case_deletes_every_campaign_and_reports_count(self) -> None:
        log = MagicMock()

        result, mock_tables, mock_unit_tables = _run(
            [
                {"Items": [_campaign("CAMPAIGN#owner-1"), _campaign("CAMPAIGN#owner-2")]},
                {"Items": []},
            ],
            log,
        )

        assert result == 2
        assert mock_unit_tables.campaigns.delete_item.call_count == 2
        assert [call.kwargs["Key"]["campaignId"] for call in mock_unit_tables.campaigns.delete_item.call_args_list] == [
            "CAMPAIGN#owner-1",
            "CAMPAIGN#owner-2",
        ]
        log.info.assert_any_call("Deleted user campaigns", count=2)

    def test_verification_queries_the_base_table_again_strongly_consistently(self) -> None:
        log = MagicMock()

        _, mock_tables, _ = _run([{"Items": [_campaign("CAMPAIGN#owner-1")]}, {"Items": []}], log)

        assert mock_tables.campaigns.query.call_count == 2
        verification_kwargs = mock_tables.campaigns.query.call_args.kwargs
        assert verification_kwargs["ConsistentRead"] is True
        assert verification_kwargs["KeyConditionExpression"] == "profileId = :pid"
        assert verification_kwargs["ExpressionAttributeValues"] == {":pid": PROFILE_ID}
        assert "IndexName" not in verification_kwargs

    def test_profile_without_campaigns_still_verifies(self) -> None:
        log = MagicMock()

        result, mock_tables, _ = _run([{"Items": []}, {"Items": []}], log)

        assert result == 0
        assert mock_tables.campaigns.meta.client.batch_write_item.call_count == 0
        assert mock_tables.campaigns.query.call_count == 2
        assert mock_tables.campaigns.query.call_args.kwargs["ConsistentRead"] is True


def test_profiles_without_profile_id_skip_preflight() -> None:
    """Malformed profile rows without a profileId are skipped by the preflight loop."""
    from src.handlers import deletion_cascade

    log = MagicMock()
    with (
        patch.object(deletion_cascade, "assert_profile_deletable") as mock_guard,
        patch.object(deletion_cascade, "batch_delete_keys", return_value=0),
    ):
        assert deletion_cascade.delete_user_profiles("user-1", [{"sellerName": "no-id"}], log) == 0
        assert deletion_cascade.delete_user_orders([{"sellerName": "no-id"}], log) == 0
        assert deletion_cascade.delete_user_shares([{"sellerName": "no-id"}], log) == 0
        mock_guard.assert_not_called()

    with (
        patch.object(
            deletion_cascade,
            "get_user_profiles",
            side_effect=[[{"sellerName": "no-id"}], []],
        ),
        patch.object(deletion_cascade, "assert_account_not_final_unit_admin"),
        patch.object(deletion_cascade, "assert_profile_deletable") as mock_guard,
        patch.object(deletion_cascade, "reconcile_account_unit_grants"),
        patch.object(deletion_cascade, "delete_user_orders"),
        patch.object(deletion_cascade, "delete_user_campaigns"),
        patch.object(deletion_cascade, "delete_user_shares"),
        patch.object(deletion_cascade, "delete_invites_for_owned_profiles"),
        patch.object(deletion_cascade, "delete_inbound_shares"),
        patch.object(deletion_cascade, "delete_user_s3_reports"),
        patch.object(deletion_cascade, "delete_user_profiles"),
        patch.object(deletion_cascade, "delete_all_user_qr_codes"),
        patch.object(deletion_cascade.tables.accounts, "delete_item"),
    ):
        deletion_cascade.delete_all_user_data("user-1", log)
        mock_guard.assert_not_called()
