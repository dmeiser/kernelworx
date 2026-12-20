"""Unit-domain guards for account and SellerProfile deletion (ARCH-4).

Account deletion used to delete the ``accounts`` row and Cognito user without
touching ``UnitAccessGrant`` rows: a co-admin left a dangling grant pointing at
a deleted account, and the last admin left an orphaned Unit with ``adminCount``
no longer backed by a live identity. This module enforces the safe default from
``SHOW_AND_SELL_EXISTING_APPLICATION_IMPACT.md`` §7.3 / §11:

- Deleting an account that is the sole admin of any Unit is refused with
  ``CONFLICT`` before anything is deleted.
- Deleting a co-admin's account revokes each of their grants and decrements the
  Unit's ``adminCount`` atomically, guarded so two racing deletions cannot
  orphan the Unit.

Hard SellerProfile deletion likewise checks Unit-domain dependencies before the
legacy cascade removes Orders, Campaigns, and the Profile: an ACTIVE roster
membership or join guard, an ACTIVE event commitment, non-zero With-Scout
custody, or finalized Scout credit. Membership removal (``REMOVED``) preserves
history by design and does not block deleting a Profile.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Sequence, Set, cast

from boto3.dynamodb.conditions import Key

from . import (
    inventory_models,
    show_and_sell_finalization_models,
    show_and_sell_models,
    unit_auth,
    unit_campaign_models,
    unit_models,
)
from .dynamodb import get_dynamodb_client, tables
from .errors import AppError, ErrorCode
from .logging import get_logger
from .mutations import WritePlan, classify_transaction_error, utc_now_iso, wire_key, wire_value
from .pagination import query_all_items

_FINAL_ADMIN_MESSAGE = (
    "Cannot delete this account: it is the last admin of {unit}. Add another Unit admin before deleting the account."
)


@dataclass(frozen=True)
class AccountGrantSnapshot:
    """One Account's consistent view of a Unit it holds a grant on."""

    unit_id: str
    unit: Dict[str, Any]
    grant: Dict[str, Any]
    grant_count: int


def bare_account_sub(account_id: str) -> str:
    """Strip the storage ``ACCOUNT#`` prefix; Unit grant rows key on the bare Cognito sub."""
    return account_id[len("ACCOUNT#") :] if account_id.startswith("ACCOUNT#") else account_id


def list_account_grants(account_id: str) -> List[AccountGrantSnapshot]:
    """Discover the Account's grants via the GSI, then re-read every row consistently.

    ``accountId-unitId-index`` is eventually consistent, so a discovered Unit is
    only counted when the strongly consistent Unit metadata and the grant itself
    still exist. ``adminCount`` stays the authoritative count (§1.2.3); the
    consistent grant listing is what protects the floor when ``adminCount`` was
    written before the guard existed.
    """
    snapshots: List[AccountGrantSnapshot] = []
    for unit_id in unit_auth.list_unit_ids_for_account(bare_account_sub(account_id)):
        unit = unit_models.read_unit(unit_id)
        grant = unit_auth.read_grant(unit_id, bare_account_sub(account_id))
        if unit is None or grant is None:
            continue
        grant_count = len(unit_auth.list_unit_grants(unit_id))
        snapshots.append(AccountGrantSnapshot(unit_id=unit_id, unit=unit, grant=grant, grant_count=grant_count))
    return snapshots


def _is_final_admin(snapshot: AccountGrantSnapshot) -> bool:
    admin_count = int(snapshot.unit.get("adminCount") or 0)
    return admin_count <= 1 or snapshot.grant_count <= 1


def _unit_label(unit: Mapping[str, Any]) -> str:
    display = unit.get("displayName")
    if display:
        return str(display)
    return f"{unit.get('unitType', 'Unit')} {unit.get('unitNumber', '')}".strip()


