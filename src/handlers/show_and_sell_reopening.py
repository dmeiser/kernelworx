from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from . import unit_common as _uc
from .show_and_sell_common import event_detail, require_read_version
from .show_and_sell_finalization import enrich_replayed_answer, total_update_action

AppError = _uc.AppError
ErrorCode = _uc.ErrorCode
IdempotentMutationRunner = _uc.IdempotentMutationRunner
MAX_TRANSACTION_ACTIONS = _uc.MAX_TRANSACTION_ACTIONS
SHOW_AND_SELL_ID_ARGUMENT = _uc.SHOW_AND_SELL_ID_ARGUMENT
WritePlan = _uc.WritePlan
idempotency_key = _uc.idempotency_key
once = _uc.once
replay = _uc.replay
require_input = _uc.require_input
require_unit_admin_or_not_found = _uc.require_unit_admin_or_not_found
resource_id = _uc.resource_id
update_fingerprint = _uc.update_fingerprint
get_logger = _uc.get_logger
show_and_sell_finalization_models = _uc.show_and_sell_finalization_models
show_and_sell_marker = _uc.show_and_sell_marker
show_and_sell_models = _uc.show_and_sell_models
show_and_sell_sale_models = _uc.show_and_sell_sale_models
utc_now_iso = _uc.utc_now_iso

REOPEN_SHOW_AND_SELL_FIELD = "reopenShowAndSell"


def _reopen_total_entries(credits: Sequence[Mapping[str, Any]], now_iso: str) -> List[Dict[str, Any]]:
    fm = show_and_sell_finalization_models
    by_scope: Dict[Tuple[str, str], List[Mapping[str, Any]]] = {}
    for credit in credits:
        if str(credit.get(fm.STATUS_ATTRIBUTE)) != fm.ALLOCATION_STATUS_APPROVED:
            raise AppError(
                ErrorCode.INTERNAL_ERROR,
                "a reopen can only subtract credit that is still approved",
                details={"allocationId": str(credit.get(fm.ALLOCATION_ID_ATTRIBUTE))},
            )
        scope = (
            str(credit[fm.UNIT_CAMPAIGN_ID_ATTRIBUTE]),
            str(credit[fm.CAMPAIGN_ID_ATTRIBUTE]),
        )
        by_scope.setdefault(scope, []).append(credit)
    entries: List[Dict[str, Any]] = []
    for (unit_campaign_id, campaign_id), group in by_scope.items():
        existing = fm.load_campaign_total(unit_campaign_id, campaign_id)
        if existing is None:
            raise AppError(
                ErrorCode.INTERNAL_ERROR,
                "the approved credit has no scoped total to suspend",
                details={"unitCampaignId": unit_campaign_id, "campaignId": campaign_id},
            )
        total: Optional[Dict[str, Any]] = existing
        for credit in group:
            total = fm.reverse_approved_credit(
                total, amount_cents=credit[fm.AMOUNT_CENTS_ATTRIBUTE], updated_at=now_iso
            )
        entries.append({"existing": existing, "total": total})
    return entries


def _reopen_answer(
    event_id: str, finalization_id: str, *, committed: Optional[Mapping[str, Any]] = None
) -> Dict[str, Any]:
    fm = show_and_sell_finalization_models
    if committed is None:
        event_row = dict(show_and_sell_models.load_show_and_sell_or_not_found(event_id))
        row = fm.read_finalization(event_id, finalization_id)
        if row is None:  # pragma: no cover - the marker only exists after the version was approved
            raise AppError(ErrorCode.INTERNAL_ERROR, "the suspended finalization is missing after its commit")
        credits = fm.finalization_credit_rows(event_id, finalization_id)
    else:
        event_row = dict(committed["eventRow"])
        row = dict(committed["finalization"])
        credits = list(committed["credits"])
    return {
        "event": event_detail(event_row),
        "finalization": fm.finalization_detail_payload(row),
        "scoutAllocations": [
            fm.finalization_credit_payload(credit, int(row[fm.VERSION_NUMBER_ATTRIBUTE])) for credit in credits
        ],
    }


def _load_reopen_answer(stored_id: str) -> Dict[str, Any]:
    event_id, _, finalization_id = stored_id.partition(":")
    return _reopen_answer(event_id, finalization_id)


