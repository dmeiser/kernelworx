from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, cast

if TYPE_CHECKING:  # pragma: no cover
    from .inventory_operations import (
        _position_payload,
        _show_and_sell_marker,
    )
    from .unit_common import (
        MAX_TRANSACTION_ACTIONS,
        AbstractSet,
        AppError,
        ErrorCode,
        IdempotentMutationRunner,
        WritePlan,
        _campaign_admin_guard,
        _catalog_or_not_found,
        _catalog_products,
        _expected_version,
        _fingerprint,
        _idempotency_key,
        _number,
        _once,
        _optional_argument,
        _page_argument,
        _query_argument,
        _read_expected_version,
        _replay,
        _require_catalog_products,
        _require_input,
        _require_unit_admin_or_not_found,
        _resource_id,
        _update_fingerprint,
        allocation_models,
        batch_check_profile_access,
        check_profile_access,
        ensure_campaign_id,
        ensure_profile_id,
        get_logger,
        inventory_models,
        paginate_page,
        put_new_item_action,
        require_profile_access,
        route_unit_event,
        sale_payment_models,
        show_and_sell_finalization_models,
        show_and_sell_models,
        show_and_sell_sale_models,
        tables,
        unit_auth,
        unit_campaign_models,
        unit_models,
        utc_now_iso,
        wire_key,
        wire_value,
    )
else:  # pragma: no cover
    try:  # pragma: no cover
        from handlers.inventory_operations import (
            _position_payload,
            _show_and_sell_marker,
        )
        from handlers.unit_common import (
            MAX_TRANSACTION_ACTIONS,
            AbstractSet,
            AppError,
            ErrorCode,
            IdempotentMutationRunner,
            WritePlan,
            _campaign_admin_guard,
            _catalog_or_not_found,
            _catalog_products,
            _expected_version,
            _fingerprint,
            _idempotency_key,
            _number,
            _once,
            _optional_argument,
            _page_argument,
            _query_argument,
            _read_expected_version,
            _replay,
            _require_catalog_products,
            _require_input,
            _require_unit_admin_or_not_found,
            _resource_id,
            _update_fingerprint,
            allocation_models,
            batch_check_profile_access,
            check_profile_access,
            ensure_campaign_id,
            ensure_profile_id,
            get_logger,
            inventory_models,
            paginate_page,
            put_new_item_action,
            require_profile_access,
            route_unit_event,
            sale_payment_models,
            show_and_sell_finalization_models,
            show_and_sell_models,
            show_and_sell_sale_models,
            tables,
            unit_auth,
            unit_campaign_models,
            unit_models,
            utc_now_iso,
            wire_key,
            wire_value,
        )
    except ModuleNotFoundError:  # pragma: no cover
        from .inventory_operations import (
            _position_payload,
            _show_and_sell_marker,
        )
        from .unit_common import (
            MAX_TRANSACTION_ACTIONS,
            AbstractSet,
            AppError,
            ErrorCode,
            IdempotentMutationRunner,
            WritePlan,
            _campaign_admin_guard,
            _catalog_or_not_found,
            _catalog_products,
            _expected_version,
            _fingerprint,
            _idempotency_key,
            _number,
            _once,
            _optional_argument,
            _page_argument,
            _query_argument,
            _read_expected_version,
            _replay,
            _require_catalog_products,
            _require_input,
            _require_unit_admin_or_not_found,
            _resource_id,
            _update_fingerprint,
            allocation_models,
            batch_check_profile_access,
            check_profile_access,
            ensure_campaign_id,
            ensure_profile_id,
            get_logger,
            inventory_models,
            paginate_page,
            put_new_item_action,
            require_profile_access,
            route_unit_event,
            sale_payment_models,
            show_and_sell_finalization_models,
            show_and_sell_models,
            show_and_sell_sale_models,
            tables,
            unit_auth,
            unit_campaign_models,
            unit_models,
            utc_now_iso,
            wire_key,
            wire_value,
        )


if TYPE_CHECKING:  # pragma: no cover
    from ..utils.errors import AppError as AppErrorType
    from ..utils.handlers import lambda_handler as with_error_handling
else:  # pragma: no cover
    try:
        from utils.handlers import lambda_handler as with_error_handling
    except ModuleNotFoundError:
        from ..utils.handlers import lambda_handler as with_error_handling

CREATE_SHOW_AND_SELL_FIELD = "createShowAndSell"


UPDATE_SHOW_AND_SELL_FIELD = "updateShowAndSell"


UPDATE_ROUNDING_DRAFT_FIELD = "updateShowAndSellRoundingDraft"


FINALIZE_SHOW_AND_SELL_FIELD = "finalizeShowAndSell"


REOPEN_SHOW_AND_SELL_FIELD = "reopenShowAndSell"


CANCEL_SHOW_AND_SELL_FIELD = "cancelShowAndSell"


SHOW_AND_SELL_FIELD = "showAndSell"


SHOW_AND_SELLS_FIELD = "showAndSells"


SHOW_AND_SELL_ID_ARGUMENT = "showAndSellId"


ASSIGN_SHOW_AND_SELL_INVENTORY_FIELD = "assignShowAndSellInventory"


EVENT_INVENTORY_ALLOCATIONS_FIELD = "eventInventoryAllocations"


UPSERT_SLOT_FIELD = "upsertShowAndSellSlot"


DELETE_SLOT_FIELD = "deleteShowAndSellSlot"


SIGNUP_SCOUT_FIELD = "signupScoutForShowAndSellSlot"


CANCEL_SIGNUP_FIELD = "cancelShowAndSellSignup"


CONFIRM_WORK_FIELD = "confirmShowAndSellWork"


SHOW_AND_SELL_SALES_FIELD = "showAndSellSales"


SHOW_AND_SELL_FINALIZATION_PREVIEW_FIELD = "showAndSellFinalizationPreview"


SHOW_AND_SELL_FINALIZATIONS_FIELD = "showAndSellFinalizations"


SHOW_AND_SELL_FINALIZATION_FIELD = "showAndSellFinalization"


FINALIZATION_ID_ARGUMENT = "finalizationId"


FINALIZATION_SALE_SNAPSHOTS_FIELD = "showAndSellFinalizationSaleSnapshots"


FINALIZATION_WORK_SNAPSHOTS_FIELD = "showAndSellFinalizationWorkSnapshots"


FINALIZATION_RETURN_LINES_FIELD = "showAndSellFinalizationReturnLines"


FINALIZATION_CREDITS_FIELD = "showAndSellFinalizationCredits"


UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD = "unitCampaignCreditAllocations"


UNIT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD = "unitCampaignPendingAllocations"


SHOW_AND_SELL_SIGNUPS_FIELD = "showAndSellSignups"


_EVENT_INPUT_BOOKKEEPING = frozenset({"idempotency", "version", SHOW_AND_SELL_ID_ARGUMENT})


_ALLOCATION_FILTER_ORDER: tuple[str, ...] = ("productId", "showAndSellId", "status")


def _event_admin_guard(event: Dict[str, Any], caller_id: str, name: str = SHOW_AND_SELL_ID_ARGUMENT) -> Dict[str, Any]:
    stored: Dict[str, Any] = dict(show_and_sell_models.load_show_and_sell_or_not_found(_query_argument(event, name)))
    _require_unit_admin_or_not_found(
        caller_id, str(stored[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )
    return stored


def _event_detail(event_row: Mapping[str, Any]) -> Dict[str, Any]:
    payload: Dict[str, Any] = dict(show_and_sell_models.event_admin_payload(event_row))
    payload["allocations"] = _event_allocations_payload(event_row)
    payload["slots"] = _event_slots_payload(str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]))
    return payload


def _event_allocations_payload(event_row: Mapping[str, Any]) -> List[Dict[str, Any]]:
    return [show_and_sell_models.allocation_payload(row) for row in show_and_sell_models.event_allocations(event_row)]


def _event_slots_payload(event_id: str) -> List[Dict[str, Any]]:
    return [
        show_and_sell_models.slot_admin_payload(row)
        for row in sorted(
            show_and_sell_models.event_slot_rows(event_id),
            key=lambda row: (str(row.get(show_and_sell_models.START_AT_ATTRIBUTE) or ""), str(row.get("slotId") or "")),
        )
    ]


def _event_list_filters(event: Dict[str, Any]) -> Dict[str, Any]:
    arguments = event.get("arguments")
    status = arguments.get("status") if isinstance(arguments, Mapping) else None
    range_value = arguments.get("dateRange") if isinstance(arguments, Mapping) else None
    start_at, end_at = inventory_models.normalize_date_range(range_value)
    return {
        "status": None if status is None else show_and_sell_models.normalize_event_status(status),
        "startAt": start_at,
        "endAt": end_at,
    }


def _event_in_window(event_row: Mapping[str, Any], filters: Mapping[str, Any]) -> bool:
    start = str(event_row.get(show_and_sell_models.START_AT_ATTRIBUTE) or "")
    lower = filters.get("startAt")
    upper = filters.get("endAt")
    if isinstance(lower, str) and start < lower:
        return False
    return not (isinstance(upper, str) and start > upper)


def _event_has_state(event_row: Mapping[str, Any], wanted: Optional[str]) -> bool:
    if wanted is None:
        return True
    return bool(show_and_sell_models.derive_event_status(event_row) == wanted)


def _create_show_and_sell(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    unit_campaign_id = _resource_id(payload, "unitCampaignId")

    campaign = unit_campaign_models.load_unit_campaign_or_not_found(unit_campaign_id)
    try:
        unit = unit_models.load_unit_or_not_found(str(campaign["unitId"]))
    except AppError as refused:
        if refused.error_code == ErrorCode.NOT_FOUND:
            raise AppError(ErrorCode.NOT_FOUND, "Unit Campaign not found") from None
        raise
    _require_unit_admin_or_not_found(caller_id, str(campaign["unitId"]), "Unit Campaign not found")

    runner = IdempotentMutationRunner()
    keys = _show_and_sell_marker(
        caller_id=caller_id, operation=CREATE_SHOW_AND_SELL_FIELD, scope=unit_campaign_id, idempotency_key=key
    )
    replayed = _replay(runner, keys, fingerprint, CREATE_SHOW_AND_SELL_FIELD, _load_event_answer)
    if replayed is not None:
        return replayed

    event_id = show_and_sell_models.new_show_and_sell_id()
    item = show_and_sell_models.build_show_and_sell_item(
        show_and_sell_id=event_id,
        unit_id=str(campaign["unitId"]),
        unit_campaign_id=unit_campaign_id,
        location_name=payload.get("locationName"),
        address=payload.get("address"),
        start_at=payload.get("startAt"),
        end_at=payload.get("endAt"),
        split_method=payload.get("splitMethod") or unit.get("splitDefault"),
        we_owe_enabled=payload.get("weOweEnabled"),
        created_by_account_id=caller_id,
        now_iso=utc_now_iso(),
    )

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=event_id)
    plan.add(*show_and_sell_models.put_show_and_sell_action(item))
    build_result = _once(lambda: _event_detail(item))
    outcome = runner.execute(
        keys,
        plan,
        operation=CREATE_SHOW_AND_SELL_FIELD,
        fingerprint=fingerprint,
        result_id=event_id,
        load_result=_load_event_answer,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    created = build_result()
    log.info(
        "Show & Sell created",
        show_and_sell_id=event_id,
        unit_campaign_id=unit_campaign_id,
        caller_id=caller_id,
        start_at=created["startAt"],
    )
    return created


def _load_event_answer(stored_id: str) -> Dict[str, Any]:
    return _event_detail(show_and_sell_models.load_show_and_sell_or_not_found(stored_id))


def _event_update_changes(payload: Mapping[str, Any]) -> Dict[str, Any]:
    offered = {name: value for name, value in payload.items() if name not in _EVENT_INPUT_BOOKKEEPING}
    changes = show_and_sell_models.writable_changes(offered)
    normalized: Dict[str, Any] = {}
    if changes.get(show_and_sell_models.LOCATION_NAME_ATTRIBUTE) is not None:
        normalized[show_and_sell_models.LOCATION_NAME_ATTRIBUTE] = show_and_sell_models.normalize_location_name(
            changes[show_and_sell_models.LOCATION_NAME_ATTRIBUTE]
        )
    if show_and_sell_models.ADDRESS_ATTRIBUTE in changes:
        normalized[show_and_sell_models.ADDRESS_ATTRIBUTE] = show_and_sell_models.normalize_address(
            changes[show_and_sell_models.ADDRESS_ATTRIBUTE]
        )
    if changes.get(show_and_sell_models.SPLIT_METHOD_ATTRIBUTE) is not None:
        normalized[show_and_sell_models.SPLIT_METHOD_ATTRIBUTE] = show_and_sell_models.normalize_split_method(
            changes[show_and_sell_models.SPLIT_METHOD_ATTRIBUTE]
        )
    if changes.get(show_and_sell_models.WE_OWE_ENABLED_ATTRIBUTE) is not None:
        normalized[show_and_sell_models.WE_OWE_ENABLED_ATTRIBUTE] = show_and_sell_models.normalize_we_owe_enabled(
            changes[show_and_sell_models.WE_OWE_ENABLED_ATTRIBUTE]
        )
    if not normalized:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"At least one of {', '.join(sorted(show_and_sell_models.WRITABLE_FIELDS))} must be provided.",
        )
    return normalized


def _require_read_version(row: Mapping[str, Any], expected_version: int, noun: str = "event") -> None:
    read_version = show_and_sell_models.normalize_required_version(row.get(show_and_sell_models.VERSION_ATTRIBUTE, 1))
    if expected_version == read_version:
        return
    raise AppError(
        ErrorCode.CONFLICT,
        f"This {noun} was updated elsewhere. Refresh and try again.",
        details={
            "subcode": "VERSION_MISMATCH",
            "expectedVersion": expected_version,
            "currentVersion": read_version,
        },
    )


def _refuse_unsafe_we_owe_disable(event_row: Mapping[str, Any], changes: Mapping[str, Any], event_id: str) -> None:
    turning_off = changes.get(show_and_sell_models.WE_OWE_ENABLED_ATTRIBUTE) is False
    if not turning_off or not bool(event_row.get(show_and_sell_models.WE_OWE_ENABLED_ATTRIBUTE)):
        return
    obligations = show_and_sell_models.event_we_owe_rows(event_id)
    if not show_and_sell_models.we_owe_disable_blocked(obligations):
        return
    open_count = sum(
        1 for row in obligations if str(row.get("status") or "") == show_and_sell_models.WE_OWE_STATUS_OPEN
    )
    raise AppError(
        ErrorCode.CONFLICT,
        (
            f"This event still has {open_count} open We Owe obligation(s). Close or cancel them before "
            "turning We Owe off, so no buyer is left owing and unaccounted for."
        ),
        details={"subcode": "WE_OWE_OBLIGATIONS_OPEN", "openObligationCount": open_count},
    )