def _revoke_grant_action(snapshot: AccountGrantSnapshot) -> tuple[str, Dict[str, Any]]:
    return (
        "Delete",
        {
            "TableName": tables.units.table_name,
            "Key": wire_key(unit_models.grant_key(snapshot.unit_id, bare_account_sub(snapshot.grant["accountId"]))),
            "ConditionExpression": "attribute_exists(#pk) AND attribute_exists(#sk)",
            "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def _decrement_admin_action(snapshot: AccountGrantSnapshot) -> tuple[str, Dict[str, Any]]:
    """Pin both ``version`` and ``adminCount > 1`` so a racing revocation fails closed."""
    return (
        "Update",
        {
            "TableName": tables.units.table_name,
            "Key": wire_key(unit_models.unit_metadata_key(snapshot.unit_id)),
            "UpdateExpression": "SET #adminCount = #adminCount - :one, #version = #version + :one, #updatedAt = :now",
            "ExpressionAttributeNames": {"#adminCount": "adminCount", "#version": "version", "#updatedAt": "updatedAt"},
            "ExpressionAttributeValues": {
                ":one": {"N": "1"},
                ":floor": {"N": "1"},
                ":expectedVersion": {"N": str(int(snapshot.unit.get("version") or 1))},
                ":now": wire_value(utc_now_iso()),
            },
            "ConditionExpression": "#version = :expectedVersion AND #adminCount > :floor",
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def _revoke_non_final_grant(snapshot: AccountGrantSnapshot) -> None:
    """Atomically remove one co-admin grant and decrement ``adminCount``."""
    plan = WritePlan()
    plan.add(*_revoke_grant_action(snapshot))
    plan.add(*_decrement_admin_action(snapshot))
    try:
        get_dynamodb_client().transact_write_items(TransactItems=cast(Any, plan.transact_items()))
    except Exception as exc:
        # A concurrent revocation may have beaten us to the same floor. Re-read:
        # if the grant is gone the work is done; if the Account is now the last
        # admin the account deletion must stop rather than orphan the Unit.
        if unit_auth.read_grant(snapshot.unit_id, bare_account_sub(snapshot.grant["accountId"])) is None:
            return
        current_unit = unit_models.read_unit(snapshot.unit_id)
        if current_unit is not None:
            current = AccountGrantSnapshot(
                unit_id=snapshot.unit_id,
                unit=current_unit,
                grant=snapshot.grant,
                grant_count=len(unit_auth.list_unit_grants(snapshot.unit_id)),
            )
            if _is_final_admin(current):
                raise AppError(ErrorCode.CONFLICT, _FINAL_ADMIN_MESSAGE.format(unit=_unit_label(current.unit))) from exc
        raise classify_transaction_error(exc, operation="reconcileAccountUnitGrants") from exc


def reconcile_account_unit_grants(account_id: str, logger: Any = None) -> None:
    """Preflight the final-admin invariant, then revoke the Account's remaining grants.

    The final-admin pass completes before any write so a refusal leaves every
    grant and Unit untouched.
    """
    log = logger or get_logger(__name__)
    snapshots = list_account_grants(account_id)
    for snapshot in snapshots:
        if _is_final_admin(snapshot):
            raise AppError(ErrorCode.CONFLICT, _FINAL_ADMIN_MESSAGE.format(unit=_unit_label(snapshot.unit)))
    for snapshot in snapshots:
        _revoke_non_final_grant(snapshot)
        log.info(
            "Revoked Unit access grant for deleted account",
            unit_id=snapshot.unit_id,
            account_id=bare_account_sub(account_id),
        )


def _list_profile_memberships(profile_id: str) -> List[Dict[str, Any]]:
    """Membership rows naming this Profile across Unit Campaigns (GSI discovery)."""
    return query_all_items(
        tables.unit_campaigns,
        {
            "IndexName": "profileId-unitCampaignId-index",
            "KeyConditionExpression": Key("profileId").eq(profile_id),
        },
    )


def _campaign_join_guard_units(campaigns: Sequence[Mapping[str, Any]]) -> Set[str]:
    """Refuse ACTIVE join guards on the Profile's Campaigns; collect known Unit Campaign ids."""
    unit_campaign_ids: Set[str] = set()
    for campaign in campaigns:
        campaign_id = str(campaign.get("campaignId") or "")
        if not campaign_id:
            continue
        guard = unit_campaign_models.read_membership_guard(campaign_id)
        if unit_campaign_models.guard_active_unit_campaign_id(guard) is not None:
            raise AppError(
                ErrorCode.CONFLICT,
                f"Cannot delete this profile: Scout Campaign {campaign_id} is joined to a Unit Campaign. "
                "Remove the membership and reconcile its records first.",
            )
        for membership in unit_campaign_models.list_memberships_for_campaign(campaign_id):
            if membership.get("unitCampaignId"):
                unit_campaign_ids.add(str(membership["unitCampaignId"]))
    return unit_campaign_ids


def _assert_no_active_memberships(profile_id: str, unit_campaign_ids: Set[str]) -> None:
    """Confirm any ACTIVE membership discovered on the GSI against the base table."""
    for row in _list_profile_memberships(profile_id):
        unit_campaign_id = row.get("unitCampaignId")
        if not unit_campaign_id:
            continue
        unit_campaign_ids.add(str(unit_campaign_id))
        if row.get("status") != unit_campaign_models.MEMBERSHIP_STATUS_ACTIVE:
            continue
        current = unit_campaign_models.read_membership(str(unit_campaign_id), profile_id)
        if current is not None and current.get("status") == unit_campaign_models.MEMBERSHIP_STATUS_ACTIVE:
            raise AppError(
                ErrorCode.CONFLICT,
                f"Cannot delete this profile: it has an ACTIVE membership on Unit Campaign "
                f"{unit_campaign_id}. Remove the membership first.",
            )


def _assert_no_active_joins(profile_id: str, campaigns: Sequence[Mapping[str, Any]]) -> Set[str]:
    """Refuse ACTIVE join guards or roster memberships; return discovered Unit Campaign ids."""
    unit_campaign_ids = _campaign_join_guard_units(campaigns)
    _assert_no_active_memberships(profile_id, unit_campaign_ids)
    return unit_campaign_ids


def _assert_no_active_commitments(profile_id: str) -> None:
    """Refuse an ACTIVE event signup/commitment projection for this Profile."""
    for row in show_and_sell_models.commitment_rows(profile_id):
        if row.get(show_and_sell_models.STATUS_ATTRIBUTE) == show_and_sell_models.SIGNUP_ACTIVE:
            raise AppError(
                ErrorCode.CONFLICT,
                "Cannot delete this profile: it has an active Show & Sell signup. Cancel the signup first.",
            )


def _discover_custody_campaigns(profile_id: str) -> Set[str]:
    """Unit Campaign ids carrying a custody row for this Profile (GSI discovery)."""
    rows = query_all_items(
        tables.inventory,
        {
            "IndexName": "profileId-unitCampaignId-index",
            "KeyConditionExpression": Key("profileId").eq(profile_id),
        },
    )
    return {str(row["unitCampaignId"]) for row in rows if row.get("unitCampaignId")}


def _assert_no_outstanding_custody(profile_id: str, unit_campaign_ids: Set[str]) -> None:
    """Refuse any non-zero With-Scout balance, verified on the strongly consistent base table."""
    for unit_campaign_id in sorted(unit_campaign_ids | _discover_custody_campaigns(profile_id)):
        for row in inventory_models.campaign_custody_rows(unit_campaign_id, profile_id=profile_id):
            if int(row.get(inventory_models.WITH_SCOUT_QTY) or 0) > 0:
                raise AppError(
                    ErrorCode.CONFLICT,
                    f"Cannot delete this profile: Scout still holds {row[inventory_models.WITH_SCOUT_QTY]} "
                    f"unit(s) of stock on Unit Campaign {unit_campaign_id}. Return or sell the stock first.",
                )


def _assert_no_credit_history(campaigns: Sequence[Mapping[str, Any]]) -> None:
    """Refuse deletion when finalized Scout credit exists on any of the Profile's Campaigns."""
    for campaign in campaigns:
        campaign_id = str(campaign.get("campaignId") or "")
        if not campaign_id:
            continue
        if show_and_sell_finalization_models.campaign_credit_rows(campaign_id):
            raise AppError(
                ErrorCode.CONFLICT,
                f"Cannot delete this profile: finalized Show & Sell credit exists for Scout Campaign "
                f"{campaign_id} and must remain attached to an identifiable Scout.",
            )


def assert_profile_deletable(profile_id: str, campaigns: Sequence[Mapping[str, Any]]) -> None:
    """Preflight Unit-domain dependencies before deleting a Profile's legacy data."""
    unit_campaign_ids = _assert_no_active_joins(profile_id, campaigns)
    if not unit_campaign_ids and not campaigns:
        return
    _assert_no_active_commitments(profile_id)
    # Membership rows are never hard-deleted in production (§5.6): a Profile
    # with no membership on any Unit Campaign has no custody or credit history
    # to check, and legacy-only accounts never touch the Stage 2 tables.
    if not unit_campaign_ids:
        return
    _assert_no_outstanding_custody(profile_id, unit_campaign_ids)
    _assert_no_credit_history(campaigns)
