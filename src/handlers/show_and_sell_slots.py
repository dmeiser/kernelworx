from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, cast

from . import unit_common as _uc
from .show_and_sell_common import (
    competing_action_counts,
    event_admin_guard,
    event_obligation_count,
    event_sale_count,
    re_approval_credit_count,
    require_event_finalization_feasible,
    require_read_version,
    resolved_slot_count,
    signup_profile_id,
)
from .show_and_sell_sales import re_finalization_obligation_extra_actions

AppError = _uc.AppError
ErrorCode = _uc.ErrorCode
IdempotentMutationRunner = _uc.IdempotentMutationRunner
MAX_TRANSACTION_ACTIONS = _uc.MAX_TRANSACTION_ACTIONS
SHOW_AND_SELL_ID_ARGUMENT = _uc.SHOW_AND_SELL_ID_ARGUMENT
WritePlan = _uc.WritePlan
ensure_campaign_id = _uc.ensure_campaign_id
idempotency_key = _uc.idempotency_key
number = _uc.number
once = _uc.once
optional_argument = _uc.optional_argument
read_expected_version = _uc.read_expected_version
replay = _uc.replay
require_input = _uc.require_input
require_unit_admin_or_not_found = _uc.require_unit_admin_or_not_found
resource_id = _uc.resource_id
allocation_models = _uc.allocation_models
get_logger = _uc.get_logger
cursor_scope = _uc.cursor_scope
decode_string_cursor = _uc.decode_string_cursor
keyset_page_response = _uc.keyset_page_response
paginate_keyset_page = _uc.paginate_keyset_page
parse_page_cursor = _uc.parse_page_cursor
parse_page_limit = _uc.parse_page_limit
require_profile_access = _uc.require_profile_access
show_and_sell_marker = _uc.show_and_sell_marker
show_and_sell_models = _uc.show_and_sell_models
show_and_sell_sale_models = _uc.show_and_sell_sale_models
unit_auth = _uc.unit_auth
unit_campaign_models = _uc.unit_campaign_models
unit_models = _uc.unit_models
utc_now_iso = _uc.utc_now_iso

UPSERT_SLOT_FIELD = "upsertShowAndSellSlot"


DELETE_SLOT_FIELD = "deleteShowAndSellSlot"


SIGNUP_SCOUT_FIELD = "signupScoutForShowAndSellSlot"


CANCEL_SIGNUP_FIELD = "cancelShowAndSellSignup"


CONFIRM_WORK_FIELD = "confirmShowAndSellWork"


SHOW_AND_SELL_SIGNUPS_FIELD = "showAndSellSignups"


SHOW_AND_SELL_SALES_FIELD = "showAndSellSales"


def _slot_target(payload: Mapping[str, Any]) -> Tuple[Optional[str], Optional[int]]:
    raw_slot = payload.get("slotId")
    slot_id = None if raw_slot is None else show_and_sell_models.normalize_slot_id(raw_slot)
    expected_slot_version = read_expected_version(payload, "slotVersion")
    if slot_id is None:
        if expected_slot_version is not None:
            raise AppError(
                ErrorCode.INVALID_INPUT,
                "slotVersion is only for an existing slot; omit it when creating one.",
            )
        return None, None
    if expected_slot_version is None:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "slotVersion.expectedVersion is required when updating an existing slot.",
        )
    return slot_id, expected_slot_version


def _slot_offer(event_row: Mapping[str, Any], payload: Mapping[str, Any]) -> Dict[str, Any]:
    start_at, end_at = show_and_sell_models.normalize_interval(payload.get("startAt"), payload.get("endAt"))
    capacity = show_and_sell_models.normalize_capacity(payload.get("capacity"))
    bounds = show_and_sell_models.slot_bounds_violations(event_row, start_at, end_at)
    if bounds:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"This slot does not fit the event: {'; '.join(bounds)}.",
            details={"subcode": "SLOT_BOUNDS", "startAt": start_at, "endAt": end_at},
        )
    return {
        "startAt": start_at,
        "endAt": end_at,
        "capacity": capacity,
        "label": show_and_sell_models.normalize_label(payload.get("label")),
    }


