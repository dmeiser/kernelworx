"""Regression tests for Unit-domain reconciliation in account and profile deletion (ARCH-4).

Every refusal test here fails on a tree without the fix: previously account
deletion deleted the accounts row and Cognito user while leaving Unit grants
behind (including a sole admin's last grant), and profile deletion cascaded
through Orders/Campaigns/Profile while an ACTIVE join guard, custody balance,
commitment, or credit row still named the deleted Profile.
"""

from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import boto3
import pytest
from botocore.exceptions import ClientError

from src.handlers.account_operations import delete_my_account
from src.handlers.admin_account_purge import admin_purge_user_account
from src.handlers.admin_user_deletion import admin_delete_user_profiles
from src.handlers.delete_profile_cascade import lambda_handler as delete_profile_handler
from src.utils import (
    inventory_models,
    show_and_sell_finalization_models,
    show_and_sell_models,
    unit_campaign_models,
    unit_models,
)
from src.utils.dynamodb import clear_all_overrides
from src.utils.errors import AppError, ErrorCode
from src.utils.unit_deletion import (
    AccountGrantSnapshot,
    _revoke_non_final_grant,
    assert_account_not_final_unit_admin,
    bare_account_sub,
    list_account_grants,
    reconcile_account_unit_grants,
)

OWNER_SUB = "owner-559"
OTHER_ADMIN_SUB = "other-admin-559"
ADMIN_SUB = "global-admin-559"
UNIT_ID = "UNIT#559001"
UNIT_CAMPAIGN_ID = "uc-559001"
PROFILE_ID = "PROFILE#scout-559"
CAMPAIGN_ID = "CAMPAIGN#scout-559"
NOW = "2026-12-19T00:00:00+00:00"


@pytest.fixture(autouse=True)
def reset_tables() -> None:
    clear_all_overrides()


@pytest.fixture
def unit_tables(dynamodb_table: Any, inventory_table: Any, show_and_sells_table: Any, s3_bucket: Any) -> Any:
    return dynamodb_table


def _table(name: str) -> Any:
    return boto3.resource("dynamodb", region_name="us-east-1").Table(name)


def _seed_account(sub: str) -> None:
    _table("kernelworx-accounts-ue1-dev").put_item(
        Item={"accountId": f"ACCOUNT#{sub}", "email": f"{sub}@example.com", "createdAt": NOW}
    )


def _seed_profile(owner_sub: str = OWNER_SUB, profile_id: str = PROFILE_ID) -> None:
    _table("kernelworx-profiles-v2-ue1-dev").put_item(
        Item={
            "ownerAccountId": f"ACCOUNT#{owner_sub}",
            "profileId": profile_id,
            "sellerName": "Scout 559",
            "createdAt": NOW,
        }
    )


def _seed_campaign(profile_id: str = PROFILE_ID, campaign_id: str = CAMPAIGN_ID) -> None:
    _table("kernelworx-campaigns-v2-ue1-dev").put_item(
        Item={"profileId": profile_id, "campaignId": campaign_id, "campaignName": "Fall 2026", "campaignYear": 2026}
    )


def _seed_unit(admin_subs: List[str], unit_id: str = UNIT_ID, display_name: str | None = "Pack 559") -> None:
    item: Dict[str, Any] = {
        "pk": unit_models.unit_pk(unit_id),
        "sk": unit_models.METADATA_SK,
        "unitId": unit_id,
        "unitType": "Pack",
        "unitNumber": 559,
        "city": "Ann Arbor",
        "state": "MI",
        "adminCount": len(admin_subs),
        "version": 1,
        "createdAt": NOW,
        "updatedAt": NOW,
    }
    if display_name is not None:
        item["displayName"] = display_name
    units = _table("kernelworx-units-ue1-dev")
    units.put_item(Item=item)
    for sub in admin_subs:
        units.put_item(
            Item=unit_models.build_grant_item(
                unit_id=unit_id, account_id=sub, created_by_account_id=admin_subs[0], now_iso=NOW
            )
        )


def _seed_membership(
    status: str = unit_campaign_models.MEMBERSHIP_STATUS_ACTIVE,
    *,
    with_guard: bool = True,
) -> None:
    campaigns = _table("kernelworx-unit-campaigns-ue1-dev")
    campaigns.put_item(
        Item=unit_campaign_models.build_membership_item(
            unit_campaign_id=UNIT_CAMPAIGN_ID,
            unit_id=UNIT_ID,
            campaign_id=CAMPAIGN_ID,
            profile_id=PROFILE_ID,
            joined_by_account_id=OWNER_SUB,
            now_iso=NOW,
            status=status,
        )
    )
    if with_guard:
        campaigns.put_item(
            Item=unit_campaign_models.build_membership_guard_item(
                campaign_id=CAMPAIGN_ID,
                profile_id=PROFILE_ID,
                active_unit_campaign_id=UNIT_CAMPAIGN_ID,
                unit_id=UNIT_ID,
                membership_version=1,
                now_iso=NOW,
            )
        )


def _seed_custody(quantity: int) -> None:
    _table("kernelworx-inventory-ue1-dev").put_item(
        Item={
            "pk": inventory_models.inventory_pk(UNIT_CAMPAIGN_ID),
            "sk": inventory_models.custody_sk("product-1", PROFILE_ID),
            "entityType": inventory_models.CUSTODY_ENTITY_TYPE,
            "unitCampaignId": UNIT_CAMPAIGN_ID,
            "productId": "product-1",
            "profileId": PROFILE_ID,
            inventory_models.WITH_SCOUT_QTY: quantity,
            "version": 1,
        }
    )


def _seed_commitment(status: str = show_and_sell_models.SIGNUP_ACTIVE) -> None:
    _table("kernelworx-unit-campaigns-ue1-dev").put_item(
        Item=show_and_sell_models.build_scout_commitment_item(
            profile_id=PROFILE_ID,
            unit_campaign_id=UNIT_CAMPAIGN_ID,
            show_and_sell_id="sas-559",
            slot_id="slot-1",
            start_at="2026-10-01T18:00:00Z",
            end_at="2026-10-01T20:00:00Z",
            now_iso=NOW,
            version=1,
            status=status,
        )
    )


def _seed_credit() -> None:
    row = show_and_sell_finalization_models.build_credit_row(
        finalization={
            show_and_sell_finalization_models.FINALIZATION_ID_ATTRIBUTE: "fin-1",
            show_and_sell_finalization_models.SHOW_AND_SELL_ID_ATTRIBUTE: "sas-559",
            show_and_sell_finalization_models.UNIT_CAMPAIGN_ID_ATTRIBUTE: UNIT_CAMPAIGN_ID,
        },
        campaign_id=CAMPAIGN_ID,
        profile_id=PROFILE_ID,
        actual_minutes=120,
        base_amount_cents=2500,
        rounding_credit_cents=0,
        created_at=NOW,
        updated_at=NOW,
    )
    _table("kernelworx-show-and-sells-ue1-dev").put_item(Item=row)


def _self_service_event(sub: str = OWNER_SUB) -> Dict[str, Any]:
    return {"identity": {"sub": sub}, "arguments": {}}


def _admin_event(target_sub: str, profile_ids: List[str] | None = None) -> Dict[str, Any]:
    return {
        "identity": {"sub": ADMIN_SUB, "claims": {"cognito:groups": ["ADMIN"], "mfa": True}},
        "arguments": {"accountId": target_sub, "profileIds": profile_ids or []},
    }


def _mock_cognito() -> MagicMock:
    cognito = MagicMock()
    cognito.list_users.return_value = {
        "Users": [{"Username": "cognito-user", "Attributes": [{"Name": "email", "Value": "a@b.c"}]}]
    }
    return cognito


def test_self_service_deletion_refuses_sole_unit_admin(unit_tables: Any, monkeypatch: Any) -> None:
    """Deleting the last Unit admin's account is refused before any row or Cognito user is removed."""
    monkeypatch.setenv("USER_POOL_ID", "pool-559")
    _seed_account(OWNER_SUB)
    _seed_profile()
    _seed_unit([OWNER_SUB])
    cognito = _mock_cognito()

    with patch("src.handlers.account_operations.get_cognito_client", return_value=cognito):
        result = delete_my_account(_self_service_event(), None)

    assert result["__isError"] is True
    assert result["errorCode"] == ErrorCode.CONFLICT
    assert "last admin" in result["message"]
    assert "Pack 559" in result["message"]
    assert "Item" in _table("kernelworx-accounts-ue1-dev").get_item(Key={"accountId": f"ACCOUNT#{OWNER_SUB}"})
    assert "Item" in _table("kernelworx-profiles-v2-ue1-dev").get_item(
        Key={"ownerAccountId": f"ACCOUNT#{OWNER_SUB}", "profileId": PROFILE_ID}
    )
    assert _table("kernelworx-units-ue1-dev").get_item(Key=unit_models.grant_key(UNIT_ID, OWNER_SUB))["Item"]
    cognito.admin_delete_user.assert_not_called()


