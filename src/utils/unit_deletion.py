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
legacy cascade removes Orders, Campaigns, and the Profile: any roster
membership (ACTIVE or REMOVED, so roster history keeps resolving Scout and
Campaign names) or join guard, an ACTIVE event commitment, non-zero With-Scout
custody, or finalized Scout credit. Campaign rows are then deleted under a
write-boundary condition that rejects any concurrent Unit join.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, cast

from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import BotoCoreError, ClientError

from . import (
    inventory_models,
    show_and_sell_finalization_models,
    show_and_sell_models,
    unit_auth,
    unit_campaign_models,
    unit_models,
)
from .dynamodb import get_dynamodb_client, is_transient_client_error, tables
from .errors import AppError, ErrorCode
from .logging import get_logger
from .mutations import WritePlan, classify_transaction_error, utc_now_iso, wire_key, wire_value
from .pagination import query_all_items, scan_all_items

_FINAL_ADMIN_MESSAGE = (
    "Cannot delete this account: it is the last admin of {unit}. Add another Unit admin before deleting the account."
)

# A deletionPending claim is a lease: it blocks a Unit join only until this
# many seconds after it was taken, so a Lambda killed mid-cascade cannot
# fence a Campaign out of joining forever.
DELETION_CLAIM_TTL_SECONDS = 900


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
    """Discover the Account's grants from the strongly consistent base table.

    ``accountId-unitId-index`` is eventually consistent and can omit a
    just-committed grant, so discovery scans Unit metadata rows with
    ``ConsistentRead=True`` and reads each Unit's grant rows consistently.
    """
    sub = bare_account_sub(account_id)
    unit_rows = scan_all_items(
        tables.units,
        {
            "FilterExpression": Attr("sk").eq(unit_models.METADATA_SK),
            "ProjectionExpression": "unitId",
            "ConsistentRead": True,
        },
    )
    snapshots: List[AccountGrantSnapshot] = []
    for row in sorted(unit_rows, key=lambda item: str(item.get("unitId") or "")):
        unit_id = str(row.get("unitId") or "")
        if not unit_id:
            continue
        grant = unit_auth.read_grant(unit_id, sub)
        if grant is None:
            continue
        unit = unit_models.read_unit(unit_id)
        if unit is None:
            continue
        snapshots.append(
            AccountGrantSnapshot(
                unit_id=unit_id,
                unit=unit,
                grant=grant,
                grant_count=len(unit_auth.list_unit_grants(unit_id)),
            )
        )
    return snapshots


def assert_account_not_final_unit_admin(account_id: str) -> List[AccountGrantSnapshot]:
    """Read-only refusal used before any destructive step of an account cascade.

    Returns the discovered snapshots so the caller can hand them to
    ``reconcile_account_unit_grants`` instead of paying for a second full
    discovery scan.
    """
    snapshots = list_account_grants(account_id)
    for snapshot in snapshots:
        if _is_final_admin(snapshot):
            raise AppError(ErrorCode.CONFLICT, _FINAL_ADMIN_MESSAGE.format(unit=_unit_label(snapshot.unit)))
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
    """Atomically remove one co-admin grant and decrement ``adminCount``.

    A benign concurrent Unit update bumps ``version`` and fails the pinned
    transaction without changing admin status; retry once on the re-read
    snapshot instead of aborting the whole cascade.
    """
    current = snapshot
    retried = False
    while True:
        plan = WritePlan()
        plan.add(*_revoke_grant_action(current))
        plan.add(*_decrement_admin_action(current))
        try:
            get_dynamodb_client().transact_write_items(TransactItems=cast(Any, plan.transact_items()))
            return
        except Exception as exc:
            # A concurrent revocation may have beaten us to the same floor. Re-read:
            # if the grant is gone the work is done; if the Account is now the last
            # admin the account deletion must stop rather than orphan the Unit.
            if unit_auth.read_grant(current.unit_id, bare_account_sub(current.grant["accountId"])) is None:
                return
            current_unit = unit_models.read_unit(current.unit_id)
            if current_unit is not None:
                refreshed = AccountGrantSnapshot(
                    unit_id=current.unit_id,
                    unit=current_unit,
                    grant=current.grant,
                    grant_count=len(unit_auth.list_unit_grants(current.unit_id)),
                )
                if _is_final_admin(refreshed):
                    raise AppError(
                        ErrorCode.CONFLICT, _FINAL_ADMIN_MESSAGE.format(unit=_unit_label(refreshed.unit))
                    ) from exc
                if not retried and int(refreshed.unit.get("version") or 1) != int(current.unit.get("version") or 1):
                    current = refreshed
                    retried = True
                    continue
            raise classify_transaction_error(exc, operation="reconcileAccountUnitGrants") from exc