def _slot_board(event_id: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    return show_and_sell_models.event_slot_rows(event_id), show_and_sell_models.active_signups(event_id)


def _revalidation_commitments(signups: Sequence[Mapping[str, Any]], slot_id: str) -> Dict[str, List[Dict[str, Any]]]:
    return {
        profile_id: show_and_sell_models.commitment_rows(profile_id)
        for profile_id in show_and_sell_models.active_signup_profiles(signups, slot_id)
    }


def _refuse_slot_limit(slots: Sequence[Mapping[str, Any]]) -> None:
    if len(slots) < show_and_sell_models.MAX_SLOTS_PER_EVENT:
        return
    raise AppError(
        ErrorCode.CONFLICT,
        (
            f"This event already has {len(slots)} slots, and one event may hold at most "
            f"{show_and_sell_models.MAX_SLOTS_PER_EVENT}. Delete a slot that is not in use first."
        ),
        details={"subcode": "SLOT_LIMIT", "slotCount": len(slots), "limit": show_and_sell_models.MAX_SLOTS_PER_EVENT},
    )


def _refuse_slot_revalidation(
    event_row: Mapping[str, Any],
    slot_id: str,
    offer: Mapping[str, Any],
    slots: Sequence[Mapping[str, Any]],
    signups: Sequence[Mapping[str, Any]],
    commitments: Mapping[str, Sequence[Mapping[str, Any]]],
) -> None:
    violations = show_and_sell_models.slot_revalidation_violations(
        show_and_sell_id=str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
        slot_id=slot_id,
        start_at=str(offer["startAt"]),
        end_at=str(offer["endAt"]),
        capacity=int(offer["capacity"]),
        slots=slots,
        signups=signups,
        commitments_by_profile=commitments,
    )
    if not violations:
        return
    raise AppError(
        ErrorCode.CONFLICT,
        f"This slot change would break an existing signup: {'; '.join(violations)}. Nothing was written.",
        details={"subcode": "SLOT_REVALIDATION", "slotId": slot_id, "violations": violations},
    )


def _revalidation_guards(signups: Sequence[Mapping[str, Any]], slot_id: str) -> Dict[str, int]:
    versions: Dict[str, int] = {}
    for profile_id in show_and_sell_models.active_signup_profiles(signups, slot_id):
        guard = show_and_sell_models.read_commitment_guard(profile_id)
        if guard is None:
            continue
        versions[profile_id] = show_and_sell_models.normalize_required_version(
            guard.get(show_and_sell_models.COMMITMENT_VERSION_ATTRIBUTE, 1)
        )
    return versions


def _refuse_slot_aggregate(slot_id: str, violations: Sequence[str]) -> None:
    if not violations:
        return
    raise AppError(
        ErrorCode.CONFLICT,
        f"This slot's board and its Scouts' commitments disagree: {'; '.join(violations)}. Nothing was written.",
        details={"subcode": "SLOT_AGGREGATE_BROKEN", "slotId": slot_id, "violations": list(violations)},
    )


def _refuse_slot_guard_board(
    moves: Sequence[Tuple[Dict[str, Any], Dict[str, Any]]], slot_id: str, guards: Mapping[str, int]
) -> None:
    missing = sorted(
        {
            str(stale.get(show_and_sell_models.PROFILE_ID_ATTRIBUTE) or "")
            for stale, _ in moves
            if str(stale.get(show_and_sell_models.PROFILE_ID_ATTRIBUTE) or "") not in guards
        }
    )
    if not missing:
        return
    raise AppError(
        ErrorCode.CONFLICT,
        (
            f"Scout {', '.join(missing)} holds a commitment on this slot with no commitment guard row, so "
            "moving it cannot be serialized against the Scout's other commitments. Nothing was written."
        ),
        details={"subcode": "COMMITMENT_GUARD_MISSING", "slotId": slot_id, "profileIds": missing},
    )


def _commitment_moves(
    *,
    event_row: Mapping[str, Any],
    pairs: Sequence[Tuple[str, Dict[str, Any]]],
    offer: Mapping[str, Any],
    now_iso: str,
) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    unit_campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    moves: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    for profile_id, stale in pairs:
        if _interval_matches(stale, offer):
            continue
        moves.append(
            (
                stale,
                show_and_sell_models.build_scout_commitment_item(
                    profile_id=profile_id,
                    unit_campaign_id=unit_campaign_id,
                    show_and_sell_id=event_id,
                    slot_id=str(stale[show_and_sell_models.SLOT_ID_ATTRIBUTE]),
                    start_at=offer["startAt"],
                    end_at=offer["endAt"],
                    now_iso=now_iso,
                    version=show_and_sell_models.normalize_required_version(
                        stale.get(show_and_sell_models.VERSION_ATTRIBUTE, 1)
                    ),
                    status=str(stale.get(show_and_sell_models.STATUS_ATTRIBUTE) or show_and_sell_models.SIGNUP_ACTIVE),
                ),
            )
        )
    return moves


def _interval_matches(stale: Mapping[str, Any], offer: Mapping[str, Any]) -> bool:
    return bool(
        str(stale.get(show_and_sell_models.START_AT_ATTRIBUTE) or "") == str(offer["startAt"])
        and str(stale.get(show_and_sell_models.END_AT_ATTRIBUTE) or "") == str(offer["endAt"])
    )


def _refuse_oversized_slot_move(moves: Sequence[Tuple[Dict[str, Any], Dict[str, Any]]]) -> None:
    actions = 3 * len(moves) + 3
    if actions <= MAX_TRANSACTION_ACTIONS:
        return
    raise AppError(
        ErrorCode.CONFLICT,
        (
            f"This slot has {len(moves)} active signup(s), and moving its time re-commits each of them; "
            f"that is more than one transaction can carry ({MAX_TRANSACTION_ACTIONS} writes). Cancel the "
            "signups first, then move the slot."
        ),
        details={"subcode": "SLOT_MOVE_TOO_LARGE", "signupCount": len(moves), "maxActions": MAX_TRANSACTION_ACTIONS},
    )


def _stage_slot_writes(
    plan: Any,
    runner: Any,
    *,
    keys: Any,
    fingerprint: str,
    slot_id: str,
    existing: Optional[Mapping[str, Any]],
    event_row: Mapping[str, Any],
    offer: Mapping[str, Any],
    caller_id: str,
    expected_event_version: int,
    expected_slot_version: Optional[int],
    moves: Sequence[Tuple[Dict[str, Any], Dict[str, Any]]],
    guards: Mapping[str, int],
    slot_count: int,
    now_iso: str,
) -> None:
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=slot_id)
    if existing is None:
        plan.add(
            *show_and_sell_models.put_slot_action(
                show_and_sell_models.build_show_and_sell_slot_item(
                    event=event_row,
                    slot_id=slot_id,
                    start_at=offer["startAt"],
                    end_at=offer["endAt"],
                    capacity=offer["capacity"],
                    label=offer["label"],
                    now_iso=now_iso,
                )
            )
        )
    else:
        plan.add(
            *show_and_sell_models.update_slot_action(
                show_and_sell_id=str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
                slot_id=slot_id,
                expected_version=cast(int, expected_slot_version),
                label=offer["label"],
                start_at=offer["startAt"],
                end_at=offer["endAt"],
                capacity=offer["capacity"],
                updated_at=now_iso,
            )
        )
    for stale, replacement in moves:
        plan.add(*show_and_sell_models.move_commitment_action(commitment=stale))
        plan.add(*show_and_sell_models.put_commitment_action(item=replacement))
    for profile_id in sorted({str(stale.get(show_and_sell_models.PROFILE_ID_ATTRIBUTE) or "") for stale, _ in moves}):
        plan.add(
            *show_and_sell_models.bump_commitment_guard_action(
                profile_id=profile_id,
                updated_at=now_iso,
                expected_commitment_version=guards[profile_id],
            )
        )
    plan.add(
        *show_and_sell_models.bump_event_version_action(
            show_and_sell_id=str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
            expected_version=expected_event_version,
            updated_by_account_id=caller_id,
            updated_at=now_iso,
            slot_count=slot_count,
        )
    )