def test_admin_purge_refuses_sole_unit_admin(unit_tables: Any, monkeypatch: Any) -> None:
    """The admin purge path enforces the same final-admin invariant."""
    monkeypatch.setenv("USER_POOL_ID", "pool-559")
    _seed_account(OWNER_SUB)
    _seed_unit([OWNER_SUB], display_name=None)
    cognito = _mock_cognito()

    with patch("src.handlers.admin_account_purge.get_cognito_client", return_value=cognito):
        result = admin_purge_user_account(_admin_event(OWNER_SUB), None)

    assert result["__isError"] is True
    assert result["errorCode"] == ErrorCode.CONFLICT
    assert "Pack 559" in result["message"]
    assert "Item" in _table("kernelworx-accounts-ue1-dev").get_item(Key={"accountId": f"ACCOUNT#{OWNER_SUB}"})
    cognito.admin_delete_user.assert_not_called()


def test_co_admin_self_service_deletion_revokes_grant_atomically(unit_tables: Any, monkeypatch: Any) -> None:
    """A co-admin's account deletion revokes their grant and decrements adminCount, leaving the Unit intact."""
    monkeypatch.setenv("USER_POOL_ID", "pool-559")
    _seed_account(OWNER_SUB)
    _seed_profile()
    _seed_unit([OWNER_SUB, OTHER_ADMIN_SUB])

    with patch("src.handlers.account_operations.get_cognito_client", return_value=_mock_cognito()):
        result = delete_my_account(_self_service_event(), None)

    assert result is True
    units = _table("kernelworx-units-ue1-dev")
    assert "Item" not in units.get_item(Key=unit_models.grant_key(UNIT_ID, OWNER_SUB))
    assert "Item" in units.get_item(Key=unit_models.grant_key(UNIT_ID, OTHER_ADMIN_SUB))
    metadata = units.get_item(Key=unit_models.unit_metadata_key(UNIT_ID))["Item"]
    assert int(metadata["adminCount"]) == 1
    assert int(metadata["version"]) == 2


def test_co_admin_admin_purge_revokes_grant_atomically(unit_tables: Any, monkeypatch: Any) -> None:
    """The admin purge reconciles a co-admin's grants before deleting the account record."""
    monkeypatch.setenv("USER_POOL_ID", "pool-559")
    _seed_account(OWNER_SUB)
    _seed_unit([OWNER_SUB, OTHER_ADMIN_SUB])

    with patch("src.handlers.admin_account_purge.get_cognito_client", return_value=_mock_cognito()):
        result = admin_purge_user_account(_admin_event(OWNER_SUB), None)

    assert result is True
    units = _table("kernelworx-units-ue1-dev")
    assert "Item" not in units.get_item(Key=unit_models.grant_key(UNIT_ID, OWNER_SUB))
    assert int(units.get_item(Key=unit_models.unit_metadata_key(UNIT_ID))["Item"]["adminCount"]) == 1