def _assert_no_final_admin_in(snapshots: Sequence[AccountGrantSnapshot]) -> None:
    for snapshot in snapshots:
        if _is_final_admin(snapshot):
            raise AppError(ErrorCode.CONFLICT, _FINAL_ADMIN_MESSAGE.format(unit=_unit_label(snapshot.unit)))


def reconcile_account_unit_grants(
    account_id: str,
    logger: Any = None,
    known_snapshots: Optional[Sequence[AccountGrantSnapshot]] = None,
) -> None:
    """Preflight the final-admin invariant, then revoke the Account's grants.

    The final-admin pass completes before any write so a refusal leaves every
    grant and Unit untouched. A second authoritative pass catches a grant
    committed while the first pass was revoking; if that grant made the
    Account a sole admin, deletion refuses rather than orphaning the new Unit.
    ``known_snapshots`` (from a preceding ``assert_account_not_final_unit_admin``
    in the same cascade) seeds only the first pass; later passes re-discover.
    """
    log = logger or get_logger(__name__)
    for pass_index in range(2):
        seeded = known_snapshots if pass_index == 0 else None
        snapshots = list_account_grants(account_id) if seeded is None else list(seeded)
        if not snapshots:
            if seeded is None:
                return
            continue
        _assert_no_final_admin_in(snapshots)
        for snapshot in snapshots:
            _revoke_non_final_grant(snapshot)
            log.info(
                "Revoked Unit access grant for deleted account",
                unit_id=snapshot.unit_id,
                account_id=bare_account_sub(account_id),
            )
    if list_account_grants(account_id):
        raise AppError(ErrorCode.CONFLICT, "Unit access changed while the account was being deleted. Retry deletion.")