def _load_slot_answer(event_id: str, stored_slot_id: str) -> Dict[str, Any]:
    return dict(
        show_and_sell_models.slot_admin_payload(show_and_sell_models.load_slot_or_not_found(event_id, stored_slot_id))
    )


def upsert_show_and_sell_slot(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = require_input(event)
    key = idempotency_key(payload)
    fingerprint = _uc.fingerprint(payload)
    event_id = resource_id(payload, show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE)
    expected_event_version = _uc.expected_version(payload)
    slot_id, expected_slot_version = _slot_target(payload)

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )

    runner = IdempotentMutationRunner()
    keys = show_and_sell_marker(caller_id=caller_id, operation=UPSERT_SLOT_FIELD, scope=event_id, idempotency_key=key)
    replayed = replay(runner, keys, fingerprint, UPSERT_SLOT_FIELD, lambda stored: _load_slot_answer(event_id, stored))
    if replayed is not None:
        return replayed

    require_read_version(event_row, expected_event_version)
    show_and_sell_models.require_slots_writable(event_row)
    offer = _slot_offer(event_row, payload)
    slots, signups = _slot_board(event_id)

    existing: Optional[Dict[str, Any]] = None
    if slot_id is None:
        _refuse_slot_limit(slots)
        slot_id = show_and_sell_models.new_slot_id()
    else:
        existing = show_and_sell_models.load_slot_or_not_found(event_id, slot_id)
        require_read_version(existing, cast(int, expected_slot_version), noun="slot")
    commitments = _revalidation_commitments(signups, slot_id)
    guards = _revalidation_guards(signups, slot_id)
    _refuse_slot_revalidation(event_row, slot_id, offer, slots, signups, commitments)
    pairs, aggregate = show_and_sell_models.slot_commitment_state(
        show_and_sell_id=event_id, slot_id=slot_id, signups=signups, commitments_by_profile=commitments
    )
    _refuse_slot_aggregate(slot_id, aggregate)

    now_iso = utc_now_iso()
    moves = _commitment_moves(event_row=event_row, pairs=pairs, offer=offer, now_iso=now_iso)
    _refuse_slot_guard_board(moves, slot_id, guards)
    _refuse_oversized_slot_move(moves)

    plan = WritePlan()
    _stage_slot_writes(
        plan,
        runner,
        keys=keys,
        fingerprint=fingerprint,
        slot_id=slot_id,
        existing=existing,
        event_row=event_row,
        offer=offer,
        caller_id=caller_id,
        expected_event_version=expected_event_version,
        expected_slot_version=expected_slot_version,
        moves=moves,
        guards=guards,
        slot_count=len(slots) + 1 if existing is None else len(slots),
        now_iso=now_iso,
    )

    build_result = once(lambda: _load_slot_answer(event_id, slot_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=UPSERT_SLOT_FIELD,
        fingerprint=fingerprint,
        result_id=slot_id,
        load_result=lambda stored: _load_slot_answer(event_id, stored),
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    answer = build_result()
    log.info(
        "Show & Sell slot upserted",
        show_and_sell_id=event_id,
        slot_id=slot_id,
        caller_id=caller_id,
        version=answer["version"],
        created=existing is None,
        commitments_moved=len(moves),
    )
    return answer


def _refuse_deleting_a_held_slot(
    event_row: Mapping[str, Any], slot_id: str, signups: Sequence[Mapping[str, Any]]
) -> None:
    held = len(show_and_sell_models.active_slot_signups(signups, slot_id))
    if held == 0:
        return
    raise AppError(
        ErrorCode.CONFLICT,
        (
            f"This slot has {held} active signup(s). Cancel the signups before deleting the slot; "
            "deleting it would drop those Scouts without a cancellation of their own."
        ),
        details={
            "subcode": "SLOT_HAS_SIGNUPS",
            "showAndSellId": str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
            "slotId": slot_id,
            "activeSignupCount": held,
        },
    )


def delete_show_and_sell_slot(event: Dict[str, Any], caller_id: str) -> bool:
    log = get_logger(__name__)
    payload = require_input(event)
    key = idempotency_key(payload)
    fingerprint = _uc.fingerprint(payload)
    event_id = resource_id(payload, show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE)
    slot_id = show_and_sell_models.normalize_slot_id(payload.get("slotId"))
    expected_event_version = _uc.expected_version(payload)

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )

    runner = IdempotentMutationRunner()
    keys = show_and_sell_marker(caller_id=caller_id, operation=DELETE_SLOT_FIELD, scope=event_id, idempotency_key=key)
    replayed = replay(runner, keys, fingerprint, DELETE_SLOT_FIELD, lambda stored: True)
    if replayed is not None:
        return True

    require_read_version(event_row, expected_event_version)
    show_and_sell_models.require_slots_writable(event_row)
    slot_row = show_and_sell_models.load_slot_or_not_found(event_id, slot_id)
    _refuse_deleting_a_held_slot(event_row, slot_id, show_and_sell_models.active_signups(event_id))

    now_iso = utc_now_iso()
    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=slot_id)
    plan.add(
        *show_and_sell_models.delete_slot_action(
            show_and_sell_id=event_id,
            slot_id=slot_id,
            expected_version=show_and_sell_models.normalize_required_version(slot_row.get("version", 1)),
        )
    )
    plan.add(
        *show_and_sell_models.bump_event_version_action(
            show_and_sell_id=event_id,
            expected_version=expected_event_version,
            updated_by_account_id=caller_id,
            updated_at=now_iso,
            slot_count=max(0, resolved_slot_count(event_row, event_id) - 1),
        )
    )
    outcome = runner.execute(
        keys,
        plan,
        operation=DELETE_SLOT_FIELD,
        fingerprint=fingerprint,
        result_id=slot_id,
        load_result=lambda stored: True,
        result_payload=lambda: True,
        skip_replay=True,
    )
    if outcome.replayed:
        return bool(outcome.result)
    log.info("Show & Sell slot deleted", show_and_sell_id=event_id, slot_id=slot_id, caller_id=caller_id)
    return True