def test_profile_deletion_refuses_active_join_guard_and_membership(unit_tables: Any) -> None:
    """A joined Scout Campaign cannot be hard-deleted out from under its ACTIVE membership guard."""
    _seed_profile()
    _seed_campaign()
    _seed_membership(unit_campaign_models.MEMBERSHIP_STATUS_ACTIVE, with_guard=True)

    result = delete_profile_handler({"identity": {"sub": OWNER_SUB}, "arguments": {"profileId": PROFILE_ID}}, None)

    assert result["__isError"] is True
    assert result["errorCode"] == ErrorCode.CONFLICT
    assert "joined to a Unit Campaign" in result["message"]
    assert "Item" in _table("kernelworx-campaigns-v2-ue1-dev").get_item(
        Key={"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID}
    )


def test_profile_deletion_refuses_active_membership_when_guard_absent(unit_tables: Any) -> None:
    """Even if the guard row was already cleaned up, an ACTIVE roster row still blocks profile deletion."""
    _seed_profile()
    _seed_campaign()
    _seed_membership(unit_campaign_models.MEMBERSHIP_STATUS_ACTIVE, with_guard=False)

    result = delete_profile_handler({"identity": {"sub": OWNER_SUB}, "arguments": {"profileId": PROFILE_ID}}, None)

    assert result["__isError"] is True
    assert result["errorCode"] == ErrorCode.CONFLICT
    assert "ACTIVE membership" in result["message"]


def test_profile_deletion_refuses_outstanding_custody(unit_tables: Any) -> None:
    """With-Scout stock must be returned or sold before the Scout's Profile can be deleted."""
    _seed_profile()
    _seed_campaign()
    _seed_membership(unit_campaign_models.MEMBERSHIP_STATUS_REMOVED, with_guard=False)
    _seed_custody(3)

    with patch("src.utils.unit_deletion._list_profile_memberships", return_value=[]):
        result = delete_profile_handler({"identity": {"sub": OWNER_SUB}, "arguments": {"profileId": PROFILE_ID}}, None)

    assert result["__isError"] is True
    assert result["errorCode"] == ErrorCode.CONFLICT
    assert "holds 3 unit(s)" in result["message"]


def test_profile_deletion_refuses_active_commitment(unit_tables: Any) -> None:
    """An ACTIVE Show & Sell signup blocks hard profile deletion."""
    _seed_profile()
    _seed_campaign()
    _seed_membership(unit_campaign_models.MEMBERSHIP_STATUS_REMOVED, with_guard=False)
    _seed_commitment(show_and_sell_models.SIGNUP_ACTIVE)

    with patch("src.utils.unit_deletion._list_profile_memberships", return_value=[]):
        result = delete_profile_handler({"identity": {"sub": OWNER_SUB}, "arguments": {"profileId": PROFILE_ID}}, None)

    assert result["__isError"] is True
    assert result["errorCode"] == ErrorCode.CONFLICT
    assert "active Show & Sell signup" in result["message"]


def test_profile_deletion_refuses_finalized_credit(unit_tables: Any) -> None:
    """Finalized credit history keeps its Scout identity and blocks hard profile deletion."""
    _seed_profile()
    _seed_campaign()
    _seed_membership(unit_campaign_models.MEMBERSHIP_STATUS_REMOVED, with_guard=False)
    _seed_credit()

    with patch("src.utils.unit_deletion._list_profile_memberships", return_value=[]):
        result = delete_profile_handler({"identity": {"sub": OWNER_SUB}, "arguments": {"profileId": PROFILE_ID}}, None)

    assert result["__isError"] is True
    assert result["errorCode"] == ErrorCode.CONFLICT
    assert "finalized Show & Sell credit" in result["message"]


@pytest.mark.parametrize("dependency", ["custody", "credit"])
def test_profile_deletion_checks_custody_and_credit_on_legacy_campaigns(unit_tables: Any, dependency: str) -> None:
    """Custody and credit checks run even when no roster membership rows exist."""
    _seed_profile()
    _seed_campaign()
    if dependency == "custody":
        _seed_custody(2)
    else:
        _seed_credit()

    result = delete_profile_handler({"identity": {"sub": OWNER_SUB}, "arguments": {"profileId": PROFILE_ID}}, None)

    assert result["__isError"] is True
    assert result["errorCode"] == ErrorCode.CONFLICT
    expected = "holds 2 unit(s)" if dependency == "custody" else "finalized Show & Sell credit"
    assert expected in result["message"]


def test_profile_deletion_refuses_removed_membership_to_preserve_roster_names(unit_tables: Any) -> None:
    """REMOVED roster history must keep resolving the Scout and Campaign names after a refused delete."""
    _seed_unit([OWNER_SUB, OTHER_ADMIN_SUB])
    _table("kernelworx-unit-campaigns-ue1-dev").put_item(
        Item={
            "pk": unit_campaign_models.unit_campaign_pk(UNIT_CAMPAIGN_ID),
            "sk": "METADATA",
            "unitCampaignId": UNIT_CAMPAIGN_ID,
            "unitId": UNIT_ID,
            "campaignName": "Fall Popcorn",
        }
    )
    _seed_profile()
    _seed_campaign()
    _seed_membership(unit_campaign_models.MEMBERSHIP_STATUS_REMOVED, with_guard=False)
    _seed_custody(0)
    _seed_commitment(show_and_sell_models.SIGNUP_CANCELLED)

    before = unit_campaign_models.roster_display([{"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID}])[PROFILE_ID]
    assert before["scoutName"] == "Scout 559"
    assert before["campaignName"] == "Fall 2026"

    result = delete_profile_handler({"identity": {"sub": OWNER_SUB}, "arguments": {"profileId": PROFILE_ID}}, None)

    assert result["__isError"] is True
    assert result["errorCode"] == ErrorCode.CONFLICT
    assert "roster history" in result["message"]
    assert "Item" in _table("kernelworx-profiles-v2-ue1-dev").get_item(
        Key={"ownerAccountId": f"ACCOUNT#{OWNER_SUB}", "profileId": PROFILE_ID}
    )
    assert "Item" in _table("kernelworx-campaigns-v2-ue1-dev").get_item(
        Key={"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID}
    )
    after = unit_campaign_models.roster_display([{"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID}])[PROFILE_ID]
    assert after["scoutName"] == "Scout 559"
    assert after["campaignName"] == "Fall 2026"


def test_profile_deletion_allows_unjoined_profile_with_zero_custody_and_cancelled_signup(unit_tables: Any) -> None:
    """A Profile with no roster history, zero custody, and only a cancelled signup can be deleted."""
    _seed_profile()
    _seed_campaign()
    _seed_custody(0)
    _seed_commitment(show_and_sell_models.SIGNUP_CANCELLED)

    result = delete_profile_handler({"identity": {"sub": OWNER_SUB}, "arguments": {"profileId": PROFILE_ID}}, None)

    assert result is True
    assert "Item" not in _table("kernelworx-profiles-v2-ue1-dev").get_item(
        Key={"ownerAccountId": f"ACCOUNT#{OWNER_SUB}", "profileId": PROFILE_ID}
    )


def test_committed_grant_missing_from_gsi_still_blocks_sole_admin_deletion(unit_tables: Any, monkeypatch: Any) -> None:
    """Discovery reads the base table consistently, so GSI propagation lag cannot hide a sole-admin grant."""
    monkeypatch.setenv("USER_POOL_ID", "pool-559")
    _seed_account(OWNER_SUB)
    _seed_profile()
    _seed_unit([OWNER_SUB])
    cognito = _mock_cognito()

    with (
        patch("src.handlers.account_operations.get_cognito_client", return_value=cognito),
        patch("src.utils.unit_deletion.unit_auth.list_unit_ids_for_account", return_value=[]),
    ):
        result = delete_my_account(_self_service_event(), None)

    assert result["__isError"] is True
    assert result["errorCode"] == ErrorCode.CONFLICT
    assert "Item" in _table("kernelworx-accounts-ue1-dev").get_item(Key={"accountId": f"ACCOUNT#{OWNER_SUB}"})
    assert "Item" in _table("kernelworx-units-ue1-dev").get_item(Key=unit_models.grant_key(UNIT_ID, OWNER_SUB))
    cognito.admin_delete_user.assert_not_called()


def test_grant_committed_during_revocation_is_caught_on_second_pass(unit_tables: Any) -> None:
    """A co-admin grant added while the first pass revokes is revoked before deletion proceeds."""
    _seed_unit([OWNER_SUB, OTHER_ADMIN_SUB])
    original_revoke = _revoke_non_final_grant
    injected = False

    def _revoke_then_add(snapshot: AccountGrantSnapshot) -> None:
        nonlocal injected
        original_revoke(snapshot)
        if not injected:
            injected = True
            _seed_unit([OWNER_SUB, OTHER_ADMIN_SUB], unit_id="UNIT#late-559")

    with patch("src.utils.unit_deletion._revoke_non_final_grant", side_effect=_revoke_then_add):
        reconcile_account_unit_grants(OWNER_SUB)

    assert list_account_grants(OWNER_SUB) == []


def test_revoke_grant_race_tolerates_already_removed_grant() -> None:
    """A transaction cancelled because a concurrent revocation already removed the grant converges cleanly."""
    snapshot = AccountGrantSnapshot(
        unit_id=UNIT_ID,
        unit={"version": 1, "adminCount": 2},
        grant={"accountId": OWNER_SUB},
        grant_count=2,
    )
    cancel_error = ClientError(
        {"Error": {"Code": "TransactionCanceledException", "Message": "cancelled"}, "CancellationReasons": [{}]},
        "TransactWriteItems",
    )
    with (
        patch("src.utils.unit_deletion.get_dynamodb_client") as mock_client,
        patch("src.utils.unit_deletion.unit_auth.read_grant", return_value=None),
    ):
        mock_client.return_value.transact_write_items.side_effect = cancel_error
        _revoke_non_final_grant(snapshot)


def test_revoke_grant_race_refuses_when_account_became_final_admin() -> None:
    """A lost revocation race that leaves the Account as sole admin refuses account deletion."""
    snapshot = AccountGrantSnapshot(
        unit_id=UNIT_ID,
        unit={"version": 1, "adminCount": 2, "unitType": "Pack", "unitNumber": 559},
        grant={"accountId": OWNER_SUB},
        grant_count=2,
    )
    cancel_error = ClientError(
        {"Error": {"Code": "TransactionCanceledException", "Message": "cancelled"}, "CancellationReasons": [{}]},
        "TransactWriteItems",
    )
    with (
        patch("src.utils.unit_deletion.get_dynamodb_client") as mock_client,
        patch("src.utils.unit_deletion.unit_auth.read_grant", return_value=snapshot.grant),
        patch(
            "src.utils.unit_deletion.unit_models.read_unit",
            return_value={"adminCount": 1, "unitType": "Pack", "unitNumber": 559},
        ),
        patch("src.utils.unit_deletion.unit_auth.list_unit_grants", return_value=[snapshot.grant]),
    ):
        mock_client.return_value.transact_write_items.side_effect = cancel_error
        with pytest.raises(AppError) as exc_info:
            _revoke_non_final_grant(snapshot)
    assert exc_info.value.error_code == ErrorCode.CONFLICT


def test_revoke_grant_race_surfaces_other_transaction_failures() -> None:
    """A non-race transaction failure is classified rather than swallowed."""
    snapshot = AccountGrantSnapshot(
        unit_id=UNIT_ID,
        unit={"version": 1, "adminCount": 3},
        grant={"accountId": OWNER_SUB},
        grant_count=2,
    )
    busy = ClientError(
        {"Error": {"Code": "TransactionInProgressException", "Message": "in flight"}}, "TransactWriteItems"
    )
    with (
        patch("src.utils.unit_deletion.get_dynamodb_client") as mock_client,
        patch("src.utils.unit_deletion.unit_auth.read_grant", return_value=snapshot.grant),
        patch("src.utils.unit_deletion.unit_models.read_unit", return_value={"adminCount": 3}),
        patch(
            "src.utils.unit_deletion.unit_auth.list_unit_grants",
            return_value=[snapshot.grant, {"accountId": OTHER_ADMIN_SUB}],
        ),
    ):
        mock_client.return_value.transact_write_items.side_effect = busy
        with pytest.raises(AppError) as exc_info:
            _revoke_non_final_grant(snapshot)
    assert exc_info.value.error_code == ErrorCode.RESOURCE_BUSY


def test_revoke_grant_race_with_vanished_unit_surfaces_classified_error() -> None:
    """If the Unit metadata itself is gone on re-read, the original transaction error is classified."""
    snapshot = AccountGrantSnapshot(
        unit_id=UNIT_ID,
        unit={"version": 1, "adminCount": 2},
        grant={"accountId": OWNER_SUB},
        grant_count=2,
    )
    busy = ClientError({"Error": {"Code": "TransactionInProgressException", "Message": "busy"}}, "TransactWriteItems")
    with (
        patch("src.utils.unit_deletion.get_dynamodb_client") as mock_client,
        patch("src.utils.unit_deletion.unit_auth.read_grant", return_value=snapshot.grant),
        patch("src.utils.unit_deletion.unit_models.read_unit", return_value=None),
    ):
        mock_client.return_value.transact_write_items.side_effect = busy
        with pytest.raises(AppError) as exc_info:
            _revoke_non_final_grant(snapshot)
    assert exc_info.value.error_code == ErrorCode.RESOURCE_BUSY


def test_bare_account_sub_and_missing_unit_id_rows(unit_tables: Any) -> None:
    """The ACCOUNT# prefix is stripped, and membership rows without unitCampaignId are ignored."""
    from src.utils.unit_deletion import assert_profile_deletable

    assert bare_account_sub("ACCOUNT#abc") == "abc"
    assert bare_account_sub("abc") == "abc"
    _seed_profile()
    _seed_campaign()
    _table("kernelworx-unit-campaigns-ue1-dev").put_item(
        Item={
            "pk": f"SCOUT_CAMPAIGN#{CAMPAIGN_ID}",
            "sk": "MEMBERSHIP_GUARD",
            "campaignId": CAMPAIGN_ID,
            "profileId": PROFILE_ID,
        }
    )
    assert_profile_deletable(PROFILE_ID, [{"profileId": PROFILE_ID}])
    with (
        patch(
            "src.utils.unit_deletion.unit_campaign_models.list_memberships_for_campaign",
            return_value=[{"profileId": PROFILE_ID}],
        ),
        patch(
            "src.utils.unit_deletion._list_profile_memberships",
            return_value=[{"profileId": PROFILE_ID}],
        ),
    ):
        assert_profile_deletable(PROFILE_ID, [{"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID}])
        assert_profile_deletable(PROFILE_ID, [{"profileId": PROFILE_ID}])
    result = delete_profile_handler({"identity": {"sub": OWNER_SUB}, "arguments": {"profileId": PROFILE_ID}}, None)
    assert result is True


def test_multi_unit_deletion_refuses_before_revoking_any_grant(unit_tables: Any) -> None:
    """Being final admin of one Unit refuses the whole deletion without revoking grants on other Units."""
    _seed_unit([OWNER_SUB], unit_id="UNIT#sole-559")
    _seed_unit([OWNER_SUB, OTHER_ADMIN_SUB], unit_id="UNIT#shared-559")

    with pytest.raises(AppError) as exc_info:
        reconcile_account_unit_grants(OWNER_SUB)

    assert exc_info.value.error_code == ErrorCode.CONFLICT
    units = _table("kernelworx-units-ue1-dev")
    assert "Item" in units.get_item(Key=unit_models.grant_key("UNIT#shared-559", OWNER_SUB))
    assert int(units.get_item(Key=unit_models.unit_metadata_key("UNIT#shared-559"))["Item"]["adminCount"]) == 2


def test_join_landing_before_campaign_delete_preserves_orders_and_profile(unit_tables: Any) -> None:
    """A join that commits after preflight trips the conditional campaign delete and stops the cascade."""
    _seed_profile()
    _seed_campaign()
    _table("kernelworx-orders-v2-ue1-dev").put_item(
        Item={"campaignId": CAMPAIGN_ID, "orderId": "ORDER#race-1", "profileId": PROFILE_ID, "orderTotal": 100}
    )

    def _join_after_preflight(profile_id: str, campaigns: Any) -> None:
        # Mirror unit_campaign_models.campaign_latest_link_action, which the join
        # transaction writes on the Scout Campaign row alongside the roster guard.
        _table("kernelworx-campaigns-v2-ue1-dev").update_item(
            Key={"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID},
            UpdateExpression="SET unitId = :u, unitCampaignId = :uc",
            ExpressionAttributeValues={":u": UNIT_ID, ":uc": UNIT_CAMPAIGN_ID},
        )

    from src.handlers.deletion_cascade import delete_user_campaigns

    with (
        patch("src.handlers.deletion_cascade.assert_profile_deletable", side_effect=_join_after_preflight),
        pytest.raises(AppError) as exc_info,
    ):
        delete_user_campaigns([{"profileId": PROFILE_ID}], MagicMock())

    assert exc_info.value.error_code == ErrorCode.CONFLICT
    assert "joined a Unit Campaign while deletion was in progress" in str(exc_info.value)
    assert "Item" in _table("kernelworx-orders-v2-ue1-dev").get_item(
        Key={"campaignId": CAMPAIGN_ID, "orderId": "ORDER#race-1"}
    )
    assert "Item" in _table("kernelworx-campaigns-v2-ue1-dev").get_item(
        Key={"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID}
    )
    assert "Item" in _table("kernelworx-profiles-v2-ue1-dev").get_item(
        Key={"ownerAccountId": f"ACCOUNT#{OWNER_SUB}", "profileId": PROFILE_ID}
    )


def test_admin_purge_verifies_profiles_before_revoking_grants(unit_tables: Any, monkeypatch: Any) -> None:
    """When any profile still exists, purge refuses without revoking a co-admin grant."""
    monkeypatch.setenv("USER_POOL_ID", "pool-559")
    _seed_account(OWNER_SUB)
    _seed_profile()
    _seed_unit([OWNER_SUB, OTHER_ADMIN_SUB])

    with patch("src.handlers.admin_account_purge.get_cognito_client", return_value=_mock_cognito()):
        result = admin_purge_user_account(_admin_event(OWNER_SUB, profile_ids=[PROFILE_ID]), None)

    assert result["__isError"] is True
    assert result["errorCode"] == ErrorCode.CONFLICT
    units = _table("kernelworx-units-ue1-dev")
    assert "Item" in units.get_item(Key=unit_models.grant_key(UNIT_ID, OWNER_SUB))
    assert int(units.get_item(Key=unit_models.unit_metadata_key(UNIT_ID))["Item"]["adminCount"]) == 2


def test_standalone_admin_delete_profiles_enforces_unit_guard(unit_tables: Any) -> None:
    """The adminDeleteUserProfiles entry point refuses before batch-deleting a Unit-bound profile."""
    _seed_profile()
    _seed_campaign()
    _seed_membership(unit_campaign_models.MEMBERSHIP_STATUS_ACTIVE, with_guard=True)

    result = admin_delete_user_profiles(_admin_event(OWNER_SUB), None)

    assert result["__isError"] is True
    assert result["errorCode"] == ErrorCode.CONFLICT
    assert "Item" in _table("kernelworx-profiles-v2-ue1-dev").get_item(
        Key={"ownerAccountId": f"ACCOUNT#{OWNER_SUB}", "profileId": PROFILE_ID}
    )


def test_scan_and_convergence_edge_branches(unit_tables: Any) -> None:
    """Rows missing unitId or vanished metadata are skipped; non-converging grant writes refuse."""
    from src.utils.unit_deletion import _assert_no_credit_history, delete_unjoined_campaign_rows

    with (
        patch("src.utils.unit_deletion.scan_all_items", return_value=[{"sk": "METADATA"}, {"unitId": "UNIT#gone"}]),
        patch("src.utils.unit_deletion.unit_auth.read_grant", return_value={"accountId": OWNER_SUB}),
        patch("src.utils.unit_deletion.unit_models.read_unit", return_value=None),
    ):
        assert list_account_grants(OWNER_SUB) == []

    snapshot = AccountGrantSnapshot(
        unit_id=UNIT_ID, unit={"adminCount": 2}, grant={"accountId": OWNER_SUB}, grant_count=2
    )
    with (
        patch("src.utils.unit_deletion.list_account_grants", side_effect=[[snapshot], [snapshot], [snapshot]]),
        patch("src.utils.unit_deletion._revoke_non_final_grant"),
        pytest.raises(AppError) as exc_info,
    ):
        reconcile_account_unit_grants(OWNER_SUB)
    assert "Unit access changed" in str(exc_info.value)

    _assert_no_credit_history([{"profileId": PROFILE_ID}])

    validation_error = ClientError({"Error": {"Code": "ValidationException", "Message": "bad key"}}, "DeleteItem")
    with (
        patch("src.utils.unit_deletion.tables.campaigns.delete_item", side_effect=validation_error),
        pytest.raises(ClientError),
    ):
        delete_unjoined_campaign_rows(PROFILE_ID, [{"campaignId": CAMPAIGN_ID}])

    throttled_error = ClientError(
        {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "slow"}}, "DeleteItem"
    )
    with (
        patch("src.utils.unit_deletion.tables.campaigns.delete_item", side_effect=throttled_error),
        pytest.raises(AppError) as busy_info,
    ):
        delete_unjoined_campaign_rows(PROFILE_ID, [{"campaignId": CAMPAIGN_ID}])
    assert busy_info.value.error_code == ErrorCode.RESOURCE_BUSY


def test_claim_campaign_error_mapping_and_direct_delete_refusal(unit_tables: Any) -> None:
    """claim_unjoined_campaign_rows maps throttling/validation errors and skips id-less rows."""
    from src.utils.unit_deletion import claim_unjoined_campaign_rows, delete_unjoined_campaign_rows

    _seed_profile()
    _seed_campaign()
    assert claim_unjoined_campaign_rows(PROFILE_ID, [{"campaignName": "no-id"}]) == 0
    assert delete_unjoined_campaign_rows(PROFILE_ID, [{"campaignName": "no-id"}]) == 0

    validation_error = ClientError({"Error": {"Code": "ValidationException", "Message": "bad key"}}, "UpdateItem")
    with (
        patch("src.utils.unit_deletion.tables.campaigns.update_item", side_effect=validation_error),
        pytest.raises(ClientError),
    ):
        claim_unjoined_campaign_rows(PROFILE_ID, [{"campaignId": CAMPAIGN_ID}])

    throttled_error = ClientError(
        {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "slow"}}, "UpdateItem"
    )
    with (
        patch("src.utils.unit_deletion.tables.campaigns.update_item", side_effect=throttled_error),
        pytest.raises(AppError) as busy_info,
    ):
        claim_unjoined_campaign_rows(PROFILE_ID, [{"campaignId": CAMPAIGN_ID}])
    assert busy_info.value.error_code == ErrorCode.RESOURCE_BUSY

    # A link written directly (without passing the claim) is still refused by the delete condition.
    _commit_unit_link_after_preflight(PROFILE_ID, [])
    with pytest.raises(AppError) as conflict_info:
        delete_unjoined_campaign_rows(PROFILE_ID, [{"campaignId": CAMPAIGN_ID}])
    assert conflict_info.value.error_code == ErrorCode.CONFLICT


def test_authoritative_credit_scan_and_zero_custody_paths(unit_tables: Any) -> None:
    """The consistent credit scan catches rows missing from the index; zero custody passes."""
    from src.utils.unit_deletion import assert_profile_deletable

    _seed_profile()
    _seed_campaign()
    _seed_membership(unit_campaign_models.MEMBERSHIP_STATUS_REMOVED, with_guard=False)
    _seed_custody(0)
    _seed_credit()
    with (
        patch("src.utils.unit_deletion._list_profile_memberships", return_value=[]),
        patch("src.utils.unit_deletion.show_and_sell_finalization_models.campaign_credit_rows", return_value=[]),
        pytest.raises(AppError) as exc_info,
    ):
        assert_profile_deletable(PROFILE_ID, [{"campaignId": CAMPAIGN_ID}])
    assert "finalized Show & Sell credit" in str(exc_info.value)

    _table("kernelworx-show-and-sells-ue1-dev").delete_item(
        Key={
            "pk": show_and_sell_finalization_models.show_and_sell_pk("sas-559"),
            "sk": show_and_sell_finalization_models.credit_sk("fin-1", PROFILE_ID),
        }
    )
    with (
        patch("src.utils.unit_deletion._list_profile_memberships", return_value=[]),
        patch("src.utils.unit_deletion.show_and_sell_finalization_models.campaign_credit_rows", return_value=[]),
    ):
        assert_profile_deletable(PROFILE_ID, [{"campaignId": CAMPAIGN_ID}])


def test_assert_account_not_final_unit_admin_checks_every_grant(unit_tables: Any) -> None:
    """The standalone preflight used by admin per-entity deletion refuses sole-admin Units."""
    _seed_unit([OWNER_SUB, OTHER_ADMIN_SUB])
    assert_account_not_final_unit_admin(OWNER_SUB)

    _table("kernelworx-units-ue1-dev").update_item(
        Key={"pk": f"UNIT#{UNIT_ID}", "sk": "METADATA"},
        UpdateExpression="SET #count = :one",
        ExpressionAttributeNames={"#count": "adminCount"},
        ExpressionAttributeValues={":one": 1},
    )
    with pytest.raises(AppError) as exc_info:
        assert_account_not_final_unit_admin(OWNER_SUB)
    assert exc_info.value.error_code == ErrorCode.CONFLICT


@pytest.mark.parametrize("entity", ["orders", "shares"])
def test_admin_delete_orders_and_shares_refuse_unit_bound_profile_before_writes(unit_tables: Any, entity: str) -> None:
    """Admin per-entity order/share deletion refuses a Unit-bound Profile without deleting rows."""
    from src.handlers.admin_user_deletion import admin_delete_user_orders, admin_delete_user_shares

    _seed_account(OWNER_SUB)
    _seed_unit([OWNER_SUB, OTHER_ADMIN_SUB])
    _seed_profile()
    _seed_campaign()
    _seed_membership(unit_campaign_models.MEMBERSHIP_STATUS_REMOVED, with_guard=False)
    orders = _table("kernelworx-orders-v2-ue1-dev")
    shares = _table("kernelworx-shares-ue1-dev")
    orders.put_item(Item={"campaignId": CAMPAIGN_ID, "orderId": "ORDER#keep-1", "profileId": PROFILE_ID})
    shares.put_item(
        Item={"profileId": PROFILE_ID, "targetAccountId": f"ACCOUNT#{OTHER_ADMIN_SUB}", "permissions": ["READ"]}
    )

    handler = admin_delete_user_orders if entity == "orders" else admin_delete_user_shares
    result = handler(_admin_event(OWNER_SUB), None)

    assert result["__isError"] is True
    assert result["errorCode"] == ErrorCode.CONFLICT
    assert "Item" in orders.get_item(Key={"campaignId": CAMPAIGN_ID, "orderId": "ORDER#keep-1"})
    assert "Item" in shares.get_item(Key={"profileId": PROFILE_ID, "targetAccountId": f"ACCOUNT#{OTHER_ADMIN_SUB}"})


def _commit_unit_link_after_preflight(profile_id: str, campaigns: Any) -> None:
    """Simulate a concurrent join committing after the preflight read."""
    _table("kernelworx-campaigns-v2-ue1-dev").update_item(
        Key={"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID},
        UpdateExpression="SET unitId = :u, unitCampaignId = :uc",
        ExpressionAttributeValues={":u": UNIT_ID, ":uc": UNIT_CAMPAIGN_ID},
    )


def test_join_during_profile_cascade_preserves_orders_s3_and_profile(unit_tables: Any) -> None:
    """A join landing after preflight aborts delete_profile_cascade before Orders or S3 cleanup."""
    import src.handlers.delete_profile_cascade as profile_cascade

    _seed_profile()
    _seed_campaign()
    orders = _table("kernelworx-orders-v2-ue1-dev")
    orders.put_item(Item={"campaignId": CAMPAIGN_ID, "orderId": "ORDER#race-1", "profileId": PROFILE_ID})

    real_guard = profile_cascade.assert_profile_deletable

    def join_after_guard(profile_id: str, campaigns: Any) -> None:
        real_guard(profile_id, campaigns)
        _commit_unit_link_after_preflight(profile_id, campaigns)

    with (
        patch.object(profile_cascade, "assert_profile_deletable", side_effect=join_after_guard),
        patch.object(profile_cascade, "_delete_s3_reports") as mock_s3,
    ):
        result = delete_profile_handler({"identity": {"sub": OWNER_SUB}, "arguments": {"profileId": PROFILE_ID}}, None)

    assert result["__isError"] is True
    assert result["errorCode"] == ErrorCode.CONFLICT
    mock_s3.assert_not_called()
    assert "Item" in orders.get_item(Key={"campaignId": CAMPAIGN_ID, "orderId": "ORDER#race-1"})
    assert "Item" in _table("kernelworx-campaigns-v2-ue1-dev").get_item(
        Key={"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID}
    )
    assert "Item" in _table("kernelworx-profiles-v2-ue1-dev").get_item(
        Key={"ownerAccountId": f"ACCOUNT#{OWNER_SUB}", "profileId": PROFILE_ID}
    )


def test_join_during_account_deletion_preserves_orders_campaign_and_co_admin_grant(unit_tables: Any) -> None:
    """A join landing after preflight aborts delete_all_user_data before Orders, S3, or grant revocation."""
    import src.handlers.deletion_cascade as account_cascade

    _seed_account(OWNER_SUB)
    _seed_unit([OWNER_SUB, OTHER_ADMIN_SUB])
    _seed_profile()
    _seed_campaign()
    orders = _table("kernelworx-orders-v2-ue1-dev")
    orders.put_item(Item={"campaignId": CAMPAIGN_ID, "orderId": "ORDER#race-2", "profileId": PROFILE_ID})

    real_guard = account_cascade.assert_profile_deletable

    def join_after_guard(profile_id: str, campaigns: Any) -> None:
        real_guard(profile_id, campaigns)
        _commit_unit_link_after_preflight(profile_id, campaigns)

    with (
        patch.object(account_cascade, "assert_profile_deletable", side_effect=join_after_guard),
        patch.object(account_cascade, "delete_user_s3_reports") as mock_s3,
        pytest.raises(AppError) as exc_info,
    ):
        account_cascade.delete_all_user_data(OWNER_SUB, MagicMock())

    assert exc_info.value.error_code == ErrorCode.CONFLICT
    mock_s3.assert_not_called()
    assert "Item" in orders.get_item(Key={"campaignId": CAMPAIGN_ID, "orderId": "ORDER#race-2"})
    assert "Item" in _table("kernelworx-campaigns-v2-ue1-dev").get_item(
        Key={"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID}
    )
    assert "Item" in _table("kernelworx-profiles-v2-ue1-dev").get_item(
        Key={"ownerAccountId": f"ACCOUNT#{OWNER_SUB}", "profileId": PROFILE_ID}
    )
    units = _table("kernelworx-units-ue1-dev")
    assert "Item" in units.get_item(Key=unit_models.grant_key(UNIT_ID, OWNER_SUB))
    assert int(units.get_item(Key=unit_models.unit_metadata_key(UNIT_ID))["Item"]["adminCount"]) == 2
    assert "Item" in _table("kernelworx-accounts-ue1-dev").get_item(Key={"accountId": f"ACCOUNT#{OWNER_SUB}"})


def test_claim_skips_missing_row_and_rolls_back_partial_claims(unit_tables: Any) -> None:
    """Missing rows are not resurrected as stubs; a later conflict rolls back earlier claims."""
    from src.utils.unit_deletion import claim_unjoined_campaign_rows, release_unjoined_campaign_rows

    _seed_profile()
    _seed_campaign(campaign_id="CAMPAIGN#a")
    _seed_campaign(campaign_id="CAMPAIGN#b")
    campaigns = _table("kernelworx-campaigns-v2-ue1-dev")
    campaigns.update_item(
        Key={"profileId": PROFILE_ID, "campaignId": "CAMPAIGN#b"},
        UpdateExpression="SET unitId = :u, unitCampaignId = :uc",
        ExpressionAttributeValues={":u": UNIT_ID, ":uc": UNIT_CAMPAIGN_ID},
    )

    assert claim_unjoined_campaign_rows(PROFILE_ID, [{"campaignId": "CAMPAIGN#gone"}]) == 0
    assert "Item" not in campaigns.get_item(Key={"profileId": PROFILE_ID, "campaignId": "CAMPAIGN#gone"})

    with pytest.raises(AppError) as exc_info:
        claim_unjoined_campaign_rows(PROFILE_ID, [{"campaignId": "CAMPAIGN#a"}, {"campaignId": "CAMPAIGN#b"}])
    assert exc_info.value.error_code == ErrorCode.CONFLICT
    item_a = campaigns.get_item(Key={"profileId": PROFILE_ID, "campaignId": "CAMPAIGN#a"})["Item"]
    assert "deletionPending" not in item_a

    # release_unjoined_campaign_rows ignores id-less rows, ConditionalCheckFailed, and logs other ClientErrors.
    release_unjoined_campaign_rows(PROFILE_ID, [{"campaignName": "no-id"}, {"campaignId": "CAMPAIGN#a"}])
    unexpected = ClientError({"Error": {"Code": "InternalServerError", "Message": "boom"}}, "UpdateItem")
    with patch("src.utils.unit_deletion.tables.campaigns.update_item", side_effect=unexpected):
        release_unjoined_campaign_rows(PROFILE_ID, [{"campaignId": "CAMPAIGN#a"}])


def test_claim_token_ownership_live_conflict_and_expired_reclaim(unit_tables: Any) -> None:
    """Claims are token-owned leases: a live claim blocks duplicates, a wrong-token release is a no-op, an expired claim can be reclaimed."""
    from src.utils.unit_deletion import claim_unjoined_campaign_rows, release_unjoined_campaign_rows

    _seed_profile()
    _seed_campaign()
    campaigns = _table("kernelworx-campaigns-v2-ue1-dev")
    key = {"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID}

    assert claim_unjoined_campaign_rows(PROFILE_ID, [{"campaignId": CAMPAIGN_ID}], claim_token="tok-1") == 1
    stored = campaigns.get_item(Key=key)["Item"]
    assert stored["deletionPending"] == "tok-1"
    assert int(stored["deletionPendingExpiresAt"]) > 0

    with pytest.raises(AppError) as exc_info:
        claim_unjoined_campaign_rows(PROFILE_ID, [{"campaignId": CAMPAIGN_ID}], claim_token="tok-2")
    assert exc_info.value.error_code == ErrorCode.RESOURCE_BUSY

    release_unjoined_campaign_rows(PROFILE_ID, [{"campaignId": CAMPAIGN_ID}], claim_token="tok-2")
    assert campaigns.get_item(Key=key)["Item"]["deletionPending"] == "tok-1"

    release_unjoined_campaign_rows(PROFILE_ID, [{"campaignId": CAMPAIGN_ID}], claim_token="tok-1")
    stored = campaigns.get_item(Key=key)["Item"]
    assert "deletionPending" not in stored
    assert "deletionPendingExpiresAt" not in stored

    # An abandoned (expired) claim no longer fences off a new cascade.
    campaigns.update_item(
        Key=key,
        UpdateExpression="SET deletionPending = :t, deletionPendingExpiresAt = :e",
        ExpressionAttributeValues={":t": "stale", ":e": 1},
    )
    assert claim_unjoined_campaign_rows(PROFILE_ID, [{"campaignId": CAMPAIGN_ID}], claim_token="tok-3") == 1
    assert campaigns.get_item(Key=key)["Item"]["deletionPending"] == "tok-3"

    # An expired claim on an already-joined row still reports the join conflict.
    campaigns.update_item(
        Key=key,
        UpdateExpression="SET deletionPending = :t, deletionPendingExpiresAt = :e, unitId = :u",
        ExpressionAttributeValues={":t": "stale", ":e": 1, ":u": UNIT_ID},
    )
    with pytest.raises(AppError) as exc_info:
        claim_unjoined_campaign_rows(PROFILE_ID, [{"campaignId": CAMPAIGN_ID}], claim_token="tok-4")
    assert exc_info.value.error_code == ErrorCode.CONFLICT


def test_claim_without_expiry_is_reclaimable(unit_tables: Any) -> None:
    """A legacy boolean claim without deletionPendingExpiresAt is reclaimable by claim and join."""
    from src.utils.dynamodb import get_dynamodb_client
    from src.utils.unit_campaign_models import campaign_latest_link_action
    from src.utils.unit_deletion import _claim_is_live, claim_unjoined_campaign_rows

    _seed_profile()
    _seed_campaign()
    campaigns = _table("kernelworx-campaigns-v2-ue1-dev")
    campaigns.update_item(
        Key={"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID},
        UpdateExpression="SET catalogId = :c, deletionPending = :t",
        ExpressionAttributeValues={":c": "CAT#1", ":t": True},
    )
    assert _claim_is_live({"deletionPending": True}, 1000) is False

    # Reclaiming with claim_unjoined_campaign_rows replaces the legacy boolean with a leased token.
    assert claim_unjoined_campaign_rows(PROFILE_ID, [{"campaignId": CAMPAIGN_ID}], claim_token="tok-reclaim") == 1
    reclaimed = campaigns.get_item(Key={"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID})["Item"]
    assert reclaimed["deletionPending"] == "tok-reclaim"
    assert int(reclaimed["deletionPendingExpiresAt"]) > 0

    # Joining also succeeds against a legacy boolean claim without deletionPendingExpiresAt.
    campaigns.update_item(
        Key={"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID},
        UpdateExpression="SET deletionPending = :t REMOVE deletionPendingExpiresAt",
        ExpressionAttributeValues={":t": True},
    )
    _op, payload = campaign_latest_link_action(
        profile_id=PROFILE_ID,
        campaign_id=CAMPAIGN_ID,
        unit_id=UNIT_ID,
        unit_campaign_id=UNIT_CAMPAIGN_ID,
        expected_catalog_id="CAT#1",
    )
    get_dynamodb_client().transact_write_items(TransactItems=[{"Update": payload}])
    joined = campaigns.get_item(Key={"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID})["Item"]
    assert joined["unitId"] == UNIT_ID
    assert "deletionPending" not in joined
    assert "deletionPendingExpiresAt" not in joined


def test_release_swallows_transport_errors(unit_tables: Any) -> None:
    """A BotoCoreError (transport) during best-effort release must not mask the cascade error."""
    from botocore.exceptions import EndpointConnectionError

    from src.utils.unit_deletion import release_unjoined_campaign_rows

    with patch(
        "src.utils.unit_deletion.tables.campaigns.update_item",
        side_effect=EndpointConnectionError(endpoint_url="https://dynamodb.example.com"),
    ):
        release_unjoined_campaign_rows(PROFILE_ID, [{"campaignId": CAMPAIGN_ID}], claim_token="tok-x")


def test_revoke_grant_retries_once_on_benign_version_bump() -> None:
    """A concurrent Unit update (version bump only) retries on the re-read snapshot instead of aborting."""
    snapshot = AccountGrantSnapshot(
        unit_id=UNIT_ID,
        unit={"version": 1, "adminCount": 3},
        grant={"accountId": OWNER_SUB},
        grant_count=2,
    )
    cancel_error = ClientError(
        {"Error": {"Code": "TransactionCanceledException", "Message": "cancelled"}, "CancellationReasons": [{}]},
        "TransactWriteItems",
    )
    with (
        patch("src.utils.unit_deletion.get_dynamodb_client") as mock_client,
        patch("src.utils.unit_deletion.unit_auth.read_grant", return_value=snapshot.grant),
        patch("src.utils.unit_deletion.unit_models.read_unit", return_value={"version": 2, "adminCount": 3}),
        patch(
            "src.utils.unit_deletion.unit_auth.list_unit_grants",
            return_value=[snapshot.grant, {"accountId": OTHER_ADMIN_SUB}],
        ),
    ):
        mock_client.return_value.transact_write_items.side_effect = [cancel_error, None]
        _revoke_non_final_grant(snapshot)
    assert mock_client.return_value.transact_write_items.call_count == 2

    with (
        patch("src.utils.unit_deletion.get_dynamodb_client") as mock_client,
        patch("src.utils.unit_deletion.unit_auth.read_grant", return_value=snapshot.grant),
        patch(
            "src.utils.unit_deletion.unit_models.read_unit",
            side_effect=[{"version": 2, "adminCount": 3}, {"version": 3, "adminCount": 3}],
        ),
        patch(
            "src.utils.unit_deletion.unit_auth.list_unit_grants",
            return_value=[snapshot.grant, {"accountId": OTHER_ADMIN_SUB}],
        ),
    ):
        mock_client.return_value.transact_write_items.side_effect = cancel_error
        with pytest.raises(AppError):
            _revoke_non_final_grant(snapshot)


def test_delete_user_orders_refuses_campaign_created_after_claim(unit_tables: Any) -> None:
    """With a claimed snapshot, a Campaign created after the claim aborts before any Order is deleted."""
    from src.handlers.deletion_cascade import delete_user_orders

    _seed_profile()
    _seed_campaign()
    with pytest.raises(AppError) as exc_info:
        delete_user_orders(
            [{"profileId": PROFILE_ID}], MagicMock(), already_checked=True, claimed_campaigns={PROFILE_ID: []}
        )
    assert exc_info.value.error_code == ErrorCode.CONFLICT


def test_profile_cascade_reverify_refuses_campaign_created_mid_cascade(unit_tables: Any) -> None:
    """A Campaign row created after the snapshot (still present at re-verify) aborts profile deletion."""
    from src.handlers.delete_profile_cascade import _assert_no_new_campaigns

    _seed_profile()
    _seed_campaign()
    _assert_no_new_campaigns(PROFILE_ID, [{"campaignId": CAMPAIGN_ID}])
    with pytest.raises(AppError) as exc_info:
        _assert_no_new_campaigns(PROFILE_ID, [{"campaignName": "no-id snapshot"}])
    assert exc_info.value.error_code == ErrorCode.CONFLICT


def test_admin_purge_sweep_failure_after_early_grant_revocation(unit_tables: Any, monkeypatch: Any) -> None:
    """Grants are revoked before the sweep: a later sweep failure leaves the grant revoked (retry resumes)."""
    monkeypatch.setenv("USER_POOL_ID", "pool-559")
    _seed_account(OWNER_SUB)
    _seed_unit([OWNER_SUB, OTHER_ADMIN_SUB])

    with (
        patch("src.handlers.admin_account_purge.get_cognito_client", return_value=_mock_cognito()),
        patch(
            "src.handlers.admin_account_purge.delete_all_user_qr_codes",
            side_effect=RuntimeError("S3 failed"),
        ),
    ):
        result = admin_purge_user_account(_admin_event(OWNER_SUB, profile_ids=[]), None)

    assert result["__isError"] is True
    units = _table("kernelworx-units-ue1-dev")
    assert "Item" not in units.get_item(Key=unit_models.grant_key(UNIT_ID, OWNER_SUB))
    assert int(units.get_item(Key=unit_models.unit_metadata_key(UNIT_ID))["Item"]["adminCount"]) == 1


def test_standalone_delete_user_orders_claims_and_releases_campaign(
    unit_tables: Any, order_fulfillments_table: Any
) -> None:
    """Standalone delete_user_orders claims unjoined campaigns before deleting orders and releases afterward."""
    from src.handlers.deletion_cascade import delete_user_orders

    _seed_profile()
    _seed_campaign()
    orders = _table("kernelworx-orders-v2-ue1-dev")
    orders.put_item(
        Item={"campaignId": CAMPAIGN_ID, "orderId": "ORDER#standalone-1", "profileId": PROFILE_ID, "orderTotal": 100}
    )

    assert delete_user_orders([{"profileId": PROFILE_ID}], MagicMock()) == 1
    assert "Item" not in orders.get_item(Key={"campaignId": CAMPAIGN_ID, "orderId": "ORDER#standalone-1"})
    stored = _table("kernelworx-campaigns-v2-ue1-dev").get_item(
        Key={"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID}
    )["Item"]
    assert "deletionPending" not in stored


@pytest.mark.parametrize(
    "handler_name",
    [
        "admin_delete_user_orders",
        "admin_delete_user_campaigns",
        "admin_delete_user_shares",
        "admin_delete_user_profiles",
    ],
)
def test_admin_per_entity_deletes_refuse_sole_unit_admin(unit_tables: Any, handler_name: str) -> None:
    """Every admin per-entity delete refuses a sole Unit admin before touching rows."""
    import src.handlers.admin_user_deletion as admin_user_deletion

    _seed_account(OWNER_SUB)
    _seed_unit([OWNER_SUB])
    _seed_profile()
    _seed_campaign()

    handler = getattr(admin_user_deletion, handler_name)
    result = handler(_admin_event(OWNER_SUB), None)
    assert result["__isError"] is True
    assert result["errorCode"] == ErrorCode.CONFLICT
    assert "Item" in _table("kernelworx-profiles-v2-ue1-dev").get_item(
        Key={"ownerAccountId": f"ACCOUNT#{OWNER_SUB}", "profileId": PROFILE_ID}
    )
    assert "Item" in _table("kernelworx-campaigns-v2-ue1-dev").get_item(
        Key={"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID}
    )


def test_reconcile_empty_known_snapshots_rediscovers_grants(unit_tables: Any) -> None:
    """An empty known_snapshots list must not skip the authoritative re-discovery pass."""
    from src.utils.unit_deletion import reconcile_account_unit_grants

    _seed_account(OWNER_SUB)
    _seed_unit([OWNER_SUB])
    with pytest.raises(AppError) as exc_info:
        reconcile_account_unit_grants(OWNER_SUB, MagicMock(), known_snapshots=[])
    assert exc_info.value.error_code == ErrorCode.CONFLICT


def test_campaign_latest_link_action_removes_expired_deletion_claim(unit_tables: Any) -> None:
    """Joining after an expired deletion claim must remove the stale claim markers."""
    from src.utils.dynamodb import get_dynamodb_client
    from src.utils.unit_campaign_models import campaign_latest_link_action

    _seed_profile()
    _seed_campaign()
    campaigns = _table("kernelworx-campaigns-v2-ue1-dev")
    campaigns.update_item(
        Key={"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID},
        UpdateExpression="SET catalogId = :c, deletionPending = :p, deletionPendingExpiresAt = :e",
        ExpressionAttributeValues={":c": "CAT#1", ":p": "tok-stale", ":e": 1},
    )
    _op, payload = campaign_latest_link_action(
        profile_id=PROFILE_ID,
        campaign_id=CAMPAIGN_ID,
        unit_id=UNIT_ID,
        unit_campaign_id=UNIT_CAMPAIGN_ID,
        expected_catalog_id="CAT#1",
    )
    get_dynamodb_client().transact_write_items(TransactItems=[{"Update": payload}])
    stored = campaigns.get_item(Key={"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID})["Item"]
    assert stored["unitId"] == UNIT_ID
    assert stored["unitCampaignId"] == UNIT_CAMPAIGN_ID
    assert "deletionPending" not in stored
    assert "deletionPendingExpiresAt" not in stored


def test_release_unjoined_campaign_rows_allow_linked_with_token(unit_tables: Any) -> None:
    """Token-owned release with allow_linked=True clears markers left on a REMOVED-membership row."""
    from src.utils.unit_deletion import release_unjoined_campaign_rows

    _seed_profile()
    _seed_campaign()
    campaigns = _table("kernelworx-campaigns-v2-ue1-dev")
    campaigns.update_item(
        Key={"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID},
        UpdateExpression="SET unitId = :u, unitCampaignId = :uc, deletionPending = :p, deletionPendingExpiresAt = :e",
        ExpressionAttributeValues={":u": UNIT_ID, ":uc": UNIT_CAMPAIGN_ID, ":p": "tok-owned", ":e": 9999999999},
    )
    # Without allow_linked, the release leaves the marker intact.
    release_unjoined_campaign_rows(PROFILE_ID, [{"campaignId": CAMPAIGN_ID}], claim_token="tok-owned")
    stored = campaigns.get_item(Key={"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID})["Item"]
    assert stored["deletionPending"] == "tok-owned"

    # With allow_linked=True and matching token, the marker is removed.
    release_unjoined_campaign_rows(
        PROFILE_ID, [{"campaignId": CAMPAIGN_ID}], claim_token="tok-owned", allow_linked=True
    )
    stored = campaigns.get_item(Key={"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID})["Item"]
    assert "deletionPending" not in stored
    assert "deletionPendingExpiresAt" not in stored
    assert stored["unitId"] == UNIT_ID


def test_admin_purge_refuses_omitted_remaining_profile(unit_tables: Any, monkeypatch: Any) -> None:
    """Purge refuses when the account still has a profile even if profileIds omits it."""
    monkeypatch.setenv("USER_POOL_ID", "pool-559")
    _seed_account(OWNER_SUB)
    _seed_profile()
    with patch("src.handlers.admin_account_purge.get_cognito_client", return_value=_mock_cognito()):
        result = admin_purge_user_account(_admin_event(OWNER_SUB, profile_ids=[]), None)
    assert result["__isError"] is True
    assert result["errorCode"] == ErrorCode.CONFLICT
    assert "Item" in _table("kernelworx-accounts-ue1-dev").get_item(Key={"accountId": f"ACCOUNT#{OWNER_SUB}"})


def test_admin_purge_maps_remaining_profiles_client_error(unit_tables: Any, monkeypatch: Any) -> None:
    """A DynamoDB error during the authoritative remaining-profiles query surfaces cleanly."""
    monkeypatch.setenv("USER_POOL_ID", "pool-559")
    _seed_account(OWNER_SUB)
    err = ClientError({"Error": {"Code": "InternalServerError", "Message": "boom"}}, "Query")
    with (
        patch("src.handlers.admin_account_purge.get_cognito_client", return_value=_mock_cognito()),
        patch("src.handlers.deletion_cascade.get_user_profiles", side_effect=err),
    ):
        result = admin_purge_user_account(_admin_event(OWNER_SUB, profile_ids=[]), None)
    assert result["__isError"] is True


def test_already_checked_without_claimed_snapshot_is_rejected() -> None:
    """already_checked=True requires claimed_campaigns so preflight cannot be silently bypassed."""
    from src.handlers.deletion_cascade import delete_user_campaigns, delete_user_orders

    with pytest.raises(AppError) as exc_orders:
        delete_user_orders([{"profileId": PROFILE_ID}], MagicMock(), already_checked=True)
    assert exc_orders.value.error_code == ErrorCode.INTERNAL_ERROR

    with pytest.raises(AppError) as exc_campaigns:
        delete_user_campaigns([{"profileId": PROFILE_ID}], MagicMock(), already_checked=True)
    assert exc_campaigns.value.error_code == ErrorCode.INTERNAL_ERROR


def test_delete_user_profiles_rechecks_campaigns_after_already_checked(unit_tables: Any) -> None:
    """delete_user_profiles refuses when a Campaign appears before batch delete even if already_checked=True."""
    from src.handlers.deletion_cascade import delete_user_profiles

    _seed_profile()
    _seed_campaign()
    with pytest.raises(AppError) as exc_info:
        delete_user_profiles(OWNER_SUB, [{"profileId": PROFILE_ID}], MagicMock(), already_checked=True)
    assert exc_info.value.error_code == ErrorCode.CONFLICT
    assert "Item" in _table("kernelworx-profiles-v2-ue1-dev").get_item(
        Key={"ownerAccountId": f"ACCOUNT#{OWNER_SUB}", "profileId": PROFILE_ID}
    )


def test_delete_profile_cascade_refuses_new_campaign_before_deleting_orders(unit_tables: Any) -> None:
    """Early _assert_no_new_campaigns runs before any Order is deleted."""
    from src.handlers.delete_profile_cascade import _run_profile_cascade_body

    _seed_profile()
    _seed_campaign()
    with (
        patch("src.handlers.delete_profile_cascade.delete_order_rows") as mock_del,
        pytest.raises(AppError) as exc_info,
    ):
        _run_profile_cascade_body(f"ACCOUNT#{OWNER_SUB}", PROFILE_ID, [], [], [])
    assert exc_info.value.error_code == ErrorCode.CONFLICT
    mock_del.assert_not_called()


def test_delete_all_user_data_refuses_profile_created_before_account_delete(unit_tables: Any) -> None:
    """A profile appearing mid-cascade must prevent tables.accounts.delete_item."""
    from src.handlers.deletion_cascade import delete_all_user_data

    _seed_account(OWNER_SUB)
    with (
        patch("src.handlers.deletion_cascade.get_user_profiles", side_effect=[[], [{"profileId": PROFILE_ID}]]),
        pytest.raises(AppError) as exc_info,
    ):
        delete_all_user_data(OWNER_SUB, MagicMock())
    assert exc_info.value.error_code == ErrorCode.CONFLICT
    assert "Item" in _table("kernelworx-accounts-ue1-dev").get_item(Key={"accountId": f"ACCOUNT#{OWNER_SUB}"})


def test_delete_all_user_data_refuses_sole_admin_grant_created_before_account_delete(unit_tables: Any) -> None:
    """A sole-admin Unit grant committed mid-cascade must prevent tables.accounts.delete_item."""
    from src.handlers.deletion_cascade import delete_all_user_data

    _seed_account(OWNER_SUB)

    def _seed_sole_admin_mid_cascade(*_args: Any, **_kwargs: Any) -> int:
        _seed_unit([OWNER_SUB])
        return 0

    with (
        patch("src.handlers.deletion_cascade.delete_all_user_qr_codes", side_effect=_seed_sole_admin_mid_cascade),
        pytest.raises(AppError) as exc_info,
    ):
        delete_all_user_data(OWNER_SUB, MagicMock())
    assert exc_info.value.error_code == ErrorCode.CONFLICT
    assert "Item" in _table("kernelworx-accounts-ue1-dev").get_item(Key={"accountId": f"ACCOUNT#{OWNER_SUB}"})


def test_roster_display_deduplicates_profiles_and_passes_limit_one(unit_tables: Any, monkeypatch: Any) -> None:
    """roster_display deduplicates profileId lookups and passes Limit=1 on profileId-index queries."""
    from src.utils import dynamodb

    _seed_profile()
    _seed_campaign()
    profiles_table = _table("kernelworx-profiles-v2-ue1-dev")
    query_calls: list[Dict[str, Any]] = []
    real_query = profiles_table.query

    def _recording_query(**kwargs: Any) -> Dict[str, Any]:
        query_calls.append(kwargs)
        return real_query(**kwargs)

    monkeypatch.setattr(profiles_table, "query", _recording_query)
    dynamodb.override_table("profiles", profiles_table)

    assert unit_campaign_models.roster_display([]) == {}
    displays = unit_campaign_models.roster_display(
        [
            {"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID},
            {"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID},
        ]
    )
    assert displays[PROFILE_ID]["scoutName"] == "Scout 559"
    assert displays[PROFILE_ID]["campaignName"] == "Fall 2026"
    assert len(query_calls) == 1
    assert query_calls[0]["IndexName"] == "profileId-index"
    assert query_calls[0]["Limit"] == 1