def reopen_show_and_sell(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    fm = show_and_sell_finalization_models
    payload = require_input(event)
    key = idempotency_key(payload)
    fingerprint = update_fingerprint(payload)
    event_id = resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    expected_version = _uc.expected_version(payload)
    reason = show_and_sell_sale_models.normalize_sale_reason(payload.get("reason"))
    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )

    runner = IdempotentMutationRunner()
    keys = show_and_sell_marker(
        caller_id=caller_id, operation=REOPEN_SHOW_AND_SELL_FIELD, scope=event_id, idempotency_key=key
    )
    approved_id = event_row.get(show_and_sell_models.APPROVED_FINALIZATION_ID_ATTRIBUTE)
    result_id = f"{event_id}:{approved_id}"
    replayed = replay(runner, keys, fingerprint, REOPEN_SHOW_AND_SELL_FIELD, _load_reopen_answer)
    if replayed is not None:
        return enrich_replayed_answer(replayed)

    require_read_version(event_row, expected_version)
    state = show_and_sell_models.derive_event_status(event_row)
    if state != show_and_sell_models.STATUS_FINALIZED:
        raise AppError(
            ErrorCode.CONFLICT,
            "only a finalized event can be reopened",
            details={"subcode": "FINALIZATION_STATE_INVALID", "status": state},
        )
    finalization = fm.read_finalization(event_id, str(approved_id))
    if finalization is None or str(finalization.get(fm.STATUS_ATTRIBUTE)) != fm.FINALIZATION_STATUS_APPROVED:
        raise AppError(
            ErrorCode.CONFLICT,
            "the event's approved finalization is missing or no longer approved",
            details={"subcode": "FINALIZATION_STATE_INVALID"},
        )
    credits = fm.finalization_credit_rows(event_id, str(approved_id))
    now_iso = utc_now_iso()
    totals = _reopen_total_entries(credits, now_iso)
    suspended = fm.mark_finalization_suspended(
        finalization, suspended_by_account_id=caller_id, suspended_at=now_iso, suspension_reason=reason
    )
    suspended_credits = [
        dict(credit, **{fm.STATUS_ATTRIBUTE: fm.ALLOCATION_STATUS_SUSPENDED, fm.UPDATED_AT_ATTRIBUTE: now_iso})
        for credit in credits
    ]
    reopened_row = dict(event_row)
    reopened_row[show_and_sell_models.STATUS_ATTRIBUTE] = show_and_sell_models.STATUS_REOPENED
    reopened_row.pop(show_and_sell_models.APPROVED_FINALIZATION_ID_ATTRIBUTE, None)
    reopened_row[show_and_sell_models.VERSION_ATTRIBUTE] = expected_version + 1
    reopened_row[show_and_sell_models.UPDATED_BY_ATTRIBUTE] = caller_id
    reopened_row[show_and_sell_models.UPDATED_AT_ATTRIBUTE] = now_iso

    plan = WritePlan(max_actions=MAX_TRANSACTION_ACTIONS)
    build_result = once(
        lambda: _reopen_answer(
            event_id,
            str(approved_id),
            committed={"eventRow": reopened_row, "finalization": suspended, "credits": suspended_credits},
        )
    )
    runner.stage_marker(
        plan, keys, fingerprint=fingerprint, result_id=result_id, result_payload=json.dumps(build_result())
    )
    plan.add(
        *fm.suspend_finalization_action(
            row=finalization,
            suspended_by_account_id=caller_id,
            suspended_at=now_iso,
            suspension_reason=reason,
        )
    )
    for credit in credits:
        plan.add(*fm.suspend_credit_action(credit, updated_at=now_iso))
    for entry in totals:
        plan.add(*total_update_action(entry["total"], entry["existing"], now_iso))
    plan.add(
        *show_and_sell_models.reopen_event_action(
            show_and_sell_id=event_id,
            expected_version=expected_version,
            updated_by_account_id=caller_id,
            updated_at=now_iso,
        )
    )
    outcome = runner.execute(
        keys,
        plan,
        operation=REOPEN_SHOW_AND_SELL_FIELD,
        fingerprint=fingerprint,
        result_id=result_id,
        load_result=_load_reopen_answer,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return enrich_replayed_answer(dict(outcome.result))
    answer = build_result()
    get_logger(__name__).info(
        "Show & Sell reopened",
        show_and_sell_id=event_id,
        finalization_id=str(approved_id),
        credits=len(credits),
        planned_actions=plan.action_count,
    )
    return answer