def _signup_scout_identity(payload: Mapping[str, Any], event_row: Mapping[str, Any], caller_id: str) -> Dict[str, Any]:
    profile_id = signup_profile_id(payload)
    campaign_id = unit_campaign_models.normalize_campaign_id(
        ensure_campaign_id(
            unit_campaign_models.normalize_campaign_id(
                payload.get("campaignId"), "campaignId", unit_models.MAX_CAMPAIGN_ID_LENGTH
            )
        ),
        "campaignId",
        unit_models.MAX_CAMPAIGN_ID_LENGTH,
    )
    unit_campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    if not unit_auth.is_unit_admin(caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE])):
        require_profile_access(caller_id, profile_id, "WRITE")
    membership = unit_campaign_models.read_membership(unit_campaign_id, profile_id)
    if membership is None:
        raise AppError(ErrorCode.NOT_FOUND, "This Scout is not on this event's Unit Campaign roster")
    if str(membership["status"]) != unit_campaign_models.MEMBERSHIP_STATUS_ACTIVE:
        raise AppError(
            ErrorCode.CONFLICT, "This Scout's roster entry is REMOVED; rejoin before taking a place in a slot"
        )
    if str(membership["campaignId"]) != campaign_id:
        raise AppError(ErrorCode.CONFLICT, "This Scout's roster entry belongs to a different Scout Campaign")
    return dict(membership)


def _refuse_existing_signup(
    event_row: Mapping[str, Any], slot_id: str, profile_id: str, existing: Optional[Mapping[str, Any]]
) -> None:
    if existing is None:
        return
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    if str(existing.get(show_and_sell_models.STATUS_ATTRIBUTE) or "") == show_and_sell_models.SIGNUP_ACTIVE:
        raise AppError(
            ErrorCode.CONFLICT,
            "This Scout already holds a place in this slot.",
            details={
                "subcode": "SIGNUP_DUPLICATE",
                "showAndSellId": event_id,
                "slotId": slot_id,
                "profileId": profile_id,
            },
        )
    raise AppError(
        ErrorCode.CONFLICT,
        "This Scout's place in this slot was cancelled, and a cancelled signup stays history. Choose another slot.",
        details={
            "subcode": "SIGNUP_CANCELLED",
            "showAndSellId": event_id,
            "slotId": slot_id,
            "profileId": profile_id,
        },
    )


def _refuse_signup_capacity(slot_row: Mapping[str, Any]) -> None:
    capacity = int(slot_row.get(show_and_sell_models.CAPACITY_ATTRIBUTE) or 0)
    active = int(slot_row.get(show_and_sell_models.ACTIVE_SIGNUP_COUNT_ATTRIBUTE) or 0)
    if active < capacity:
        return
    raise AppError(
        ErrorCode.CONFLICT,
        f"This slot is full: {active} of {capacity} places are taken. Choose another slot.",
        details={
            "subcode": "SLOT_CAPACITY",
            "slotId": str(slot_row[show_and_sell_models.SLOT_ID_ATTRIBUTE]),
            "capacity": capacity,
            "activeSignupCount": active,
        },
    )


def _refuse_signup_overlap(
    event_row: Mapping[str, Any], slot_row: Mapping[str, Any], commitments: Sequence[Mapping[str, Any]]
) -> None:
    overlap = show_and_sell_models.overlapping_commitment(
        commitments,
        start_at=str(slot_row[show_and_sell_models.START_AT_ATTRIBUTE]),
        end_at=str(slot_row[show_and_sell_models.END_AT_ATTRIBUTE]),
    )
    if overlap is None:
        return
    raise AppError(
        ErrorCode.CONFLICT,
        (
            "This Scout is already committed to another Show & Sell at these hours, and one Scout may not "
            "hold two overlapping places. Cancel that commitment first."
        ),
        details={
            "subcode": "COMMITMENT_OVERLAP",
            "showAndSellId": str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
            "slotId": str(slot_row[show_and_sell_models.SLOT_ID_ATTRIBUTE]),
            "overlap": True,
        },
    )


def _refuse_signup_budget(event_row: Mapping[str, Any], signups: Sequence[Mapping[str, Any]], profile_id: str) -> None:
    profiles = {str(row.get(show_and_sell_models.PROFILE_ID_ATTRIBUTE) or "") for row in signups}
    profiles.add(profile_id)
    confirmed = sum(1 for row in signups if int(row.get(show_and_sell_models.ACTUAL_MINUTES_ATTRIBUTE) or 0) > 0)
    require_event_finalization_feasible(
        event_row,
        len(show_and_sell_models.event_allocations(event_row)),
        confirmed_work_rows=confirmed,
        participating_scouts=len(profiles),
        re_finalization_obligation_actions=re_finalization_obligation_extra_actions(event_row),
    )


