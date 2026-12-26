from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Sequence, Tuple

from . import unit_common as _uc
from .show_and_sell_common import (
    campaign_product_names,
    event_admin_guard,
    event_allocation_row,
    re_finalization_targets,
    sold_qty_by_product,
)

if TYPE_CHECKING:  # pragma: no cover
    from .unit_common import AppErrorType

AppError = _uc.AppError
ErrorCode = _uc.ErrorCode
inventory_models = _uc.inventory_models
sale_payment_models = _uc.sale_payment_models
show_and_sell_finalization_models = _uc.show_and_sell_finalization_models
show_and_sell_models = _uc.show_and_sell_models
show_and_sell_sale_models = _uc.show_and_sell_sale_models

SHOW_AND_SELL_FINALIZATION_PREVIEW_FIELD = "showAndSellFinalizationPreview"


def show_and_sell_finalization_preview(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    return finalization_preview_for_row(event_admin_guard(event, caller_id))


def finalization_preview_for_row(event_row: Dict[str, Any], *, with_returns: bool = True) -> Dict[str, Any]:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    state = _preview_state_guard(event_row)
    active_sales = [
        row
        for row in show_and_sell_sale_models.event_sale_rows(event_id)
        if str(row.get(show_and_sell_sale_models.STATUS_ATTRIBUTE)) == show_and_sell_sale_models.SALE_STATUS_ACTIVE
    ]
    whole_pool = show_and_sell_finalization_models.whole_pool_cents(active_sales)
    calculated_cash = sum(
        sale_payment_models.expected_cash_cents(
            row[show_and_sell_sale_models.PAYMENT_SNAPSHOT_ATTRIBUTE],
            row[show_and_sell_sale_models.TOTAL_CENTS_ATTRIBUTE],
        )
        for row in active_sales
    )

    minutes_by_profile, campaign_by_profile = preview_eligible_work(event_id)
    shares = show_and_sell_finalization_models.base_shares(
        whole_pool_cents=whole_pool,
        split_method=str(event_row[show_and_sell_models.SPLIT_METHOD_ATTRIBUTE]),
        eligible_work=list(minutes_by_profile.items()),
    )
    unassigned = show_and_sell_finalization_models.unassigned_cents(whole_pool, shares)

    draft: Dict[str, int] = {
        str(key): int(value)
        for key, value in dict(event_row.get(show_and_sell_models.ROUNDING_DRAFT_ATTRIBUTE) or {}).items()
    }
    base_allocations, applied_draft = _preview_base_allocations(shares, campaign_by_profile, minutes_by_profile, draft)
    return_lines, return_issues = _preview_return_lines(event_row, state, active_sales, with_returns=with_returns)
    issues = _preview_issues(state, whole_pool, shares, draft, applied_draft, unassigned, return_issues)
    return {
        "wholePoolCents": whole_pool,
        "baseAllocations": base_allocations,
        "unassignedCents": unassigned,
        "returnLines": return_lines,
        "cashPreview": {"calculatedExpectedCents": calculated_cash},
        "issues": issues,
        "eventVersion": int(event_row[show_and_sell_models.VERSION_ATTRIBUTE]),
    }


def _preview_state_guard(event_row: Dict[str, Any]) -> str:
    state = str(show_and_sell_models.derive_event_status(event_row))
    if state == show_and_sell_models.STATUS_FINALIZED:
        raise AppError(
            ErrorCode.CONFLICT,
            "this event's credit is approved and final; read the finalization itself, or reopen the event to revise it",
            details={"subcode": "FINALIZATION_APPROVED"},
        )
    if state == show_and_sell_models.STATUS_CANCELLED:
        raise AppError(
            ErrorCode.CONFLICT,
            "a cancelled event is never finalized; it has no pool to split",
            details={"subcode": "EVENT_CANCELLED"},
        )
    return state


def eligible_work_from_signups(signup_rows: Sequence[Mapping[str, Any]]) -> Tuple[Dict[str, int], Dict[str, str]]:
    minutes_by_profile: Dict[str, int] = {}
    campaign_by_profile: Dict[str, str] = {}
    for row in signup_rows:
        if str(row.get(show_and_sell_models.STATUS_ATTRIBUTE)) != show_and_sell_models.SIGNUP_ACTIVE:
            continue
        minutes = int(row.get(show_and_sell_models.ACTUAL_MINUTES_ATTRIBUTE) or 0)
        if minutes < 1:
            continue
        profile = str(row[show_and_sell_models.PROFILE_ID_ATTRIBUTE])
        minutes_by_profile[profile] = minutes_by_profile.get(profile, 0) + minutes
        campaign_by_profile.setdefault(profile, str(row[show_and_sell_models.CAMPAIGN_ID_ATTRIBUTE]))
    return minutes_by_profile, campaign_by_profile


def preview_eligible_work(event_id: str) -> Tuple[Dict[str, int], Dict[str, str]]:
    return eligible_work_from_signups(show_and_sell_models.event_signup_rows(event_id))


def _preview_base_allocations(
    shares: Dict[str, int],
    campaign_by_profile: Dict[str, str],
    minutes_by_profile: Dict[str, int],
    draft: Dict[str, int],
) -> Tuple[List[Dict[str, Any]], int]:
    base_allocations: List[Dict[str, Any]] = []
    applied_draft = 0
    for profile in sorted(shares):
        rounding = int(draft.get(profile, 0))
        applied_draft += rounding
        base_allocations.append(
            {
                "profileId": profile,
                "campaignId": campaign_by_profile[profile],
                "actualMinutes": minutes_by_profile[profile],
                "baseAmountCents": shares[profile],
                "roundingCreditCents": rounding,
                "amountCents": shares[profile] + rounding,
            }
        )
    return base_allocations, applied_draft


def _preview_issues(
    state: str,
    whole_pool: int,
    shares: Dict[str, int],
    draft: Dict[str, int],
    applied_draft: int,
    unassigned: int,
    return_issues: Sequence[Dict[str, Any]] = (),
) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = list(return_issues)
    if state not in (show_and_sell_models.STATUS_ENDED, show_and_sell_models.STATUS_REOPENED):
        issues.append(
            {
                "code": "EVENT_NOT_ENDED",
                "field": "status",
                "message": "This Show & Sell cannot be finalized until after its scheduled end time.",
            }
        )
    if whole_pool > 0 and not shares:
        issues.append(
            {
                "code": "NO_CONFIRMED_WORK",
                "field": "work",
                "message": "the pool has cents but no confirmed participant to award them to",
            }
        )
    for profile in sorted(draft):
        if profile not in shares:
            issues.append(
                {
                    "code": "ROUNDING_PARTICIPANT_INELIGIBLE",
                    "field": "roundingDraft",
                    "message": "the rounding draft names a profile that holds no confirmed share of this pool",
                    "profileId": profile,
                }
            )
    if applied_draft > unassigned:
        issues.append(
            {
                "code": "ROUNDING_OVERSUM",
                "field": "roundingDraft",
                "message": "the rounding draft assigns more cents than the split left unassigned",
            }
        )
    elif shares and unassigned - applied_draft > 0:
        issues.append(
            {
                "code": "ROUNDING_CENTS_UNASSIGNED",
                "field": "roundingDraft",
                "message": "every leftover cent must be assigned before approval",
            }
        )
    issues.sort(key=lambda issue: (issue["code"], str(issue.get("profileId") or "")))
    return issues


def _preview_return_lines(
    event_row: Dict[str, Any],
    state: str,
    active_sales: Sequence[Mapping[str, Any]],
    *,
    with_returns: bool = True,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    if not with_returns:
        return [], []
    if state == show_and_sell_models.STATUS_REOPENED:
        return _re_finalization_preview_returns(event_row, active_sales)
    return_lines: List[Dict[str, Any]] = []
    for row in show_and_sell_models.event_allocations(event_row):
        if str(row.get(inventory_models.STATUS_ATTRIBUTE)) != inventory_models.ALLOCATION_OPEN:
            continue
        allocated = int(row[inventory_models.ALLOCATED_QTY])
        sold = int(row[inventory_models.SOLD_QTY])
        return_lines.append(
            {
                "productId": str(row[inventory_models.PRODUCT_ID_ATTRIBUTE]),
                "allocatedQty": allocated,
                "soldQty": sold,
                "expectedQty": show_and_sell_finalization_models.expected_return_qty(allocated, sold),
            }
        )
    return_lines.sort(key=lambda line: line["productId"])
    return return_lines, []


def _re_finalization_preview_returns(
    event_row: Dict[str, Any], active_sales: Sequence[Mapping[str, Any]]
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    product_ids = show_and_sell_models.normalize_product_ids(event_row.get(show_and_sell_models.PRODUCT_IDS_ATTRIBUTE))
    sold_by_product = sold_qty_by_product(active_sales)
    draft_targets = event_row.get(show_and_sell_models.ALLOCATION_DRAFT_ATTRIBUTE) or {}
    sections = inventory_models.campaign_product_sections(campaign_id, product_ids)
    product_names = campaign_product_names(campaign_id)
    return_lines: List[Dict[str, Any]] = []
    blockers: List[Dict[str, Any]] = []
    for product_id in product_ids:
        allocation = event_allocation_row(sections[product_id]["allocations"], event_id)
        sold = sold_by_product.get(product_id, 0)
        try:
            allocated, expected = re_finalization_targets(
                product_id, event_id, allocation, draft_targets, sold, product_name=product_names.get(product_id)
            )
        except AppError as shortage:
            blockers.append(_return_settlement_blocker(product_id, shortage))
            continue
        return_lines.append(
            {"productId": product_id, "allocatedQty": allocated, "soldQty": sold, "expectedQty": int(expected)}
        )
    return_lines.sort(key=lambda line: line["productId"])
    blockers.sort(key=lambda issue: str(issue.get("productId") or ""))
    return return_lines, blockers


def _return_settlement_blocker(product_id: str, shortage: "AppErrorType") -> Dict[str, Any]:
    return {
        "code": "RETURN_TARGET_BELOW_SALES",
        "field": "returnLines",
        "message": f"{shortage.message}; raise the allocation target or correct the sale before approval",
        "productId": product_id,
    }