def _update_show_and_sell(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _update_fingerprint(payload)
    event_id = _resource_id(payload, show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE)
    expected_version = _expected_version(payload)

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    _require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )

    runner = IdempotentMutationRunner()
    keys = _show_and_sell_marker(
        caller_id=caller_id, operation=UPDATE_SHOW_AND_SELL_FIELD, scope=event_id, idempotency_key=key
    )
    replayed = _replay(runner, keys, fingerprint, UPDATE_SHOW_AND_SELL_FIELD, _load_event_answer)
    if replayed is not None:
        return replayed

    _require_read_version(event_row, expected_version)
    changes = _event_update_changes(payload)
    show_and_sell_models.require_editable(event_row)
    _refuse_unsafe_we_owe_disable(event_row, changes, event_id)

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=event_id)
    plan.add(
        *show_and_sell_models.update_event_settings_action(
            show_and_sell_id=event_id,
            expected_version=expected_version,
            changes=changes,
            updated_by_account_id=caller_id,
            updated_at=utc_now_iso(),
        )
    )
    build_result = _once(lambda: _load_event_answer(event_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=UPDATE_SHOW_AND_SELL_FIELD,
        fingerprint=fingerprint,
        result_id=event_id,
        load_result=_load_event_answer,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    updated = build_result()
    log.info(
        "Show & Sell updated",
        show_and_sell_id=event_id,
        caller_id=caller_id,
        version=updated["version"],
        changed=sorted(changes),
    )
    return updated


def _cancellation_reads(event_row: Mapping[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    signups = show_and_sell_models.active_signups(event_id)
    profiles: List[str] = []
    commitments: List[Dict[str, Any]] = []
    for signup in signups:
        profile_id = str(signup[show_and_sell_models.PROFILE_ID_ATTRIBUTE])
        if profile_id not in profiles:
            profiles.append(profile_id)
        commitments.extend(
            row
            for row in show_and_sell_models.active_commitments(profile_id, event_id)
            if str(row.get(show_and_sell_models.SLOT_ID_ATTRIBUTE) or "")
            == str(signup[show_and_sell_models.SLOT_ID_ATTRIBUTE])
        )
    return {
        "allocations": show_and_sell_models.open_allocations(event_row),
        "signups": signups,
        "profiles": profiles,
        "commitments": commitments,
        "slots": show_and_sell_models.slots_holding_signups(event_id),
    }


def _stage_cancellation_writes(
    plan: Any,
    event_row: Mapping[str, Any],
    reads: Mapping[str, List[Dict[str, Any]]],
    *,
    event_id: str,
    expected_version: int,
    caller_id: str,
    reason: str,
    now_iso: str,
    idempotency_key: str,
) -> None:
    plan.add(
        *show_and_sell_models.cancel_event_action(
            show_and_sell_id=event_id,
            expected_version=expected_version,
            cancelled_by_account_id=caller_id,
            cancelled_at=now_iso,
            reason=reason,
        )
    )
    for allocation in reads["allocations"]:
        remaining = int(allocation.get(inventory_models.REMAINING_QTY, 0) or 0)
        released_total = int(allocation.get(inventory_models.RELEASED_QTY, 0) or 0) + remaining
        plan.add(
            *show_and_sell_models.cancel_allocation_action(
                allocation=allocation, released_total=released_total, updated_at=now_iso
            )
        )
        plan.add(
            *show_and_sell_models.event_release_movement_action(
                event=event_row,
                allocation=allocation,
                released_qty=remaining,
                actor_account_id=caller_id,
                occurred_at=now_iso,
                idempotency_key=idempotency_key,
            )
        )
    new_signup_versions: Dict[Tuple[str, str], int] = {}
    for signup in reads["signups"]:
        signup_version = show_and_sell_models.normalize_required_version(signup.get("version", 1))
        slot_id = str(signup[show_and_sell_models.SLOT_ID_ATTRIBUTE])
        profile_id = str(signup[show_and_sell_models.PROFILE_ID_ATTRIBUTE])
        new_signup_versions[(profile_id, slot_id)] = signup_version + 1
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
    for commitment in reads["commitments"]:
        pair = (
            str(commitment[show_and_sell_models.PROFILE_ID_ATTRIBUTE]),
            str(commitment[show_and_sell_models.SLOT_ID_ATTRIBUTE]),
        )
        plan.add(
            *show_and_sell_models.cancel_commitment_action(
                commitment=commitment,
                new_version=new_signup_versions[pair],
                updated_at=now_iso,
            )
        )
    for guard_profile_id in reads["profiles"]:
        plan.add(*show_and_sell_models.bump_commitment_guard_action(profile_id=guard_profile_id, updated_at=now_iso))
    for slot in reads["slots"]:
        plan.add(
            *show_and_sell_models.zero_slot_counter_action(
                show_and_sell_id=event_id,
                slot_id=str(slot[show_and_sell_models.SLOT_ID_ATTRIBUTE]),
                expected_version=show_and_sell_models.normalize_required_version(slot.get("version", 1)),
                updated_at=now_iso,
            )
        )


def _cancellation_answer(event_id: str) -> Dict[str, Any]:
    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    stamp = str(event_row.get(show_and_sell_models.CANCELLED_AT_ATTRIBUTE) or "")
    released = [
        show_and_sell_models.allocation_payload(row)
        for row in show_and_sell_models.event_allocations(event_row)
        if _written_by_this_commit(row, stamp)
    ]
    signups = [
        show_and_sell_models.signup_admin_payload(row)
        for row in show_and_sell_models.event_signup_rows(event_id)
        if _written_by_this_commit(row, stamp)
    ]
    return {"event": _event_detail(event_row), "releasedAllocations": released, "cancelledSignups": signups}


def _written_by_this_commit(row: Mapping[str, Any], cancelled_at: str) -> bool:
    status = str(row.get(show_and_sell_models.STATUS_ATTRIBUTE) or "")
    if status not in (inventory_models.ALLOCATION_CANCELLED, show_and_sell_models.SIGNUP_CANCELLED):
        return False
    return str(row.get(show_and_sell_models.UPDATED_AT_ATTRIBUTE) or "") == cancelled_at


def _cancel_show_and_sell(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    event_id = _resource_id(payload, show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE)
    expected_version = _expected_version(payload)
    reason = show_and_sell_models.normalize_cancellation_reason(payload.get("reason"))

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    _require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )

    runner = IdempotentMutationRunner()
    keys = _show_and_sell_marker(
        caller_id=caller_id, operation=CANCEL_SHOW_AND_SELL_FIELD, scope=event_id, idempotency_key=key
    )
    replayed = _replay(runner, keys, fingerprint, CANCEL_SHOW_AND_SELL_FIELD, _cancellation_answer)
    if replayed is not None:
        return replayed

    _require_read_version(event_row, expected_version)
    show_and_sell_models.require_cancellable(event_row)
    reads = _cancellation_reads(event_row)

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=event_id)
    _stage_cancellation_writes(
        plan,
        event_row,
        reads,
        event_id=event_id,
        expected_version=expected_version,
        caller_id=caller_id,
        reason=reason,
        now_iso=utc_now_iso(),
        idempotency_key=key,
    )
    build_result = _once(lambda: _cancellation_answer(event_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=CANCEL_SHOW_AND_SELL_FIELD,
        fingerprint=fingerprint,
        result_id=event_id,
        load_result=_cancellation_answer,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    cancelled = build_result()
    log.info(
        "Show & Sell cancelled",
        show_and_sell_id=event_id,
        caller_id=caller_id,
        allocations=len(cancelled["releasedAllocations"]),
        signups=len(cancelled["cancelledSignups"]),
        planned_actions=plan.action_count,
    )
    return cancelled


def _show_and_sell(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    return _event_detail(_event_admin_guard(event, caller_id))


def _show_and_sells(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    campaign = _campaign_admin_guard(event, caller_id, "unitCampaignId")
    unit_campaign_id = str(campaign["unitCampaignId"])
    filters = _event_list_filters(event)
    rows = [
        row for row in show_and_sell_models.list_campaign_events(unit_campaign_id) if _event_in_window(row, filters)
    ]
    rows = [row for row in rows if _event_has_state(row, filters["status"])]
    token = "#".join("" if filters[name] is None else str(filters[name]) for name in ("status", "startAt", "endAt"))
    page = dict(paginate_page(rows, f"{SHOW_AND_SELLS_FIELD}#{unit_campaign_id}#{token}", _page_argument(event)))
    page["items"] = [_event_detail(row) for row in page["items"]]
    return page


def _eligible_scout_ids(caller_id: str, unit_campaign_id: str) -> List[Dict[str, Any]]:
    roster = unit_campaign_models.list_memberships(unit_campaign_id, consistent_read=True)
    profile_ids = [str(row["profileId"]) for row in roster]
    if not profile_ids:
        return []
    accessible = batch_check_profile_access(caller_id, profile_ids, "READ")
    return [row for row in roster if str(row["profileId"]) in accessible]


def _opportunity_answer(
    event_row: Mapping[str, Any], *, timezone_name: str, signups: Sequence[Mapping[str, Any]]
) -> Dict[str, Any]:
    slots = show_and_sell_models.event_slot_rows(str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]))
    ordered = sorted(slots, key=lambda row: (str(row.get("startAt") or ""), str(row.get("slotId") or "")))
    starts = {str(row.get("slotId") or ""): str(row.get("startAt") or "") for row in ordered}
    signups = sorted(
        signups, key=lambda row: (starts.get(str(row.get("slotId") or ""), ""), str(row.get("slotId") or ""))
    )
    return dict(
        show_and_sell_models.opportunity_payload(
            event_row,
            timezone_name=timezone_name,
            slots=ordered,
            signups=signups,
        )
    )


def _signup_rows_for(event_id: str, profile_ids: Sequence[str]) -> List[Dict[str, Any]]:
    wanted = set(profile_ids)
    rows = [
        row
        for row in show_and_sell_models.event_signup_rows(event_id)
        if str(row.get(show_and_sell_models.PROFILE_ID_ATTRIBUTE) or "") in wanted
    ]
    return sorted(rows, key=lambda row: (str(row.get("slotId") or ""), str(row.get("profileId") or "")))


def _roster_membership_split(eligible: Sequence[Mapping[str, Any]]) -> Tuple[List[str], List[str]]:
    active: List[str] = []
    former: List[str] = []
    for row in eligible:
        profile_id = str(row["profileId"])
        if str(row.get("status") or "") == unit_campaign_models.MEMBERSHIP_STATUS_ACTIVE:
            active.append(profile_id)
        else:
            former.append(profile_id)
    return active, former


def _visible_opportunities(
    unit_campaign_id: str,
    *,
    active_ids: Sequence[str],
    former_ids: Sequence[str],
    include_past: bool,
) -> List[Tuple[Dict[str, Any], List[Dict[str, Any]]]]:
    all_ids = list(active_ids) + list(former_ids)
    candidates: List[Tuple[Dict[str, Any], List[Dict[str, Any]]]] = []
    for event_row in show_and_sell_models.list_campaign_events(unit_campaign_id):
        state = show_and_sell_models.derive_event_status(event_row)
        if state == show_and_sell_models.STATUS_CANCELLED:
            continue
        if not include_past and state not in show_and_sell_models.OPEN_STATUSES:
            continue
        event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
        signups = _signup_rows_for(event_id, all_ids)
        if not active_ids and not any(str(row.get("profileId") or "") in former_ids for row in signups):
            continue
        candidates.append((dict(event_row), signups))
    return candidates


def _assignment_targets(payload: Mapping[str, Any]) -> List[allocation_models.AllocationTarget]:
    return cast(
        List[allocation_models.AllocationTarget],
        allocation_models.normalize_allocation_targets(payload.get("items")),
    )


def _assignment_sections(
    unit_campaign_id: str, product_ids: Sequence[str]
) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
    return dict(inventory_models.campaign_product_sections(unit_campaign_id, product_ids))


def _section_balance(section: Mapping[str, List[Dict[str, Any]]]) -> Optional[Dict[str, Any]]:
    return section["balance"][0] if section["balance"] else None


def _event_allocation_row(allocations: Sequence[Mapping[str, Any]], event_id: str) -> Optional[Dict[str, Any]]:
    for row in allocations:
        if str(row.get(show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE) or "") == event_id:
            return cast(Dict[str, Any], row)
    return None


def _refuse_concurrent_over_assignment(conflict: allocation_models.ConcurrentConflict) -> None:
    raise AppError(
        ErrorCode.CONFLICT,
        allocation_models.conflict_message(conflict),
        details={
            "subcode": allocation_models.CONCURRENT_OVER_ASSIGNMENT,
            "productId": conflict.product_id,
            "currentStockQty": conflict.current_stock_qty,
            "assignedQty": conflict.assigned_qty,
            "overageQty": conflict.overage_qty,
            "at": conflict.at,
        },
    )


def _plan_live_assignments(
    event_row: Mapping[str, Any],
    targets: Sequence[allocation_models.AllocationTarget],
    sections: Mapping[str, Mapping[str, List[Dict[str, Any]]]],
    event_id: str,
) -> List[allocation_models.AllocationChange]:
    existing_by_product = {
        target.product_id: _event_allocation_row(
            sections[target.product_id]["allocations"],
            event_id,
        )
        for target in targets
    }
    changes: List[allocation_models.AllocationChange] = allocation_models.plan_allocation_targets(
        event_row, targets, existing_by_product
    )
    for change in changes:
        section = sections[change.product_id]
        existing = existing_by_product[change.product_id]
        conflict = allocation_models.concurrent_conflict(
            product_id=change.product_id,
            sellable_qty=inventory_models.sellable_kernel_qty(_section_balance(section)),
            start_at=change.start_at,
            end_at=change.end_at,
            remaining_qty=change.remaining_qty,
            other_allocations=[row for row in section["allocations"] if row is not existing],
            current_allocation=existing,
        )
        if conflict is not None:
            _refuse_concurrent_over_assignment(conflict)
    return changes


def _stage_assignment_writes(
    plan: Any,
    event_row: Mapping[str, Any],
    changes: Sequence[allocation_models.AllocationChange],
    sections: Mapping[str, Mapping[str, List[Dict[str, Any]]]],
    *,
    event_id: str,
    product_ids: Sequence[str],
    expected_version: int,
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
) -> None:
    for change in changes:
        section = sections[change.product_id]
        balance = _section_balance(section)
        balance_version: Optional[int] = None
        if balance is not None:
            balance_expected_version = _number(balance[inventory_models.VERSION_ATTRIBUTE])
            balance_version = balance_expected_version + 1
            plan.add(
                *inventory_models.inventory_balance_delta_action(
                    unit_campaign_id=change.unit_campaign_id,
                    product_id=change.product_id,
                    existing=balance,
                    expected_version=balance_expected_version,
                    now_iso=now_iso,
                )
            )
        if change.creates_row:
            plan.add(
                *show_and_sell_models.put_allocation_action(
                    inventory_models.build_event_inventory_allocation_item(
                        unit_campaign_id=change.unit_campaign_id,
                        product_id=change.product_id,
                        show_and_sell_id=change.show_and_sell_id,
                        start_at=change.start_at,
                        end_at=change.end_at,
                        allocated_qty=change.allocated_qty,
                        status=change.status,
                        sold_qty=change.sold_qty,
                        released_qty=change.released_qty,
                        now_iso=now_iso,
                    )
                )
            )
        else:
            existing = _event_allocation_row(section["allocations"], event_id)
            if existing is None:  # pragma: no cover - the planner only answers "update" for a row it read
                raise AppError(
                    ErrorCode.INTERNAL_ERROR,
                    f"{change.product_id} allocation row disappeared between this request's read and its write",
                )
            plan.add(
                *show_and_sell_models.assignment_allocation_action(
                    allocation=existing,
                    allocated_qty=change.allocated_qty,
                    remaining_qty=change.remaining_qty,
                    updated_at=now_iso,
                )
            )
        plan.add(
            *show_and_sell_models.event_assignment_movement_action(
                event=event_row,
                product_id=change.product_id,
                movement_type=change.movement_type,
                assigned_delta=change.assigned_delta,
                inventory_version=balance_version,
                actor_account_id=caller_id,
                occurred_at=now_iso,
                idempotency_key=idempotency_key,
            )
        )
    plan.add(
        *show_and_sell_models.assignment_event_action(
            show_and_sell_id=event_id,
            expected_version=expected_version,
            product_ids=product_ids,
            updated_by_account_id=caller_id,
            updated_at=now_iso,
        )
    )


def _assignment_answer(event_row: Mapping[str, Any]) -> Dict[str, Any]:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    unit_campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    product_ids = show_and_sell_models.normalize_product_ids(event_row.get(show_and_sell_models.PRODUCT_IDS_ATTRIBUTE))
    sections = inventory_models.campaign_product_sections(unit_campaign_id, product_ids)
    allocations: List[Dict[str, Any]] = []
    positions: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    for product_id in product_ids:
        section = sections[product_id]
        allocations.extend(
            show_and_sell_models.allocation_payload(row)
            for row in section["allocations"]
            if str(row.get(show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE) or "") == event_id
        )
        positions.append(_position_payload(unit_campaign_id, product_id, section))
        warning = allocation_models.sequential_warning(
            product_id=product_id,
            sellable_qty=inventory_models.sellable_kernel_qty(_section_balance(section)),
            allocations=section["allocations"],
        )
        if warning is not None:
            warnings.append(warning)
    return {"allocations": allocations, "inventoryPositions": positions, "warnings": warnings}


def _load_assignment_answer(stored_id: str) -> Dict[str, Any]:
    return _assignment_answer(show_and_sell_models.load_show_and_sell_or_not_found(stored_id))


def _assign_show_and_sell_inventory(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    event_id = _resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    expected_version = _expected_version(payload)
    targets = _assignment_targets(payload)

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    _require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )

    runner = IdempotentMutationRunner()
    keys = _show_and_sell_marker(
        caller_id=caller_id,
        operation=ASSIGN_SHOW_AND_SELL_INVENTORY_FIELD,
        scope=event_id,
        idempotency_key=key,
    )
    replayed = _replay(runner, keys, fingerprint, ASSIGN_SHOW_AND_SELL_INVENTORY_FIELD, _load_assignment_answer)
    if replayed is not None:
        return replayed

    _require_read_version(event_row, expected_version)
    state = show_and_sell_models.require_editable(event_row)
    reopened = state == show_and_sell_models.STATUS_REOPENED
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    campaign = unit_campaign_models.load_unit_campaign_or_not_found(campaign_id)
    _require_catalog_products(campaign, [target.product_id for target in targets])
    sections = _assignment_sections(campaign_id, [target.product_id for target in targets])
    now_iso = utc_now_iso()

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=event_id)
    if reopened:
        product_ids = allocation_models.draft_product_ids(event_row, targets)
        _require_event_finalization_feasible(event_row, len(product_ids))
        plan.add(
            *show_and_sell_models.assignment_draft_action(
                show_and_sell_id=event_id,
                expected_version=expected_version,
                product_ids=product_ids,
                draft=allocation_models.draft_allocation_targets(event_row, targets),
                updated_by_account_id=caller_id,
                updated_at=now_iso,
            )
        )
        changes: List[allocation_models.AllocationChange] = []
    else:
        changes = _plan_live_assignments(event_row, targets, sections, event_id)
        product_ids = allocation_models.planned_product_ids(event_row, changes)
        _require_event_finalization_feasible(event_row, len(product_ids))
        _stage_assignment_writes(
            plan,
            event_row,
            changes,
            sections,
            event_id=event_id,
            product_ids=product_ids,
            expected_version=expected_version,
            caller_id=caller_id,
            idempotency_key=key,
            now_iso=now_iso,
        )

    build_result = _once(lambda: _load_assignment_answer(event_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=ASSIGN_SHOW_AND_SELL_INVENTORY_FIELD,
        fingerprint=fingerprint,
        result_id=event_id,
        load_result=_load_assignment_answer,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    answer = build_result()
    log.info(
        "Show & Sell inventory assigned",
        show_and_sell_id=event_id,
        caller_id=caller_id,
        products=len(changes),
        warnings=len(answer["warnings"]),
        draft_only=reopened,
    )
    return answer


def _allocation_filters(event: Dict[str, Any]) -> Dict[str, Any]:
    values: Dict[str, Any] = {}
    for name in ("productId", "showAndSellId"):
        raw = _optional_argument(event, name)
        values[name] = None if raw is None else inventory_models.normalize_inventory_id(raw, name)
    raw_status = _optional_argument(event, "status")
    values["status"] = None if raw_status is None else inventory_models.normalize_allocation_status(raw_status)
    return values


def _event_inventory_allocations(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    campaign = _campaign_admin_guard(event, caller_id, "unitCampaignId")
    unit_campaign_id = str(campaign["unitCampaignId"])
    filters = _allocation_filters(event)
    rows = inventory_models.campaign_allocation_rows(
        unit_campaign_id,
        product_id=filters["productId"],
        show_and_sell_id=filters["showAndSellId"],
        status=filters["status"],
    )
    token = "#".join("" if filters[name] is None else str(filters[name]) for name in _ALLOCATION_FILTER_ORDER)
    page = dict(
        paginate_page(rows, f"{EVENT_INVENTORY_ALLOCATIONS_FIELD}#{unit_campaign_id}#{token}", _page_argument(event))
    )
    page["items"] = [show_and_sell_models.allocation_payload(row) for row in page["items"]]
    return page


def _slot_target(payload: Mapping[str, Any]) -> Tuple[Optional[str], Optional[int]]:
    raw_slot = payload.get("slotId")
    slot_id = None if raw_slot is None else show_and_sell_models.normalize_slot_id(raw_slot)
    expected_slot_version = _read_expected_version(payload, "slotVersion")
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
        )
    )


def _load_slot_answer(event_id: str, stored_slot_id: str) -> Dict[str, Any]:
    return dict(
        show_and_sell_models.slot_admin_payload(show_and_sell_models.load_slot_or_not_found(event_id, stored_slot_id))
    )


def _upsert_show_and_sell_slot(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    event_id = _resource_id(payload, show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE)
    expected_event_version = _expected_version(payload)
    slot_id, expected_slot_version = _slot_target(payload)

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    _require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )

    runner = IdempotentMutationRunner()
    keys = _show_and_sell_marker(caller_id=caller_id, operation=UPSERT_SLOT_FIELD, scope=event_id, idempotency_key=key)
    replayed = _replay(runner, keys, fingerprint, UPSERT_SLOT_FIELD, lambda stored: _load_slot_answer(event_id, stored))
    if replayed is not None:
        return replayed

    _require_read_version(event_row, expected_event_version)
    show_and_sell_models.require_slots_writable(event_row)
    offer = _slot_offer(event_row, payload)
    slots, signups = _slot_board(event_id)

    existing: Optional[Dict[str, Any]] = None
    if slot_id is None:
        _refuse_slot_limit(slots)
        slot_id = show_and_sell_models.new_slot_id()
    else:
        existing = show_and_sell_models.load_slot_or_not_found(event_id, slot_id)
        _require_read_version(existing, cast(int, expected_slot_version), noun="slot")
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
        now_iso=now_iso,
    )

    build_result = _once(lambda: _load_slot_answer(event_id, slot_id))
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


def _delete_show_and_sell_slot(event: Dict[str, Any], caller_id: str) -> bool:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    event_id = _resource_id(payload, show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE)
    slot_id = show_and_sell_models.normalize_slot_id(payload.get("slotId"))
    expected_event_version = _expected_version(payload)

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    _require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )

    runner = IdempotentMutationRunner()
    keys = _show_and_sell_marker(caller_id=caller_id, operation=DELETE_SLOT_FIELD, scope=event_id, idempotency_key=key)
    replayed = _replay(runner, keys, fingerprint, DELETE_SLOT_FIELD, lambda stored: True)
    if replayed is not None:
        return True

    _require_read_version(event_row, expected_event_version)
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


def _signup_profile_id(payload: Mapping[str, Any]) -> str:
    return str(
        ensure_profile_id(
            show_and_sell_models.normalize_event_id(payload.get("profileId"), show_and_sell_models.PROFILE_ID_ATTRIBUTE)
        )
    )


def _signup_scout_identity(payload: Mapping[str, Any], event_row: Mapping[str, Any], caller_id: str) -> Dict[str, Any]:
    profile_id = _signup_profile_id(payload)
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


def _event_obligation_count(event_id: str) -> int:
    return sum(
        1
        for row in show_and_sell_models.event_we_owe_rows(event_id)
        if str(row.get("entityType")) == show_and_sell_sale_models.WE_OWE_ENTITY_TYPE
    )


def _active_event_sales(event_id: str) -> List[Dict[str, Any]]:
    return [
        dict(row)
        for row in show_and_sell_sale_models.event_sale_rows(event_id)
        if str(row.get(show_and_sell_sale_models.STATUS_ATTRIBUTE) or "")
        == show_and_sell_sale_models.SALE_STATUS_ACTIVE
    ]


def _event_sale_count(event_id: str) -> int:
    return len(_active_event_sales(event_id))


def _event_work_counts(event_id: str) -> Tuple[int, int]:
    confirmed = 0
    scouts: set[str] = set()
    for signup in show_and_sell_models.active_signups(event_id):
        if int(signup.get(show_and_sell_models.ACTUAL_MINUTES_ATTRIBUTE) or 0) > 0:
            confirmed += 1
            scouts.add(str(signup[show_and_sell_models.PROFILE_ID_ATTRIBUTE]))
    return confirmed, len(scouts)


def _re_approval_credit_count(event_row: Mapping[str, Any]) -> Optional[int]:
    fm = show_and_sell_finalization_models
    if show_and_sell_models.derive_event_status(event_row) != show_and_sell_models.STATUS_REOPENED:
        return None
    prior_id = event_row.get(show_and_sell_models.LATEST_FINALIZATION_ID_ATTRIBUTE)
    if not prior_id:
        return None
    return len(
        fm.finalization_credit_rows(str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]), str(prior_id))
    )


def _require_event_finalization_feasible(
    event_row: Mapping[str, Any],
    product_count: int,
    *,
    sale_delta: int = 0,
    obligation_delta: int = 0,
    confirmed_work_rows: Optional[int] = None,
    participating_scouts: Optional[int] = None,
    sale_count: Optional[int] = None,
) -> None:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    default_work_rows, default_scouts = _event_work_counts(event_id)
    base_sale_count = _event_sale_count(event_id) if sale_count is None else sale_count
    allocation_models.require_finalization_feasible(
        product_count,
        MAX_TRANSACTION_ACTIONS,
        confirmed_work_rows=default_work_rows if confirmed_work_rows is None else confirmed_work_rows,
        participating_scouts=default_scouts if participating_scouts is None else participating_scouts,
        sale_count=base_sale_count + sale_delta,
        we_owe_count=_event_obligation_count(event_id) + obligation_delta,
        re_approval_credit_count=_re_approval_credit_count(event_row),
    )


def _refuse_signup_budget(event_row: Mapping[str, Any], signups: Sequence[Mapping[str, Any]], profile_id: str) -> None:
    profiles = {str(row.get(show_and_sell_models.PROFILE_ID_ATTRIBUTE) or "") for row in signups}
    profiles.add(profile_id)
    confirmed = sum(1 for row in signups if int(row.get(show_and_sell_models.ACTUAL_MINUTES_ATTRIBUTE) or 0) > 0)
    _require_event_finalization_feasible(
        event_row,
        len(show_and_sell_models.event_allocations(event_row)),
        confirmed_work_rows=confirmed,
        participating_scouts=len(profiles),
    )


def _load_signup_answer(event_id: str, slot_id: str, profile_id: str) -> Dict[str, Any]:
    signup = show_and_sell_models.read_signup(event_id, slot_id, profile_id)
    if signup is None:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell signup not found")
    slot_row = show_and_sell_models.load_slot_or_not_found(event_id, slot_id)
    return dict(show_and_sell_models.signup_summary_payload(signup, slot_row))


def _signup_scout_for_show_and_sell_slot(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    event_id = _resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    slot_id = show_and_sell_models.normalize_slot_id(payload.get("slotId"))
    profile_id = _signup_profile_id(payload)

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    membership = _signup_scout_identity(payload, event_row, caller_id)

    runner = IdempotentMutationRunner()
    keys = _show_and_sell_marker(caller_id=caller_id, operation=SIGNUP_SCOUT_FIELD, scope=event_id, idempotency_key=key)
    replayed = _replay(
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
                expected_commitment_version=_number(guard[show_and_sell_models.COMMITMENT_VERSION_ATTRIBUTE]),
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

    build_result = _once(lambda: _load_signup_answer(event_id, slot_id, profile_id))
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


def _cancel_show_and_sell_signup(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    event_id = _resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    slot_id = show_and_sell_models.normalize_slot_id(payload.get("slotId"))
    profile_id = _signup_profile_id(payload)
    expected_signup_version = _expected_version(payload)

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    is_admin = unit_auth.is_unit_admin(caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]))
    if not is_admin:
        require_profile_access(caller_id, profile_id, "WRITE")
    signup_row = show_and_sell_models.read_signup(event_id, slot_id, profile_id)
    if signup_row is None:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell signup not found")

    runner = IdempotentMutationRunner()
    keys = _show_and_sell_marker(
        caller_id=caller_id, operation=CANCEL_SIGNUP_FIELD, scope=event_id, idempotency_key=key
    )
    replayed = _replay(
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
                expected_commitment_version=_number(guard[show_and_sell_models.COMMITMENT_VERSION_ATTRIBUTE]),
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

    build_result = _once(lambda: _load_signup_answer(event_id, slot_id, profile_id))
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
    _require_read_version(signup_row, expected_version, noun="signup")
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
            "profileId": _signup_profile_id(entry),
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


def _work_preview(
    event_row: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    signup_rows: Sequence[Mapping[str, Any]],
) -> Dict[str, Any]:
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
    return {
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
            sale_count=_event_sale_count(event_id),
            we_owe_count=_event_obligation_count(event_id),
            re_approval_credit_count=_re_approval_credit_count(event_row),
        ),
    }


def _refuse_work_budget(
    event_row: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    signup_rows: Sequence[Mapping[str, Any]],
) -> None:
    preview = _work_preview(event_row, rows, signup_rows)
    _require_event_finalization_feasible(
        event_row,
        len(show_and_sell_models.event_allocations(event_row)),
        confirmed_work_rows=int(preview["confirmedWorkRows"]),
        participating_scouts=int(preview["confirmedParticipants"]),
    )


def _work_answer(event_id: str, rows: Sequence[Mapping[str, Any]], event_row: Mapping[str, Any]) -> Dict[str, Any]:
    signup_rows = show_and_sell_models.event_signup_rows(event_id)
    signups_by_key = _signups_by_key(signup_rows)
    items = []
    for row in rows:
        signup = signups_by_key.get((str(row["slotId"]), str(row["profileId"])))
        if signup is None:  # pragma: no cover - the rows were read back after a commit that wrote them
            raise AppError(ErrorCode.NOT_FOUND, "Show & Sell signup not found")
        items.append(show_and_sell_models.signup_admin_payload(signup))
    return {"work": items, "preview": _work_preview(event_row, rows, signup_rows)}


def _confirm_show_and_sell_work(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    event_id = _resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    expected_event_version = _expected_version(payload)
    rows = _work_rows(payload)

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    _require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )

    runner = IdempotentMutationRunner()
    keys = _show_and_sell_marker(caller_id=caller_id, operation=CONFIRM_WORK_FIELD, scope=event_id, idempotency_key=key)
    replayed = _replay(
        runner,
        keys,
        fingerprint,
        CONFIRM_WORK_FIELD,
        lambda stored: _work_answer(event_id, rows, show_and_sell_models.load_show_and_sell_or_not_found(event_id)),
    )
    if replayed is not None:
        return replayed

    show_and_sell_models.require_work_confirmable(event_row)
    _require_read_version(event_row, expected_event_version)
    signup_rows = show_and_sell_models.event_signup_rows(event_id)
    targets = _work_row_targets(event_row, rows, signup_rows)
    _refuse_work_budget(event_row, rows, signup_rows)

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
    build_result = _once(lambda: _work_answer(event_id, rows, answer_event_row))
    outcome = runner.execute(
        keys,
        plan,
        operation=CONFIRM_WORK_FIELD,
        fingerprint=fingerprint,
        result_id=event_id,
        load_result=lambda stored: _work_answer(event_id, rows, answer_event_row),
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


def _show_and_sell_signups(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    event_row = _event_admin_guard(event, caller_id)
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    raw_status = _optional_argument(event, "status")
    status = None if raw_status is None else show_and_sell_models.normalize_signup_status(raw_status)
    rows = [
        row
        for row in show_and_sell_models.event_signup_rows(event_id)
        if status is None or str(row.get(show_and_sell_models.STATUS_ATTRIBUTE) or "") == status
    ]
    rows.sort(
        key=lambda row: (
            str(row.get(show_and_sell_models.SLOT_ID_ATTRIBUTE) or ""),
            str(row.get(show_and_sell_models.PROFILE_ID_ATTRIBUTE) or ""),
        )
    )
    return dict(
        paginate_page(
            [show_and_sell_models.signup_admin_payload(row) for row in rows],
            f"{SHOW_AND_SELL_SIGNUPS_FIELD}#{event_id}#{status or 'ALL'}",
            _page_argument(event),
        )
    )


def _show_and_sell_sales(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    event_row = _event_admin_guard(event, caller_id)
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    raw_status = _optional_argument(event, "status")
    status = None if raw_status is None else show_and_sell_sale_models.normalize_sale_status(raw_status)
    rows = [
        row
        for row in show_and_sell_sale_models.event_sale_rows(event_id)
        if status is None or str(row.get(show_and_sell_sale_models.STATUS_ATTRIBUTE) or "") == status
    ]
    rows.sort(
        key=lambda row: (
            str(row.get(show_and_sell_sale_models.SALE_AT_ATTRIBUTE) or ""),
            str(row.get(show_and_sell_sale_models.SALE_ID_ATTRIBUTE) or ""),
        )
    )
    page = dict(
        paginate_page(
            rows,
            f"{SHOW_AND_SELL_SALES_FIELD}#{event_id}#{status or 'ALL'}",
            _page_argument(event),
        )
    )
    page["items"] = [show_and_sell_sale_models.sale_payload(row) for row in page["items"]]
    return page


def _show_and_sell_finalization_preview(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    return _finalization_preview_for_row(_event_admin_guard(event, caller_id))


def _finalization_preview_for_row(event_row: Dict[str, Any], *, with_returns: bool = True) -> Dict[str, Any]:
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

    minutes_by_profile, campaign_by_profile = _preview_eligible_work(event_id)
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


def _eligible_work_from_signups(signup_rows: Sequence[Mapping[str, Any]]) -> Tuple[Dict[str, int], Dict[str, str]]:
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


def _preview_eligible_work(event_id: str) -> Tuple[Dict[str, int], Dict[str, str]]:
    return _eligible_work_from_signups(show_and_sell_models.event_signup_rows(event_id))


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
    sold_by_product = _sold_qty_by_product(active_sales)
    draft_targets = event_row.get(show_and_sell_models.ALLOCATION_DRAFT_ATTRIBUTE) or {}
    sections = inventory_models.campaign_product_sections(campaign_id, product_ids)
    return_lines: List[Dict[str, Any]] = []
    blockers: List[Dict[str, Any]] = []
    for product_id in product_ids:
        allocation = _event_allocation_row(sections[product_id]["allocations"], event_id)
        sold = sold_by_product.get(product_id, 0)
        try:
            allocated, expected = _re_finalization_targets(product_id, event_id, allocation, draft_targets, sold)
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


def _update_rounding_draft(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _update_fingerprint(payload)
    event_id = _resource_id(payload, show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE)
    expected_version = _expected_version(payload)
    raw_assignments = payload.get("assignments")
    if not isinstance(raw_assignments, list) or not all(isinstance(entry, Mapping) for entry in raw_assignments):
        raise AppError(
            ErrorCode.INVALID_INPUT, "assignments is required and must be a list of {profileId, cents} entries"
        )
    normalized_entries = [
        {**entry, show_and_sell_models.PROFILE_ID_ATTRIBUTE: _signup_profile_id(entry)} for entry in raw_assignments
    ]
    draft = show_and_sell_finalization_models.normalize_rounding_assignments(normalized_entries)

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    _require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )

    runner = IdempotentMutationRunner()
    keys = _show_and_sell_marker(
        caller_id=caller_id, operation=UPDATE_ROUNDING_DRAFT_FIELD, scope=event_id, idempotency_key=key
    )
    replayed = _replay(runner, keys, fingerprint, UPDATE_ROUNDING_DRAFT_FIELD, _rounding_draft_answer)
    if replayed is not None:
        return replayed

    _require_read_version(event_row, expected_version)
    show_and_sell_models.require_editable(event_row)

    preview = _finalization_preview_for_row(event_row)
    show_and_sell_finalization_models.validate_rounding_draft(
        draft,
        eligible_profile_ids=[str(row["profileId"]) for row in preview["baseAllocations"]],
        unassigned=int(preview["unassignedCents"]),
    )

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=event_id)
    plan.add(
        *show_and_sell_models.update_rounding_draft_action(
            show_and_sell_id=event_id,
            expected_version=expected_version,
            draft=draft,
            updated_by_account_id=caller_id,
            updated_at=utc_now_iso(),
        )
    )
    build_result = _once(lambda: _rounding_draft_answer(event_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=UPDATE_ROUNDING_DRAFT_FIELD,
        fingerprint=fingerprint,
        result_id=event_id,
        load_result=_rounding_draft_answer,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    updated = build_result()
    log.info(
        "Show & Sell rounding draft updated",
        show_and_sell_id=event_id,
        caller_id=caller_id,
        version=updated["eventVersion"],
        participants=len(draft),
        assigned_cents=sum(draft.values()),
    )
    return updated


def _rounding_draft_answer(event_id: str) -> Dict[str, Any]:
    return _finalization_preview_for_row(dict(show_and_sell_models.load_show_and_sell_or_not_found(event_id)))


def _parse_return_answers(raw_returns: Any) -> Dict[str, Tuple[int, Optional[str]]]:
    if not isinstance(raw_returns, list) or not all(isinstance(entry, Mapping) for entry in raw_returns):
        raise AppError(ErrorCode.INVALID_INPUT, "returns is required and must be a list of product returns")
    returns: Dict[str, Tuple[int, Optional[str]]] = {}
    for entry in raw_returns:
        product_id = inventory_models.normalize_inventory_id(entry.get("productId"), "returns.productId")
        if product_id in returns:
            raise AppError(
                ErrorCode.INVALID_INPUT, f"returns names {product_id} twice; one actual count is required per product"
            )
        returns[product_id] = (
            inventory_models.normalize_quantity(entry.get("actualQty"), "returns.actualQty"),
            entry.get("reason"),
        )
    return returns


def _parse_cash_answer(raw_cash: Any, calculated_cash: int) -> Dict[str, Any]:
    if not isinstance(raw_cash, Mapping) or "actualCashCents" not in raw_cash:
        raise AppError(ErrorCode.INVALID_INPUT, "cash.actualCashCents is required")
    return dict(
        show_and_sell_finalization_models.cash_reconciliation(
            calculated_expected_cents=calculated_cash,
            manual_adjustment_cents=raw_cash.get("manualAdjustmentCents", 0),
            manual_adjustment_reason=raw_cash.get("manualAdjustmentReason"),
            actual_cash_cents=raw_cash["actualCashCents"],
            discrepancy_explanation=raw_cash.get("discrepancyExplanation"),
        )
    )


def _parse_rounding_answer(raw_assignments: Any) -> Dict[str, int]:
    if not isinstance(raw_assignments, list) or not all(isinstance(entry, Mapping) for entry in raw_assignments):
        raise AppError(
            ErrorCode.INVALID_INPUT, "roundingAssignments is required and must be a list of {profileId, cents}"
        )
    normalized_entries = [
        {**entry, show_and_sell_models.PROFILE_ID_ATTRIBUTE: _signup_profile_id(entry)} for entry in raw_assignments
    ]
    return dict(show_and_sell_finalization_models.normalize_rounding_assignments(normalized_entries))


def _finalization_input(
    payload: Mapping[str, Any], calculated_cash: int
) -> Tuple[Dict[str, Tuple[int, Optional[str]]], Dict[str, Any], Dict[str, int]]:
    return (
        _parse_return_answers(payload.get("returns")),
        _parse_cash_answer(payload.get("cash"), calculated_cash),
        _parse_rounding_answer(payload.get("roundingAssignments")),
    )


def _version_check(
    table_name: str, key: Mapping[str, str], expected_version: int, attribute: str = "version"
) -> Tuple[str, Dict[str, Any]]:
    return (
        "ConditionCheck",
        {
            "TableName": table_name,
            "Key": wire_key(dict(key)),
            "ConditionExpression": "#version = :expectedVersion",
            "ExpressionAttributeNames": {"#version": attribute},
            "ExpressionAttributeValues": {":expectedVersion": wire_value(expected_version)},
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def _put_new_row(table_name: str, row: Mapping[str, Any]) -> Tuple[str, Dict[str, Any]]:
    return cast(Tuple[str, Dict[str, Any]], put_new_item_action(table_name, row))


def _finalization_event_action(
    event_id: str, expected_version: int, finalization_id: str, caller_id: str, now_iso: str
) -> Tuple[str, Dict[str, Any]]:
    return (
        "Update",
        {
            "TableName": tables.show_and_sells.table_name,
            "Key": wire_key(show_and_sell_models.event_metadata_key(event_id)),
            "UpdateExpression": (
                "SET #status = :status, #approved = :approved, #latest = :latest, "
                "#version = :nextVersion, #updatedBy = :updatedBy, #updatedAt = :updatedAt "
                "REMOVE #allocationDraft"
            ),
            "ConditionExpression": "#version = :expectedVersion",
            "ExpressionAttributeNames": {
                "#status": show_and_sell_models.STATUS_ATTRIBUTE,
                "#approved": show_and_sell_models.APPROVED_FINALIZATION_ID_ATTRIBUTE,
                "#latest": show_and_sell_models.LATEST_FINALIZATION_ID_ATTRIBUTE,
                "#allocationDraft": show_and_sell_models.ALLOCATION_DRAFT_ATTRIBUTE,
                "#version": show_and_sell_models.VERSION_ATTRIBUTE,
                "#updatedBy": show_and_sell_models.UPDATED_BY_ATTRIBUTE,
                "#updatedAt": show_and_sell_models.UPDATED_AT_ATTRIBUTE,
            },
            "ExpressionAttributeValues": {
                ":status": wire_value(show_and_sell_models.STATUS_FINALIZED),
                ":approved": wire_value(finalization_id),
                ":latest": wire_value(finalization_id),
                ":expectedVersion": wire_value(expected_version),
                ":nextVersion": wire_value(expected_version + 1),
                ":updatedBy": wire_value(caller_id),
                ":updatedAt": wire_value(now_iso),
            },
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def _finalized_event_row(
    event_row: Mapping[str, Any], expected_version: int, finalization_id: str, caller_id: str, now_iso: str
) -> Dict[str, Any]:
    row = dict(event_row)
    row[show_and_sell_models.STATUS_ATTRIBUTE] = show_and_sell_models.STATUS_FINALIZED
    row[show_and_sell_models.APPROVED_FINALIZATION_ID_ATTRIBUTE] = finalization_id
    row[show_and_sell_models.LATEST_FINALIZATION_ID_ATTRIBUTE] = finalization_id
    row[show_and_sell_models.VERSION_ATTRIBUTE] = expected_version + 1
    row[show_and_sell_models.UPDATED_BY_ATTRIBUTE] = caller_id
    row[show_and_sell_models.UPDATED_AT_ATTRIBUTE] = now_iso
    return row


def _finalization_credit_rows(
    finalization: Mapping[str, Any],
    shares: Mapping[str, int],
    campaign_by_profile: Mapping[str, str],
    minutes_by_profile: Mapping[str, int],
    rounding: Mapping[str, int],
    now_iso: str,
) -> List[Dict[str, Any]]:
    fm = show_and_sell_finalization_models
    rows = [
        fm.build_credit_row(
            finalization=finalization,
            campaign_id=campaign_by_profile[profile],
            profile_id=profile,
            actual_minutes=minutes_by_profile[profile],
            base_amount_cents=shares[profile],
            rounding_credit_cents=rounding.get(profile, 0),
            created_at=now_iso,
            updated_at=now_iso,
        )
        for profile in sorted(shares)
    ]
    fm.validate_credit_set(finalization, rows)
    return rows


def _return_movement(
    *,
    event_id: str,
    campaign_id: str,
    product_id: str,
    movement_id: str,
    variance: int,
    expected: int,
    reason: Optional[str],
    balance_version: Optional[int],
    finalization_id: str,
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
) -> Dict[str, Any]:
    return cast(
        Dict[str, Any],
        inventory_models.build_inventory_movement_item(
            movement_id=movement_id,
            unit_campaign_id=campaign_id,
            product_id=product_id,
            movement_type=(inventory_models.EVENT_RETURN_RECONCILE if variance else inventory_models.EVENT_RELEASE),
            actor_account_id=caller_id,
            occurred_at=now_iso,
            idempotency_key=idempotency_key,
            kernel_physical_delta=variance,
            assigned_delta=-expected,
            show_and_sell_id=event_id,
            finalization_id=finalization_id,
            reason=reason if variance else None,
            inventory_version=balance_version,
        ),
    )


def _return_plans(
    event_row: Mapping[str, Any],
    returns: Mapping[str, Tuple[int, Optional[str]]],
    finalization_id: str,
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
    sections: Mapping[str, Mapping[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, Tuple[Optional[Dict[str, Any]], int]]]:
    fm = show_and_sell_finalization_models
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    product_ids = show_and_sell_models.normalize_product_ids(event_row.get(show_and_sell_models.PRODUCT_IDS_ATTRIBUTE))
    plans: List[Dict[str, Any]] = []
    balances: Dict[str, Tuple[Optional[Dict[str, Any]], int]] = {}
    for product_id in product_ids:
        section = sections[product_id]
        allocation = _event_allocation_row(section["allocations"], event_id)
        if (allocation is None) or str(allocation.get("status")) != inventory_models.ALLOCATION_OPEN:
            continue
        if product_id not in returns:
            raise AppError(
                ErrorCode.INVALID_INPUT,
                f"returns must name every allocated product; {product_id} has an open allocation",
                details={"subcode": "RETURN_INPUT_INCOMPLETE", "productId": product_id},
            )
        actual, reason = returns[product_id]
        allocated = int(allocation[inventory_models.ALLOCATED_QTY])
        sold = int(allocation[inventory_models.SOLD_QTY])
        expected = fm.expected_return_qty(allocated, sold)
        variance = actual - expected
        balance = _section_balance(section)
        balance_version = int(balance["version"]) + 1 if balance is not None else 1
        balances[product_id] = (balance, balance_version)
        movement_id = inventory_models.new_inventory_movement_id()
        line = fm.build_return_line_row(
            show_and_sell_id=event_id,
            finalization_id=finalization_id,
            product_id=product_id,
            allocated_qty=allocated,
            expected_qty=expected,
            actual_qty=actual,
            reconciliation_movement_id=movement_id if variance else None,
            reason=reason if variance else None,
        )
        movement = _return_movement(
            event_id=event_id,
            campaign_id=campaign_id,
            product_id=product_id,
            movement_id=movement_id,
            variance=variance,
            expected=expected,
            reason=reason,
            balance_version=balance_version if balance is not None else None,
            finalization_id=finalization_id,
            caller_id=caller_id,
            idempotency_key=idempotency_key,
            now_iso=now_iso,
        )
        plans.append(
            {
                "productId": product_id,
                "allocation": allocation,
                "releasedQty": int(allocation[inventory_models.RELEASED_QTY]) + expected,
                "remainingQty": 0,
                "line": line,
                "movement": movement,
            }
        )
    return plans, balances


def _competing_allocations(
    event_row: Mapping[str, Any],
    balances: Mapping[str, Tuple[Optional[Dict[str, Any]], int]],
    sections: Mapping[str, Mapping[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]], Dict[str, int]]:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    own_start = str(event_row[show_and_sell_models.START_AT_ATTRIBUTE])
    later: List[Dict[str, Any]] = []
    event_rows: Dict[str, Dict[str, Any]] = {}
    earlier: Dict[str, int] = {}
    for product_id, (_, version) in balances.items():
        for row in sections[product_id]["allocations"]:
            if (
                str(row.get("status")) != inventory_models.ALLOCATION_OPEN
                or str(row.get(show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE)) == event_id
            ):
                continue
            other_id = str(row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
            other = event_rows.setdefault(
                other_id, dict(show_and_sell_models.load_show_and_sell_or_not_found(other_id))
            )
            if str(show_and_sell_models.derive_event_status(other)) in (
                show_and_sell_models.STATUS_FINALIZED,
                show_and_sell_models.STATUS_CANCELLED,
            ):
                continue
            if str(other[show_and_sell_models.START_AT_ATTRIBUTE]) < own_start:
                earlier[product_id] = earlier.get(product_id, 0) + int(row[inventory_models.REMAINING_QTY])
            else:
                later.append({"allocation": row, "productId": product_id, "eventRow": other, "version": version})
    return later, event_rows, earlier


def _reduction_rows(
    later: Sequence[Mapping[str, Any]],
    remaining: Dict[str, int],
    stock_after_return: Mapping[str, int],
    sections: Mapping[str, Mapping[str, Any]],
    campaign_id: str,
    finalization_id: str,
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
) -> List[Dict[str, Any]]:
    reductions: List[Dict[str, Any]] = []
    for entry in later:
        allocation = entry["allocation"]
        product_id = str(entry["productId"])
        requested = int(allocation[inventory_models.REMAINING_QTY])
        target = min(requested, remaining[product_id])
        remaining[product_id] -= target
        reduction = requested - target
        if not reduction:
            continue
        movement = inventory_models.build_inventory_movement_item(
            movement_id=inventory_models.new_inventory_movement_id(),
            unit_campaign_id=campaign_id,
            product_id=product_id,
            movement_type=inventory_models.EVENT_AUTO_REDUCE,
            actor_account_id=caller_id,
            occurred_at=now_iso,
            idempotency_key=idempotency_key,
            assigned_delta=-reduction,
            show_and_sell_id=str(allocation[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
            finalization_id=finalization_id,
            inventory_version=entry["version"] if _section_balance(sections[product_id]) is not None else None,
        )
        reductions.append(
            {
                "allocation": allocation,
                "movement": movement,
                "productId": product_id,
                "reduction": reduction,
                "assignedQty": int(allocation[inventory_models.ALLOCATED_QTY]) - reduction,
                "currentStockQty": stock_after_return[product_id],
                "eventRow": entry["eventRow"],
            }
        )
    return reductions


def _sellable_stock_deltas(stock_deltas: Mapping[str, int], reservation_releases: Mapping[str, int]) -> Dict[str, int]:
    return {product_id: delta + reservation_releases.get(product_id, 0) for product_id, delta in stock_deltas.items()}


def _later_reduction_plans(
    event_row: Mapping[str, Any],
    balances: Mapping[str, Tuple[Optional[Dict[str, Any]], int]],
    sellable_deltas: Mapping[str, int],
    finalization_id: str,
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
    sections: Mapping[str, Mapping[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    later, event_rows, earlier = _competing_allocations(event_row, balances, sections)
    returned_delta = dict(sellable_deltas)
    remaining = {
        product_id: max(
            0,
            inventory_models.sellable_kernel_qty(balance)
            + returned_delta.get(product_id, 0)
            - earlier.get(product_id, 0),
        )
        for product_id, (balance, _) in balances.items()
    }
    later.sort(
        key=lambda entry: (
            str(entry["eventRow"][show_and_sell_models.START_AT_ATTRIBUTE]),
            str(entry["eventRow"][show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
            str(entry["productId"]),
        )
    )
    return (
        _reduction_rows(
            later,
            remaining,
            dict(remaining),
            sections,
            campaign_id,
            finalization_id,
            caller_id,
            idempotency_key,
            now_iso,
        ),
        event_rows,
    )


def _suspended_prior_version(event_row: Mapping[str, Any]) -> Dict[str, Any]:
    fm = show_and_sell_finalization_models
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    prior_id = event_row.get(show_and_sell_models.LATEST_FINALIZATION_ID_ATTRIBUTE)
    if not prior_id:
        raise AppError(
            ErrorCode.CONFLICT,
            "this reopened event has no approved version to supersede",
            details={"subcode": "FINALIZATION_STATE_INVALID", "showAndSellId": event_id},
        )
    row = fm.read_finalization(event_id, str(prior_id))
    if row is None or str(row.get(fm.STATUS_ATTRIBUTE)) != fm.FINALIZATION_STATUS_SUSPENDED:
        raise AppError(
            ErrorCode.CONFLICT,
            "the version this event was reopened from is no longer suspended",
            details={
                "subcode": "FINALIZATION_STATE_INVALID",
                "showAndSellId": event_id,
                "finalizationId": str(prior_id),
            },
        )
    return dict(row)


def _sold_qty_by_product(active_sales: Sequence[Mapping[str, Any]]) -> Dict[str, int]:
    totals: Dict[str, int] = {}
    for sale in active_sales:
        for product_id, qty in show_and_sell_sale_models.sale_line_quantities(
            sale.get(show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE) or []
        ).items():
            totals[product_id] = totals.get(product_id, 0) + int(qty)
    return totals


def _re_finalization_targets(
    product_id: str,
    event_id: str,
    allocation: Optional[Mapping[str, Any]],
    draft_targets: Mapping[str, Any],
    sold: int,
) -> Tuple[int, int]:
    draft = draft_targets.get(product_id)
    if allocation is not None:
        row_target = int(allocation[inventory_models.ALLOCATED_QTY])
        if draft is None:
            allocated = row_target
        elif int(draft) == 0:
            allocated = sold
            if sold > row_target:
                allocated = row_target
        else:
            allocated = int(draft)
    elif draft:
        allocated = int(draft)
    else:
        allocated = sold
    if sold > allocated:
        raise AppError(
            ErrorCode.CONFLICT,
            f"{product_id}: the corrected sales sell {sold} of a product this event holds {allocated} for",
            details={
                "subcode": show_and_sell_sale_models.INSUFFICIENT_EVENT_STOCK,
                "productId": product_id,
                "showAndSellId": event_id,
            },
        )
    return allocated, allocated - sold


def _re_finalization_adjustment(
    *,
    product_id: str,
    event_id: str,
    campaign_id: str,
    balance: Optional[Dict[str, Any]],
    balance_version: Optional[int],
    physical_delta: int,
    assigned_delta: int,
    reservation_released: int,
    earlier_claim: int,
    finalization_id: str,
    caller_id: str,
    idempotency_key: str,
    movement_id: str,
    now_iso: str,
) -> Optional[Dict[str, Any]]:
    available = max(0, inventory_models.sellable_kernel_qty(balance) + reservation_released - earlier_claim)
    if physical_delta < 0 and -physical_delta > available:
        raise AppError(
            ErrorCode.CONFLICT,
            f"{product_id}: re-finalizing needs {int(-physical_delta)} more {product_id} than this Unit holds",
            details={"subcode": "INSUFFICIENT_STOCK", "productId": product_id, "showAndSellId": event_id},
        )
    if not physical_delta and not assigned_delta:
        return None
    return cast(
        Dict[str, Any],
        inventory_models.build_inventory_movement_item(
            movement_id=movement_id,
            unit_campaign_id=campaign_id,
            product_id=product_id,
            movement_type=inventory_models.EVENT_RE_FINALIZE_ADJUST,
            actor_account_id=caller_id,
            occurred_at=now_iso,
            idempotency_key=idempotency_key,
            kernel_physical_delta=physical_delta,
            assigned_delta=assigned_delta,
            show_and_sell_id=event_id,
            finalization_id=finalization_id,
            inventory_version=balance_version,
        ),
    )


def _re_finalization_classification(
    balance: Optional[Dict[str, Any]],
    physical_delta: int,
    reservation_released: int,
    variance: int,
    previous_variance: int,
) -> Tuple[bool, Optional[int]]:
    linked = physical_delta != 0 and (variance != 0 or previous_variance != 0)
    balance_moves = physical_delta != 0 or reservation_released != 0
    balance_version: Optional[int] = (
        None if not balance_moves else (1 if balance is None else int(balance["version"]) + 1)
    )
    return linked, balance_version


def _re_finalization_plan(
    *,
    event_row: Mapping[str, Any],
    product_id: str,
    section: Mapping[str, List[Dict[str, Any]]],
    previous: Optional[Mapping[str, Any]],
    returns: Mapping[str, Tuple[int, Optional[str]]],
    sold: int,
    draft_targets: Mapping[str, Any],
    reservation_released: int,
    earlier_claim: int,
    finalization_id: str,
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
) -> Tuple[Dict[str, Any], Tuple[Optional[Dict[str, Any]], int]]:
    fm = show_and_sell_finalization_models
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    if product_id not in returns:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"returns must name every product of the new version; {product_id} is missing",
            details={"subcode": "RETURN_INPUT_INCOMPLETE", "productId": product_id},
        )
    allocation = _event_allocation_row(section["allocations"], event_id)
    actual, reason = returns[product_id]
    allocated, expected = _re_finalization_targets(product_id, event_id, allocation, draft_targets, sold)
    previous_allocated = int(previous[fm.ALLOCATED_QTY_ATTRIBUTE]) if previous else 0
    previous_expected = int(previous[fm.EXPECTED_QTY_ATTRIBUTE]) if previous else 0
    previous_actual = int(previous[fm.ACTUAL_QTY_ATTRIBUTE]) if previous else 0
    physical_delta = (actual - allocated) - (previous_actual - previous_allocated)
    balance = _section_balance(section)
    variance = actual - expected
    previous_variance = previous_actual - previous_expected
    linked, balance_version = _re_finalization_classification(
        balance, physical_delta, reservation_released, variance, previous_variance
    )
    movement_id = inventory_models.new_inventory_movement_id()
    plan_entry = {
        "productId": product_id,
        "allocation": allocation,
        "allocatedQty": allocated,
        "soldQty": sold,
        "releasedQty": expected,
        "physicalDelta": physical_delta,
        "movement": _re_finalization_adjustment(
            product_id=product_id,
            event_id=event_id,
            campaign_id=campaign_id,
            balance=balance,
            balance_version=balance_version,
            physical_delta=physical_delta,
            assigned_delta=0,
            reservation_released=reservation_released,
            earlier_claim=earlier_claim,
            finalization_id=finalization_id,
            caller_id=caller_id,
            idempotency_key=idempotency_key,
            movement_id=movement_id,
            now_iso=now_iso,
        ),
        "allocationRow": (
            None
            if allocation is not None
            else inventory_models.build_event_inventory_allocation_item(
                unit_campaign_id=campaign_id,
                product_id=product_id,
                show_and_sell_id=event_id,
                start_at=event_row["startAt"],
                end_at=event_row["endAt"],
                allocated_qty=allocated,
                status=inventory_models.ALLOCATION_RELEASED,
                sold_qty=sold,
                released_qty=expected,
                now_iso=now_iso,
            )
        ),
        "line": fm.build_return_line_row(
            show_and_sell_id=event_id,
            finalization_id=finalization_id,
            product_id=product_id,
            allocated_qty=allocated,
            expected_qty=expected,
            actual_qty=actual,
            reason=reason if linked else None,
            reconciliation_movement_id=movement_id if linked else None,
            informational_variance=not linked,
            prior_variance_qty=previous_variance,
        ),
    }
    return plan_entry, (balance, int(balance["version"]) + 1 if balance is not None else 1)


def _re_finalization_plans(
    event_row: Mapping[str, Any],
    prior_version: Mapping[str, Any],
    returns: Mapping[str, Tuple[int, Optional[str]]],
    active_sales: Sequence[Mapping[str, Any]],
    reservation_releases: Mapping[str, int],
    finalization_id: str,
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
    sections: Mapping[str, Mapping[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, Tuple[Optional[Dict[str, Any]], int]]]:
    fm = show_and_sell_finalization_models
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    product_ids = show_and_sell_models.normalize_product_ids(event_row.get(show_and_sell_models.PRODUCT_IDS_ATTRIBUTE))
    baseline = {
        str(line[fm.PRODUCT_ID_ATTRIBUTE]): line
        for line in fm.finalization_return_line_rows(event_id, str(prior_version[fm.FINALIZATION_ID_ATTRIBUTE]))
    }
    sold_by_product = _sold_qty_by_product(active_sales)
    draft_targets = event_row.get(show_and_sell_models.ALLOCATION_DRAFT_ATTRIBUTE) or {}
    releases = dict(reservation_releases)
    balances: Dict[str, Tuple[Optional[Dict[str, Any]], int]] = {}
    for product_id in product_ids:
        balance = _section_balance(sections[product_id])
        balances[product_id] = (balance, int(balance["version"]) + 1 if balance is not None else 1)
    _, _, earlier = _competing_allocations(event_row, balances, sections)
    plans: List[Dict[str, Any]] = []
    for product_id in product_ids:
        plan_entry, _ = _re_finalization_plan(
            event_row=event_row,
            product_id=product_id,
            section=sections[product_id],
            previous=baseline.get(product_id),
            returns=returns,
            sold=sold_by_product.get(product_id, 0),
            draft_targets=draft_targets,
            reservation_released=releases.get(product_id, 0),
            earlier_claim=earlier.get(product_id, 0),
            finalization_id=finalization_id,
            caller_id=caller_id,
            idempotency_key=idempotency_key,
            now_iso=now_iso,
        )
        plans.append(plan_entry)
    return plans, balances


def _approval_plans(
    event_row: Mapping[str, Any],
    prior_version: Mapping[str, Any],
    returns: Mapping[str, Tuple[int, Optional[str]]],
    active_sales: Sequence[Mapping[str, Any]],
    reservation_releases: Mapping[str, int],
    finalization_id: str,
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
    sections: Mapping[str, Mapping[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, Tuple[Optional[Dict[str, Any]], int]], Dict[str, int], int, Optional[str]]:
    if not prior_version:
        plans, balances = _return_plans(
            event_row, returns, finalization_id, caller_id, idempotency_key, now_iso, sections
        )
        stock_deltas = {
            str(entry["productId"]): int(entry["movement"][inventory_models.KERNEL_PHYSICAL_DELTA])
            if entry["movement"] is not None
            else 0
            for entry in plans
        }
        return plans, balances, stock_deltas, 1, None
    plans, balances = _re_finalization_plans(
        event_row,
        prior_version,
        returns,
        active_sales,
        reservation_releases,
        finalization_id,
        caller_id,
        idempotency_key,
        now_iso,
        sections,
    )
    return (
        plans,
        balances,
        {str(entry["productId"]): int(entry["physicalDelta"]) for entry in plans},
        int(prior_version[show_and_sell_finalization_models.VERSION_NUMBER_ATTRIBUTE]) + 1,
        str(prior_version[show_and_sell_finalization_models.FINALIZATION_ID_ATTRIBUTE]),
    )


def _stage_superseded_version(plan: Any, event_id: str, prior_version: Mapping[str, Any], now_iso: str) -> None:
    fm = show_and_sell_finalization_models
    plan.add(*fm.supersede_finalization_action(prior_version))
    for credit in fm.finalization_credit_rows(event_id, str(prior_version[fm.FINALIZATION_ID_ATTRIBUTE])):
        plan.add(*fm.supersede_credit_action(credit, updated_at=now_iso))


def _obligations_by_sale(obligations: Sequence[Mapping[str, Any]]) -> Dict[str, List[Mapping[str, Any]]]:
    grouped: Dict[str, List[Mapping[str, Any]]] = {}
    for row in obligations:
        sale_id = str(row.get(show_and_sell_sale_models.SALE_ID_ATTRIBUTE) or "")
        grouped.setdefault(sale_id, []).append(row)
    for sale_rows in grouped.values():
        sale_rows.sort(key=lambda row: str(row.get(show_and_sell_sale_models.LINE_ITEM_ID_ATTRIBUTE) or ""))
    return grouped


def _re_finalization_obligations(
    event_id: str,
    active_sales: Sequence[Mapping[str, Any]],
    obligations: Sequence[Mapping[str, Any]],
    now_iso: str,
) -> Tuple[List[Tuple[Dict[str, Any], show_and_sell_sale_models.WeOweTarget]], List[Dict[str, Any]], Dict[str, int]]:
    corrected_lines = {
        str(sale[show_and_sell_sale_models.SALE_ID_ATTRIBUTE]): cast(
            Sequence[Mapping[str, Any]], sale[show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE]
        )
        for sale in active_sales
    }
    obligations_by_sale = _obligations_by_sale(obligations)
    updates: List[Tuple[Dict[str, Any], show_and_sell_sale_models.WeOweTarget]] = []
    created: List[Dict[str, Any]] = []
    releases: Dict[str, int] = {}
    for sale_row in show_and_sell_sale_models.event_sale_rows(event_id):
        sale_id = str(sale_row[show_and_sell_sale_models.SALE_ID_ATTRIBUTE])
        line_items = corrected_lines.get(sale_id, [])
        sale_updates, sale_releases = _correction_obligation_plan(
            sale_row, line_items, obligations=obligations_by_sale.get(sale_id, ())
        )
        updates.extend((row, target) for row, target in sale_updates if target.changed or target.release_qty)
        for product_id, qty in sale_releases.items():
            releases[product_id] = releases.get(product_id, 0) + qty
        if sale_id not in corrected_lines:
            continue
        created.extend(
            _supplemental_obligations(
                sale_row,
                line_items,
                sale_row.get(show_and_sell_sale_models.BUYER_NAME_ATTRIBUTE),
                sale_updates,
                now_iso,
            )
        )
    return updates, created, releases


def _obligations_to_pin(
    obligations: Sequence[Mapping[str, Any]],
    updates: Sequence[Tuple[Mapping[str, Any], show_and_sell_sale_models.WeOweTarget]],
) -> List[Mapping[str, Any]]:
    rewritten = {str(target.we_owe_id) for _row, target in updates}
    return [row for row in obligations if str(row[show_and_sell_sale_models.WE_OWE_ID_ATTRIBUTE]) not in rewritten]


def _copy_sections(
    sections: Mapping[str, Mapping[str, List[Dict[str, Any]]]],
) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
    return {
        product_id: {
            "balance": [dict(row) for row in bucket["balance"]],
            "allocations": [dict(row) for row in bucket["allocations"]],
            "custody": list(bucket["custody"]),
        }
        for product_id, bucket in sections.items()
    }


def _update_section_allocation(
    post_sections: Dict[str, Dict[str, List[Dict[str, Any]]]],
    product_id: str,
    allocation: Mapping[str, Any],
    **updates: Any,
) -> None:
    target_key = (str(allocation["pk"]), str(allocation["sk"]))
    row = next(
        entry
        for entry in post_sections[product_id]["allocations"]
        if (str(entry["pk"]), str(entry["sk"])) == target_key
    )
    row.update(updates)


def _update_section_balance(
    post_sections: Dict[str, Dict[str, List[Dict[str, Any]]]],
    product_id: str,
    *,
    version: int,
    kernel_physical_delta: int = 0,
    sold_possession_delta: int = 0,
    now_iso: str,
) -> None:
    row = post_sections[product_id]["balance"][0]
    row[inventory_models.VERSION_ATTRIBUTE] = version
    row[show_and_sell_models.UPDATED_AT_ATTRIBUTE] = show_and_sell_models.normalize_moment(
        now_iso, show_and_sell_models.UPDATED_AT_ATTRIBUTE
    )
    row[inventory_models.KERNEL_PHYSICAL_QTY] = int(row[inventory_models.KERNEL_PHYSICAL_QTY]) + kernel_physical_delta
    row[inventory_models.SOLD_IN_POSSESSION_QTY] = (
        int(row[inventory_models.SOLD_IN_POSSESSION_QTY]) + sold_possession_delta
    )


def _re_finalization_balance_writes(
    plan: Any,
    campaign_id: str,
    product_plans: Sequence[Mapping[str, Any]],
    balances: Mapping[str, Tuple[Optional[Dict[str, Any]], int]],
    releases: Mapping[str, int],
    reduced_products: AbstractSet[str],
    now_iso: str,
    post_sections: Dict[str, Dict[str, List[Dict[str, Any]]]],
) -> Dict[str, int]:
    produced: Dict[str, int] = {}
    for product_id, (balance, _) in balances.items():
        delta = next(
            (int(entry["physicalDelta"]) for entry in product_plans if str(entry["productId"]) == product_id),
            0,
        )
        released = releases.get(product_id, 0)
        if balance is None:
            if released:
                raise AppError(
                    ErrorCode.CONFLICT,
                    f"{product_id}: a We Owe reservation is being released with no Unit stock row to return it to",
                    details={
                        "subcode": "INVENTORY_BALANCE_MISSING",
                        "productId": product_id,
                        "releasedQty": released,
                    },
                )
            if delta <= 0:
                continue
            item = inventory_models.build_inventory_balance_item(
                unit_campaign_id=campaign_id,
                product_id=product_id,
                kernel_physical_qty=delta,
                now_iso=now_iso,
            )
            plan.add(*inventory_models.put_inventory_balance_action(item))
            post_sections[product_id]["balance"] = [item]
            produced[product_id] = 1
            continue
        if delta or released or product_id in reduced_products:
            plan.add(
                *inventory_models.inventory_balance_delta_action(
                    unit_campaign_id=campaign_id,
                    product_id=product_id,
                    existing=balance,
                    expected_version=int(balance["version"]),
                    kernel_physical_delta=delta,
                    sold_possession_delta=-released,
                    now_iso=now_iso,
                )
            )
            _update_section_balance(
                post_sections,
                product_id,
                version=int(balance["version"]) + 1,
                kernel_physical_delta=delta,
                sold_possession_delta=-released,
                now_iso=now_iso,
            )
            produced[product_id] = int(balance["version"]) + 1
        else:
            plan.add(
                *_version_check(
                    tables.inventory.table_name,
                    inventory_models.balance_key(campaign_id, product_id),
                    int(balance["version"]),
                )
            )
    return produced


def _stage_re_finalization_products(
    plan: Any,
    campaign_id: str,
    product_plans: Sequence[Mapping[str, Any]],
    balances: Mapping[str, Tuple[Optional[Dict[str, Any]], int]],
    releases: Mapping[str, int],
    reduced_products: AbstractSet[str],
    now_iso: str,
    post_sections: Dict[str, Dict[str, List[Dict[str, Any]]]],
) -> Dict[str, int]:
    for entry in product_plans:
        allocation = entry["allocation"]
        product_id = str(entry["productId"])
        if allocation is None:
            plan.add(*_put_new_row(tables.inventory.table_name, entry["allocationRow"]))
            post_sections[product_id]["allocations"].append(dict(entry["allocationRow"]))
        else:
            plan.add(
                *show_and_sell_models.re_finalize_allocation_action(
                    allocation=allocation,
                    allocated_qty=int(entry["allocatedQty"]),
                    sold_qty=int(entry["soldQty"]),
                    released_total=int(entry["releasedQty"]),
                    updated_at=now_iso,
                )
            )
            _update_section_allocation(
                post_sections,
                product_id,
                allocation,
                **{
                    inventory_models.ALLOCATED_QTY: int(entry["allocatedQty"]),
                    inventory_models.SOLD_QTY: int(entry["soldQty"]),
                    inventory_models.RELEASED_QTY: int(entry["releasedQty"]),
                    inventory_models.REMAINING_QTY: 0,
                    inventory_models.VERSION_ATTRIBUTE: int(allocation.get(inventory_models.VERSION_ATTRIBUTE, 1)) + 1,
                    show_and_sell_models.UPDATED_AT_ATTRIBUTE: now_iso,
                },
            )
        plan.add(*_put_new_row(tables.show_and_sells.table_name, entry["line"]))
        if entry["movement"] is not None:
            plan.add(*inventory_models.put_inventory_movement_action(entry["movement"]))
    return _re_finalization_balance_writes(
        plan, campaign_id, product_plans, balances, releases, reduced_products, now_iso, post_sections
    )


def _finalization_warnings(reductions: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    return [
        {
            "code": "AUTOMATIC_ALLOCATION_REDUCTION",
            "productId": str(entry["productId"]),
            "currentStockQty": int(entry["currentStockQty"]),
            "assignedQty": int(entry["assignedQty"]),
            "overageQty": int(entry["reduction"]),
            "message": (
                f"{entry['productId']}: an earlier event's final return left {int(entry['assignedQty'])} available; "
                f"this event's allocation was reduced by {int(entry['reduction'])}."
            ),
        }
        for entry in reductions
    ]


def _finalization_answer(
    event_id: str, finalization_id: str, *, committed: Optional[Mapping[str, Any]] = None
) -> Dict[str, Any]:
    fm = show_and_sell_finalization_models
    if committed is None:
        event_row = dict(show_and_sell_models.load_show_and_sell_or_not_found(event_id))
        row = fm.read_finalization(event_id, finalization_id)
        if row is None:  # pragma: no cover - the marker only exists after the row committed
            raise AppError(ErrorCode.INTERNAL_ERROR, "the approved finalization is missing after its commit")
        credits = fm.finalization_credit_rows(event_id, finalization_id)
        warnings = [dict(entry) for entry in row.get(fm.WARNINGS_ATTRIBUTE) or []]
        product_ids = show_and_sell_models.normalize_product_ids(
            event_row.get(show_and_sell_models.PRODUCT_IDS_ATTRIBUTE)
        )
        campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
        sections = inventory_models.campaign_product_sections(campaign_id, product_ids)
    else:
        event_row = dict(committed["eventRow"])
        row = dict(committed["finalization"])
        credits = list(committed["credits"])
        warnings = [dict(entry) for entry in committed["warnings"]]
        product_ids = show_and_sell_models.normalize_product_ids(
            event_row.get(show_and_sell_models.PRODUCT_IDS_ATTRIBUTE)
        )
        campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
        sections = committed["sections"]
    return {
        "event": _event_detail(event_row),
        "finalization": fm.finalization_detail_payload(row),
        "scoutAllocations": [
            fm.finalization_credit_payload(credit, int(row[fm.VERSION_NUMBER_ATTRIBUTE])) for credit in credits
        ],
        "inventoryPositions": [
            _position_payload(campaign_id, product_id, sections[product_id]) for product_id in product_ids
        ],
        "warnings": warnings,
    }


def _answer_with_version_number(answer: Dict[str, Any]) -> Dict[str, Any]:
    finalization = answer.get("finalization")
    rows = answer.get("scoutAllocations")
    if not isinstance(finalization, dict) or not isinstance(rows, list):
        return answer
    number = finalization.get(show_and_sell_finalization_models.VERSION_NUMBER_ATTRIBUTE)
    if not isinstance(number, int):
        return answer
    enriched = dict(answer)
    enriched["scoutAllocations"] = [
        row if not isinstance(row, dict) or "versionNumber" in row else {**row, "versionNumber": number} for row in rows
    ]
    return enriched


def _enrich_replayed_answer(answer: Dict[str, Any]) -> Dict[str, Any]:
    enriched = _answer_with_version_number(answer)
    event = enriched.get("event")
    if not isinstance(event, dict) or ("allocations" in event and "slots" in event):
        return enriched
    event_id = event.get(show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE)
    if not isinstance(event_id, str) or not event_id:
        return enriched
    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    patched = dict(event)
    if "allocations" not in patched:
        patched["allocations"] = _event_allocations_payload(event_row)
    if "slots" not in patched:
        patched["slots"] = _event_slots_payload(event_id)
    return {**enriched, "event": patched}


def _load_finalization_answer(stored_id: str) -> Dict[str, Any]:
    event_id, _, finalization_id = stored_id.partition(":")
    return _finalization_answer(event_id, finalization_id)


def _finalization_sources(
    event_id: str, payload: Mapping[str, Any]
) -> Tuple[
    List[Dict[str, Any]],
    Dict[str, Tuple[int, Optional[str]]],
    Dict[str, Any],
    Dict[str, int],
    Dict[str, int],
    Dict[str, str],
    List[Dict[str, Any]],
]:
    active_sales = [
        row
        for row in show_and_sell_sale_models.event_sale_rows(event_id)
        if str(row.get(show_and_sell_sale_models.STATUS_ATTRIBUTE)) == show_and_sell_sale_models.SALE_STATUS_ACTIVE
    ]
    calculated_cash = sum(
        sale_payment_models.expected_cash_cents(
            row[show_and_sell_sale_models.PAYMENT_SNAPSHOT_ATTRIBUTE],
            row[show_and_sell_sale_models.TOTAL_CENTS_ATTRIBUTE],
        )
        for row in active_sales
    )
    returns, cash, rounding = _finalization_input(payload, calculated_cash)
    signup_rows = list(show_and_sell_models.event_signup_rows(event_id))
    minutes_by_profile, campaign_by_profile = _eligible_work_from_signups(signup_rows)
    return active_sales, returns, cash, rounding, minutes_by_profile, campaign_by_profile, signup_rows


def _approved_shares(
    event_row: Mapping[str, Any],
    active_sales: Sequence[Mapping[str, Any]],
    minutes_by_profile: Mapping[str, int],
    rounding: Mapping[str, int],
) -> Tuple[int, Dict[str, int]]:
    fm = show_and_sell_finalization_models
    whole_pool = fm.whole_pool_cents(active_sales)
    shares = fm.base_shares(
        whole_pool_cents=whole_pool,
        split_method=str(event_row[show_and_sell_models.SPLIT_METHOD_ATTRIBUTE]),
        eligible_work=list(minutes_by_profile.items()),
    )
    unassigned = fm.unassigned_cents(whole_pool, shares)
    if whole_pool > 0 and not shares:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "a pool with cents needs confirmed work before it can be split",
            details={"subcode": "NO_CONFIRMED_WORK"},
        )
    fm.validate_rounding_draft(rounding, eligible_profile_ids=list(shares), unassigned=unassigned)
    if sum(rounding.values()) != unassigned:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "every unassigned cent must be assigned before approval",
            details={
                "subcode": "ROUNDING_CENTS_UNASSIGNED",
                "assignedCents": sum(rounding.values()),
                "unassignedCents": unassigned,
            },
        )
    return whole_pool, shares


def _finalization_rows(
    *,
    event_row: Mapping[str, Any],
    expected_version: int,
    finalization_id: str,
    caller_id: str,
    now_iso: str,
    cash: Mapping[str, Any],
    whole_pool: int,
    shares: Mapping[str, int],
    campaign_by_profile: Mapping[str, str],
    minutes_by_profile: Mapping[str, int],
    rounding: Mapping[str, int],
    active_sales: Sequence[Mapping[str, Any]],
    signup_rows: Sequence[Mapping[str, Any]],
    warnings: Sequence[Mapping[str, Any]],
    version_number: int = 1,
    previous_finalization_id: Optional[str] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    fm = show_and_sell_finalization_models
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    finalization = fm.build_finalization_row(
        show_and_sell_id=event_id,
        unit_campaign_id=str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE]),
        finalization_id=finalization_id,
        version_number=version_number,
        whole_pool_cents=whole_pool,
        split_method=str(event_row[show_and_sell_models.SPLIT_METHOD_ATTRIBUTE]),
        cash=cash,
        previous_finalization_id=previous_finalization_id,
        approved_by_account_id=caller_id,
        approved_at=now_iso,
        source_event_version=expected_version,
        warnings=warnings,
    )
    credits = _finalization_credit_rows(
        finalization, shares, campaign_by_profile, minutes_by_profile, rounding, now_iso
    )
    sale_snapshots = [
        fm.build_sale_snapshot_row(finalization_id, sale, show_and_sell_id=event_id) for sale in active_sales
    ]
    work_snapshots = [
        fm.build_work_snapshot_row(
            finalization_id=finalization_id,
            show_and_sell_id=event_id,
            slot_id=row[show_and_sell_models.SLOT_ID_ATTRIBUTE],
            profile_id=row[show_and_sell_models.PROFILE_ID_ATTRIBUTE],
            campaign_id=row[show_and_sell_models.CAMPAIGN_ID_ATTRIBUTE],
            actual_minutes=row[show_and_sell_models.ACTUAL_MINUTES_ATTRIBUTE],
            source_signup_version=row["version"],
        )
        for row in signup_rows
        if str(row.get(show_and_sell_models.STATUS_ATTRIBUTE)) == show_and_sell_models.SIGNUP_ACTIVE
        and int(row.get(show_and_sell_models.ACTUAL_MINUTES_ATTRIBUTE) or 0) > 0
    ]
    return finalization, credits, sale_snapshots, work_snapshots


def _scoped_totals(credits: Sequence[Dict[str, Any]], now_iso: str) -> List[Dict[str, Any]]:
    fm = show_and_sell_finalization_models
    by_campaign: Dict[str, List[Dict[str, Any]]] = {}
    for credit in credits:
        by_campaign.setdefault(str(credit[fm.CAMPAIGN_ID_ATTRIBUTE]), []).append(credit)
    totals: List[Dict[str, Any]] = []
    for campaign, group in by_campaign.items():
        existing = fm.load_campaign_total(str(group[0][fm.UNIT_CAMPAIGN_ID_ATTRIBUTE]), campaign)
        total: Optional[Dict[str, Any]] = existing
        for credit in group:
            total = fm.apply_approved_credit(total, credit=credit, updated_at=now_iso)
        totals.append({"existing": existing, "total": total})
    return totals


def _stage_documents(
    plan: Any,
    finalization: Mapping[str, Any],
    sale_snapshots: Sequence[Mapping[str, Any]],
    work_snapshots: Sequence[Mapping[str, Any]],
) -> None:
    plan.add(*_put_new_row(tables.show_and_sells.table_name, finalization))
    for snapshot in sale_snapshots:
        plan.add(*_put_new_row(tables.show_and_sells.table_name, snapshot))
    for snapshot in work_snapshots:
        plan.add(*_put_new_row(tables.show_and_sells.table_name, snapshot))


def _stage_source_checks(plan: Any, obligations: Sequence[Mapping[str, Any]]) -> None:
    for obligation in obligations:
        plan.add(
            *_version_check(
                tables.show_and_sells.table_name,
                {"pk": str(obligation["pk"]), "sk": str(obligation["sk"])},
                int(obligation["version"]),
            )
        )


def _stage_returns(
    plan: Any,
    campaign_id: str,
    return_plans: Sequence[Mapping[str, Any]],
    balances: Mapping[str, Tuple[Optional[Dict[str, Any]], int]],
    now_iso: str,
    post_sections: Dict[str, Dict[str, List[Dict[str, Any]]]],
) -> None:
    for plan_line in return_plans:
        allocation = plan_line["allocation"]
        product_id = str(plan_line["productId"])
        plan.add(
            *show_and_sell_models.release_allocation_action(
                allocation=allocation,
                released_total=int(plan_line["releasedQty"]),
                updated_at=now_iso,
            )
        )
        _update_section_allocation(
            post_sections,
            product_id,
            allocation,
            **{
                inventory_models.VERSION_ATTRIBUTE: int(allocation.get(inventory_models.VERSION_ATTRIBUTE, 1)) + 1,
                inventory_models.RELEASED_QTY: int(plan_line["releasedQty"]),
                inventory_models.REMAINING_QTY: 0,
                inventory_models.STATUS_ATTRIBUTE: show_and_sell_models.ALLOCATION_RELEASED,
                show_and_sell_models.UPDATED_AT_ATTRIBUTE: now_iso,
            },
        )
        plan.add(*_put_new_row(tables.show_and_sells.table_name, plan_line["line"]))
        plan.add(*inventory_models.put_inventory_movement_action(plan_line["movement"]))
    physical_delta: Dict[str, int] = {product_id: 0 for product_id in balances}
    for plan_line in return_plans:
        product_id = str(plan_line["productId"])
        physical_delta[product_id] += int(plan_line["movement"][inventory_models.KERNEL_PHYSICAL_DELTA])
    for product_id, (balance, version) in balances.items():
        if balance is not None:
            plan.add(
                *inventory_models.inventory_balance_delta_action(
                    unit_campaign_id=campaign_id,
                    product_id=product_id,
                    existing=balance,
                    expected_version=version - 1,
                    kernel_physical_delta=physical_delta[product_id],
                    now_iso=now_iso,
                )
            )
            _update_section_balance(
                post_sections,
                product_id,
                version=version,
                kernel_physical_delta=physical_delta[product_id],
                now_iso=now_iso,
            )


def _stage_reductions(
    plan: Any,
    reductions: Sequence[Mapping[str, Any]],
    later_events: Mapping[str, Mapping[str, Any]],
    caller_id: str,
    now_iso: str,
    post_sections: Dict[str, Dict[str, List[Dict[str, Any]]]],
) -> None:
    for reduction in reductions:
        allocation = reduction["allocation"]
        remaining_qty = int(allocation[inventory_models.REMAINING_QTY]) - int(reduction["reduction"])
        plan.add(
            *show_and_sell_models.assignment_allocation_action(
                allocation=allocation,
                allocated_qty=int(reduction["assignedQty"]),
                remaining_qty=remaining_qty,
                updated_at=now_iso,
            )
        )
        _update_section_allocation(
            post_sections,
            str(reduction["productId"]),
            allocation,
            **{
                inventory_models.ALLOCATED_QTY: int(reduction["assignedQty"]),
                inventory_models.REMAINING_QTY: remaining_qty,
                inventory_models.VERSION_ATTRIBUTE: int(allocation.get(inventory_models.VERSION_ATTRIBUTE, 1)) + 1,
                show_and_sell_models.UPDATED_AT_ATTRIBUTE: now_iso,
            },
        )
        plan.add(*inventory_models.put_inventory_movement_action(reduction["movement"]))
    affected = {str(reduction["eventRow"][show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]) for reduction in reductions}
    for other_id, other in later_events.items():
        if other_id in affected:
            plan.add(
                *show_and_sell_models.update_event_settings_action(
                    show_and_sell_id=other_id,
                    expected_version=int(other[show_and_sell_models.VERSION_ATTRIBUTE]),
                    changes={},
                    updated_by_account_id=caller_id,
                    updated_at=now_iso,
                )
            )
        else:
            plan.add(
                *_version_check(
                    tables.show_and_sells.table_name,
                    show_and_sell_models.event_metadata_key(other_id),
                    int(other[show_and_sell_models.VERSION_ATTRIBUTE]),
                )
            )


def _total_update_action(
    total: Mapping[str, Any], existing: Mapping[str, Any], now_iso: str
) -> Tuple[str, Dict[str, Any]]:
    fm = show_and_sell_finalization_models
    return (
        "Update",
        {
            "TableName": tables.unit_campaigns.table_name,
            "Key": wire_key(
                fm.total_key(str(total[fm.UNIT_CAMPAIGN_ID_ATTRIBUTE]), str(total[fm.CAMPAIGN_ID_ATTRIBUTE]))
            ),
            "UpdateExpression": "SET #amount = :amount, #version = :version, #updatedAt = :updatedAt",
            "ConditionExpression": "#version = :expectedVersion",
            "ExpressionAttributeNames": {
                "#amount": fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE,
                "#version": "version",
                "#updatedAt": "updatedAt",
            },
            "ExpressionAttributeValues": {
                ":amount": wire_value(total[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE]),
                ":version": wire_value(total["version"]),
                ":updatedAt": wire_value(now_iso),
                ":expectedVersion": wire_value(int(existing["version"])),
            },
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def _stage_credits_and_totals(
    plan: Any, credits: Sequence[Mapping[str, Any]], totals: Sequence[Mapping[str, Any]], now_iso: str
) -> None:
    for credit in credits:
        plan.add(*_put_new_row(tables.show_and_sells.table_name, credit))
    for entry in totals:
        existing = entry["existing"]
        total = entry["total"]
        if existing is None:
            plan.add(*_put_new_row(tables.unit_campaigns.table_name, total))
        else:
            plan.add(*_total_update_action(total, existing, now_iso))


def _stage_finalization_products(
    *,
    plan: Any,
    re_finalizing: bool,
    event_row: Mapping[str, Any],
    return_plans: Sequence[Any],
    balances: Mapping[str, Any],
    reservation_releases: Mapping[str, int],
    obligation_updates: Sequence[Any],
    new_obligations: Sequence[Any],
    reductions: Sequence[Any],
    later_events: Mapping[str, Any],
    credits: Sequence[Dict[str, Any]],
    totals: Sequence[Dict[str, Any]],
    event_id: str,
    expected_version: int,
    finalization_id: str,
    caller_id: str,
    now_iso: str,
    idempotency_key: str,
    post_sections: Dict[str, Dict[str, List[Dict[str, Any]]]],
) -> None:
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    if re_finalizing:
        reduced_products = {str(reduction["productId"]) for reduction in reductions}
        produced_balances = _stage_re_finalization_products(
            plan,
            campaign_id,
            return_plans,
            balances,
            reservation_releases,
            reduced_products,
            now_iso,
            post_sections,
        )
        _stage_obligation_writes(plan, obligation_updates, new_obligations, now_iso)
        _stage_sale_release_writes(plan, obligation_updates, produced_balances, caller_id, now_iso, idempotency_key)
    else:
        _stage_returns(plan, campaign_id, return_plans, balances, now_iso, post_sections)
    _stage_reductions(plan, reductions, later_events, caller_id, now_iso, post_sections)
    _stage_credits_and_totals(plan, credits, totals, now_iso)
    plan.add(*_finalization_event_action(event_id, expected_version, finalization_id, caller_id, now_iso))


def _finalize_show_and_sell(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _update_fingerprint(payload)
    event_id = _resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    expected_version = _expected_version(payload)
    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    _require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )

    runner = IdempotentMutationRunner()
    keys = _show_and_sell_marker(
        caller_id=caller_id, operation=FINALIZE_SHOW_AND_SELL_FIELD, scope=event_id, idempotency_key=key
    )
    result_id = f"{event_id}:{show_and_sell_finalization_models.new_finalization_id()}"
    replayed = _replay(runner, keys, fingerprint, FINALIZE_SHOW_AND_SELL_FIELD, _load_finalization_answer)
    if replayed is not None:
        return _enrich_replayed_answer(replayed)

    _require_read_version(event_row, expected_version)
    state = show_and_sell_models.derive_event_status(event_row)
    if state not in (show_and_sell_models.STATUS_ENDED, show_and_sell_models.STATUS_REOPENED):
        raise AppError(
            ErrorCode.CONFLICT,
            "only an ended or a reopened event has a finalization to approve",
            details={"subcode": "FINALIZATION_STATE_INVALID", "status": state},
        )
    re_finalizing = state == show_and_sell_models.STATUS_REOPENED
    prior_version: Dict[str, Any] = _suspended_prior_version(event_row) if re_finalizing else {}

    now_iso = utc_now_iso()
    finalization_id = result_id.partition(":")[2]
    active_sales, returns, cash, rounding, minutes, campaigns, signup_rows = _finalization_sources(event_id, payload)
    whole_pool, shares = _approved_shares(event_row, active_sales, minutes, rounding)
    obligations = [
        row
        for row in show_and_sell_models.event_we_owe_rows(event_id)
        if str(row.get("entityType")) == show_and_sell_sale_models.WE_OWE_ENTITY_TYPE
    ]
    obligation_updates, new_obligations, reservation_releases = (
        _re_finalization_obligations(event_id, active_sales, obligations, now_iso) if re_finalizing else ([], [], {})
    )
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    product_ids = show_and_sell_models.normalize_product_ids(event_row.get(show_and_sell_models.PRODUCT_IDS_ATTRIBUTE))
    sections = inventory_models.campaign_product_sections(campaign_id, product_ids)
    post_sections = _copy_sections(sections)
    return_plans, balances, stock_deltas, version_number, previous_finalization_id = _approval_plans(
        event_row,
        prior_version,
        returns,
        active_sales,
        reservation_releases,
        finalization_id,
        caller_id,
        key,
        now_iso,
        sections,
    )
    reductions, later_events = _later_reduction_plans(
        event_row,
        balances,
        _sellable_stock_deltas(stock_deltas, reservation_releases),
        finalization_id,
        caller_id,
        key,
        now_iso,
        sections,
    )
    warnings = _finalization_warnings(reductions)
    finalization, credits, sale_snapshots, work_snapshots = _finalization_rows(
        event_row=event_row,
        expected_version=expected_version,
        finalization_id=finalization_id,
        caller_id=caller_id,
        now_iso=now_iso,
        cash=cash,
        whole_pool=whole_pool,
        shares=shares,
        campaign_by_profile=campaigns,
        minutes_by_profile=minutes,
        rounding=rounding,
        active_sales=active_sales,
        signup_rows=signup_rows,
        warnings=warnings,
        version_number=version_number,
        previous_finalization_id=previous_finalization_id,
    )
    totals = _scoped_totals(credits, now_iso)

    plan = WritePlan(max_actions=MAX_TRANSACTION_ACTIONS)
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=result_id)
    if re_finalizing:
        _stage_superseded_version(plan, event_id, prior_version, now_iso)
    _stage_documents(plan, finalization, sale_snapshots, work_snapshots)
    _stage_source_checks(plan, _obligations_to_pin(obligations, obligation_updates))
    _stage_finalization_products(
        plan=plan,
        re_finalizing=re_finalizing,
        event_row=event_row,
        return_plans=return_plans,
        balances=balances,
        reservation_releases=reservation_releases,
        obligation_updates=obligation_updates,
        new_obligations=new_obligations,
        reductions=reductions,
        later_events=later_events,
        credits=credits,
        totals=totals,
        event_id=event_id,
        expected_version=expected_version,
        finalization_id=finalization_id,
        caller_id=caller_id,
        now_iso=now_iso,
        idempotency_key=key,
        post_sections=post_sections,
    )
    planned_actions = plan.action_count
    committed = {
        "eventRow": _finalized_event_row(event_row, expected_version, finalization_id, caller_id, now_iso),
        "finalization": finalization,
        "credits": credits,
        "warnings": warnings,
        "sections": post_sections,
    }
    build_result = _once(lambda: _finalization_answer(event_id, finalization_id, committed=committed))

    outcome = runner.execute(
        keys,
        plan,
        operation=FINALIZE_SHOW_AND_SELL_FIELD,
        fingerprint=fingerprint,
        result_id=result_id,
        load_result=_load_finalization_answer,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return _enrich_replayed_answer(dict(outcome.result))
    answer = build_result()
    log.info(
        "Show & Sell finalized",
        show_and_sell_id=event_id,
        finalization_id=finalization_id,
        credits=len(credits),
        reductions=len(reductions),
        planned_actions=planned_actions,
    )
    return answer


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
        "event": _event_detail(event_row),
        "finalization": fm.finalization_detail_payload(row),
        "scoutAllocations": [
            fm.finalization_credit_payload(credit, int(row[fm.VERSION_NUMBER_ATTRIBUTE])) for credit in credits
        ],
    }


def _load_reopen_answer(stored_id: str) -> Dict[str, Any]:
    event_id, _, finalization_id = stored_id.partition(":")
    return _reopen_answer(event_id, finalization_id)


def _reopen_show_and_sell(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    fm = show_and_sell_finalization_models
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _update_fingerprint(payload)
    event_id = _resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    expected_version = _expected_version(payload)
    reason = show_and_sell_sale_models.normalize_sale_reason(payload.get("reason"))
    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    _require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )

    runner = IdempotentMutationRunner()
    keys = _show_and_sell_marker(
        caller_id=caller_id, operation=REOPEN_SHOW_AND_SELL_FIELD, scope=event_id, idempotency_key=key
    )
    approved_id = event_row.get(show_and_sell_models.APPROVED_FINALIZATION_ID_ATTRIBUTE)
    result_id = f"{event_id}:{approved_id}"
    replayed = _replay(runner, keys, fingerprint, REOPEN_SHOW_AND_SELL_FIELD, _load_reopen_answer)
    if replayed is not None:
        return _enrich_replayed_answer(replayed)

    _require_read_version(event_row, expected_version)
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
    build_result = _once(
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
        plan.add(*_total_update_action(entry["total"], entry["existing"], now_iso))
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
        return _enrich_replayed_answer(dict(outcome.result))
    answer = build_result()
    get_logger(__name__).info(
        "Show & Sell reopened",
        show_and_sell_id=event_id,
        finalization_id=str(approved_id),
        credits=len(credits),
        planned_actions=plan.action_count,
    )
    return answer


def _show_and_sell_finalizations(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    event_row = _event_admin_guard(event, caller_id)
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    rows = show_and_sell_finalization_models.finalization_rows(event_id)
    rows.sort(key=lambda row: int(row[show_and_sell_finalization_models.VERSION_NUMBER_ATTRIBUTE]))
    page = dict(
        paginate_page(
            rows,
            f"{SHOW_AND_SELL_FINALIZATIONS_FIELD}#{event_id}",
            _page_argument(event),
        )
    )
    page["items"] = [show_and_sell_finalization_models.finalization_summary_payload(row) for row in page["items"]]
    return page


def _finalization_address(event: Dict[str, Any], caller_id: str) -> Tuple[str, str]:
    event_row = _event_admin_guard(event, caller_id)
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    finalization_id = show_and_sell_finalization_models.normalize_finalization_id(
        _query_argument(event, FINALIZATION_ID_ARGUMENT)
    )
    return event_id, finalization_id


def _show_and_sell_finalization(event: Dict[str, Any], caller_id: str) -> Optional[Dict[str, Any]]:
    event_id, finalization_id = _finalization_address(event, caller_id)
    row = show_and_sell_finalization_models.read_finalization(event_id, finalization_id)
    return None if row is None else show_and_sell_finalization_models.finalization_detail_payload(row)


def _finalization_child_page(
    event: Dict[str, Any],
    caller_id: str,
    *,
    field: str,
    load_rows: Any,
    payload: Any,
    sort_key: Any,
) -> Dict[str, Any]:
    event_id, finalization_id = _finalization_address(event, caller_id)
    if show_and_sell_finalization_models.read_finalization(event_id, finalization_id) is None:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell finalization not found")
    rows = load_rows(event_id, finalization_id)
    rows.sort(key=sort_key)
    page = dict(
        paginate_page(
            rows,
            f"{field}#{event_id}#{finalization_id}",
            _page_argument(event),
        )
    )
    page["items"] = [payload(row) for row in page["items"]]
    return page


def _show_and_sell_finalization_sale_snapshots(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    return _finalization_child_page(
        event,
        caller_id,
        field=FINALIZATION_SALE_SNAPSHOTS_FIELD,
        load_rows=show_and_sell_finalization_models.finalization_sale_snapshot_rows,
        payload=show_and_sell_finalization_models.finalization_sale_snapshot_payload,
        sort_key=lambda row: str(row[show_and_sell_finalization_models.SALE_ID_ATTRIBUTE]),
    )


def _show_and_sell_finalization_work_snapshots(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    return _finalization_child_page(
        event,
        caller_id,
        field=FINALIZATION_WORK_SNAPSHOTS_FIELD,
        load_rows=show_and_sell_finalization_models.finalization_work_snapshot_rows,
        payload=show_and_sell_finalization_models.finalization_work_snapshot_payload,
        sort_key=lambda row: (
            str(row[show_and_sell_finalization_models.SLOT_ID_ATTRIBUTE]),
            str(row[show_and_sell_finalization_models.PROFILE_ID_ATTRIBUTE]),
        ),
    )


def _show_and_sell_finalization_return_lines(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    return _finalization_child_page(
        event,
        caller_id,
        field=FINALIZATION_RETURN_LINES_FIELD,
        load_rows=show_and_sell_finalization_models.finalization_return_line_rows,
        payload=show_and_sell_finalization_models.finalization_return_line_payload,
        sort_key=lambda row: str(row[show_and_sell_finalization_models.PRODUCT_ID_ATTRIBUTE]),
    )


def _show_and_sell_finalization_credits(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    versions: Dict[str, int] = {}
    return _finalization_child_page(
        event,
        caller_id,
        field=FINALIZATION_CREDITS_FIELD,
        load_rows=show_and_sell_finalization_models.finalization_credit_rows,
        payload=lambda row: show_and_sell_finalization_models.finalization_credit_payload(
            row, _credit_version_number(row, versions)
        ),
        sort_key=lambda row: str(row[show_and_sell_finalization_models.PROFILE_ID_ATTRIBUTE]),
    )


def _finalization_version_number(event_id: str, finalization_id: str) -> int:
    record = show_and_sell_finalization_models.read_finalization(event_id, finalization_id)
    if record is None:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell finalization not found")
    return int(record[show_and_sell_finalization_models.VERSION_NUMBER_ATTRIBUTE])


_CREDIT_FILTER_ORDER: Tuple[str, ...] = ("campaignId", "profileId", "status", "showAndSellId")


def _credit_allocation_filters(event: Dict[str, Any]) -> Dict[str, Any]:
    raw = {name: _optional_argument(event, name) for name in _CREDIT_FILTER_ORDER}
    filters: Dict[str, Any] = {}
    for name in ("campaignId", "profileId"):
        value = raw[name]
        normalized = (
            None
            if value is None
            else inventory_models.normalize_inventory_id(
                value,
                name,
                unit_models.MAX_CAMPAIGN_ID_LENGTH if name == "campaignId" else unit_models.MAX_ID_LENGTH,
            )
        )
        filters[name] = ensure_campaign_id(normalized) if name == "campaignId" else ensure_profile_id(normalized)
    filters["showAndSellId"] = (
        None if raw["showAndSellId"] is None else show_and_sell_models.normalize_event_id(raw["showAndSellId"])
    )
    filters["status"] = (
        None
        if raw["status"] is None
        else show_and_sell_finalization_models.normalize_allocation_status(raw["status"], "status")
    )
    return filters


def _credit_admin_guard(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    try:
        return _campaign_admin_guard(event, caller_id, "unitCampaignId")
    except AppError as refused:
        if refused.error_code != ErrorCode.NOT_FOUND:
            raise
        raise AppError(
            ErrorCode.NOT_FOUND,
            "Unit Campaign not found",
            details={"subcode": "SCOPE_NOT_ANSWERABLE", "unitCampaignId": _query_argument(event, "unitCampaignId")},
        ) from refused


def _unit_campaign_credit_allocations(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    campaign = _credit_admin_guard(event, caller_id)
    unit_campaign_id = str(campaign["unitCampaignId"])
    filters = _credit_allocation_filters(event)
    rows = show_and_sell_finalization_models.unit_campaign_credit_rows(unit_campaign_id, status=filters["status"])
    rows = [
        row
        for row in rows
        if all(
            filters[name] is None or str(row.get(name) or "") == str(filters[name])
            for name in ("campaignId", "profileId", "showAndSellId")
        )
    ]
    token = "#".join("" if filters[name] is None else str(filters[name]) for name in _CREDIT_FILTER_ORDER)
    page = dict(
        paginate_page(
            rows, f"{UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD}#{unit_campaign_id}#{token}", _page_argument(event)
        )
    )
    versions: Dict[str, int] = {}
    page["items"] = [
        show_and_sell_finalization_models.finalization_credit_payload(row, _credit_version_number(row, versions))
        for row in page["items"]
    ]
    return page


def _unit_campaign_pending_rows(unit_campaign_id: str, computed_at: str) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for event_row in show_and_sell_models.list_campaign_events(unit_campaign_id):
        if str(show_and_sell_models.derive_event_status(event_row)) in (
            show_and_sell_models.STATUS_FINALIZED,
            show_and_sell_models.STATUS_CANCELLED,
        ):
            continue
        event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
        preview = _finalization_preview_for_row(event_row, with_returns=False)
        for share in preview["baseAllocations"]:
            rows.append(
                show_and_sell_finalization_models.pending_allocation_payload(
                    show_and_sell_id=event_id,
                    unit_campaign_id=unit_campaign_id,
                    campaign_id=str(share["campaignId"]),
                    profile_id=str(share["profileId"]),
                    pending_amount_cents=int(share["amountCents"]),
                    event_version=int(preview["eventVersion"]),
                    computed_at=computed_at,
                )
            )
    rows.sort(
        key=lambda row: (
            str(row[show_and_sell_finalization_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
            str(row[show_and_sell_finalization_models.CAMPAIGN_ID_ATTRIBUTE]),
            str(row[show_and_sell_finalization_models.PROFILE_ID_ATTRIBUTE]),
        )
    )
    return rows


def _unit_campaign_pending_allocations(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    campaign = _credit_admin_guard(event, caller_id)
    unit_campaign_id = str(campaign["unitCampaignId"])
    scope_base = f"{UNIT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD}#{unit_campaign_id}"
    return dict(
        show_and_sell_finalization_models.paginate_unit_campaign_pending(
            scope_base,
            unit_campaign_id,
            _page_argument(event),
            lambda: _unit_campaign_pending_rows(unit_campaign_id, utc_now_iso()),
        )
    )


def _credit_version_number(row: Mapping[str, Any], cache: Dict[str, int]) -> int:
    finalization_id = str(row[show_and_sell_finalization_models.FINALIZATION_ID_ATTRIBUTE])
    if finalization_id not in cache:
        cache[finalization_id] = _finalization_version_number(
            str(row[show_and_sell_finalization_models.SHOW_AND_SELL_ID_ATTRIBUTE]), finalization_id
        )
    return cache[finalization_id]


def _credit_event_version(row: Mapping[str, Any], cache: Dict[Tuple[str, str], int]) -> int:
    key = (
        str(row[show_and_sell_finalization_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
        str(row[show_and_sell_finalization_models.FINALIZATION_ID_ATTRIBUTE]),
    )
    if key not in cache:
        finalization = show_and_sell_finalization_models.read_finalization(key[0], key[1])
        cache[key] = (
            0
            if finalization is None
            else int(finalization[show_and_sell_finalization_models.SOURCE_EVENT_VERSION_ATTRIBUTE])
        )
    return cache[key]


_PARTICIPANT_CREDIT_STATES: Tuple[str, ...] = (
    show_and_sell_finalization_models.ALLOCATION_STATUS_APPROVED,
    show_and_sell_finalization_models.ALLOCATION_STATUS_SUSPENDED,
)


def _credit_state_argument(event: Dict[str, Any]) -> Optional[str]:
    raw_state = _optional_argument(event, "creditState")
    if raw_state is None:
        return None
    state = str(show_and_sell_finalization_models.normalize_allocation_status(raw_state, "creditState"))
    if state not in _PARTICIPANT_CREDIT_STATES:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "creditState must be APPROVED or SUSPENDED; a superseded version is read from the event's history",
            details={"subcode": "CREDIT_STATE_NOT_VISIBLE", "creditState": state},
        )
    return state


def _credit_rows_in_scope(
    rows: List[Dict[str, Any]], unit_campaign_id: Optional[str], profiles: Optional[set[str]]
) -> List[Dict[str, Any]]:
    return [row for row in rows if _credit_row_in_scope(row, unit_campaign_id, profiles)]


def _credit_row_in_scope(row: Dict[str, Any], unit_campaign_id: Optional[str], profiles: Optional[set[str]]) -> bool:
    scoped = show_and_sell_finalization_models.UNIT_CAMPAIGN_ID_ATTRIBUTE
    if str(row.get(show_and_sell_finalization_models.STATUS_ATTRIBUTE) or "") not in _PARTICIPANT_CREDIT_STATES:
        return False
    if unit_campaign_id is not None and str(row.get(scoped) or "") != unit_campaign_id:
        return False
    profile = str(row.get(show_and_sell_finalization_models.PROFILE_ID_ATTRIBUTE) or "")
    return profiles is None or profile in profiles


def _candidate_pending_event_ids(unit_campaign_id: str, profile_ids: Iterable[str]) -> set[str]:
    event_ids: set[str] = set()
    for profile_id in sorted(set(profile_ids)):
        for row in show_and_sell_models.commitment_rows(profile_id):
            if str(row.get(show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE) or "") != unit_campaign_id:
                continue
            if str(row.get(show_and_sell_models.STATUS_ATTRIBUTE) or "") != show_and_sell_models.SIGNUP_ACTIVE:
                continue
            event_id = str(row.get(show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE) or "")
            if event_id:
                event_ids.add(event_id)
    return event_ids


def _pending_event_rows(unit_campaign_id: str, profile_ids: Iterable[str]) -> List[Dict[str, Any]]:
    event_ids = _candidate_pending_event_ids(unit_campaign_id, profile_ids)
    return [
        row
        for row in show_and_sell_models.load_events_by_ids(event_ids)
        if str(row.get(show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE) or "") == unit_campaign_id
        and str(show_and_sell_models.derive_event_status(row))
        not in (show_and_sell_models.STATUS_FINALIZED, show_and_sell_models.STATUS_CANCELLED)
    ]


def _pending_candidate_profiles(unit_campaign_id: str, campaign_id: str, profiles: Optional[set[str]]) -> set[str]:
    if profiles is not None:
        return profiles
    return {
        str(row["profileId"])
        for row in unit_campaign_models.list_memberships_for_campaign(campaign_id)
        if str(row.get("unitCampaignId") or "") == unit_campaign_id and row.get("profileId") is not None
    }


def _pending_rows_for_scope(
    unit_campaign_id: str, campaign_id: str, profiles: Optional[set[str]], computed_at: str
) -> List[Dict[str, Any]]:
    candidate_profiles = _pending_candidate_profiles(unit_campaign_id, campaign_id, profiles)
    rows: List[Dict[str, Any]] = []
    for event_row in _pending_event_rows(unit_campaign_id, candidate_profiles):
        preview = _finalization_preview_for_row(event_row, with_returns=False)
        for share in preview["baseAllocations"]:
            if str(share["campaignId"]) != campaign_id:
                continue
            if profiles is not None and str(share["profileId"]) not in profiles:
                continue
            rows.append(
                show_and_sell_finalization_models.pending_allocation_payload(
                    show_and_sell_id=str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
                    unit_campaign_id=unit_campaign_id,
                    campaign_id=campaign_id,
                    profile_id=str(share["profileId"]),
                    pending_amount_cents=int(share["amountCents"]),
                    event_version=int(preview["eventVersion"]),
                    computed_at=computed_at,
                )
            )
    return rows


def _commitment_read_scope(caller_id: str, profile_id: str, unit_id: Any) -> Optional[set[str]]:
    if unit_id is None:
        require_profile_access(caller_id, profile_id, "READ")
        return None
    try:
        has_profile_access = check_profile_access(caller_id, profile_id, "READ")
    except AppError as refused:
        if refused.error_code not in (ErrorCode.NOT_FOUND, ErrorCode.FORBIDDEN):
            raise
        has_profile_access = False
    if not has_profile_access:
        unit_auth.require_unit_admin(caller_id, str(unit_id))
    return {
        str(campaign[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
        for campaign in unit_campaign_models.list_unit_campaigns(str(unit_id))
    }


def _visible_commitments(
    profile_id: str, campaign_ids: Optional[set[str]], include_cancelled: bool
) -> List[Dict[str, Any]]:
    rows = [
        row
        for row in show_and_sell_models.commitment_rows(profile_id)
        if (
            include_cancelled
            or str(row.get(show_and_sell_models.STATUS_ATTRIBUTE) or "") == show_and_sell_models.SIGNUP_ACTIVE
        )
        and (
            campaign_ids is None or str(row.get(show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE) or "") in campaign_ids
        )
    ]
    rows.sort(
        key=lambda row: (
            str(row.get(show_and_sell_models.START_AT_ATTRIBUTE) or ""),
            str(row.get(show_and_sell_models.SLOT_ID_ATTRIBUTE) or ""),
        )
    )
    return rows


CREATE_SALE_FIELD = "createShowAndSellSale"


CORRECT_SALE_FIELD = "correctShowAndSellSale"


VOID_SALE_FIELD = "voidShowAndSellSale"


def _sale_entry_window(event_row: Mapping[str, Any], expected_version: int, sale_at: str) -> bool:
    state: str = show_and_sell_sale_models.require_sale_state(event_row)
    live: bool = state == show_and_sell_sale_models.SALE_STATE_LIVE
    _require_read_version(event_row, expected_version)
    show_and_sell_sale_models.require_sale_at_in_event(sale_at, event_row)
    return live


def _sale_payment_snapshot(
    payload: Mapping[str, Any], unit_id: str, *, require_active: bool
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    decision = sale_payment_models.sale_payment_decision(
        unit_id=unit_id,
        method_code=payload.get("paymentMethodCode"),
        other_details=payload.get("otherDetails"),
        require_active=require_active,
    )
    return cast(Dict[str, Any], decision["snapshot"]), decision["condition"]


def _kept_payment_details(payload: Mapping[str, Any], stored_code: str, stored_details: Optional[str]) -> Optional[str]:
    supplied = payload.get("otherDetails")
    if supplied is None:
        return stored_details
    return cast(Optional[str], sale_payment_models.normalize_other_details(stored_code, supplied))


def _restated_payment_result(
    stored_snapshot: Mapping[str, Any], details: Optional[str]
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    return {
        "methodCode": str(stored_snapshot["methodCode"]),
        "displayName": str(stored_snapshot["displayName"]),
        "otherDetails": details,
    }, None


def _correction_payment(
    payload: Mapping[str, Any], unit_id: str, stored_snapshot: Mapping[str, Any]
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    stored_code = str(stored_snapshot["methodCode"])
    stored_details = cast(Optional[str], stored_snapshot.get("otherDetails"))
    raw_code = payload.get("paymentMethodCode")
    if raw_code is None or sale_payment_models.normalize_method_code(raw_code) == stored_code:
        details = _kept_payment_details(payload, stored_code, stored_details)
        if details == stored_details:
            return dict(stored_snapshot), None
        return _restated_payment_result(stored_snapshot, details)
    return _sale_payment_snapshot(payload, unit_id, require_active=True)


def _require_sale_buyer(buyer: Optional[str], line_items: Sequence[Mapping[str, Any]]) -> Optional[str]:
    if show_and_sell_sale_models.buyer_name_required(line_items) and buyer is None:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "buyerName is required because at least one line creates We Owe; a We Owe obligation has no Account, only a buyer name",
        )
    return buyer


def _correction_buyer_fields(
    payload: Mapping[str, Any], sale_row: Mapping[str, Any], line_items: Sequence[Mapping[str, Any]]
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    name_raw = payload.get(show_and_sell_sale_models.BUYER_NAME_ATTRIBUTE)
    stored_name = cast(Optional[str], sale_row.get(show_and_sell_sale_models.BUYER_NAME_ATTRIBUTE))
    buyer = stored_name if name_raw is None else show_and_sell_sale_models.normalize_buyer_name(name_raw)
    _require_sale_buyer(buyer, line_items)
    phone_raw = payload.get(show_and_sell_sale_models.BUYER_PHONE_ATTRIBUTE)
    email_raw = payload.get(show_and_sell_sale_models.BUYER_EMAIL_ATTRIBUTE)
    return (
        buyer,
        cast(Optional[str], sale_row.get(show_and_sell_sale_models.BUYER_PHONE_ATTRIBUTE))
        if phone_raw is None
        else show_and_sell_sale_models.normalize_buyer_phone(phone_raw),
        cast(Optional[str], sale_row.get(show_and_sell_sale_models.BUYER_EMAIL_ATTRIBUTE))
        if email_raw is None
        else show_and_sell_sale_models.normalize_buyer_email(email_raw),
    )


def _sale_line_snapshot(campaign: Mapping[str, Any], lines: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    prices: Dict[str, Dict[str, Any]] = show_and_sell_sale_models.catalog_price_table(
        _catalog_products(_catalog_or_not_found(campaign))
    )
    items: List[Dict[str, Any]] = show_and_sell_sale_models.snapshot_line_items(lines, prices)
    return items


def _correction_line_items(
    sale_row: Mapping[str, Any], payload_lines: Sequence[Mapping[str, Any]], campaign: Mapping[str, Any]
) -> List[Dict[str, Any]]:
    original = {
        str(line[show_and_sell_sale_models.LINE_ITEM_ID_ATTRIBUTE]): line
        for line in cast(Sequence[Mapping[str, Any]], sale_row[show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE])
    }
    items: List[Dict[str, Any]] = []
    for line in payload_lines:
        raw_id = line.get(show_and_sell_sale_models.LINE_ITEM_ID_ATTRIBUTE)
        if raw_id is None:
            items.extend(_sale_line_snapshot(campaign, [line]))
            continue
        line_item_id = show_and_sell_sale_models.normalize_line_item_id(raw_id)
        existing = original.get(line_item_id)
        if existing is None:
            raise AppError(
                ErrorCode.NOT_FOUND,
                "Show & Sell sale line not found: a lineItemId belongs to the sale that minted it",
            )
        requested_product = str(line[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE])
        if requested_product != str(existing[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE]):
            raise AppError(
                ErrorCode.INVALID_INPUT,
                "a corrected line keeps the product it sold; move the quantity by omitting this "
                "line and adding a supplemental line for the other product",
            )
        items.append(
            show_and_sell_sale_models.reprice_line_item(
                existing,
                int(line[show_and_sell_sale_models.IMMEDIATE_QTY_ATTRIBUTE]),
                int(line[show_and_sell_sale_models.WE_OWE_QTY_ATTRIBUTE]),
            )
        )
    return items


def _correction_obligation_plan(
    sale_row: Mapping[str, Any],
    line_items: Sequence[Mapping[str, Any]],
    *,
    obligations: Optional[Sequence[Mapping[str, Any]]] = None,
) -> Tuple[List[Tuple[Dict[str, Any], show_and_sell_sale_models.WeOweTarget]], Dict[str, int]]:
    sale_id = str(sale_row[show_and_sell_sale_models.SALE_ID_ATTRIBUTE])
    event_id = str(sale_row[show_and_sell_sale_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    corrected_by_line = {
        str(line[show_and_sell_sale_models.LINE_ITEM_ID_ATTRIBUTE]): int(
            line[show_and_sell_sale_models.WE_OWE_QTY_ATTRIBUTE]
        )
        for line in line_items
    }
    updates: List[Tuple[Dict[str, Any], show_and_sell_sale_models.WeOweTarget]] = []
    releases: Dict[str, int] = {}
    rows = obligations if obligations is not None else show_and_sell_sale_models.sale_obligations(event_id, sale_id)
    for row in rows:
        target = show_and_sell_sale_models.we_owe_correction_targets(
            row, corrected_by_line.get(str(row[show_and_sell_sale_models.LINE_ITEM_ID_ATTRIBUTE]), 0)
        )
        updates.append((dict(row), target))
        if target.release_qty:
            product = str(row[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE])
            releases[product] = releases.get(product, 0) + target.release_qty
    return updates, releases


def _supplemental_obligations(
    sale_row: Mapping[str, Any],
    line_items: Sequence[Mapping[str, Any]],
    buyer: Optional[str],
    updates: Sequence[Tuple[Dict[str, Any], show_and_sell_sale_models.WeOweTarget]],
    now_iso: str,
) -> List[Dict[str, Any]]:
    owed_lines = {str(row[show_and_sell_sale_models.LINE_ITEM_ID_ATTRIBUTE]) for row, _target in updates}
    created: List[Dict[str, Any]] = []
    for line in line_items:
        if int(line[show_and_sell_sale_models.WE_OWE_QTY_ATTRIBUTE]) < 1:
            continue
        if str(line[show_and_sell_sale_models.LINE_ITEM_ID_ATTRIBUTE]) in owed_lines:
            continue
        if buyer is None:  # pragma: no cover - _require_sale_buyer ran before this plan was built
            raise AppError(ErrorCode.INTERNAL_ERROR, "a supplemental We Owe line requires a buyer name")
        created.append(
            show_and_sell_sale_models.build_we_owe_item(
                show_and_sell_id=str(sale_row[show_and_sell_sale_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
                unit_campaign_id=str(sale_row[show_and_sell_sale_models.UNIT_CAMPAIGN_ID_ATTRIBUTE]),
                sale_id=str(sale_row[show_and_sell_sale_models.SALE_ID_ATTRIBUTE]),
                line_item=line,
                buyer_name=buyer,
                now_iso=now_iso,
            )
        )
    return created


def _sale_sections(campaign_id: str, product_ids: Sequence[str]) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
    return dict(inventory_models.campaign_product_sections(campaign_id, product_ids))


def _create_stock_changes(
    event_row: Mapping[str, Any],
    sections: Mapping[str, Mapping[str, List[Dict[str, Any]]]],
    totals: Mapping[str, int],
) -> List[Optional[show_and_sell_sale_models.SaleStockChange]]:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    changes: List[Optional[show_and_sell_sale_models.SaleStockChange]] = []
    for product_id, immediate in totals.items():
        section = sections[product_id]
        changes.append(
            show_and_sell_sale_models.plan_sale_stock(
                show_and_sell_id=event_id,
                product_id=product_id,
                immediate_qty=immediate,
                allocation=_event_allocation_row(section["allocations"], event_id),
                balance=_section_balance(section),
            )
        )
    return changes


def _reversal_stock_changes(
    event_row: Mapping[str, Any],
    sections: Mapping[str, Mapping[str, List[Dict[str, Any]]]],
    original_totals: Mapping[str, int],
    corrected_totals: Mapping[str, int],
) -> List[Optional[show_and_sell_sale_models.SaleStockChange]]:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    changes: List[Optional[show_and_sell_sale_models.SaleStockChange]] = []
    for product_id in sorted(set(original_totals) | set(corrected_totals)):
        delta = corrected_totals.get(product_id, 0) - original_totals.get(product_id, 0)
        if delta == 0:
            changes.append(None)
            continue
        section = sections[product_id]
        changes.append(
            show_and_sell_sale_models.corrected_sale_stock_change(
                show_and_sell_id=event_id,
                product_id=product_id,
                immediate_delta=delta,
                allocation=_event_allocation_row(section["allocations"], event_id),
                balance=_section_balance(section),
            )
        )
    return changes


def _stage_sale_balance_writes(
    plan: Any,
    campaign_id: str,
    changes: Sequence[Optional[show_and_sell_sale_models.SaleStockChange]],
    sections: Mapping[str, Mapping[str, List[Dict[str, Any]]]],
    releases: Mapping[str, int],
    now_iso: str,
) -> Dict[str, int]:
    by_product = {change.product_id: change for change in changes if change is not None}
    produced: Dict[str, int] = {}
    for product_id in sorted(set(by_product) | set(releases)):
        change = by_product.get(product_id)
        section = sections[product_id]
        balance = _section_balance(section)
        expected = _number(balance[inventory_models.VERSION_ATTRIBUTE]) if balance is not None else 0
        plan.add(
            *inventory_models.inventory_balance_delta_action(
                unit_campaign_id=campaign_id,
                product_id=product_id,
                existing=balance,
                expected_version=expected,
                kernel_physical_delta=change.physical_delta if change is not None else 0,
                sold_possession_delta=-releases.get(product_id, 0),
                now_iso=now_iso,
            )
        )
        produced[product_id] = expected + 1
    return produced


def _stage_sale_stock_writes(
    plan: Any,
    event_row: Mapping[str, Any],
    changes: Sequence[Optional[show_and_sell_sale_models.SaleStockChange]],
    sections: Mapping[str, Mapping[str, List[Dict[str, Any]]]],
    produced_versions: Mapping[str, int],
    *,
    sale_id: str,
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
) -> None:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    for change in changes:
        if change is None:
            continue
        plan.add(
            *show_and_sell_sale_models.sale_allocation_action(
                change, _event_allocation_row(sections[change.product_id]["allocations"], event_id), now_iso
            )
        )
        plan.add(
            *show_and_sell_sale_models.sale_immediate_movement_action(
                event_row=event_row,
                sale_id=sale_id,
                change=change,
                actor_account_id=caller_id,
                occurred_at=now_iso,
                idempotency_key=idempotency_key,
                inventory_version=produced_versions.get(change.product_id),
            )
        )


def _stage_sale_release_writes(
    plan: Any,
    updates: Sequence[Tuple[Dict[str, Any], show_and_sell_sale_models.WeOweTarget]],
    produced_versions: Mapping[str, int],
    caller_id: str,
    now_iso: str,
    idempotency_key: str,
) -> None:
    for row, target in updates:
        if not target.release_qty:
            continue
        product_id = str(row[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE])
        plan.add(
            *show_and_sell_sale_models.we_owe_release_movement_action(
                unit_campaign_id=str(row[show_and_sell_sale_models.UNIT_CAMPAIGN_ID_ATTRIBUTE]),
                product_id=product_id,
                we_owe_id=target.we_owe_id,
                release_qty=target.release_qty,
                inventory_version=produced_versions[product_id],
                actor_account_id=caller_id,
                occurred_at=now_iso,
                idempotency_key=idempotency_key,
            )
        )


def _stage_obligation_writes(
    plan: Any,
    updates: Sequence[Tuple[Dict[str, Any], show_and_sell_sale_models.WeOweTarget]],
    created: Sequence[Mapping[str, Any]],
    now_iso: str,
) -> None:
    for row, target in updates:
        if target.changed:
            plan.add(*show_and_sell_sale_models.we_owe_update_action(row=row, target=target, updated_at=now_iso))
    for obligation in created:
        plan.add(*show_and_sell_sale_models.put_we_owe_action(obligation))


def _sale_product_ids(event_row: Mapping[str, Any], sale_products: Sequence[str]) -> List[str]:
    return list(
        show_and_sell_models.merge_product_ids(event_row.get(show_and_sell_models.PRODUCT_IDS_ATTRIBUTE), sale_products)
    )


def _stage_sale_event_write(
    plan: Any,
    event_row: Mapping[str, Any],
    *,
    expected_version: int,
    product_ids: Sequence[str],
    live: bool,
    caller_id: str,
    now_iso: str,
) -> None:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    if live:
        plan.add(
            *show_and_sell_sale_models.sale_event_action(
                show_and_sell_id=event_id,
                expected_version=expected_version,
                product_ids=product_ids,
                updated_by_account_id=caller_id,
                updated_at=now_iso,
            )
        )
        return
    stored = event_row.get(show_and_sell_models.ALLOCATION_DRAFT_ATTRIBUTE)
    draft: Dict[str, int] = (
        {str(name): int(value) for name, value in stored.items()} if isinstance(stored, Mapping) else {}
    )
    existing_products = {
        str(product_id) for product_id in event_row.get(show_and_sell_models.PRODUCT_IDS_ATTRIBUTE) or []
    }
    for product_id in product_ids:
        if product_id not in existing_products:
            draft.setdefault(product_id, 0)
    plan.add(
        *show_and_sell_models.assignment_draft_action(
            show_and_sell_id=event_id,
            expected_version=expected_version,
            product_ids=product_ids,
            draft=draft,
            updated_by_account_id=caller_id,
            updated_at=now_iso,
        )
    )


def _sale_feasible(
    event_row: Mapping[str, Any],
    product_ids: Sequence[str],
    *,
    sale_delta: int,
    pool_delta_cents: int,
    obligation_delta: int = 0,
) -> None:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    active_sales = _active_event_sales(event_id)
    projected_pool = show_and_sell_finalization_models.whole_pool_cents(active_sales) + pool_delta_cents
    if projected_pool > show_and_sell_sale_models.MAX_MONEY_CENTS:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"event sale pool cannot exceed {show_and_sell_sale_models.MAX_MONEY_CENTS} cents",
            details={
                "field": show_and_sell_finalization_models.WHOLE_POOL_CENTS_ATTRIBUTE,
                "maxCents": show_and_sell_sale_models.MAX_MONEY_CENTS,
                "projectedTotalCents": projected_pool,
            },
        )
    _require_event_finalization_feasible(
        event_row,
        len(product_ids),
        sale_delta=sale_delta,
        obligation_delta=obligation_delta,
        sale_count=len(active_sales),
    )


def _line_product_ids(row: Mapping[str, Any]) -> set[str]:
    return {
        str(line[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE])
        for line in cast(Sequence[Mapping[str, Any]], row[show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE])
    }


def _sale_touched_products(
    sale_row: Mapping[str, Any], prior_row: Optional[Mapping[str, Any]], obligations: Sequence[Mapping[str, Any]]
) -> List[str]:
    products = _line_product_ids(sale_row)
    products |= {str(obligation[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE]) for obligation in obligations}
    if prior_row is not None:
        products |= _line_product_ids(prior_row)
    return sorted(products)


def _sale_stock_answer(answer: Dict[str, Any], campaign_id: str, event_id: str, product_ids: Sequence[str]) -> None:
    sections = _sale_sections(campaign_id, product_ids)
    for product_id in product_ids:
        section = sections[product_id]
        answer["allocations"].extend(
            show_and_sell_models.allocation_payload(row)
            for row in section["allocations"]
            if str(row.get(show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE) or "") == event_id
        )
        answer["inventoryPositions"].append(_position_payload(campaign_id, product_id, section))
        warning = allocation_models.sequential_warning(
            product_id=product_id,
            sellable_qty=inventory_models.sellable_kernel_qty(_section_balance(section)),
            allocations=section["allocations"],
        )
        if warning is not None:
            answer["warnings"].append(warning)


def _sale_answer(sale_row: Mapping[str, Any]) -> Dict[str, Any]:
    sale_id = str(sale_row[show_and_sell_sale_models.SALE_ID_ATTRIBUTE])
    event_id = str(sale_row[show_and_sell_sale_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    campaign_id = str(sale_row[show_and_sell_sale_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    live = str(event_row[show_and_sell_models.STATUS_ATTRIBUTE]) != show_and_sell_models.STATUS_REOPENED
    revision = int(sale_row[show_and_sell_sale_models.REVISION_ATTRIBUTE])
    prior_row = show_and_sell_sale_models.read_sale_revision(event_id, sale_id, revision - 1) if revision > 1 else None
    obligations = [
        show_and_sell_sale_models.we_owe_payload(row)
        for row in show_and_sell_sale_models.sale_obligations(event_id, sale_id)
    ]
    product_ids = _sale_touched_products(sale_row, prior_row, obligations)
    answer: Dict[str, Any] = {
        "sale": show_and_sell_sale_models.sale_payload(sale_row),
        "priorRevision": (
            show_and_sell_sale_models.sale_revision_payload(prior_row) if prior_row is not None else None
        ),
        "obligations": obligations,
        "allocations": [],
        "inventoryPositions": [],
        "warnings": [],
        "eventVersion": _number(event_row[show_and_sell_models.VERSION_ATTRIBUTE]),
        "draftOnly": not live,
    }
    if live and product_ids:
        _sale_stock_answer(answer, campaign_id, event_id, product_ids)
    return answer


def _load_sale_answer(stored: str) -> Dict[str, Any]:
    event_id, _, sale_id = stored.partition(":")
    return _sale_answer(show_and_sell_sale_models.load_sale_or_not_found(event_id, sale_id))


def _expected_revision(payload: Mapping[str, Any]) -> int:
    value = _read_expected_version(payload, "saleVersion")
    if value is None:
        raise AppError(ErrorCode.INVALID_INPUT, "saleVersion.expectedVersion is required")
    return value


def _load_live_sale(event_id: str, sale_id: str, expected_revision: int) -> Dict[str, Any]:
    sale_row = dict(show_and_sell_sale_models.load_sale_or_not_found(event_id, sale_id))
    show_and_sell_sale_models.require_sale_active(sale_row)
    show_and_sell_sale_models.require_sale_revision(sale_row, expected_revision)
    return sale_row


def _create_show_and_sell_sale(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    event_id = _resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    expected_version = _expected_version(payload)
    sale_at = show_and_sell_sale_models.normalize_sale_at(payload.get(show_and_sell_sale_models.SALE_AT_ATTRIBUTE))
    lines = show_and_sell_sale_models.normalize_sale_lines(payload.get(show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE))

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    unit_id = str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE])
    _require_unit_admin_or_not_found(caller_id, unit_id, "Show & Sell not found")

    runner = IdempotentMutationRunner()
    keys = _show_and_sell_marker(caller_id=caller_id, operation=CREATE_SALE_FIELD, scope=event_id, idempotency_key=key)
    replayed = _replay(runner, keys, fingerprint, CREATE_SALE_FIELD, _load_sale_answer)
    if replayed is not None:
        return replayed

    live = _sale_entry_window(event_row, expected_version, sale_at)
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    campaign = unit_campaign_models.load_unit_campaign_or_not_found(campaign_id)
    line_items = _sale_line_snapshot(campaign, lines)
    show_and_sell_sale_models.require_we_owe_available(event_row, line_items)
    buyer = _require_sale_buyer(
        show_and_sell_sale_models.normalize_buyer_name(payload.get(show_and_sell_sale_models.BUYER_NAME_ATTRIBUTE)),
        line_items,
    )
    snapshot, condition = _sale_payment_snapshot(payload, unit_id, require_active=True)

    now_iso = utc_now_iso()
    sale_id = show_and_sell_sale_models.new_sale_id()
    sale_row = show_and_sell_sale_models.build_show_and_sell_sale_item(
        show_and_sell_id=event_id,
        unit_id=unit_id,
        unit_campaign_id=campaign_id,
        sale_at=sale_at,
        entered_by_account_id=caller_id,
        line_items=line_items,
        payment_method_snapshot=snapshot,
        idempotency_key=key,
        now_iso=now_iso,
        sale_id=sale_id,
        buyer_name=buyer,
        buyer_phone=payload.get(show_and_sell_sale_models.BUYER_PHONE_ATTRIBUTE),
        buyer_email=payload.get(show_and_sell_sale_models.BUYER_EMAIL_ATTRIBUTE),
    )
    product_ids = _sale_product_ids(
        event_row, sorted({str(line[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE]) for line in line_items})
    )
    _sale_feasible(
        event_row,
        product_ids,
        sale_delta=1,
        pool_delta_cents=int(sale_row[show_and_sell_sale_models.TOTAL_CENTS_ATTRIBUTE]),
        obligation_delta=_obligation_line_count(line_items),
    )

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=f"{event_id}:{sale_id}")
    plan.add(*show_and_sell_sale_models.put_sale_action(sale_row))
    if condition is not None:
        plan.add("ConditionCheck", condition)
    if live:
        totals = show_and_sell_sale_models.sale_line_quantities(line_items)
        sections = _sale_sections(campaign_id, sorted(totals))
        changes = _create_stock_changes(event_row, sections, totals)
        produced = _stage_sale_balance_writes(plan, campaign_id, changes, sections, {}, now_iso)
        _stage_sale_stock_writes(
            plan,
            event_row,
            changes,
            sections,
            produced,
            sale_id=sale_id,
            caller_id=caller_id,
            idempotency_key=key,
            now_iso=now_iso,
        )
        for line in line_items:
            if int(line[show_and_sell_sale_models.WE_OWE_QTY_ATTRIBUTE]) < 1:
                continue
            if buyer is None:  # pragma: no cover - _require_sale_buyer ran before this plan was built
                raise AppError(ErrorCode.INTERNAL_ERROR, "a We Owe line requires a buyer name")
            plan.add(
                *show_and_sell_sale_models.put_we_owe_action(
                    show_and_sell_sale_models.build_we_owe_item(
                        show_and_sell_id=event_id,
                        unit_campaign_id=campaign_id,
                        sale_id=sale_id,
                        line_item=line,
                        buyer_name=buyer,
                        now_iso=now_iso,
                    )
                )
            )
    _stage_sale_event_write(
        plan,
        event_row,
        expected_version=expected_version,
        product_ids=product_ids,
        live=live,
        caller_id=caller_id,
        now_iso=now_iso,
    )

    build_result = _once(lambda: _load_sale_answer(f"{event_id}:{sale_id}"))
    outcome = runner.execute(
        keys,
        plan,
        operation=CREATE_SALE_FIELD,
        fingerprint=fingerprint,
        result_id=f"{event_id}:{sale_id}",
        load_result=_load_sale_answer,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    answer = build_result()
    get_logger(__name__).info(
        "Show & Sell sale created",
        show_and_sell_id=event_id,
        caller_id=caller_id,
        sale_id=sale_id,
        draft_only=answer["draftOnly"],
        obligations=len(answer["obligations"]),
    )
    return answer


def _obligation_line_count(line_items: Sequence[Mapping[str, Any]]) -> int:
    return sum(1 for line in line_items if int(line[show_and_sell_sale_models.WE_OWE_QTY_ATTRIBUTE]) > 0)


def _correct_show_and_sell_sale(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    event_id = _resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    sale_id = show_and_sell_sale_models.normalize_sale_id(_resource_id(payload, "saleId"))
    expected_version = _expected_version(payload)
    expected_revision = _expected_revision(payload)
    reason = show_and_sell_sale_models.normalize_sale_reason(payload.get(show_and_sell_sale_models.REASON_ATTRIBUTE))
    payload_lines = show_and_sell_sale_models.normalize_correction_lines(
        payload.get(show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE)
    )

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    _require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )
    runner = IdempotentMutationRunner()
    keys = _show_and_sell_marker(caller_id=caller_id, operation=CORRECT_SALE_FIELD, scope=event_id, idempotency_key=key)
    replayed = _replay(runner, keys, fingerprint, CORRECT_SALE_FIELD, _load_sale_answer)
    if replayed is not None:
        return replayed

    sale_row = _load_live_sale(event_id, sale_id, expected_revision)
    live = _sale_entry_window(event_row, expected_version, str(sale_row[show_and_sell_sale_models.SALE_AT_ATTRIBUTE]))
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    campaign = unit_campaign_models.load_unit_campaign_or_not_found(campaign_id)
    line_items = _correction_line_items(sale_row, payload_lines, campaign)
    show_and_sell_sale_models.require_we_owe_available(event_row, line_items)
    buyer, buyer_phone, buyer_email = _correction_buyer_fields(payload, sale_row, line_items)
    snapshot, condition = _correction_payment(
        payload,
        str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]),
        sale_row[show_and_sell_sale_models.PAYMENT_SNAPSHOT_ATTRIBUTE],
    )

    now_iso = utc_now_iso()
    updates, releases = _correction_obligation_plan(sale_row, line_items)
    created = _supplemental_obligations(sale_row, line_items, buyer, updates, now_iso)
    original_totals = show_and_sell_sale_models.sale_line_quantities(
        cast(Sequence[Mapping[str, Any]], sale_row[show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE])
    )
    corrected_totals = show_and_sell_sale_models.sale_line_quantities(line_items)
    product_ids = _sale_product_ids(
        event_row, sorted({str(line[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE]) for line in line_items})
    )
    corrected_total_cents = show_and_sell_sale_models.sale_total_cents(line_items)
    prior_total_cents = int(sale_row[show_and_sell_sale_models.TOTAL_CENTS_ATTRIBUTE])
    _sale_feasible(
        event_row,
        product_ids,
        sale_delta=0,
        pool_delta_cents=corrected_total_cents - prior_total_cents,
        obligation_delta=len(created),
    )

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=f"{event_id}:{sale_id}")
    plan.add(
        *show_and_sell_sale_models.put_sale_revision_action(
            show_and_sell_sale_models.build_sale_revision_item(
                sale_row, corrected_by_account_id=caller_id, reason=reason, corrected_at=now_iso
            )
        )
    )
    plan.add(
        *show_and_sell_sale_models.sale_revision_update_action(
            show_and_sell_id=event_id,
            sale_id=sale_id,
            expected_revision=expected_revision,
            sets={
                show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE: [dict(line) for line in line_items],
                show_and_sell_sale_models.TOTAL_CENTS_ATTRIBUTE: corrected_total_cents,
                show_and_sell_sale_models.PAYMENT_SNAPSHOT_ATTRIBUTE: snapshot,
                show_and_sell_sale_models.BUYER_NAME_ATTRIBUTE: buyer,
                show_and_sell_sale_models.BUYER_PHONE_ATTRIBUTE: buyer_phone,
                show_and_sell_sale_models.BUYER_EMAIL_ATTRIBUTE: buyer_email,
                show_and_sell_sale_models.REVISION_ATTRIBUTE: expected_revision + 1,
            },
            updated_at=now_iso,
        )
    )
    if condition is not None:
        plan.add("ConditionCheck", condition)
    if live:
        sections = _sale_sections(campaign_id, sorted(set(original_totals) | set(corrected_totals)))
        changes = _reversal_stock_changes(event_row, sections, original_totals, corrected_totals)
        produced = _stage_sale_balance_writes(plan, campaign_id, changes, sections, releases, now_iso)
        _stage_sale_stock_writes(
            plan,
            event_row,
            changes,
            sections,
            produced,
            sale_id=sale_id,
            caller_id=caller_id,
            idempotency_key=key,
            now_iso=now_iso,
        )
        _stage_obligation_writes(plan, updates, created, now_iso)
        _stage_sale_release_writes(plan, updates, produced, caller_id, now_iso, key)
    _stage_sale_event_write(
        plan,
        event_row,
        expected_version=expected_version,
        product_ids=product_ids,
        live=live,
        caller_id=caller_id,
        now_iso=now_iso,
    )

    build_result = _once(lambda: _load_sale_answer(f"{event_id}:{sale_id}"))
    outcome = runner.execute(
        keys,
        plan,
        operation=CORRECT_SALE_FIELD,
        fingerprint=fingerprint,
        result_id=f"{event_id}:{sale_id}",
        load_result=_load_sale_answer,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    answer = build_result()
    get_logger(__name__).info(
        "Show & Sell sale corrected",
        show_and_sell_id=event_id,
        caller_id=caller_id,
        sale_id=sale_id,
        revision=expected_revision + 1,
        draft_only=answer["draftOnly"],
    )
    return answer


def _void_show_and_sell_sale(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    event_id = _resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    sale_id = show_and_sell_sale_models.normalize_sale_id(_resource_id(payload, "saleId"))
    expected_version = _expected_version(payload)
    expected_revision = _expected_revision(payload)
    reason = show_and_sell_sale_models.normalize_sale_reason(payload.get(show_and_sell_sale_models.REASON_ATTRIBUTE))

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    _require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )
    runner = IdempotentMutationRunner()
    keys = _show_and_sell_marker(caller_id=caller_id, operation=VOID_SALE_FIELD, scope=event_id, idempotency_key=key)
    replayed = _replay(runner, keys, fingerprint, VOID_SALE_FIELD, _load_sale_answer)
    if replayed is not None:
        return replayed

    sale_row = _load_live_sale(event_id, sale_id, expected_revision)
    live = _sale_entry_window(event_row, expected_version, str(sale_row[show_and_sell_sale_models.SALE_AT_ATTRIBUTE]))

    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    original_items = cast(Sequence[Mapping[str, Any]], sale_row[show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE])
    original_totals = show_and_sell_sale_models.sale_line_quantities(original_items)
    empty_totals = {product_id: 0 for product_id in original_totals}
    updates: List[Tuple[Dict[str, Any], show_and_sell_sale_models.WeOweTarget]] = []
    releases: Dict[str, int] = {}
    for row in show_and_sell_sale_models.sale_obligations(event_id, sale_id):
        target = show_and_sell_sale_models.we_owe_correction_targets(row, 0)
        updates.append((dict(row), target))
        if target.release_qty:
            product = str(row[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE])
            releases[product] = releases.get(product, 0) + target.release_qty

    now_iso = utc_now_iso()
    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=f"{event_id}:{sale_id}")
    plan.add(
        *show_and_sell_sale_models.put_sale_revision_action(
            show_and_sell_sale_models.build_sale_revision_item(
                sale_row, corrected_by_account_id=caller_id, reason=reason, corrected_at=now_iso
            )
        )
    )
    plan.add(
        *show_and_sell_sale_models.sale_revision_update_action(
            show_and_sell_id=event_id,
            sale_id=sale_id,
            expected_revision=expected_revision,
            sets={
                show_and_sell_sale_models.STATUS_ATTRIBUTE: show_and_sell_sale_models.SALE_STATUS_VOIDED,
                show_and_sell_sale_models.VOIDED_BY_ATTRIBUTE: caller_id,
                show_and_sell_sale_models.VOIDED_AT_ATTRIBUTE: now_iso,
                show_and_sell_sale_models.REVISION_ATTRIBUTE: expected_revision + 1,
            },
            updated_at=now_iso,
        )
    )
    if live:
        sections = _sale_sections(campaign_id, sorted(original_totals))
        changes = _reversal_stock_changes(event_row, sections, original_totals, empty_totals)
        produced = _stage_sale_balance_writes(plan, campaign_id, changes, sections, releases, now_iso)
        _stage_sale_stock_writes(
            plan,
            event_row,
            changes,
            sections,
            produced,
            sale_id=sale_id,
            caller_id=caller_id,
            idempotency_key=key,
            now_iso=now_iso,
        )
        _stage_obligation_writes(plan, updates, [], now_iso)
        _stage_sale_release_writes(plan, updates, produced, caller_id, now_iso, key)
    _stage_sale_event_write(
        plan,
        event_row,
        expected_version=expected_version,
        product_ids=_sale_product_ids(event_row, list(original_totals)),
        live=live,
        caller_id=caller_id,
        now_iso=now_iso,
    )

    build_result = _once(lambda: _load_sale_answer(f"{event_id}:{sale_id}"))
    outcome = runner.execute(
        keys,
        plan,
        operation=VOID_SALE_FIELD,
        fingerprint=fingerprint,
        result_id=f"{event_id}:{sale_id}",
        load_result=_load_sale_answer,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    answer = build_result()
    get_logger(__name__).info(
        "Show & Sell sale voided",
        show_and_sell_id=event_id,
        caller_id=caller_id,
        sale_id=sale_id,
        draft_only=answer["draftOnly"],
    )
    return answer


WE_OWE_OBLIGATION_FIELD = "weOweObligation"


WE_OWE_OBLIGATIONS_FIELD = "weOweObligations"


SET_WE_OWE_RESERVATION_FIELD = "setWeOweReservation"


FULFILL_WE_OWE_FIELD = "fulfillWeOwe"


WE_OWE_ID_ARGUMENT = "weOweId"


_WE_OWE_FILTER_ORDER: tuple[str, ...] = ("status", "showAndSellId", "productId", "buyerName", "buyerNamePrefix")


def _we_owe_row_for_admin(we_owe_id: str, caller_id: str) -> Dict[str, Any]:
    row: Dict[str, Any] = show_and_sell_sale_models.load_we_owe_by_id_or_not_found(we_owe_id)
    try:
        campaign = unit_campaign_models.load_unit_campaign_or_not_found(
            str(row[show_and_sell_sale_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
        )
    except AppError as refused:
        if refused.error_code == ErrorCode.NOT_FOUND:
            raise AppError(ErrorCode.NOT_FOUND, "We Owe obligation not found") from None
        raise
    _require_unit_admin_or_not_found(caller_id, str(campaign["unitId"]), "We Owe obligation not found")
    return row


def _obligation_detail(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "obligation": show_and_sell_sale_models.we_owe_payload(row),
        "fulfillments": [
            show_and_sell_sale_models.we_owe_fulfillment_payload(record)
            for record in show_and_sell_sale_models.we_owe_fulfillment_history(
                str(row[show_and_sell_sale_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
                str(row[show_and_sell_sale_models.WE_OWE_ID_ATTRIBUTE]),
            )
        ],
    }


def _we_owe_obligation(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    we_owe_id = show_and_sell_sale_models.normalize_we_owe_id(_query_argument(event, WE_OWE_ID_ARGUMENT))
    return _obligation_detail(_we_owe_row_for_admin(we_owe_id, caller_id))


def _we_owe_filters(event: Dict[str, Any]) -> Dict[str, Any]:
    values: Dict[str, Any] = {}
    raw_status = _optional_argument(event, "status")
    values["status"] = None if raw_status is None else show_and_sell_sale_models.normalize_we_owe_status(raw_status)
    for name in (SHOW_AND_SELL_ID_ARGUMENT, "productId"):
        raw = _optional_argument(event, name)
        values[name] = None if raw is None else inventory_models.normalize_inventory_id(raw, name)
    for name in ("buyerName", "buyerNamePrefix"):
        raw = _optional_argument(event, name)
        values[name] = None if raw is None else show_and_sell_sale_models.normalize_buyer_name_filter(raw, name)
    return values


def _we_owe_link_match(row: Mapping[str, Any], filters: Mapping[str, Any]) -> bool:
    return all(
        filters[name] is None or str(row.get(name) or "") == str(filters[name])
        for name in (SHOW_AND_SELL_ID_ARGUMENT, "productId")
    )


def _we_owe_buyer_match(row: Mapping[str, Any], filters: Mapping[str, Any]) -> bool:
    name = str(row.get(show_and_sell_sale_models.BUYER_NAME_ATTRIBUTE) or "")
    exact = filters["buyerName"]
    if exact is not None and name != str(exact):
        return False
    prefix = filters["buyerNamePrefix"]
    return prefix is None or name.casefold().startswith(str(prefix).casefold())


def _we_owe_filter_match(row: Mapping[str, Any], filters: Mapping[str, Any]) -> bool:
    return _we_owe_link_match(row, filters) and _we_owe_buyer_match(row, filters)


def _we_owe_obligations(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    campaign = _campaign_admin_guard(event, caller_id, "unitCampaignId")
    campaign_id = str(campaign["unitCampaignId"])
    filters = _we_owe_filters(event)
    rows = [
        row
        for row in show_and_sell_sale_models.campaign_we_owe_rows(campaign_id, status=filters["status"])
        if _we_owe_filter_match(row, filters)
    ]
    token = json.dumps([filters[name] for name in _WE_OWE_FILTER_ORDER], separators=(",", ":"))
    page = dict(paginate_page(rows, f"{WE_OWE_OBLIGATIONS_FIELD}#{campaign_id}#{token}", _page_argument(event)))
    page["items"] = [show_and_sell_sale_models.we_owe_payload(row) for row in page["items"]]
    return page


def _we_owe_position(campaign_id: str, product_id: str) -> Dict[str, Any]:
    return _position_payload(campaign_id, product_id)


def _reservation_answer(stored: str) -> Dict[str, Any]:
    event_id, _, we_owe_id = stored.partition(":")
    return _write_answer(show_and_sell_sale_models.load_we_owe_or_internal(event_id, we_owe_id), position=True)


def _write_answer(
    row: Mapping[str, Any], *, position: bool, fulfillment: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    answer: Dict[str, Any] = {"obligation": show_and_sell_sale_models.we_owe_payload(row)}
    if fulfillment is not None:
        answer["fulfillment"] = fulfillment
    if position:
        answer["inventoryPosition"] = _we_owe_position(
            str(row[show_and_sell_sale_models.UNIT_CAMPAIGN_ID_ATTRIBUTE]),
            str(row[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE]),
        )
    return answer


def _stage_reservation_writes(
    plan: Any,
    row: Mapping[str, Any],
    target: show_and_sell_sale_models.WeOweTarget,
    sections: Mapping[str, Mapping[str, List[Dict[str, Any]]]],
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
) -> None:
    product_id = str(row[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE])
    campaign_id = str(row[show_and_sell_sale_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    we_owe_id = str(row[show_and_sell_sale_models.WE_OWE_ID_ATTRIBUTE])
    delta = target.reserved_qty - int(row[show_and_sell_sale_models.RESERVED_QTY_ATTRIBUTE])
    if not delta:
        return
    balance = _section_balance(sections[product_id])
    expected = _number(balance[inventory_models.VERSION_ATTRIBUTE]) if balance is not None else 0
    plan.add(
        *inventory_models.inventory_balance_delta_action(
            unit_campaign_id=campaign_id,
            product_id=product_id,
            existing=balance,
            expected_version=expected,
            sold_possession_delta=delta,
            now_iso=now_iso,
        )
    )
    common = {
        "unit_campaign_id": campaign_id,
        "product_id": product_id,
        "we_owe_id": we_owe_id,
        "inventory_version": expected + 1,
        "actor_account_id": caller_id,
        "occurred_at": now_iso,
        "idempotency_key": idempotency_key,
    }
    if delta > 0:
        plan.add(*show_and_sell_sale_models.we_owe_reserve_movement_action(reserve_qty=delta, **common))
    else:
        plan.add(*show_and_sell_sale_models.we_owe_release_movement_action(release_qty=-delta, **common))


def _set_we_owe_reservation(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    we_owe_id = show_and_sell_sale_models.normalize_we_owe_id(_resource_id(payload, WE_OWE_ID_ARGUMENT))
    expected_version = _expected_version(payload)

    row = _we_owe_row_for_admin(we_owe_id, caller_id)
    event_id = str(row[show_and_sell_sale_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    campaign_id = str(row[show_and_sell_sale_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    product_id = str(row[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE])

    runner = IdempotentMutationRunner()
    keys = _show_and_sell_marker(
        caller_id=caller_id, operation=SET_WE_OWE_RESERVATION_FIELD, scope=we_owe_id, idempotency_key=key
    )
    replayed = _replay(runner, keys, fingerprint, SET_WE_OWE_RESERVATION_FIELD, _reservation_answer)
    if replayed is not None:
        return replayed

    show_and_sell_sale_models.require_we_owe_version(row, expected_version)
    sections = _sale_sections(campaign_id, [product_id])
    target = show_and_sell_sale_models.we_owe_reservation_targets(
        row,
        payload.get(show_and_sell_sale_models.TARGET_RESERVED_QTY_ARGUMENT),
        unassigned_qty=inventory_models.unassigned_kernel_qty(
            _section_balance(sections[product_id]), sections[product_id]["allocations"]
        ),
    )

    now_iso = utc_now_iso()
    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=f"{event_id}:{we_owe_id}")
    if target.changed:
        plan.add(*show_and_sell_sale_models.we_owe_update_action(row=row, target=target, updated_at=now_iso))
    else:
        plan.add(
            "ConditionCheck",
            {
                "TableName": tables.show_and_sells.table_name,
                "Key": wire_key(show_and_sell_sale_models.we_owe_key(event_id, we_owe_id)),
                "ConditionExpression": "#version = :expectedVersion",
                "ExpressionAttributeNames": {"#version": show_and_sell_sale_models.VERSION_ATTRIBUTE},
                "ExpressionAttributeValues": {":expectedVersion": wire_value(expected_version)},
                "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
            },
        )
    _stage_reservation_writes(plan, row, target, sections, caller_id, key, now_iso)

    build_result = _once(lambda: _reservation_answer(f"{event_id}:{we_owe_id}"))
    outcome = runner.execute(
        keys,
        plan,
        operation=SET_WE_OWE_RESERVATION_FIELD,
        fingerprint=fingerprint,
        result_id=f"{event_id}:{we_owe_id}",
        load_result=_reservation_answer,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    answer = build_result()
    get_logger(__name__).info(
        "We Owe reservation set",
        we_owe_id=we_owe_id,
        caller_id=caller_id,
        reserved_qty=target.reserved_qty,
        released_qty=target.release_qty,
    )
    return answer


def _stage_fulfillment_writes(
    plan: Any,
    row: Mapping[str, Any],
    plan_target: show_and_sell_sale_models.WeOweFulfillmentTarget,
    sections: Mapping[str, Mapping[str, List[Dict[str, Any]]]],
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
) -> None:
    product_id = str(row[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE])
    campaign_id = str(row[show_and_sell_sale_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    we_owe_id = str(row[show_and_sell_sale_models.WE_OWE_ID_ATTRIBUTE])
    movement_id = plan_target.inventory_movement_id
    plan.add(
        *show_and_sell_sale_models.put_we_owe_fulfillment_action(
            show_and_sell_sale_models.build_we_owe_fulfillment_item(
                show_and_sell_id=str(row[show_and_sell_sale_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
                we_owe_id=we_owe_id,
                fulfillment_id=plan_target.fulfillment_id,
                quantity=plan_target.quantity,
                source=plan_target.source,
                actor_account_id=caller_id,
                now_iso=now_iso,
                inventory_movement_id=movement_id,
            )
        )
    )
    if movement_id is None:
        return
    balance = _section_balance(sections[product_id])
    expected = _number(balance[inventory_models.VERSION_ATTRIBUTE]) if balance is not None else 0
    plan.add(
        *inventory_models.inventory_balance_delta_action(
            unit_campaign_id=campaign_id,
            product_id=product_id,
            existing=balance,
            expected_version=expected,
            kernel_physical_delta=plan_target.kernel_physical_delta,
            sold_possession_delta=plan_target.sold_possession_delta,
            now_iso=now_iso,
        )
    )
    plan.add(
        *show_and_sell_sale_models.we_owe_fulfill_movement_action(
            unit_campaign_id=campaign_id,
            product_id=product_id,
            we_owe_id=we_owe_id,
            fulfillment_id=plan_target.fulfillment_id,
            movement_id=movement_id,
            quantity=plan_target.quantity,
            inventory_version=expected + 1,
            actor_account_id=caller_id,
            occurred_at=now_iso,
            idempotency_key=idempotency_key,
        )
    )


def _fulfill_answer(stored: str) -> Dict[str, Any]:
    event_id, we_owe_id, fulfillment_id = stored.split(":")
    row = show_and_sell_sale_models.load_we_owe_or_internal(event_id, we_owe_id)
    record = show_and_sell_sale_models.load_we_owe_fulfillment_or_internal(event_id, we_owe_id, fulfillment_id)
    return _write_answer(
        row,
        position=record[show_and_sell_sale_models.FULFILLMENT_SOURCE_ATTRIBUTE]
        == show_and_sell_sale_models.WE_OWE_SOURCE_KERNEL,
        fulfillment=show_and_sell_sale_models.we_owe_fulfillment_payload(record),
    )


def _fulfill_we_owe(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    we_owe_id = show_and_sell_sale_models.normalize_we_owe_id(_resource_id(payload, WE_OWE_ID_ARGUMENT))
    expected_version = _expected_version(payload)

    row = _we_owe_row_for_admin(we_owe_id, caller_id)
    event_id = str(row[show_and_sell_sale_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    campaign_id = str(row[show_and_sell_sale_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    product_id = str(row[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE])

    runner = IdempotentMutationRunner()
    keys = _show_and_sell_marker(
        caller_id=caller_id, operation=FULFILL_WE_OWE_FIELD, scope=we_owe_id, idempotency_key=key
    )
    replayed = _replay(runner, keys, fingerprint, FULFILL_WE_OWE_FIELD, _fulfill_answer)
    if replayed is not None:
        return replayed

    show_and_sell_sale_models.require_we_owe_version(row, expected_version)
    plan_target = show_and_sell_sale_models.we_owe_fulfillment_targets(
        row,
        payload.get(show_and_sell_sale_models.FULFILLMENT_QTY_ATTRIBUTE),
        payload.get(show_and_sell_sale_models.FULFILLMENT_SOURCE_ATTRIBUTE),
    )
    sections = _sale_sections(campaign_id, [product_id]) if plan_target.inventory_movement_id is not None else {}

    now_iso = utc_now_iso()
    result_id = f"{event_id}:{we_owe_id}:{plan_target.fulfillment_id}"
    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=result_id)
    plan.add(
        *show_and_sell_sale_models.we_owe_update_action(
            row=row,
            target=plan_target.target,
            updated_at=now_iso,
            fulfilled_qty=plan_target.target.fulfilled_qty,
        )
    )
    _stage_fulfillment_writes(plan, row, plan_target, sections, caller_id, key, now_iso)

    build_result = _once(lambda: _fulfill_answer(result_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=FULFILL_WE_OWE_FIELD,
        fingerprint=fingerprint,
        result_id=result_id,
        load_result=_fulfill_answer,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    answer = build_result()
    get_logger(__name__).info(
        "We Owe obligation fulfilled",
        we_owe_id=we_owe_id,
        caller_id=caller_id,
        quantity=plan_target.quantity,
        source=plan_target.source,
        status=plan_target.target.status,
    )
    return answer


_SHOW_AND_SELL_RESOLVERS: Dict[str, Callable[[Dict[str, Any], str], Any]] = {
    CREATE_SHOW_AND_SELL_FIELD: _create_show_and_sell,
    UPDATE_SHOW_AND_SELL_FIELD: _update_show_and_sell,
    UPDATE_ROUNDING_DRAFT_FIELD: _update_rounding_draft,
    FINALIZE_SHOW_AND_SELL_FIELD: _finalize_show_and_sell,
    REOPEN_SHOW_AND_SELL_FIELD: _reopen_show_and_sell,
    CANCEL_SHOW_AND_SELL_FIELD: _cancel_show_and_sell,
    SHOW_AND_SELL_FIELD: _show_and_sell,
    SHOW_AND_SELLS_FIELD: _show_and_sells,
    ASSIGN_SHOW_AND_SELL_INVENTORY_FIELD: _assign_show_and_sell_inventory,
    EVENT_INVENTORY_ALLOCATIONS_FIELD: _event_inventory_allocations,
    UPSERT_SLOT_FIELD: _upsert_show_and_sell_slot,
    DELETE_SLOT_FIELD: _delete_show_and_sell_slot,
    SIGNUP_SCOUT_FIELD: _signup_scout_for_show_and_sell_slot,
    CANCEL_SIGNUP_FIELD: _cancel_show_and_sell_signup,
    CONFIRM_WORK_FIELD: _confirm_show_and_sell_work,
    SHOW_AND_SELL_SALES_FIELD: _show_and_sell_sales,
    SHOW_AND_SELL_FINALIZATION_PREVIEW_FIELD: _show_and_sell_finalization_preview,
    SHOW_AND_SELL_FINALIZATIONS_FIELD: _show_and_sell_finalizations,
    SHOW_AND_SELL_FINALIZATION_FIELD: _show_and_sell_finalization,
    FINALIZATION_SALE_SNAPSHOTS_FIELD: _show_and_sell_finalization_sale_snapshots,
    FINALIZATION_WORK_SNAPSHOTS_FIELD: _show_and_sell_finalization_work_snapshots,
    FINALIZATION_RETURN_LINES_FIELD: _show_and_sell_finalization_return_lines,
    FINALIZATION_CREDITS_FIELD: _show_and_sell_finalization_credits,
    UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD: _unit_campaign_credit_allocations,
    UNIT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD: _unit_campaign_pending_allocations,
    SHOW_AND_SELL_SIGNUPS_FIELD: _show_and_sell_signups,
    CREATE_SALE_FIELD: _create_show_and_sell_sale,
    CORRECT_SALE_FIELD: _correct_show_and_sell_sale,
    VOID_SALE_FIELD: _void_show_and_sell_sale,
    WE_OWE_OBLIGATION_FIELD: _we_owe_obligation,
    WE_OWE_OBLIGATIONS_FIELD: _we_owe_obligations,
    SET_WE_OWE_RESERVATION_FIELD: _set_we_owe_reservation,
    FULFILL_WE_OWE_FIELD: _fulfill_we_owe,
}


@with_error_handling(error_message="Failed to process the Unit request")
def handle_show_and_sell_operation(event: Dict[str, Any], context: Any) -> Any:
    return route_unit_event(event, _SHOW_AND_SELL_RESOLVERS)