def _load_signup_answer(event_id: str, slot_id: str, profile_id: str) -> Dict[str, Any]:
    signup = show_and_sell_models.read_signup(event_id, slot_id, profile_id)
    if signup is None:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell signup not found")
    slot_row = show_and_sell_models.load_slot_or_not_found(event_id, slot_id)
    return dict(show_and_sell_models.signup_summary_payload(signup, slot_row))


def signup_scout_for_show_and_sell_slot(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = require_input(event)
    key = idempotency_key(payload)
    fingerprint = _uc.fingerprint(payload)
    event_id = resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    slot_id = show_and_sell_models.normalize_slot_id(payload.get("slotId"))
    profile_id = signup_profile_id(payload)

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    membership = _signup_scout_identity(payload, event_row, caller_id)

    runner = IdempotentMutationRunner()
    keys = show_and_sell_marker(caller_id=caller_id, operation=SIGNUP_SCOUT_FIELD, scope=event_id, idempotency_key=key)
    replayed = replay(
        runner, keys, fingerprint, SIGNUP_SCOUT_FIELD, lambda stored: _load_signup_answer(event_id, slot_id, profile_id)
    )
    if replayed is not None:
        return replayed

    show_and_sell_models.require_signup_window(event_row)
    slot_row = show_and_sell_models.load_slot_or_not_found(event_id, slot_id)
    existing = show_and_sell_models.read_signup(event_id, slot_id, profile_id)
    _refuse_existing_signup(event_row, slot_id, profile_id, existing)
    _refuse_signup_capacity(slot_row)
    guard = show_and_sell_models.read_commitment_guard(profile_id)
    commitments = show_and_sell_models.commitment_rows(profile_id)
    _refuse_signup_overlap(event_row, slot_row, commitments)
    _refuse_signup_budget(event_row, show_and_sell_models.active_signups(event_id), profile_id)

    now_iso = utc_now_iso()
    unit_campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    signup_item = show_and_sell_models.build_show_and_sell_signup_item(
        event=event_row,
        slot_id=slot_id,
        profile_id=profile_id,
        campaign_id=str(membership["campaignId"]),
        signed_up_by_account_id=caller_id,
        now_iso=now_iso,
    )
    commitment_item = show_and_sell_models.build_scout_commitment_item(
        profile_id=profile_id,
        unit_campaign_id=unit_campaign_id,
        show_and_sell_id=event_id,
        slot_id=slot_id,
        start_at=str(slot_row[show_and_sell_models.START_AT_ATTRIBUTE]),
        end_at=str(slot_row[show_and_sell_models.END_AT_ATTRIBUTE]),
        now_iso=now_iso,
        version=int(signup_item[show_and_sell_models.VERSION_ATTRIBUTE]),
    )
    slot_count = int(slot_row.get(show_and_sell_models.ACTIVE_SIGNUP_COUNT_ATTRIBUTE) or 0)

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=slot_id)
    plan.add(*show_and_sell_models.put_signup_action(item=signup_item))
    plan.add(*show_and_sell_models.put_commitment_action(item=commitment_item))
    if guard is None:
        plan.add(
            *show_and_sell_models.put_commitment_guard_action(
                item=show_and_sell_models.build_commitment_guard_item(
                    profile_id=profile_id, commitment_version=1, now_iso=now_iso
                )
            )
        )
    else:
        plan.add(
            *show_and_sell_models.bump_commitment_guard_action(
                profile_id=profile_id,
                updated_at=now_iso,
                expected_commitment_version=number(guard[show_and_sell_models.COMMITMENT_VERSION_ATTRIBUTE]),
            )
        )
    plan.add(
        *show_and_sell_models.slot_signup_count_action(
            show_and_sell_id=event_id,
            slot_id=slot_id,
            expected_version=show_and_sell_models.normalize_required_version(slot_row.get("version", 1)),
            expected_count=slot_count,
            new_count=slot_count + 1,
            updated_at=now_iso,
        )
    )
    plan.add(
        *unit_campaign_models.active_membership_check_action(
            unit_campaign_id=unit_campaign_id,
            profile_id=profile_id,
            expected_version=show_and_sell_models.normalize_required_version(membership.get("version", 1)),
        )
    )
    plan.add(
        *show_and_sell_models.signup_event_version_action(
            show_and_sell_id=event_id,
            expected_version=show_and_sell_models.normalize_required_version(
                event_row.get(show_and_sell_models.VERSION_ATTRIBUTE, 1)
            ),
            updated_at=now_iso,
        )
    )

    build_result = once(lambda: _load_signup_answer(event_id, slot_id, profile_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=SIGNUP_SCOUT_FIELD,
        fingerprint=fingerprint,
        result_id=slot_id,
        load_result=lambda stored: _load_signup_answer(event_id, slot_id, profile_id),
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    answer = build_result()
    log.info(
        "Show & Sell signup created",
        show_and_sell_id=event_id,
        slot_id=slot_id,
        profile_id=profile_id,
        caller_id=caller_id,
        signup_version=answer["signupVersion"],
    )
    return answer


def cancel_show_and_sell_signup(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = require_input(event)
    key = idempotency_key(payload)
    fingerprint = _uc.fingerprint(payload)
    event_id = resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    slot_id = show_and_sell_models.normalize_slot_id(payload.get("slotId"))
    profile_id = signup_profile_id(payload)
    expected_signup_version = _uc.expected_version(payload)

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    is_admin = unit_auth.is_unit_admin(caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]))
    if not is_admin:
        require_profile_access(caller_id, profile_id, "WRITE")
    signup_row = show_and_sell_models.read_signup(event_id, slot_id, profile_id)
    if signup_row is None:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell signup not found")

    runner = IdempotentMutationRunner()
    keys = show_and_sell_marker(caller_id=caller_id, operation=CANCEL_SIGNUP_FIELD, scope=event_id, idempotency_key=key)
    replayed = replay(
        runner,
        keys,
        fingerprint,
        CANCEL_SIGNUP_FIELD,
        lambda stored: _load_signup_answer(event_id, slot_id, profile_id),
    )
    if replayed is not None:
        return replayed

    _require_cancellable_signup(
        event_row,
        signup_row,
        slot_id=slot_id,
        profile_id=profile_id,
        expected_version=expected_signup_version,
        is_admin=is_admin,
    )

    now_iso = utc_now_iso()
    signup_version = show_and_sell_models.normalize_required_version(
        signup_row.get(show_and_sell_models.VERSION_ATTRIBUTE, 1)
    )
    slot_row = show_and_sell_models.load_slot_or_not_found(event_id, slot_id)
    commitment = show_and_sell_models.active_commitment_for(
        show_and_sell_models.commitment_rows(profile_id), event_id, slot_id
    )
    guard = show_and_sell_models.read_commitment_guard(profile_id)

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=slot_id)
    plan.add(
        *show_and_sell_models.cancel_signup_action(
            show_and_sell_id=event_id,
            slot_id=slot_id,
            profile_id=profile_id,
            expected_version=signup_version,
            new_version=signup_version + 1,
            updated_at=now_iso,
        )
    )
    plan.add(
        *show_and_sell_models.slot_signup_count_action(
            show_and_sell_id=event_id,
            slot_id=slot_id,
            expected_version=show_and_sell_models.normalize_required_version(slot_row.get("version", 1)),
            expected_count=int(slot_row.get(show_and_sell_models.ACTIVE_SIGNUP_COUNT_ATTRIBUTE) or 0),
            new_count=int(slot_row.get(show_and_sell_models.ACTIVE_SIGNUP_COUNT_ATTRIBUTE) or 0) - 1,
            updated_at=now_iso,
        )
    )
    if commitment is not None:
        plan.add(
            *show_and_sell_models.cancel_commitment_action(
                commitment=commitment, new_version=signup_version + 1, updated_at=now_iso
            )
        )
    if guard is not None:
        plan.add(
            *show_and_sell_models.bump_commitment_guard_action(
                profile_id=profile_id,
                updated_at=now_iso,
                expected_commitment_version=number(guard[show_and_sell_models.COMMITMENT_VERSION_ATTRIBUTE]),
            )
        )
    plan.add(
        *show_and_sell_models.signup_correction_event_version_action(
            show_and_sell_id=event_id,
            expected_version=show_and_sell_models.normalize_required_version(
                event_row.get(show_and_sell_models.VERSION_ATTRIBUTE, 1)
            ),
            updated_at=now_iso,
        )
    )

    build_result = once(lambda: _load_signup_answer(event_id, slot_id, profile_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=CANCEL_SIGNUP_FIELD,
        fingerprint=fingerprint,
        result_id=slot_id,
        load_result=lambda stored: _load_signup_answer(event_id, slot_id, profile_id),
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    answer = build_result()
    log.info(
        "Show & Sell signup cancelled",
        show_and_sell_id=event_id,
        slot_id=slot_id,
        profile_id=profile_id,
        caller_id=caller_id,
        admin=is_admin,
        signup_version=answer["signupVersion"],
    )
    return answer


def _require_cancellable_signup(
    event_row: Mapping[str, Any],
    signup_row: Mapping[str, Any],
    *,
    slot_id: str,
    profile_id: str,
    expected_version: int,
    is_admin: bool,
) -> None:
    require_read_version(signup_row, expected_version, noun="signup")
    show_and_sell_models.require_signup_cancellable(event_row, admin=is_admin)
    if str(signup_row.get(show_and_sell_models.STATUS_ATTRIBUTE) or "") == show_and_sell_models.SIGNUP_CANCELLED:
        raise AppError(
            ErrorCode.CONFLICT,
            "This signup is already cancelled; a cancelled place stays history.",
            details={"subcode": "SIGNUP_STATE", "slotId": slot_id, "profileId": profile_id},
        )


def _work_rows(payload: Mapping[str, Any]) -> List[Dict[str, Any]]:
    raw = payload.get("work")
    if not isinstance(raw, list) or not raw:
        raise AppError(ErrorCode.INVALID_INPUT, "work must carry at least one slot/Scout row")
    if len(raw) > show_and_sell_models.MAX_WORK_LINES:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"work carries {len(raw)} rows; at most {show_and_sell_models.MAX_WORK_LINES} may be confirmed at once.",
        )
    rows: List[Dict[str, Any]] = []
    seen: set[Tuple[str, str]] = set()
    for entry in raw:
        if not isinstance(entry, Mapping):
            raise AppError(ErrorCode.INVALID_INPUT, "each work row must name a slotId, profileId and actualMinutes")
        row = {
            "slotId": show_and_sell_models.normalize_slot_id(entry.get("slotId")),
            "profileId": signup_profile_id(entry),
            "actualMinutes": show_and_sell_models.normalize_actual_minutes(entry.get("actualMinutes")),
        }
        pair = (str(row["slotId"]), str(row["profileId"]))
        if pair in seen:
            raise AppError(
                ErrorCode.INVALID_INPUT,
                f"work names slot {pair[0]} for one Scout twice; confirm each Scout's slot once.",
            )
        seen.add(pair)
        rows.append(row)
    return rows


def _signups_by_key(signup_rows: Sequence[Mapping[str, Any]]) -> Dict[Tuple[str, str], Mapping[str, Any]]:
    return {
        (
            str(signup[show_and_sell_models.SLOT_ID_ATTRIBUTE]),
            str(signup[show_and_sell_models.PROFILE_ID_ATTRIBUTE]),
        ): signup
        for signup in signup_rows
    }


def _work_row_targets(
    event_row: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    signup_rows: Sequence[Mapping[str, Any]],
) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    slots_by_id = {
        str(slot[show_and_sell_models.SLOT_ID_ATTRIBUTE]): slot
        for slot in show_and_sell_models.event_slot_rows(event_id)
    }
    signups_by_key = _signups_by_key(signup_rows)
    targets: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    for row in rows:
        slot_id = str(row["slotId"])
        slot_row = slots_by_id.get(slot_id)
        if slot_row is None:
            raise AppError(ErrorCode.NOT_FOUND, "Slot not found for this Show & Sell")
        minutes = int(row["actualMinutes"])
        duration = show_and_sell_models.slot_duration_minutes(slot_row)
        if minutes > duration:
            raise AppError(
                ErrorCode.INVALID_INPUT,
                (
                    f"{minutes} minutes is longer than this slot runs ({duration} minutes). "
                    "Confirm only the work that happened in this slot."
                ),
                details={
                    "subcode": "WORK_OVER_DURATION",
                    "slotId": slot_id,
                    "actualMinutes": minutes,
                    "slotDurationMinutes": duration,
                },
            )
        signup = signups_by_key.get((slot_id, str(row["profileId"])))
        if signup is None:
            raise AppError(
                ErrorCode.NOT_FOUND, "This Scout has no signup for this slot, so there is no work here to confirm."
            )
        targets.append(({**row}, {**signup}))
    return targets


def _work_preview_with_counts(
    event_row: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    signup_rows: Sequence[Mapping[str, Any]],
    *,
    competing_counts: Optional[Tuple[int, int]] = None,
    re_finalization_obligation_actions: Optional[int] = None,
) -> Tuple[Dict[str, Any], Tuple[int, int], int]:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    batch = {(str(row["slotId"]), str(row["profileId"])): int(row["actualMinutes"]) for row in rows}
    total_minutes = 0
    confirmed_rows = 0
    scouts: set[str] = set()
    for signup in signup_rows:
        if str(signup.get(show_and_sell_models.STATUS_ATTRIBUTE)) != show_and_sell_models.SIGNUP_ACTIVE:
            continue
        key_pair = (
            str(signup[show_and_sell_models.SLOT_ID_ATTRIBUTE]),
            str(signup[show_and_sell_models.PROFILE_ID_ATTRIBUTE]),
        )
        minutes = batch.get(key_pair, int(signup.get(show_and_sell_models.ACTUAL_MINUTES_ATTRIBUTE) or 0))
        total_minutes += minutes
        if minutes > 0:
            confirmed_rows += 1
            scouts.add(key_pair[1])
    resolved_competing = competing_action_counts(event_row) if competing_counts is None else competing_counts
    later_reductions, competing_events = resolved_competing
    extra_obligations = (
        re_finalization_obligation_extra_actions(event_row)
        if re_finalization_obligation_actions is None
        else re_finalization_obligation_actions
    )
    preview = {
        "eventVersion": show_and_sell_models.normalize_required_version(
            event_row.get(show_and_sell_models.VERSION_ATTRIBUTE, 1)
        ),
        "totalConfirmedMinutes": total_minutes,
        "confirmedWorkRows": confirmed_rows,
        "confirmedParticipants": len(scouts),
        "minimumFinalizationActions": allocation_models.minimum_finalization_action_count(
            len(show_and_sell_models.event_allocations(event_row)),
            confirmed_work_rows=confirmed_rows,
            participating_scouts=len(scouts),
            sale_count=event_sale_count(event_id),
            we_owe_count=event_obligation_count(event_id),
            later_reduction_count=later_reductions,
            competing_event_count=competing_events,
            re_finalization_obligation_actions=extra_obligations,
            re_approval_credit_count=re_approval_credit_count(event_row),
        ),
    }
    return preview, resolved_competing, extra_obligations


def _work_preview(
    event_row: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    signup_rows: Sequence[Mapping[str, Any]],
    *,
    competing_counts: Optional[Tuple[int, int]] = None,
    re_finalization_obligation_actions: Optional[int] = None,
) -> Dict[str, Any]:
    preview, _competing_counts, _extra_obligations = _work_preview_with_counts(
        event_row,
        rows,
        signup_rows,
        competing_counts=competing_counts,
        re_finalization_obligation_actions=re_finalization_obligation_actions,
    )
    return preview


def _refuse_work_budget(
    event_row: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    signup_rows: Sequence[Mapping[str, Any]],
) -> Tuple[Tuple[int, int], int]:
    preview, competing_counts, extra_obligations = _work_preview_with_counts(event_row, rows, signup_rows)
    require_event_finalization_feasible(
        event_row,
        len(show_and_sell_models.event_allocations(event_row)),
        confirmed_work_rows=int(preview["confirmedWorkRows"]),
        participating_scouts=int(preview["confirmedParticipants"]),
        competing_counts=competing_counts,
        re_finalization_obligation_actions=extra_obligations,
    )
    return competing_counts, extra_obligations


def _work_answer(
    event_id: str,
    rows: Sequence[Mapping[str, Any]],
    event_row: Mapping[str, Any],
    *,
    competing_counts: Optional[Tuple[int, int]] = None,
    re_finalization_obligation_actions: Optional[int] = None,
) -> Dict[str, Any]:
    signup_rows = show_and_sell_models.event_signup_rows(event_id)
    signups_by_key = _signups_by_key(signup_rows)
    items = []
    for row in rows:
        signup = signups_by_key.get((str(row["slotId"]), str(row["profileId"])))
        if signup is None:  # pragma: no cover - the rows were read back after a commit that wrote them
            raise AppError(ErrorCode.NOT_FOUND, "Show & Sell signup not found")
        items.append(show_and_sell_models.signup_admin_payload(signup))
    return {
        "work": items,
        "preview": _work_preview(
            event_row,
            rows,
            signup_rows,
            competing_counts=competing_counts,
            re_finalization_obligation_actions=re_finalization_obligation_actions,
        ),
    }


def confirm_show_and_sell_work(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = require_input(event)
    key = idempotency_key(payload)
    fingerprint = _uc.fingerprint(payload)
    event_id = resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    expected_event_version = _uc.expected_version(payload)
    rows = _work_rows(payload)

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )

    runner = IdempotentMutationRunner()
    keys = show_and_sell_marker(caller_id=caller_id, operation=CONFIRM_WORK_FIELD, scope=event_id, idempotency_key=key)
    replayed = replay(
        runner,
        keys,
        fingerprint,
        CONFIRM_WORK_FIELD,
        lambda stored: _work_answer(event_id, rows, show_and_sell_models.load_show_and_sell_or_not_found(event_id)),
    )
    if replayed is not None:
        return replayed

    show_and_sell_models.require_work_confirmable(event_row)
    require_read_version(event_row, expected_event_version)
    signup_rows = show_and_sell_models.event_signup_rows(event_id)
    targets = _work_row_targets(event_row, rows, signup_rows)
    competing_counts, extra_obligations = _refuse_work_budget(event_row, rows, signup_rows)

    now_iso = utc_now_iso()
    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=event_id)
    for row, signup in targets:
        plan.add(
            *show_and_sell_models.confirm_signup_work_action(
                show_and_sell_id=event_id,
                slot_id=str(row["slotId"]),
                profile_id=str(row["profileId"]),
                expected_version=show_and_sell_models.normalize_required_version(
                    signup.get(show_and_sell_models.VERSION_ATTRIBUTE, 1)
                ),
                actual_minutes=int(row["actualMinutes"]),
                confirmed_by_account_id=caller_id,
                updated_at=now_iso,
            )
        )
    plan.add(
        *show_and_sell_models.signup_correction_event_version_action(
            show_and_sell_id=event_id,
            expected_version=expected_event_version,
            updated_at=now_iso,
        )
    )

    answer_event_row = dict(event_row)
    answer_event_row[show_and_sell_models.VERSION_ATTRIBUTE] = expected_event_version + 1
    build_result = once(
        lambda: _work_answer(
            event_id,
            rows,
            answer_event_row,
            competing_counts=competing_counts,
            re_finalization_obligation_actions=extra_obligations,
        )
    )
    outcome = runner.execute(
        keys,
        plan,
        operation=CONFIRM_WORK_FIELD,
        fingerprint=fingerprint,
        result_id=event_id,
        load_result=lambda stored: _work_answer(
            event_id,
            rows,
            answer_event_row,
            competing_counts=competing_counts,
            re_finalization_obligation_actions=extra_obligations,
        ),
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    answer = build_result()
    log.info(
        "Show & Sell work confirmed",
        show_and_sell_id=event_id,
        caller_id=caller_id,
        work_rows=len(rows),
        total_confirmed_minutes=answer["preview"]["totalConfirmedMinutes"],
    )
    return answer


def show_and_sell_signups(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    event_row = event_admin_guard(event, caller_id)
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    raw_status = optional_argument(event, "status")
    status = None if raw_status is None else show_and_sell_models.normalize_signup_status(raw_status)
    page_arg = _uc.page_argument(event)
    limit = parse_page_limit(page_arg)
    scope = cursor_scope(f"{SHOW_AND_SELL_SIGNUPS_FIELD}#{event_id}#{status or 'ALL'}")
    boundary = decode_string_cursor(scope, parse_page_cursor(page_arg), expected_count=1)
    rows, has_more = show_and_sell_models.event_signup_rows_page(
        event_id,
        status=status,
        limit=limit,
        start_sk=boundary[0] if boundary else None,
    )
    page = dict(
        keyset_page_response(
            rows,
            has_more=has_more,
            scope=scope,
            boundary_of=lambda row: [str(row["sk"])],
        )
    )
    page["items"] = [show_and_sell_models.signup_admin_payload(row) for row in page["items"]]
    return page


def _sale_sort_key(row: Mapping[str, Any]) -> Tuple[str, str]:
    return (
        str(row.get(show_and_sell_sale_models.SALE_AT_ATTRIBUTE) or ""),
        str(row.get(show_and_sell_sale_models.SALE_ID_ATTRIBUTE) or ""),
    )


def show_and_sell_sales(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    # Uses keyset pagination over event_sale_rows: saleId is a random UUID and
    # no GSI orders sales by (saleAt, saleId) ascending without schema changes.
    event_row = event_admin_guard(event, caller_id)
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    raw_status = optional_argument(event, "status")
    status = None if raw_status is None else show_and_sell_sale_models.normalize_sale_status(raw_status)
    rows = [
        row
        for row in show_and_sell_sale_models.event_sale_rows(event_id)
        if status is None or str(row.get(show_and_sell_sale_models.STATUS_ATTRIBUTE) or "") == status
    ]
    rows.sort(key=_sale_sort_key)
    scope = cursor_scope(f"{SHOW_AND_SELL_SALES_FIELD}#{event_id}#{status or 'ALL'}")
    page = dict(
        paginate_keyset_page(
            rows,
            key_of=_sale_sort_key,
            scope=scope,
            page=_uc.page_argument(event),
            descending=False,
        )
    )
    page["items"] = [show_and_sell_sale_models.sale_payload(row) for row in page["items"]]
    return page