def _list_profile_memberships(profile_id: str) -> List[Dict[str, Any]]:
    """Membership rows naming this Profile, scanned consistently on the base table."""
    return scan_all_items(
        tables.unit_campaigns,
        {
            "FilterExpression": Attr("profileId").eq(profile_id) & Attr("sk").begins_with("MEMBERSHIP#"),
            "ConsistentRead": True,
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


def _assert_no_roster_memberships(profile_id: str, unit_campaign_ids: Set[str]) -> None:
    """Refuse any roster row (ACTIVE or REMOVED) that must keep naming this Scout."""
    for row in _list_profile_memberships(profile_id):
        unit_campaign_id = row.get("unitCampaignId")
        if not unit_campaign_id:
            continue
        unit_campaign_ids.add(str(unit_campaign_id))
        status = str(row.get("status") or "")
        if status == unit_campaign_models.MEMBERSHIP_STATUS_ACTIVE:
            raise AppError(
                ErrorCode.CONFLICT,
                f"Cannot delete this profile: it has an ACTIVE membership on Unit Campaign "
                f"{unit_campaign_id}. Remove the membership first.",
            )
        raise AppError(
            ErrorCode.CONFLICT,
            f"Cannot delete this profile: Unit Campaign {unit_campaign_id} roster history still names this "
            "Scout and Campaign. Hard deletion would erase those names from the roster.",
        )


def _assert_no_unit_dependencies(profile_id: str, campaigns: Sequence[Mapping[str, Any]]) -> Set[str]:
    """Refuse join guards or any roster membership; return discovered Unit Campaign ids."""
    unit_campaign_ids = _campaign_join_guard_units(campaigns)
    _assert_no_roster_memberships(profile_id, unit_campaign_ids)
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


def _campaign_has_credit(campaign_id: str) -> bool:
    """Check credit from a strongly consistent base-table scan as well as the scoped index."""
    if show_and_sell_finalization_models.campaign_credit_rows(campaign_id):
        return True
    rows = scan_all_items(
        tables.show_and_sells,
        {
            "FilterExpression": Attr("entityType").eq(show_and_sell_finalization_models.CREDIT_ENTITY_TYPE)
            & Attr(show_and_sell_finalization_models.CAMPAIGN_ID_ATTRIBUTE).eq(campaign_id),
            "ProjectionExpression": "pk, sk",
            "ConsistentRead": True,
        },
        max_items=1,
    )
    return bool(rows)


def _assert_no_credit_history(campaigns: Sequence[Mapping[str, Any]]) -> None:
    """Refuse deletion when finalized Scout credit exists on any of the Profile's Campaigns."""
    for campaign in campaigns:
        campaign_id = str(campaign.get("campaignId") or "")
        if not campaign_id:
            continue
        if _campaign_has_credit(campaign_id):
            raise AppError(
                ErrorCode.CONFLICT,
                f"Cannot delete this profile: finalized Show & Sell credit exists for Scout Campaign "
                f"{campaign_id} and must remain attached to an identifiable Scout.",
            )


def assert_profile_deletable(profile_id: str, campaigns: Sequence[Mapping[str, Any]]) -> None:
    """Preflight Unit-domain dependencies before deleting a Profile's legacy data."""
    unit_campaign_ids = _assert_no_unit_dependencies(profile_id, campaigns)
    # Run commitments, custody, and credit unconditionally: a REMOVED roster
    # row on a known campaign already refused above, so custody or credit on
    # another campaign discovered by profileId must still be checked here.
    _assert_no_active_commitments(profile_id)
    _assert_no_outstanding_custody(profile_id, unit_campaign_ids)
    _assert_no_credit_history(campaigns)


def new_deletion_claim_token() -> str:
    """Unique owner token for one cascade's ``deletionPending`` claims."""
    return uuid.uuid4().hex


def _claim_is_live(item: Mapping[str, Any], now_epoch: int) -> bool:
    """True while a stored claim still fences off joins (unexpired token claim)."""
    if not item.get("deletionPending"):
        return False
    expires_at = item.get("deletionPendingExpiresAt")
    return expires_at is not None and int(expires_at) > now_epoch


def release_unjoined_campaign_rows(
    profile_id: str,
    campaigns: Sequence[Mapping[str, Any]],
    claim_token: Optional[str] = None,
    *,
    allow_linked: bool = False,
) -> None:
    """Best-effort rollback of ``deletionPending`` claims after an aborted cascade.

    Only removes the marker from rows that still exist, still carry this
    cascade's claim token (the legacy boolean when no token is given), and
    have not been linked to a Unit Campaign (unless ``allow_linked=True``
    with a ``claim_token`` for campaigns whose inert REMOVED membership left
    latest-link attributes on the row). Errors are logged rather than raised
    so the original cascade exception always propagates to the caller.
    """
    log = get_logger(__name__)
    claimed_value: Any = claim_token if claim_token is not None else True
    condition = "attribute_exists(#campaignId) AND #deletionPending = :pending"
    names = {
        "#campaignId": "campaignId",
        "#deletionPending": "deletionPending",
        "#deletionPendingExpiresAt": "deletionPendingExpiresAt",
    }
    if not (allow_linked and claim_token is not None):
        condition += " AND attribute_not_exists(#unitId) AND attribute_not_exists(#unitCampaignId)"
        names["#unitId"] = "unitId"
        names["#unitCampaignId"] = "unitCampaignId"
    for campaign in campaigns:
        campaign_id = campaign.get("campaignId")
        if not campaign_id:
            continue
        key = {"profileId": profile_id, "campaignId": str(campaign_id)}
        try:
            tables.campaigns.update_item(
                Key=key,
                UpdateExpression="REMOVE #deletionPending, #deletionPendingExpiresAt",
                ConditionExpression=condition,
                ExpressionAttributeNames=names,
                ExpressionAttributeValues={":pending": claimed_value},
            )
        except (ClientError, BotoCoreError) as exc:
            if not (
                isinstance(exc, ClientError)
                and exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"
            ):
                log.warning(
                    "Failed to release deletionPending claim on Scout Campaign",
                    profile_id=profile_id,
                    campaign_id=key["campaignId"],
                    error=str(exc),
                )


def _claim_conflict_error(key: Dict[str, str], existing: Mapping[str, Any]) -> AppError:
    """Map a failed claim on an existing row to the right refusal."""
    if _claim_is_live(existing, int(time.time())) and not existing.get("unitId") and not existing.get("unitCampaignId"):
        return AppError(
            ErrorCode.RESOURCE_BUSY, "Scout Campaign deletion is already in progress. Please retry shortly."
        )
    return AppError(
        ErrorCode.CONFLICT,
        f"Cannot delete this profile: Scout Campaign {key['campaignId']} joined a Unit Campaign "
        "while deletion was in progress. Remove the membership first.",
    )


def _campaign_item_consistent(key: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """Return the Scout Campaign row on a consistent read, or None when gone."""
    response = tables.campaigns.get_item(Key=key, ConsistentRead=True)
    item = response.get("Item")
    return dict(item) if item else None


def claim_unjoined_campaign_rows(
    profile_id: str, campaigns: Sequence[Mapping[str, Any]], claim_token: Optional[str] = None
) -> int:
    """Conditionally mark unjoined Scout Campaigns as pending deletion before destructive work.

    Sets ``deletionPending`` to this cascade's unique token (plus an expiry
    lease) only while the row exists, carries no live claim, and ``unitId`` /
    ``unitCampaignId`` are absent. A join that already committed trips this
    condition (CONFLICT) before any Order, S3 report, or Unit grant is removed;
    a join that arrives afterward fails ``campaign_latest_link_action``'s
    check on ``deletionPending`` and cancels until the lease expires. Already-
    deleted rows are skipped instead of resurrected as stubs. If a later row
    fails, earlier claims are rolled back before raising. Callers pass the
    same token to ``release_unjoined_campaign_rows`` so a concurrent duplicate
    cascade cannot release another cascade's claim.
    """
    token = claim_token or new_deletion_claim_token()
    now_epoch = int(time.time())
    expires_at = now_epoch + DELETION_CLAIM_TTL_SECONDS
    keys = [
        {"profileId": profile_id, "campaignId": str(campaign["campaignId"])}
        for campaign in campaigns
        if campaign.get("campaignId")
    ]
    claimed: List[Dict[str, str]] = []
    try:
        for key in keys:
            if _claim_one_campaign(key, token, now_epoch, expires_at):
                claimed.append(key)
    except Exception:
        if claimed:
            release_unjoined_campaign_rows(profile_id, claimed, claim_token=token)
        raise
    return len(claimed)


def _claim_one_campaign(key: Dict[str, str], token: str, now_epoch: int, expires_at: int) -> bool:
    """Claim one Campaign row; False when the row is already gone."""
    try:
        tables.campaigns.update_item(
            Key=key,
            UpdateExpression="SET #deletionPending = :pending, #deletionPendingExpiresAt = :expiresAt",
            ConditionExpression=(
                "attribute_exists(#campaignId) "
                "AND (attribute_not_exists(#deletionPending) "
                "OR attribute_not_exists(#deletionPendingExpiresAt) "
                "OR #deletionPendingExpiresAt < :nowEpoch) "
                "AND attribute_not_exists(#unitId) AND attribute_not_exists(#unitCampaignId)"
            ),
            ExpressionAttributeNames={
                "#campaignId": "campaignId",
                "#deletionPending": "deletionPending",
                "#deletionPendingExpiresAt": "deletionPendingExpiresAt",
                "#unitId": "unitId",
                "#unitCampaignId": "unitCampaignId",
            },
            ExpressionAttributeValues={":pending": token, ":expiresAt": expires_at, ":nowEpoch": now_epoch},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            existing = _campaign_item_consistent(key)
            if existing is None:
                return False
            raise _claim_conflict_error(key, existing) from exc
        if is_transient_client_error(exc):
            raise AppError(
                ErrorCode.RESOURCE_BUSY, "Temporarily unable to claim campaigns for deletion. Please retry."
            ) from exc
        raise
    return True


def delete_unjoined_campaign_rows(profile_id: str, campaigns: Sequence[Mapping[str, Any]]) -> int:
    """Delete the Profile's Scout Campaigns conditioned on no concurrent Unit join.

    The Unit join transaction sets ``unitId``/``unitCampaignId`` on the Scout
    Campaign row in the same transaction that claims the roster guard
    (``campaign_latest_link_action``). Conditioning the delete on both
    attributes being absent serializes the two writers on that item: either
    our delete lands first and the join's ``attribute_exists`` check fails, or
    the join lands first and this delete refuses before Orders or the Profile
    are removed.
    """
    keys = [
        {"profileId": profile_id, "campaignId": str(campaign["campaignId"])}
        for campaign in campaigns
        if campaign.get("campaignId")
    ]
    for key in keys:
        try:
            tables.campaigns.delete_item(
                Key=key,
                ConditionExpression="attribute_not_exists(#unitId) AND attribute_not_exists(#unitCampaignId)",
                ExpressionAttributeNames={"#unitId": "unitId", "#unitCampaignId": "unitCampaignId"},
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise AppError(
                    ErrorCode.CONFLICT,
                    f"Cannot delete this profile: Scout Campaign {key['campaignId']} joined a Unit Campaign "
                    "while deletion was in progress. Remove the membership first.",
                ) from exc
            if is_transient_client_error(exc):
                raise AppError(
                    ErrorCode.RESOURCE_BUSY, "Temporarily unable to delete campaigns. Please retry."
                ) from exc
            raise
    return len(keys)
