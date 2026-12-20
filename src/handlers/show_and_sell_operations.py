"""Show & Sell handler: events, allocations, slots/signups, sales, We Owe, and finalization.

Owns the 32 Show & Sell administration operations behind the
``show-and-sell-operations`` Lambda.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, cast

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
        _resource_id,
        _update_fingerprint,
        allocation_models,
        batch_check_profile_access,
        check_profile_access,
        get_logger,
        inventory_models,
        paginate_page,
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
            _resource_id,
            _update_fingerprint,
            allocation_models,
            batch_check_profile_access,
            check_profile_access,
            get_logger,
            inventory_models,
            paginate_page,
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
            _resource_id,
            _update_fingerprint,
            allocation_models,
            batch_check_profile_access,
            check_profile_access,
            get_logger,
            inventory_models,
            paginate_page,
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

# Stage 3.1 — the Show & Sell event aggregate (§3.1.2-§3.1.5).
CREATE_SHOW_AND_SELL_FIELD = "createShowAndSell"


UPDATE_SHOW_AND_SELL_FIELD = "updateShowAndSell"


UPDATE_ROUNDING_DRAFT_FIELD = "updateShowAndSellRoundingDraft"


FINALIZE_SHOW_AND_SELL_FIELD = "finalizeShowAndSell"


REOPEN_SHOW_AND_SELL_FIELD = "reopenShowAndSell"


CANCEL_SHOW_AND_SELL_FIELD = "cancelShowAndSell"


SHOW_AND_SELL_FIELD = "showAndSell"


SHOW_AND_SELLS_FIELD = "showAndSells"


SHOW_AND_SELL_ID_ARGUMENT = "showAndSellId"


# Stage 3.2 — event stock assignment and the raw allocation read (§3.2.3-§3.2.4).
ASSIGN_SHOW_AND_SELL_INVENTORY_FIELD = "assignShowAndSellInventory"


EVENT_INVENTORY_ALLOCATIONS_FIELD = "eventInventoryAllocations"


# Stage 3.3 — the slot board (§3.3.2-§3.3.3).
UPSERT_SLOT_FIELD = "upsertShowAndSellSlot"


DELETE_SLOT_FIELD = "deleteShowAndSellSlot"


# Stage 3.4 — signups, confirmed work, and the read surfaces over them (§3.4.1-§3.4.5).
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


SHOW_AND_SELL_SIGNUPS_FIELD = "showAndSellSignups"


# Argument names that carry no write intent, so they stay out of the writable-field
# check.  ``idempotency`` and ``version`` are the mutation contract's own envelopes and
# ``showAndSellId`` names the row being addressed; every other name in the input is a
# field the caller is offering to change, which is what makes a smuggled ``startAt`` a
# refusal rather than an ignored key.
_EVENT_INPUT_BOOKKEEPING = frozenset({"idempotency", "version", SHOW_AND_SELL_ID_ARGUMENT})


# The filter set that pins an ``eventInventoryAllocations`` cursor to the read it came
# from (PAGE-01): the same rule as the movement read, over this read's three filters.
_ALLOCATION_FILTER_ORDER: tuple[str, ...] = ("productId", "showAndSellId", "status")


def _event_admin_guard(event: Dict[str, Any], caller_id: str, name: str = SHOW_AND_SELL_ID_ARGUMENT) -> Dict[str, Any]:
    """Load the addressed event and require admin of the Unit the event row names.

    Tenancy comes from the event's own ``unitId``, never from a Unit id the caller
    sends, and the denial is ``NOT_FOUND``: a caller who is not an admin of the
    owning Unit is told the same thing whether the event exists or not, so a
    cross-Unit id is never a resource-existence oracle (SEC-03, AUTH-U).
    """
    stored: Dict[str, Any] = dict(show_and_sell_models.load_show_and_sell_or_not_found(_query_argument(event, name)))
    unit_auth.require_unit_admin(caller_id, str(stored[show_and_sell_models.UNIT_ID_ATTRIBUTE]))
    return stored


def _event_detail(event_row: Mapping[str, Any]) -> Dict[str, Any]:
    """The administrative event answer: the aggregate plus its allocation and slot reads.

    ``allocations`` are read through the event's own ``productIds`` rather than
    through ``showAndSellId-index`` — that index is for display, and an eventually
    consistent index can lag a write the event has already committed, which would
    show an admin a stock reservation that no longer matches the balance it was
    taken against (SEC-06).

    The two child reads are part of this one answer on purpose. An admin deciding
    whether to cancel an event is deciding about its stock and its slots at the same
    time, and making the screen ask three times would let the three answers come
    from three different moments.
    """
    payload: Dict[str, Any] = dict(show_and_sell_models.event_admin_payload(event_row))
    payload["allocations"] = _event_allocations_payload(event_row)
    payload["slots"] = _event_slots_payload(str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]))
    return payload


def _event_allocations_payload(event_row: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """The event's stock allocations, projected for the API."""
    return [show_and_sell_models.allocation_payload(row) for row in show_and_sell_models.event_allocations(event_row)]


def _event_slots_payload(event_id: str) -> List[Dict[str, Any]]:
    """The event's working slots, projected for the API soonest first."""
    return [
        show_and_sell_models.slot_admin_payload(row)
        for row in sorted(
            show_and_sell_models.event_slot_rows(event_id),
            key=lambda row: (str(row.get(show_and_sell_models.START_AT_ATTRIBUTE) or ""), str(row.get("slotId") or "")),
        )
    ]


def _event_list_filters(event: Dict[str, Any]) -> Dict[str, Any]:
    """Read ``showAndSells``' optional state and date-window filters."""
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
    """Whether an event's start falls inside the requested window.

    The window is on ``startAt`` because that is what a schedule is ordered by and
    what the discovery index sorts on; the bound is inclusive at both ends, matching
    ``DateRangeFilter``'s documented shape.
    """
    start = str(event_row.get(show_and_sell_models.START_AT_ATTRIBUTE) or "")
    lower = filters.get("startAt")
    upper = filters.get("endAt")
    if isinstance(lower, str) and start < lower:
        return False
    return not (isinstance(upper, str) and start > upper)


def _event_has_state(event_row: Mapping[str, Any], wanted: Optional[str]) -> bool:
    """Compare the filter against the state the answer reports, not the stored one.

    A filter of ``ENDED`` has to match an event whose row still says ``SCHEDULED`` but
    whose interval has passed, because that is the state the same query reports: a
    filter that matched the stored spelling instead would answer "no ended events"
    about an event the caller can see listed as ended two lines above.
    """
    if wanted is None:
        return True
    return bool(show_and_sell_models.derive_event_status(event_row) == wanted)


def _create_show_and_sell(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Create an event on a Unit Campaign (§3.1.2, EVT-M-01).

    The caller chooses location, interval, split and We Owe; everything else is the
    server's to decide. Two of those choices are load-bearing:

    - The interval is validated once, here, and is never writable afterwards, so
      "cancellable only before ``startAt``" and every interval comparison in later
      stages are decisions about a value that cannot have moved.
    - ``splitMethod`` inherits the Unit's default unless the caller overrides it, so
      an event never silently acquires a split nobody chose for that Unit.

    Overlap is allowed and not even warned about (SSE-02): two events may run at the
    same time, and whether they may share stock is §3.2's concurrent-assignment rule,
    decided against real allocations rather than against a calendar guess here.
    """
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    unit_campaign_id = _resource_id(payload, "unitCampaignId")

    campaign = unit_campaign_models.load_unit_campaign_or_not_found(unit_campaign_id)
    unit = unit_models.load_unit_or_not_found(str(campaign["unitId"]))
    unit_auth.require_unit_admin(caller_id, str(campaign["unitId"]))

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
    runner.execute(
        keys,
        plan,
        operation=CREATE_SHOW_AND_SELL_FIELD,
        fingerprint=fingerprint,
        result_id=event_id,
        load_result=_load_event_answer,
        result_payload=build_result,
    )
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
    """Rebuild an event answer from the stored row, for a marker with no payload."""
    return _event_detail(show_and_sell_models.load_show_and_sell_or_not_found(stored_id))


def _event_update_changes(payload: Mapping[str, Any]) -> Dict[str, Any]:
    """The writable fields this update actually offered, normalized.

    Three rules are stated here and nowhere else:

    - A field that is absent is left alone. ``address`` is the one field a caller may
      also send as null, and null means "clear it" — the difference between the two is
      the difference between an unchanged address and no address.
    - ``splitMethod`` and ``weOweEnabled`` are booleans-of-choice: sending null means
      nothing the caller wants changed, so it is not a change.
    - Any other name in the input is refused outright, which is where
      ``startAt``/``endAt`` die (EVT-M-02-01). The refusal is an invalid input rather
      than a silently ignored field: a caller who believes they rescheduled an event
      and is told nothing has an event they will show up at at the wrong time.
    """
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
    """Refuse a mutation whose supplied version is not the row that was just read.

    The version condition on the write is what makes a race safe, but on its own it
    only proves that nobody moved the row since the *caller* read it. Every state rule
    in this handler — "still editable", "still cancellable" — is evaluated against the
    row *this request* read a moment earlier. If the caller's number is allowed to be a
    different one, those two reads come apart: a request holding version 2 can pass the
    editable check against a freshly-read SCHEDULED version 1, a competing cancellation
    then commits version 2, and the write's condition matches a row whose state was
    never checked. Requiring the supplied version to equal the row just read makes the
    state and the version one fact about one row, and the conditional write still
    guards the window between this read and the commit.
    """
    read_version = show_and_sell_models.normalize_required_version(row.get(show_and_sell_models.VERSION_ATTRIBUTE, 1))
    if expected_version == read_version:
        return
    raise AppError(
        ErrorCode.CONFLICT,
        f"The {noun} changed since you read it. Re-read it and retry with the version the read answered.",
        details={
            "subcode": "VERSION_MISMATCH",
            "expectedVersion": expected_version,
            "currentVersion": read_version,
        },
    )


def _refuse_unsafe_we_owe_disable(event_row: Mapping[str, Any], changes: Mapping[str, Any], event_id: str) -> None:
    """Refuse a We Owe switch-off that would strand an open obligation (EVT-M-02-02).

    Turning We Owe off is not a display setting: it is the event saying it will not
    offer deferred payment. An obligation that is still OPEN is a Kernel the buyer is
    owed and the event has promised to account for, and an event that no longer offers
    We Owe has no legal way to finish it — so the change is refused while any
    obligation is open, and allowed once they are all closed, at which point they are
    history rather than a promise.
    """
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
    """Edit an event's location, address, split, or We Owe setting (§3.1.3, EVT-M-02).

    The state matrix is checked before the write, and the version condition is what
    makes the check honest: between the read and the commit the event may have been
    finalized, cancelled, or edited by another Kernel, and in every one of those cases
    the version the caller read has moved and the transaction writes nothing. A
    state check that only ever ran against a fresh read would let two admins each
    believe they edited an event that had already been finalized.

    Replay is consulted before the state and version checks for the usual reason: the
    first attempt's own write moved the version, and a retry that re-ran the guard
    would answer ``CONFLICT`` about a request it already completed.
    """
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _update_fingerprint(payload)
    event_id = _resource_id(payload, show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE)
    expected_version = _expected_version(payload)

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    unit_auth.require_unit_admin(caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]))

    runner = IdempotentMutationRunner()
    keys = _show_and_sell_marker(
        caller_id=caller_id, operation=UPDATE_SHOW_AND_SELL_FIELD, scope=event_id, idempotency_key=key
    )
    replayed = _replay(runner, keys, fingerprint, UPDATE_SHOW_AND_SELL_FIELD, _load_event_answer)
    if replayed is not None:
        return replayed

    # After replay for the reason the docstring names: the first attempt's own write
    # moved the version, so a retry that re-ran this would answer CONFLICT about a
    # request it already completed.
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
    runner.execute(
        keys,
        plan,
        operation=UPDATE_SHOW_AND_SELL_FIELD,
        fingerprint=fingerprint,
        result_id=event_id,
        load_result=_load_event_answer,
        result_payload=build_result,
    )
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
    """Everything a cancellation has to know before it writes anything (§8.8 step 1).

    Each read is the authoritative one: allocations come from the event's
    ``productIds`` through consistent reads, signups and slots from the event's own
    partition, and the commitment projections from the Scout's partition rather than
    from a signup index — because a commitment is what blocks a later overlapping
    signup, so the writer that releases one has to be looking at the row the blocker
    reads (SEC-06).
    """
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    signups = show_and_sell_models.active_signups(event_id)
    profiles: List[str] = []
    commitments: List[Dict[str, Any]] = []
    for signup in signups:
        profile_id = str(signup[show_and_sell_models.PROFILE_ID_ATTRIBUTE])
        if profile_id not in profiles:
            profiles.append(profile_id)
        # Only the ACTIVE commitments are released. The projection keeps cancelled
        # rows as history (§5.13), and rewriting one would move an audit record this
        # request did not create — and spend a transaction action on it.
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
    """Stage §8.8 step 3 in one plan: the event, then everything it releases.

    Every action is conditioned on the version this request read — the event's, each
    allocation's, each signup's, each slot's, and each Scout's commitment guard. That
    is what turns a race with a concurrent signup or assignment into a cancelled
    transaction instead of a partially applied one, and it is why a cancellation that
    lost the race is retried against fresh state rather than resurrecting a record the
    other writer already closed (§8.8 step 4).

    The release movement is written next to each allocation write because an
    allocation that silently dropped its reservation would leave the audit trail unable
    to explain the balance it now adds up to. Its delta is the allocation's own
    remaining quantity — the quantity this request moves — and it is the only delta
    ``EVENT_RELEASE`` may move: a cancellation releases a reservation, it never moves a
    Kernel. The allocation row's ``releasedQty`` is the other number, the new
    cumulative total, and keeping the two apart is what lets the movement trail sum to
    the allocation instead of double-counting an earlier release.

    A signup and the commitment projection it mirrors move to one shared new version
    (§5.13: ``ScoutCommitment.version`` "matches source signup update"), so a reader
    who compares the pair sees one transition rather than two disagreeing versions.
    """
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
        # One guard bump per Scout, however many slots this cancellation released for
        # them: the guard serializes commitment changes across the Scout's whole set of
        # memberships, and one transaction that moved two of their commitments has to
        # advance that single number once (§5.13).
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
    """The one coherent result a cancellation owes: the event, the stock, the Scouts.

    "Released" and "cancelled" mean *by this commit*. Every row this transaction wrote
    carries the same instant as the event's ``cancelledAt``, so that stamp is what
    separates the rows this request moved from the rows an earlier request closed —
    a signup a Scout cancelled themselves through §3.4, or an allocation §3.2 released
    before the event was called off. Reporting those as this cancellation's work would
    overstate what the caller did and, on a replay, would answer a different set of rows
    than the first attempt committed.

    The same rule makes the replay exact: the event row still carries ``cancelledAt``
    after the commit, so a retry rebuilds the identical answer from the rows the first
    attempt stamped.
    """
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
    """Whether one row is a cancelled-state row carrying this cancellation's own instant.

    A row §3.2 closed on its own — ``RELEASED`` by an allocation mutation, or cancelled
    earlier — fails here on its state or on its instant, so it is never reported as this
    request's work. An event row with no ``cancelledAt`` can only answer an empty stamp,
    which no aggregate row carries, so the result is empty rather than a guess.
    """
    status = str(row.get(show_and_sell_models.STATUS_ATTRIBUTE) or "")
    if status not in (inventory_models.ALLOCATION_CANCELLED, show_and_sell_models.SIGNUP_CANCELLED):
        return False
    return str(row.get(show_and_sell_models.UPDATED_AT_ATTRIBUTE) or "") == cancelled_at


def _cancel_show_and_sell(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Cancel a future event and release everything it holds (§3.1.4, EVT-M-03).

    Two independent guards say the same thing in different ways, and both are needed:
    the state must still be ``SCHEDULED``, and the current instant must still precede
    ``startAt``. The first catches an event the clock has already moved past; the
    second catches a stored state that has not caught up to an event that has begun.
    Past ``startAt`` the answer is ``CONFLICT`` — Scouts have begun working, so the
    event is finished by finalizing it, and §8.8's release arithmetic no longer
    describes what happened (EVT-M-03-02).

    The reason is required and is written in the same write as the state change: an
    admin cancelling stock reservations and other people's signups owes a record of
    why, and a cancellation that committed and then lost its reason would be an
    untraceable state change.

    The plan size is not checked here. ``WritePlan`` counts every action as it is
    staged — the marker, the event, each allocation with its movement, each signup,
    each commitment, each guard, each slot counter — and refuses the 91st before a
    single DynamoDB call is made (§8.10, EVT-M-03-03). The reduction that makes an
    oversized event cancellable is real and available to the caller: cancel the
    signups first, then the event.
    """
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    event_id = _resource_id(payload, show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE)
    expected_version = _expected_version(payload)
    reason = show_and_sell_models.normalize_cancellation_reason(payload.get("reason"))

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    unit_auth.require_unit_admin(caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]))

    runner = IdempotentMutationRunner()
    keys = _show_and_sell_marker(
        caller_id=caller_id, operation=CANCEL_SHOW_AND_SELL_FIELD, scope=event_id, idempotency_key=key
    )
    replayed = _replay(runner, keys, fingerprint, CANCEL_SHOW_AND_SELL_FIELD, _cancellation_answer)
    if replayed is not None:
        return replayed

    # Replay first, then one fact about one row: the state guard and the version guard
    # are both evaluated against the row this request just read, so the conditional
    # write cannot match a row whose state was never checked.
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
    runner.execute(
        keys,
        plan,
        operation=CANCEL_SHOW_AND_SELL_FIELD,
        fingerprint=fingerprint,
        result_id=event_id,
        load_result=_cancellation_answer,
        result_payload=build_result,
    )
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
    """One event's administrative detail (§6.1, EVT-Q-01-01)."""
    return _event_detail(_event_admin_guard(event, caller_id))


def _show_and_sells(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """A campaign's events, soonest first, with state and date-window filters.

    Discovery is the campaign GSI; the rows themselves come back through consistent
    reads, so the page reports the state the events are in now rather than the state
    an index had reached when it was last updated. Both filters are part of the
    cursor scope, so a cursor from a ``FINALIZED`` page cannot walk an unfiltered
    schedule (PAGE-01).

    The detail reads (allocations and slots) are built for the page's rows only,
    after the slice, so a one-page request does not pay for events it never sees.
    """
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
    """The roster rows on this campaign whose Scout this caller may read.

    The check is the existing Profile access rule — ownership or a READ/WRITE share —
    run over the campaign's own roster in one batch, so the candidate set is the
    campaign's members and never some profile id the caller typed. A Unit Admin is not
    eligible through this path: an admin reads ``showAndSells``, which answers the
    administrative type, and the participant surface stays participant-shaped.
    """
    # Consistent, because this read decides who may see anything. A stale ACTIVE row
    # that outlives a removal would put a former member back in ``active_ids``, and the
    # history-only rule for a removed Scout would then hand them the campaign's whole
    # upcoming schedule (EVT-Q-02-02).
    roster = unit_campaign_models.list_memberships(unit_campaign_id, consistent_read=True)
    profile_ids = [str(row["profileId"]) for row in roster]
    if not profile_ids:
        return []
    accessible = batch_check_profile_access(caller_id, profile_ids, "READ")
    return [row for row in roster if str(row["profileId"]) in accessible]


def _opportunity_answer(
    event_row: Mapping[str, Any], *, timezone_name: str, signups: Sequence[Mapping[str, Any]]
) -> Dict[str, Any]:
    """The participant answer for one event: its slots, and the caller's signups.

    The slots are ordered by when they run, and a signup inherits its position from the
    slot it holds — the signup row carries no interval of its own (§5.13), so the slot
    partition is the only place that order exists.
    """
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
    """The event's signup rows belonging to any of these Scouts, in a stable order.

    One partition read per event covers every Scout in the caller's set, which is why
    the profile filter happens on the rows rather than in the key. The order is the
    slot and profile identity, not an interval: §5.13 gives a signup row no
    ``startAt``/``endAt``, and sorting on a missing attribute silently degenerates into
    insertion order (the slot's own order is applied when the payload is built).
    """
    wanted = set(profile_ids)
    rows = [
        row
        for row in show_and_sell_models.event_signup_rows(event_id)
        if str(row.get(show_and_sell_models.PROFILE_ID_ATTRIBUTE) or "") in wanted
    ]
    return sorted(rows, key=lambda row: (str(row.get("slotId") or ""), str(row.get("profileId") or "")))


def _roster_membership_split(eligible: Sequence[Mapping[str, Any]]) -> Tuple[List[str], List[str]]:
    """Split a caller's eligible roster rows into current and former members.

    The split decides visibility, not eligibility: an ACTIVE row is what lets a Scout
    be offered a new event, and a REMOVED row only ever shows what that Scout already
    took part in. Keeping the two lists apart is what makes that difference a fact
    about the rows rather than a flag a caller sets.
    """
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
    """The campaign's events that are this caller's to see, soonest first.

    The answer is the candidate set — each event row paired with the signup rows that
    name it — rather than the built payloads. Hydrating a payload costs a slot partition
    read per event, so it happens after the page is cut: otherwise ``page.limit`` bounds
    what the caller receives and nothing bounds what the handler reads, and a campaign
    with a long history pays for every event on every page.

    Two exclusions, and both are about the Scout rather than the event:

    - A cancelled event is dropped. Its row is still listed for an admin through
      ``showAndSells``, with its reason and actor; on the participant surface it would
      read as a cancelled offer, which is nothing a Scout can act on.
    - With no current membership behind the caller, only the events actually holding
      one of the former member's signup rows come back (EVT-Q-02-02). A removed Scout
      keeps the participation history and gains no new opportunity.

    Signup rows are read per event, not per Scout, because the event's own partition
    covers every Scout in the caller's set at once.
    """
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
    """This batch's per-product stock targets, validated (§6.2 ``AllocationTargetInput``).

    The quantity is the event's whole target for that product, never an amount to add:
    two Kernels both reading 3 and both typing 5 must not produce 8. §3.2.1's target-not-
    delta rule is enforced by the planner, which turns a target into the one delta a
    movement is allowed to report.
    """
    return cast(
        List[allocation_models.AllocationTarget],
        allocation_models.normalize_allocation_targets(payload.get("items")),
    )


def _assignment_sections(
    unit_campaign_id: str, product_ids: Sequence[str]
) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
    """Every row each addressed product's position is made of, in one consistent read each.

    The balance and the campaign's allocation rows for that product must come from the
    same read (§8.4): the concurrent-overlap rule compares a candidate target against the
    campaign's other commitments of that product, and a balance read from a different
    moment than the allocations that compete with it is the bug where four boxes carry
    three to each of two events. Reading per product rather than the whole campaign
    partition is what keeps a two-product save cheap on a campaign with a long history,
    and it keys every product the caller named: one with no rows at all answers with an
    empty section, so a caller never has to guess whether a missing key means "not
    stocked" or "not asked for".
    """
    return dict(inventory_models.campaign_product_sections(unit_campaign_id, product_ids))


def _section_balance(section: Mapping[str, List[Dict[str, Any]]]) -> Optional[Dict[str, Any]]:
    """One product's ``InventoryBalance`` row, or ``None`` before the first receipt."""
    return section["balance"][0] if section["balance"] else None


def _event_allocation_row(allocations: Sequence[Mapping[str, Any]], event_id: str) -> Optional[Dict[str, Any]]:
    """This event's allocation row for one product, out of that product's allocation rows."""
    for row in allocations:
        if str(row.get(show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE) or "") == event_id:
            return cast(Dict[str, Any], row)
    return None


def _refuse_concurrent_over_assignment(conflict: allocation_models.ConcurrentConflict) -> None:
    """Refuse an assignment that over-assigns at a shared instant, and say where (ALLOC-02).

    The refusal carries the four numbers AC-09 asks the screen to be able to state — the
    product, the stock that is really there, the assigned total, and the overage — plus
    the instant they collide at, which is the fact a sampled check would have to guess.
    """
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
    """Plan every product in the batch and refuse the batch if any of it collides (§8.4).

    All of the planning happens before any of the staging, because a request that is
    refused must change nothing: with the writes staged first, a product accepted early
    in the batch would already be in the transaction when a later product's target turned
    out to over-assign. The concurrency rule is evaluated on the campaign's other open
    allocations for that product, with this event's own row excluded from them because the
    candidate replaces it rather than stacks on top of it, and passed to the evaluator as
    the state each instant carried before this write — ALLOC-02 is a per-instant rule, so
    the question is what each instant committed before and after, not how large the
    campaign's single worst instant is.

    A target that restates what the row already carries yields no change and is simply
    absent from the plan: it spends no movement and no allocation write, while the request
    still commits its marker and moves the event version.
    """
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
    """Stage §3.2.3's live-state write plan: allocations, movements, balance versions, event row.

    One product's three writes and their order:

    - the balance row's ``version`` moves with no quantity changed. §3.2.3 names balance
      versions, and it is what a position reader needs: ``assignedOpenQty`` is derived
      from allocation rows (§7), so without the version moving, a caller holding a
      position could not tell that the number they derived had changed underneath them.
      ``kernelPhysicalQty`` is not touched, which is EVT-M-04's "physical stock never
      changes" as a property of the staged writes rather than of the planner alone.
    - the allocation row, a conditional ``Put`` when the event holds this product for the
      first time and a versioned ``Update`` otherwise — one row per (campaign, product,
      event) is §5.11's uniqueness, and the condition is what enforces it under a
      concurrent assignment of the same product to the same event.
    - the movement, whose ``assignedDelta`` is what this request moved and whose
      ``inventoryVersion`` names the balance version the bump just produced.

    A product the campaign has never received has no balance row to bump, so its movement
    names no ``inventoryVersion`` — SDL §5.8 makes that field non-null exactly when a
    position row moved, and none did. The event row is staged last and carries the
    cumulative ``productIds`` plus ``version``: the locator and the rows it points at
    commit together, so an allocation can never be unreachable (§8.4).
    """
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
    """The assignment result: the event's allocations, positions, and warnings (§6.2).

    Everything is read back from rows rather than assembled from the plan, for the reason
    :func:`_once` states — the stored replay answer and the answer the caller received
    have to be one answer — and because the warnings are a fact about the campaign's
    allocation rows as this write leaves them (ALLOC-03). A product the event lists but
    has no rows for answers at zero, and an over-assignment that is sequential rather than
    concurrent is reported here, with the product, the current stock, the assigned total
    and the overage, exactly as AC-10 requires the screen to state them.
    """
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
    """Rebuild an assignment answer from the stored event row, for a marker with no payload."""
    return _assignment_answer(show_and_sell_models.load_show_and_sell_or_not_found(stored_id))


def _assign_show_and_sell_inventory(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Set a live event's stock target per product (§3.2.3, EVT-M-04, SS-API-01).

    The gate order is the one every Show & Sell write uses, and for the same reasons: the
    event row is the tenancy answer (``unitId`` comes from the row, never from the caller,
    so a cross-Unit event id is ``NOT_FOUND`` — AUTH-U), replay is consulted before the
    version and state guards because the first attempt's own write moved both, the caller's
    version must equal the row just read (``_require_read_version``), and the state must be
    one §3.5 allows an assignment in.

    Two write shapes, decided by that state:

    - ``SCHEDULED``/``ACTIVE``/``ENDED`` write the stock answer — allocation rows, one
      ``EVENT_ASSIGN``/``EVENT_MANUAL_REDUCE`` movement each, a balance version bump, the
      cumulative ``productIds``, and the event version — in one transaction, with the
      concurrent-overlap refusal and the finalization-feasibility preflight both evaluated
      before a single action is staged.
    - ``REOPENED`` writes the admin's inputs only: the draft target map, the cumulative
      ``productIds``, and the version. No allocation, movement, or balance row moves,
      because a reopened event's approved stock answer is the finalization that was
      suspended, and §8.6 gives re-finalization the job of validating and applying what
      was entered meanwhile.

    A batch that changes no allocation still commits its marker and moves the event
    version: the caller asked for a save, and the version is that save's receipt.
    """
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    event_id = _resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    expected_version = _expected_version(payload)
    targets = _assignment_targets(payload)

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    unit_auth.require_unit_admin(caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]))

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

    # After replay for the reason _update_show_and_sell states: this request's own write
    # moved the version, so a retry that re-ran the guard would answer CONFLICT about a
    # request it already completed.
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
    runner.execute(
        keys,
        plan,
        operation=ASSIGN_SHOW_AND_SELL_INVENTORY_FIELD,
        fingerprint=fingerprint,
        result_id=event_id,
        load_result=_load_assignment_answer,
        result_payload=build_result,
    )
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
    """The validated ``eventInventoryAllocations`` filter set."""
    values: Dict[str, Any] = {}
    for name in ("productId", "showAndSellId"):
        raw = _optional_argument(event, name)
        values[name] = None if raw is None else inventory_models.normalize_inventory_id(raw, name)
    raw_status = _optional_argument(event, "status")
    values["status"] = None if raw_status is None else inventory_models.normalize_allocation_status(raw_status)
    return values


def _event_inventory_allocations(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """One campaign's allocation intervals, raw and paginated, with no aggregation (§3.2.4).

    The answer is the rows: ``allocatedQty``/``soldQty``/``releasedQty``/``remainingQty``,
    status, ``version``, and the denormalized interval each row competes on. Assigned,
    unassigned and overage totals are NOT computed here — §9 and AC-36 put that arithmetic
    in the browser over exactly these fields, so a report view and the inventory board
    cannot drift apart by deriving the same number twice, and a saved report keeps
    reconciling after the campaign's stock moves (DATA-Q-03).

    Every filter is part of the cursor scope, so a cursor from a product-filtered page
    cannot walk the campaign's whole allocation set (PAGE-01). The read is the consistent
    campaign partition read rather than a GSI, which is what lets a caller read back the
    rows a mutation just committed and reconcile against them.
    """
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
    """Which slot this request addresses, and the version the caller read for it.

    A ``slotId`` with no ``slotVersion`` is not a create that happens to carry an
    extra field: it is an edit of a row the caller has already read, and guessing its
    version would make §3.3.2's ``expectedSlotVersion`` requirement decorative
    (VER-01). A ``slotVersion`` with no ``slotId`` is the mirror mistake — a number
    for a row the request never named.
    """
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
    """The slot this request offers, normalized, and refused if the event cannot hold it.

    Normalized once here so the revalidation, the write, and the fingerprint all
    reason about the same interval and capacity the caller will get back. The bound is
    §5.12's — the slot sits inside the event's immutable interval — and it is decided
    against the event row this request just read, so an interval that cannot hold the
    slot is refused before any write rather than stored and discovered by a signup.
    """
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
    """The event's slot rows and its ACTIVE signups, both read consistently.

    Two questions are answered from this one read pair: whether there is room for
    another slot at all, and whether the change keeps every existing signup legal.
    Both come from the event's own partition rather than an index, so the answer is
    the same rows the write conditions on (SEC-06).
    """
    return show_and_sell_models.event_slot_rows(event_id), show_and_sell_models.active_signups(event_id)


def _revalidation_commitments(signups: Sequence[Mapping[str, Any]], slot_id: str) -> Dict[str, List[Dict[str, Any]]]:
    """Every commitment held by a Scout signed up for this slot, from the Scout's partition.

    The commitment projection — not the signup row — is what a later signup consults
    before admitting a Scout to an overlapping slot, and it is partitioned by Scout so
    the cross-campaign question (SLOT-04) is one consistent read. Deciding a slot move
    per Unit Campaign would answer "no conflict" about the Scout already working a
    different campaign at that hour.

    One read serves both halves of a slot edit: the revalidation below asks "would this
    new time put one of these Scouts somewhere they already are", and the move below
    asks "which projection has to move because this slot's time changed".
    """
    return {
        profile_id: show_and_sell_models.commitment_rows(profile_id)
        for profile_id in show_and_sell_models.active_signup_profiles(signups, slot_id)
    }


def _refuse_slot_limit(slots: Sequence[Mapping[str, Any]]) -> None:
    """Refuse a 21st slot (§3.3.2's cap) before writing it.

    The cap is counted, not conditioned — DynamoDB has no count condition — and it is
    still race-safe, because the same transaction bumps the event version against the
    caller's ``expectedEventVersion``: two creates read the same 20 slots, and only the
    one holding the current event version commits, so the loser retries against a board
    that now shows 21.
    """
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
    """Refuse a slot change that would break a signup that already exists (§3.3.2).

    The rules and their sentences come from the model, so a signup write later decides
    "is this Scout free at that time" the same way (§3.4), and the refusal names the
    real Scout, slot, and event the change collides with rather than a count.
    """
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
    """The guard version each affected Scout's board was validated against.

    The revalidation is only as good as the moment it was read at, and a slot write has no
    serialization point that reaches across events: two moves of the same Scout's slots, one
    at each of two Show & Sells, hold different event versions and condition on different slot
    rows, so nothing else in either plan can see the other. The guard is the one row this
    Scout's whole commitment set shares (§5.13), so the plan pins it to the version it read.
    """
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
    """Refuse a slot edit whose signup aggregate is already broken (§3.3.2, AC-14).

    The rows §5.13 pairs — a signup and its commitment projection — are written and released
    together, so a slot whose Scout has a signup and no projection is a disagreement this
    write cannot resolve: moving the slot would leave the Scout's hours described by nothing,
    and a later signup consulted against an absent projection admits an overlap. Refusing is
    the only answer that writes nothing wrong, and the sentence names the Scout so the
    disagreement can be found.
    """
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
    """Refuse a re-time whose Scout has no guard to serialize against.

    A move is made safe by pinning the Scout's commitment guard to the version its
    revalidation read. A Scout with a commitment and no guard row has no such version, and
    an unpinned increment would commit a move nobody serialized — so this refuses the plan
    instead of staging a bump that cannot be made honest. The guard is written with the first
    signup (§5.13), which makes a missing one the same broken aggregate as a missing
    projection, and §3.7's validation owns the repair.
    """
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
    """``(stale row, replacement row)`` for every Scout whose slot moved through time.

    A commitment's sort key IS its interval (§6.2), so an event-bounded time change moves
    the projection rather than editing it. Leaving it where it was would be the worse
    answer: the cross-campaign overlap rule (SLOT-04) reads that row, so a later signup
    would be refused for hours nobody is working any more and admitted beside a Scout who
    is now working them — AC-14's "no overlapping commitments at the same or different
    Show & Sells" is decided against the projection, so §3.3 keeps it truthful in the same
    transaction that moved the slot.

    The version rides unchanged: §5.13 defines the projection's version as its source
    signup's, and the signup did not move. Each affected Scout's commitment guard still
    increments, pinned to the version this request read — and that is what makes a signup
    or a parallel slot move planned against the old guard fail rather than commit beside a
    board that moved under it.
    """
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
    """Whether the projection already describes the offered interval.

    A slot edit that only changes a label or a capacity moves no commitment, and staging
    a delete-and-put pair for a row that is not moving would spend two transaction actions
    and a guard bump on a row that cannot change.
    """
    return bool(
        str(stale.get(show_and_sell_models.START_AT_ATTRIBUTE) or "") == str(offer["startAt"])
        and str(stale.get(show_and_sell_models.END_AT_ATTRIBUTE) or "") == str(offer["endAt"])
    )


def _refuse_oversized_slot_move(moves: Sequence[Tuple[Dict[str, Any], Dict[str, Any]]]) -> None:
    """Refuse a time change whose commitment moves cannot fit one transaction.

    The move is atomic or it does not happen: a slot at its new time beside stale
    commitments is the exact disagreement AC-14 exists to prevent, so the plan is never
    split. The pair plus the guard is three actions per Scout inside the plan's 90-action
    ceiling, and the refusal says so and points at §3.4's cancellation as the way to free
    room.
    """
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
    """Stage the whole slot change: marker, slot row, the commitments the move carries, event version.

    One plan, one commit. The marker goes first (API contract §8.9) so a replay can never
    be answered for a write that did not happen, and the event version goes last so every
    concurrent slot write on this event settles against one serialization point. Each
    affected Scout's guard is pinned to the version this request revalidated against, which
    is the only condition that reaches across events — see
    :func:`show_and_sell_models.bump_commitment_guard_action`.
    """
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
    """Rebuild one slot answer from the stored row, for a replay or a post-write read."""
    return dict(
        show_and_sell_models.slot_admin_payload(show_and_sell_models.load_slot_or_not_found(event_id, stored_slot_id))
    )


def _upsert_show_and_sell_slot(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Create or edit one slot of an event (§3.3.2, SLOT-M-01).

    One request, one versioned write plan: the marker, the slot row, and the event
    version bump commit together or not at all. The three guards run in the order that
    keeps each honest:

    - Replay first, because the first attempt's own write moved both versions and a
      retry that re-ran a version guard would answer ``CONFLICT`` about a request it
      already completed.
    - Then the event's version and its state, then the slot's own version. §3.3 allows
      slot writes only while the event is ``SCHEDULED`` — after the start its slots are
      facts the Scouts already worked against — and ``REOPENED`` is refused too, because
      what a reopened event edits is the finalization draft, not the shift board.
    - Then the bounds, the 20-slot cap, and the existing-signup revalidation, before
      anything is staged.

    A create carries no ``slotId`` and no ``slotVersion``; the id is the server's, and
    the conditional insert is the duplicate guard. An update carries both, and its
    version condition is what makes the state check apply to the row the caller read.
    The capacity floor is checked twice on purpose: against the counter this request
    read, and as a condition on the write itself, which catches a signup that moved the
    counter between the read and the commit without touching the version the caller
    sent.

    A slot whose time actually changed also carries its signups' commitment projections
    to the new interval — the projection's key IS its interval, so leaving it behind
    would answer the next cross-campaign overlap question about hours nobody works
    (AC-14). That move is part of this one plan, guard bumps included, and a re-time with
    more signups than one transaction can hold is refused rather than split.

    Two things make that move safe rather than merely atomic. Each affected Scout's guard
    is pinned to the version this request revalidated against, because the event-version
    condition cannot serialize a Scout's commitments across two different events: two moves
    of one Scout's slots, each on its own event, both revalidate against the other's old
    interval and both would otherwise commit an overlapping pair (§5.13, AC-14). And a
    signup whose ACTIVE projection is missing refuses the whole edit: the write cannot tell
    which of the two rows is wrong, and a slot moved to an interval nothing describes is a
    slot the next signup cannot be refused for.
    """
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    event_id = _resource_id(payload, show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE)
    expected_event_version = _expected_version(payload)
    slot_id, expected_slot_version = _slot_target(payload)

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    unit_auth.require_unit_admin(caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]))

    runner = IdempotentMutationRunner()
    keys = _show_and_sell_marker(caller_id=caller_id, operation=UPSERT_SLOT_FIELD, scope=event_id, idempotency_key=key)
    replayed = _replay(runner, keys, fingerprint, UPSERT_SLOT_FIELD, lambda stored: _load_slot_answer(event_id, stored))
    if replayed is not None:
        return replayed

    # After replay for the reason the docstring names: the completed attempt moved the
    # event version and, for an update, the slot's too.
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
    runner.execute(
        keys,
        plan,
        operation=UPSERT_SLOT_FIELD,
        fingerprint=fingerprint,
        result_id=slot_id,
        load_result=lambda stored: _load_slot_answer(event_id, stored),
        result_payload=build_result,
    )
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
    """Refuse a deletion that would drop a participant (§3.3.3, SLOT-M-02-02).

    A signup is a Scout's place in a slot, and cancelling one is its own mutation with
    its own audit and its own commitment release (§3.4). Deleting a slot that holds
    Scouts would cancel them without either, leaving signup rows pointing at a slot that
    no longer exists.

    The count is the signup ROWS, not the slot's ``activeSignupCount``: §5.13's rows are
    the participants and the counter is the projection kept for the board's arithmetic, so
    a guard decided on the counter would delete a slot beside the Scouts it holds the
    moment that counter drifted. The write conditions on the counter anyway
    (``#activeSignupCount = :zero``), and that is what catches the opposite drift — a
    signup that landed between this read and the commit — cancelling the plan instead of
    dropping the Scout who just signed up.
    """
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
    """Delete one unused slot (§3.3.3, SLOT-M-02).

    The parent id is part of the key, which is what makes the wrong-parent case a key
    fact rather than a comparison: a slot id from another event has no row under this
    event's partition, so the answer is ``NOT_FOUND`` — the same answer as for a slot
    that never existed. The caller's version is the event's, because that is the number
    the schedule screen holds, and the slot row's own version comes from the consistent
    read this request just made: either one moving means the plan writes nothing.

    The event version bumps with the delete, so a caller holding the version from
    before the delete cannot then finalize or cancel against a slot set it never saw.
    """
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    event_id = _resource_id(payload, show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE)
    slot_id = show_and_sell_models.normalize_slot_id(payload.get("slotId"))
    expected_event_version = _expected_version(payload)

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    unit_auth.require_unit_admin(caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]))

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
    runner.execute(
        keys,
        plan,
        operation=DELETE_SLOT_FIELD,
        fingerprint=fingerprint,
        result_id=slot_id,
        load_result=lambda stored: True,
        result_payload=lambda: True,
    )
    log.info("Show & Sell slot deleted", show_and_sell_id=event_id, slot_id=slot_id, caller_id=caller_id)
    return True


def _signup_profile_id(payload: Mapping[str, Any]) -> str:
    """The Scout a signup request names, normalized before it can be used as a key."""
    return str(
        show_and_sell_models.normalize_event_id(payload.get("profileId"), show_and_sell_models.PROFILE_ID_ATTRIBUTE)
    )


def _signup_scout_identity(payload: Mapping[str, Any], event_row: Mapping[str, Any], caller_id: str) -> Dict[str, Any]:
    """The Scout and roster row a signup is written for (§3.4.1, SIGN-M-01-03).

    Three facts decide it, each read from the row that owns it:

    - the caller is a Unit Admin of the event's Unit, or holds Owner/WRITE on the
      Scout's own profile (AUTH-U, AUTH-P-05) — an admin of another Unit reaches
      neither half of that and is refused here, not by a filter later;
    - the Scout holds ACTIVE membership of the event's Unit Campaign, because a
      REMOVED Scout keeps their existing signups, credit and custody but takes no
      new place (§5.6, AC-47);
    - the ``campaignId`` is the one on that roster row: a Scout joined through a
      different Scout Campaign is a different Scout for this write, and credit and
      Orders keep the scope the roster names (§2.3.1's identity rule, applied to
      signups).
    """
    profile_id = _signup_profile_id(payload)
    campaign_id = unit_campaign_models.normalize_campaign_id(payload.get("campaignId"), "campaignId")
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
    """Refuse a signup for a place this Scout already holds or already gave back (§3.4.1, SLOT-02).

    The signup's sort key IS ``(slotId, profileId)``, so the conditional insert below is
    what actually settles two concurrent requests for one Scout in one slot — this read
    only turns that lost condition into a sentence the caller can act on. A CANCELLED row
    refuses too, and is not an oversight: §9.3 makes a cancellation terminal, and §5.13
    keeps the row as the history of who held the place, so re-taking the same slot would
    rewrite an audit row a cancellation closed. The Scout takes another slot, or the
    Kernel cancels the event and recreates it.
    """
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
    """Refuse a signup when the slot has no place left (§3.4.1, AC-13, SLOT-02-02).

    Decided on the slot's own ``activeSignupCount``, which is the counter the write below
    pins: the read answers "is there room" and the condition answers "was there room when
    this committed". Two concurrent signups for the last place both read one place left,
    and the one that loses the counter condition fails whole rather than admitting a Scout
    past capacity.
    """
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
    """Refuse a signup whose hours the Scout is already somewhere else (§3.4.1, AC-14, SIGN-M-01-01).

    The commitment projection is the authoritative answer and it is read from the Scout's
    own partition, which is what makes the rule span Unit Campaigns: the other Show & Sell
    may belong to a Unit this caller cannot see at all, so the refusal names the overlap
    and nothing about the commitment that caused it (INV-Q-06-03). Adjacent slots are not
    an overlap — :func:`show_and_sell_models.intervals_overlap` is the one rule that says
    so, the same one §3.3's revalidation uses.
    """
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
    """Every We Owe row finalization will condition-check, whatever its current state."""
    return sum(
        1
        for row in show_and_sell_models.event_we_owe_rows(event_id)
        if str(row.get("entityType")) == show_and_sell_sale_models.WE_OWE_ENTITY_TYPE
    )


def _event_sale_count(event_id: str) -> int:
    """Every active sale finalization will snapshot and condition-check."""
    return sum(
        1
        for row in show_and_sell_sale_models.event_sale_rows(event_id)
        if str(row.get(show_and_sell_sale_models.STATUS_ATTRIBUTE) or "")
        == show_and_sell_sale_models.SALE_STATUS_ACTIVE
    )


def _event_work_counts(event_id: str) -> Tuple[int, int]:
    """The confirmed work rows and distinct Scouts an event currently carries."""
    confirmed = 0
    scouts: set[str] = set()
    for signup in show_and_sell_models.active_signups(event_id):
        if int(signup.get(show_and_sell_models.ACTUAL_MINUTES_ATTRIBUTE) or 0) > 0:
            confirmed += 1
            scouts.add(str(signup[show_and_sell_models.PROFILE_ID_ATTRIBUTE]))
    return confirmed, len(scouts)


def _re_approval_credit_count(event_row: Mapping[str, Any]) -> Optional[int]:
    """How many credits a re-approval of this event's suspended version must retire.

    ``latestFinalizationId`` still names the suspended version after a reopen — the
    approved pointer is the one that is cleared — so the credit rows of that version
    are exactly the extra supersede writes the next approval carries. ``None`` answers
    for an event with no version to retire, which is the difference between an event
    priced as a first approval and a reopened one that published no credit at all: the
    latter still retires a version row, so pricing it like the former is what lets a
    draft in and strands the event at the ceiling.
    """
    fm = show_and_sell_finalization_models
    if show_and_sell_models.derive_event_status(event_row) != show_and_sell_models.STATUS_REOPENED:
        return None
    prior_id = event_row.get(show_and_sell_models.LATEST_FINALIZATION_ID_ATTRIBUTE)
    if not prior_id:
        # Nothing to retire: this event has never been approved, so its approval is
        # priced as a first approval even though a reopen-shaped state let a draft in.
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
) -> None:
    """Price the finalization a source mutation would leave behind, before it writes.

    Every source of finalization inputs has to answer the same §8.10 question: after this
    mutation lands, can approval still publish inside one transaction? The event supplies
    the sale, work, participant and obligation counts; the caller supplies only the product
    count it is changing (or the work counts its pending batch will change). Signup
    confirmation, work confirmation, stock assignment and sale entry/correction all call
    this guard, so an event admitted by preflight can still be approved in one transaction.
    That keeps the guard invariant under mutation order — sales before work and work before
    sales are priced by the same arithmetic.
    """
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    default_work_rows, default_scouts = _event_work_counts(event_id)
    allocation_models.require_finalization_feasible(
        product_count,
        MAX_TRANSACTION_ACTIONS,
        confirmed_work_rows=default_work_rows if confirmed_work_rows is None else confirmed_work_rows,
        participating_scouts=default_scouts if participating_scouts is None else participating_scouts,
        sale_count=_event_sale_count(event_id) + sale_delta,
        we_owe_count=_event_obligation_count(event_id) + obligation_delta,
        re_approval_credit_count=_re_approval_credit_count(event_row),
    )


def _refuse_signup_budget(event_row: Mapping[str, Any], signups: Sequence[Mapping[str, Any]], profile_id: str) -> None:
    """Refuse a signup this event could no longer finalize inside one transaction (§8.10).

    "Every source mutation that increases signups … also preflights the minimum resulting
    finalization write set." The signup is the mutation that knows what it adds — one
    participating Scout, and one row that may later carry confirmed work — so it supplies
    those counts to the one estimate finalization is planned against, rather than keeping a
    second arithmetic of its own that could disagree.
    """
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
    """The participant answer for one signup, read back after the commit or on a replay.

    The slot row comes along because §5.13 gives the signup no interval of its own — a
    signup runs when its slot runs — and the participant shape is defined by that interval.
    """
    signup = show_and_sell_models.read_signup(event_id, slot_id, profile_id)
    if signup is None:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell signup not found")
    slot_row = show_and_sell_models.load_slot_or_not_found(event_id, slot_id)
    return dict(show_and_sell_models.signup_summary_payload(signup, slot_row))


def _signup_scout_for_show_and_sell_slot(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Take one Scout's place in one slot (§3.4.1, SIGN-M-01).

    Sequence §3's aggregate commit, in one plan: the signup row, its cross-campaign
    commitment projection, the slot's active counter, the Scout's commitment guard, and the
    event version. The event version moving is not decoration — it is what stops
    finalization from approving a work and sale set measured against a signup that was not
    there when the Kernel opened the preview, and it is the serialization point every other
    write on this event shares.

    Order of the guards, and why:

    - Identity and roster before anything else, so a caller with no standing here never
      learns which slots exist (AUTH-U, AUTH-P-02).
    - Replay second, and before the state rule below: the attempt that completed already
      moved the slot counter and the event version, so a retry that re-ran those guards
      would answer ``CONFLICT`` about a request it finished.
    - The signup window third: only a ``SCHEDULED`` event takes places, and
      :func:`show_and_sell_models.require_signup_window` is the same state rule §3.3 puts
      on the slot board.
    - Duplicate, capacity, overlap and the finalization budget before anything is staged, so
      a refusal writes nothing at all.

    The plan pins four numbers to what this request read: the membership row's version and
    ``status = ACTIVE`` (a §1.4.3 removal that lands after the eligibility read fails the
    plan rather than committing a place for a Scout who left the roster — SIGN-M-01-03), the
    slot's version and its counter together (a version alone would let a racing signup be
    counted away, AC-13), the guard version (the only condition that reaches across events
    for one Scout), and the event version.
    """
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

    # After replay, for the reason the slot path names: the attempt that completed moved the
    # slot counter and the event version, and an event that started since then must still be
    # answered with the signup it already granted.
    show_and_sell_models.require_signup_window(event_row)
    slot_row = show_and_sell_models.load_slot_or_not_found(event_id, slot_id)
    existing = show_and_sell_models.read_signup(event_id, slot_id, profile_id)
    _refuse_existing_signup(event_row, slot_id, profile_id, existing)
    _refuse_signup_capacity(slot_row)
    # The guard is read BEFORE the commitment snapshot, and that order is the whole
    # serialization argument, not a style point. A competing signup for one Scout can land at
    # one Show & Sell while this one is being decided at another, and no event-version
    # condition can see it because the two plans condition on two different events. The pin
    # catches it only if it was taken before the set it protects: a competing commit that
    # lands before the guard read shows up in the snapshot taken after it, so the overlap
    # guard refuses; one that lands after bumps the guard past the pinned version, so the
    # write condition refuses. Read the guard after the snapshot and the middle case is
    # invisible — this request validates against a set that never held the other place, pins
    # the version the other plan just wrote, and both ACTIVE overlapping commitments stand
    # (AC-14).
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
        # The Scout's first place anywhere: the guard is written by the first signup
        # (§5.13), and the conditional insert is what makes two first-ever signups settle
        # on one guard instead of two writers each believing their own version serialized.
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
    runner.execute(
        keys,
        plan,
        operation=SIGNUP_SCOUT_FIELD,
        fingerprint=fingerprint,
        result_id=slot_id,
        load_result=lambda stored: _load_signup_answer(event_id, slot_id, profile_id),
        result_payload=build_result,
    )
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
    """Release one Scout's place (§3.4.2, SIGN-M-02).

    The state matrix is role-shaped, and :func:`show_and_sell_models.require_signup_cancellable`
    owns it: while the event is ``SCHEDULED`` the Scout may give the place back, and from
    the start onwards only the event's Kernel may correct the record, because after the
    shift ran the row is evidence about work rather than a place to release. ``CANCELLED``
    and ``FINALIZED`` are refused outright — the first already released its signups, and the
    second approved credit over them, so the only way to change what was approved is §5's
    reopen.

    Cancellation deliberately asks nothing about the roster (EVT-M-04's historical cleanup,
    SIGN-M-03): a Scout removed from membership still has a place to give back, and a
    Kernel correcting an old event's records must not be blocked by a Scout who is no longer
    on the roster. Nothing is deleted: the signup row and its commitment projection both go
    ``CANCELLED`` and keep their audit (§9.3), while the slot's counter decrements and the
    guard and event version move — the same aggregate the signup wrote, released whole.

    The commitment's version is written to the number its signup moves to, because §5.13
    defines the two as matching, and the write is still conditioned on the commitment's own
    read version. A signup whose projection is already missing releases the signup anyway:
    there is nothing at that interval to release, §3.1.4's event cancellation releases only
    the commitments it finds, and refusing here would strand a Scout who is trying to give
    a place back.
    """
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

    # After replay for the reason the slot path names: the completed attempt moved this
    # signup's own version and the event's, and an event that finalized since then must still
    # be answered with the cancellation it already granted.
    _require_read_version(signup_row, expected_signup_version, noun="signup")
    show_and_sell_models.require_signup_cancellable(event_row, admin=is_admin)
    if str(signup_row.get(show_and_sell_models.STATUS_ATTRIBUTE) or "") == show_and_sell_models.SIGNUP_CANCELLED:
        raise AppError(
            ErrorCode.CONFLICT,
            "This signup is already cancelled; a cancelled place stays history.",
            details={"subcode": "SIGNUP_STATE", "slotId": slot_id, "profileId": profile_id},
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
    runner.execute(
        keys,
        plan,
        operation=CANCEL_SIGNUP_FIELD,
        fingerprint=fingerprint,
        result_id=slot_id,
        load_result=lambda stored: _load_signup_answer(event_id, slot_id, profile_id),
        result_payload=build_result,
    )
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


def _work_rows(payload: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """The confirmed work rows this batch carries, normalized and refused if not unique (§3.4.3).

    Uniqueness of ``(slotId, profileId)`` is a request-shape rule, not a data rule: the key
    already guarantees one signup per pair, so two rows naming the same pair are two
    different answers about one row's minutes, and which of them wins would depend on the
    order the caller happened to send them in. Batch size is §3.4.3's 1-100, the smaller of
    the two ceilings that bound this mutation's plan.
    """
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
            "profileId": show_and_sell_models.normalize_event_id(
                entry.get("profileId"), show_and_sell_models.PROFILE_ID_ATTRIBUTE
            ),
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


def _work_row_targets(
    event_row: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]
) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """``(row, signup row)`` for each work row, refused against the rows that own it (§3.4.3).

    The minutes ceiling is the slot's own stored duration, computed from the interval rather
    than assumed: a slot may run 90, 120 or 180 minutes (SSE-03), and confirming more hours
    than the shift existed for is not a Kernel mis-remembering, it is a record finalization
    will pay credit against. The signup must exist, because §3.4.3 confirms work someone
    actually did in a place someone held — and it is read once here and conditioned on there,
    so the version the plan pins is the version this request validated.
    """
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    targets: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    for row in rows:
        slot_row = show_and_sell_models.load_slot_or_not_found(event_id, str(row["slotId"]))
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
                    "slotId": str(row["slotId"]),
                    "actualMinutes": minutes,
                    "slotDurationMinutes": duration,
                },
            )
        signup = show_and_sell_models.read_signup(event_id, str(row["slotId"]), str(row["profileId"]))
        if signup is None:
            raise AppError(
                ErrorCode.NOT_FOUND, "This Scout has no signup for this slot, so there is no work here to confirm."
            )
        targets.append(({**row}, {**signup}))
    return targets


def _work_preview(event_row: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """The pending work picture after this batch, computed and never approved (§3.4.3).

    The preview is the same arithmetic the preflight below refuses on, run over the rows as
    this batch leaves them: a Kernel who sees a budget number in the answer can trust it is
    the number the next write was checked against. ``minimumFinalizationActions`` is a
    lower bound on the next approval and the admission budget for the event's whole life —
    it reserves the version row and per-credit supersedes a reopen would owe — and the
    answer says nothing about credit: approving credit is finalization's decision, not this
    read's.
    """
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    batch = {(str(row["slotId"]), str(row["profileId"])): int(row["actualMinutes"]) for row in rows}
    total_minutes = 0
    confirmed_rows = 0
    scouts: set[str] = set()
    for signup in show_and_sell_models.active_signups(event_id):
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
        # The row this preview was computed against, already at the version this batch leaves
        # the event at: the caller's next read names the number it must send back.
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


def _refuse_work_budget(event_row: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> None:
    """Refuse a confirmation this event could no longer finalize inside one transaction (§8.10).

    The budget is the reason ``actualMinutes = 0`` is a real operation rather than a no-op:
    clearing a row takes a work snapshot out of finalization's write set, so a Kernel who is
    refused for budget has a lever they can pull on the same screen. Same estimate, same
    subcode, same remedy as §3.2's assignment guard, because a Kernel refused for this
    reason has to know which number moved.
    """
    preview = _work_preview(event_row, rows)
    _require_event_finalization_feasible(
        event_row,
        len(show_and_sell_models.event_allocations(event_row)),
        confirmed_work_rows=int(preview["confirmedWorkRows"]),
        participating_scouts=int(preview["confirmedParticipants"]),
    )


def _work_answer(event_id: str, rows: Sequence[Mapping[str, Any]], event_row: Mapping[str, Any]) -> Dict[str, Any]:
    """Rebuild the confirmation answer: the administrative rows it wrote, and the preview."""
    items = []
    for row in rows:
        signup = show_and_sell_models.read_signup(event_id, str(row["slotId"]), str(row["profileId"]))
        if signup is None:  # pragma: no cover - the rows were read back after a commit that wrote them
            raise AppError(ErrorCode.NOT_FOUND, "Show & Sell signup not found")
        items.append(show_and_sell_models.signup_admin_payload(signup))
    return {"work": items, "preview": _work_preview(event_row, rows)}


def _confirm_show_and_sell_work(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Confirm or clear the work a Kernel saw (§3.4.3, SIGN-M-03).

    Unit Admin only: the minutes are what the Kernel watched, and the confirmation audit
    names them, so a Scout cannot confirm their own work (AUTH-U). The state window is
    ``ACTIVE``/``ENDED``/``REOPENED`` — a ``SCHEDULED`` event has produced nothing to
    confirm, and a ``CANCELLED`` or ``FINALIZED`` one is closed over the signup set it
    already accounted for; a reopened event is back in the window precisely because the
    correction is what reopening is for.

    One batch is one atomic save. Each row conditions on the signup's own version, and the
    whole batch conditions on the event version, so a cancellation, a second confirmation,
    or another Kernel's overlapping save fails the plan rather than interleaving with it —
    and a signup whose confirmation raced a cancellation is refused by the write condition
    on the row itself, not by a read that could have gone stale between the two.
    """
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    event_id = _resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    expected_event_version = _expected_version(payload)
    rows = _work_rows(payload)

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    unit_auth.require_unit_admin(caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]))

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

    # After replay, for the reason the slot path names plus one of its own: the state window
    # closes when a later workflow finalizes or cancels the event, and §8.9 requires the
    # identical retry of a confirmation that already committed to answer the result it already
    # returned. A guard about whether a NEW confirmation is allowed cannot be allowed to
    # reject a save the caller was already given — that retry would claim the work was never
    # confirmed on an event whose credit already counts it.
    show_and_sell_models.require_work_confirmable(event_row)
    _require_read_version(event_row, expected_event_version)
    targets = _work_row_targets(event_row, rows)
    _refuse_work_budget(event_row, rows)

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
        # Not §3.3's slot-board bump: that one pins the stored state to SCHEDULED, and the
        # whole point of confirming work is that the event has already started.
        *show_and_sell_models.signup_correction_event_version_action(
            show_and_sell_id=event_id,
            expected_version=expected_event_version,
            updated_at=now_iso,
        )
    )

    answer_event_row = dict(event_row)
    answer_event_row[show_and_sell_models.VERSION_ATTRIBUTE] = expected_event_version + 1
    build_result = _once(lambda: _work_answer(event_id, rows, answer_event_row))
    runner.execute(
        keys,
        plan,
        operation=CONFIRM_WORK_FIELD,
        fingerprint=fingerprint,
        result_id=event_id,
        load_result=lambda stored: _work_answer(event_id, rows, answer_event_row),
        result_payload=build_result,
    )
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
    """One event's signup board, with the full work and actor audit (§3.4.4, EVT-Q-05).

    Unit Admin for the event's Unit, and nothing is filtered out by default: §5.13 keeps a
    cancelled signup as the history of who held the place, and the board a Kernel reads to
    correct a record has to show the places that were given back as well as the ones that
    are held. ``status`` is a presentation filter, and the cursor is pinned to it so a page
    token from the ACTIVE board cannot be replayed against the full history (PAGE-01).

    The actor fields live here and only here: SEC-04 keeps ``signedUpByAccountId`` and
    ``confirmedByAccountId`` off the participant projections, which is why
    :func:`show_and_sell_models.signup_admin_payload` and
    :func:`show_and_sell_models.signup_summary_payload` are two functions rather than one
    with a flag.
    """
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
    """One event's sales, raw and paginated (§4.5.2, PAGE-01).

    The rows are the report: every buyer, line, payment snapshot and revision the
    administrative screen needs is on each row, and no total is computed here for the
    same reason the We Owe list computes none — the browser adds up every page it
    fetched, and a second copy of that arithmetic in the server is a second answer that
    can disagree. ``status`` is a presentation filter and the cursor is pinned to it, so a
    page token from the ACTIVE list cannot be replayed against the history (PAGE-01).
    The list is never a participant projection: a sale carries buyer and payment
    snapshots, and those are administrative facts (SEC-04, §5.14).
    """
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
    """The admin preview entrypoint: guard the event, then answer §5.1.2's picture."""
    return _finalization_preview_for_row(_event_admin_guard(event, caller_id))


def _finalization_preview_for_row(event_row: Dict[str, Any], *, with_returns: bool = True) -> Dict[str, Any]:
    """The whole pending finalization picture — computed, never approved (§5.1.2).

    One answer over the whole event (SPLIT-02): the pool is every ACTIVE sale's total,
    which already contains each We Owe line — SPLIT-05 counts those sales exactly once,
    so obligations are never added to the pool a second time. Base shares are the
    round-down floor of exact integer arithmetic and the residue stays visible as
    unassigned cents (SPLIT-10); the event's rounding draft rides onto the participant
    rows and shrinks the *assigned* remainder, but never the reported unassigned
    cents, because §5.1.3 bounds a draft against the split's residue, not against what
    an earlier draft already took. Expected returns come from the event's own OPEN
    allocations read through ``productIds`` (SEC-06: the index is display, not truth),
    and expected cash is decided by the snapshotted ``methodCode`` alone (CASH-01) —
    never by parsing an Other note for the word "cash".

    The preview writes nothing (EVT-Q-06-02): no finalization row, no credit, no
    total, no inventory movement, and the event version does not move — approving any
    of it is ``finalizeShowAndSell`` (§5.2), whose transaction the preview exists to
    describe. A FINALIZED event refuses rather than answers: its credit is approved,
    and a second, computed answer beside the approved one is exactly the disagreement
    SPLIT-06 forbids; an approved picture is read from the finalization rows
    themselves. A CANCELLED event has no pool to split and refuses too.

    ``issues`` are the named blockers to approval, not an error: an in-progress event
    may be previewed, but finalization waits for the clock (``EVENT_NOT_ENDED``); a
    pool with nobody confirmed cannot be split (``NO_CONFIRMED_WORK``); leftover cents
    must all be assigned before approval (``ROUNDING_CENTS_UNASSIGNED``, SPLIT-10);
    and a stored draft that went stale — an ineligible name (``ROUNDING_PARTICIPANT_
    INELIGIBLE``) or an over-sum (``ROUNDING_OVERSUM``) — is reported rather than
    silently trimmed, because a preview that hides a broken draft promises an
    approval that will then be refused; and on a reopened event, a product whose sales
    outgrew the target the Kernel saved is reported (``RETURN_TARGET_BELOW_SALES``) with
    the other products' counts still answered, because the screen that found the shortage
    is the screen that can raise the target (§5.11). Approval itself still refuses — it
    calls the same targets and raises there (§5.2).
    """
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

    # One entry per Scout, minutes summed across slots (SPLIT-03), and the residue
    # stays visible as unassigned cents (SPLIT-10).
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
    """Refuse the two states a computed answer must not contradict; return the rest."""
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


def _preview_eligible_work(event_id: str) -> Tuple[Dict[str, int], Dict[str, str]]:
    """One entry per Scout, minutes summed across slots: SPLIT-03's equal share is per
    Scout regardless of which slots they worked, and a cancelled signup or an
    un-confirmed row (zero minutes) is not eligible work.
    """
    minutes_by_profile: Dict[str, int] = {}
    campaign_by_profile: Dict[str, str] = {}
    for row in show_and_sell_models.event_signup_rows(event_id):
        if str(row.get(show_and_sell_models.STATUS_ATTRIBUTE)) != show_and_sell_models.SIGNUP_ACTIVE:
            continue
        minutes = int(row.get(show_and_sell_models.ACTUAL_MINUTES_ATTRIBUTE) or 0)
        if minutes < 1:
            continue
        profile = str(row[show_and_sell_models.PROFILE_ID_ATTRIBUTE])
        minutes_by_profile[profile] = minutes_by_profile.get(profile, 0) + minutes
        campaign_by_profile.setdefault(profile, str(row[show_and_sell_models.CAMPAIGN_ID_ATTRIBUTE]))
    return minutes_by_profile, campaign_by_profile


def _preview_base_allocations(
    shares: Dict[str, int],
    campaign_by_profile: Dict[str, str],
    minutes_by_profile: Dict[str, int],
    draft: Dict[str, int],
) -> Tuple[List[Dict[str, Any]], int]:
    """The per-Scout answer rows plus the cents a stored draft already assigns."""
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
    """The named blockers to approval, ordered — reported, never silently trimmed."""
    issues: List[Dict[str, Any]] = list(return_issues)
    if state not in (show_and_sell_models.STATUS_ENDED, show_and_sell_models.STATUS_REOPENED):
        issues.append(
            {
                "code": "EVENT_NOT_ENDED",
                "field": "status",
                "message": "the event has not reached its endAt yet; finalization waits for the clock",
            }
        )
    if whole_pool > 0 and not shares:
        issues.append(
            {
                "code": "NO_CONFIRMED_WORK",
                "field": "work",
                "message": "the pool has cents but no confirmed participant to award them to (SPLIT-03)",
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
                "message": "every leftover cent must be assigned before approval (SPLIT-10)",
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
    """The return counts approval will demand, plus whatever it cannot answer yet.

    The answer is ``(lines, blockers)``, and a blocked product is named as a blocker
    rather than raised: a picture that refuses outright hides the pool, the shares and
    the cash the Kernel needs in order to fix it, and it makes the settlement readable by
    anyone who merely asks what the event looks like. ``with_returns=False`` skips the
    settlement entirely — the participant pending read needs the shares, not the boxes,
    and running admin settlement there would put admin inventory facts in front of a Scout
    who never asked for them (§5.4.4, DATA-Q-04A).

    A preview whose return lines do not match what ``finalizeShowAndSell`` will require
    is a form that cannot be filled in: the Kernel counts the products the preview names,
    sends exactly those, and is refused ``RETURN_INPUT_INCOMPLETE`` for the ones the
    preview never mentioned. So the two answer through the same rules.

    - **An in-progress or ended event** answers from its OPEN allocations — the only rows
      a first approval releases, read through ``productIds`` rather than the index
      (SEC-06).
    - **A reopened event** answers for *every* product of the new version, because a
      re-approval demands a count for each of them (§8.7). Its allocation rows are
      already ``RELEASED``, the target a product holds is the draft target saved while
      the event was open again, and the quantity that sold lives in the sale rows this
      version approves, not in the allocation row the retired version settled. A product
      that joined while reopened has no allocation row at all, and it still needs a box
      count.
    """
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
    """One return line per product of the new version, on the targets that version publishes.

    The same ``_re_finalization_targets`` the plan calls, so the numbers the Kernel sees
    before approving are the numbers the plan settles with afterwards — and a sale set that
    outgrows a product's published target is reported as the blocker approval will refuse on,
    with the rest of the picture still answered. The refusal stays a refusal where it belongs:
    ``finalizeShowAndSell`` calls the same targets and raises there (§5.2), so the preview
    cannot describe an approval the books will not take.
    """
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
    """The one product approval cannot settle yet, as a named blocker on the picture.

    The sentence is approval's own — the Kernel who has to fix it needs to know which
    product is short and by what — attached to ``returnLines`` and to that product, and
    kept out of every read that is not the admin's (§5.11). The other products still get
    their counts: a picture that hides the whole form over one short product cannot be
    corrected from the screen that found the problem.
    """
    return {
        "code": "RETURN_TARGET_BELOW_SALES",
        "field": "returnLines",
        "message": f"{shortage.message}; raise the allocation target or correct the sale before approval",
        "productId": product_id,
    }


def _update_rounding_draft(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Store the Kernel's rounding draft and answer the fresh preview (§5.1.3, FIN-M-01).

    The draft is the Kernel's answer to the residue SPLIT-10 leaves visible: a map
    from an eligible confirmed participant to whole cents, written onto the event row
    as ``roundingDraftByProfileId`` and nothing else — no credit, no total, no
    movement. It is a draft by name and by effect: only ``finalizeShowAndSell`` turns
    these numbers into Scout credit, so a draft that assigns too little stays legal
    (finalization is what demands every cent assigned), while a draft that names an
    ineligible or duplicated participant, sends negative cents, or assigns more than
    the split left unassigned is refused whole (§7.2).

    Eligibility and the ceiling are recomputed live from the same rows the preview
    reads — active sales, confirmed signups, the split itself — never trusted from
    anything the caller sends. That is why the mutation returns the whole preview:
    the Kernel sees the ceiling move under their own draft, an edit made while a sale
    was being entered cannot spend cents that no longer exist, and the answer shown
    is the answer the next preview will repeat.

    The state matrix is §3.5's editable set — scheduled, running, ended, reopened —
    so a draft is writable before approval and again after a §5.3 reopening, and a
    finalized or cancelled event refuses before anything is read past the guard.
    ``version.expectedVersion`` conditions the single write: two Kernels drafting
    concurrently resolve on the event row itself, the loser retries against the
    preview this mutation returns, and no merge of two partial drafts is attempted —
    a draft is one complete answer, and the duplicate-entry refusal (one participant
    cannot appear twice) is the same reason spelled out for one request.
    """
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
    draft = show_and_sell_finalization_models.normalize_rounding_assignments([dict(entry) for entry in raw_assignments])

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    unit_auth.require_unit_admin(caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]))

    runner = IdempotentMutationRunner()
    keys = _show_and_sell_marker(
        caller_id=caller_id, operation=UPDATE_ROUNDING_DRAFT_FIELD, scope=event_id, idempotency_key=key
    )
    replayed = _replay(runner, keys, fingerprint, UPDATE_ROUNDING_DRAFT_FIELD, _rounding_draft_answer)
    if replayed is not None:
        return replayed

    # After replay for the reason _update_show_and_sell names: the first attempt's own
    # write moved the version, so a retry that re-ran this would answer CONFLICT about
    # a request it already completed.
    _require_read_version(event_row, expected_version)
    show_and_sell_models.require_editable(event_row)

    # The ceiling and the eligible set come from the live rows, computed exactly as
    # the preview computes them — one dialect for the arithmetic, so a draft can
    # never be legal against one answer and illegal against the next.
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
    runner.execute(
        keys,
        plan,
        operation=UPDATE_ROUNDING_DRAFT_FIELD,
        fingerprint=fingerprint,
        result_id=event_id,
        load_result=_rounding_draft_answer,
        result_payload=build_result,
    )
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
    """The mutation's answer: the preview as the stored rows now read.

    Shared by the commit, the replay, and the marker's result loader, so the answer
    a retry receives is the answer the next preview would give — never a snapshot of
    what some other writer has since changed.
    """
    return _finalization_preview_for_row(dict(show_and_sell_models.load_show_and_sell_or_not_found(event_id)))


def _parse_return_answers(raw_returns: Any) -> Dict[str, Tuple[int, Optional[str]]]:
    """One actual count per allocated product; a duplicate is a refusal, not a merge."""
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
    """The counted cash and its two explanations; the arithmetic is recomputed here."""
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
    """The unassigned-cent assignments, in the draft's own dialect."""
    if not isinstance(raw_assignments, list) or not all(isinstance(entry, Mapping) for entry in raw_assignments):
        raise AppError(
            ErrorCode.INVALID_INPUT, "roundingAssignments is required and must be a list of {profileId, cents}"
        )
    return dict(
        show_and_sell_finalization_models.normalize_rounding_assignments([dict(entry) for entry in raw_assignments])
    )


def _finalization_input(
    payload: Mapping[str, Any], calculated_cash: int
) -> Tuple[Dict[str, Tuple[int, Optional[str]]], Dict[str, Any], Dict[str, int]]:
    """The three complete answers an approval must carry, normalized before any read."""
    return (
        _parse_return_answers(payload.get("returns")),
        _parse_cash_answer(payload.get("cash"), calculated_cash),
        _parse_rounding_answer(payload.get("roundingAssignments")),
    )


def _version_check(
    table_name: str, key: Mapping[str, str], expected_version: int, attribute: str = "version"
) -> Tuple[str, Dict[str, Any]]:
    """One source row's version guard, staged beside the writes it authorizes.

    First finalization reads sales, signups and open We Owe obligations as inputs and
    copies them into immutable rows. Without a condition on each source, a sale or
    confirmed minute that changed during the read would be frozen at a version that
    no longer describes it — the source version is part of the snapshot's meaning.
    """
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
    """Insert one immutable finalization row; a collision cancels the whole plan."""
    return (
        "Put",
        {
            "TableName": table_name,
            "Item": show_and_sell_models.wire_item(row),
            "ConditionExpression": "attribute_not_exists(#pk) AND attribute_not_exists(#sk)",
            "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def _finalization_event_action(
    event_id: str, expected_version: int, finalization_id: str, caller_id: str, now_iso: str
) -> Tuple[str, Dict[str, Any]]:
    """Publish the approval pointer and the FINALIZED state in the event's own write.

    This is the single finalization write owner: no other resolver writes
    ``approvedFinalizationId``, ``latestFinalizationId`` or a FINALIZED status.
    The version condition serializes two approving Kernels on the event row, so the
    loser's whole plan cancels rather than appending a second approved version. The
    write also removes ``draftAllocationByProductId``: an allocation draft is an input
    to the version being approved, and a target left on the event would be re-applied —
    and would silently re-cap — by the next reopen of an already published version.
    """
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
    """The event as the committed plan leaves it, for the answer and marker payload."""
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
    """The approved credit set, built once for both publication and validation."""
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
    """One ledger record for a returned remainder: release alone, or release plus variance."""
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
) -> Tuple[List[Dict[str, Any]], Dict[str, Tuple[Optional[Dict[str, Any]], int]]]:
    """Every product's return line, movement and balance target, computed once.

    The allocation's remaining quantity becomes RELEASED on approval and the physical
    variance is the only stock effect (FIN-03/04): a missing box lowers stock, an extra
    one raises it, and neither a sale nor a Scout cent moves with it. Every release
    writes one ledger movement: a matched return uses EVENT_RELEASE for the assigned
    delta alone, while a variance uses EVENT_RETURN_RECONCILE for both deltas. A
    variance must carry a reason, which the immutable return-line builder enforces
    together with its linked movement id.
    """
    fm = show_and_sell_finalization_models
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    product_ids = show_and_sell_models.normalize_product_ids(event_row.get(show_and_sell_models.PRODUCT_IDS_ATTRIBUTE))
    sections = inventory_models.campaign_product_sections(campaign_id, product_ids)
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
            # A matched return has no stock adjustment to link; its release is
            # still audited, as an EVENT_RELEASE movement instead of a reconcile.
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
    """Classify other events' open allocations as earlier stock claims or later claims.

    A finalized or cancelled competitor has already had its allocation released by its
    own workflow, so it is skipped. Every surviving competitor's event row is read —
    its version is guarded in the transaction — and the earlier ones' remainders are
    removed from the sellable stock the later ones may claim.
    """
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
    """Consume the remaining stock in start-time order, emitting one movement per cut."""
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
                # The warning is a fact of this approval, not a live position
                # that a later edit could rewrite before the response is built.
                "currentStockQty": stock_after_return[product_id],
                "eventRow": entry["eventRow"],
            }
        )
    return reductions


def _sellable_stock_deltas(stock_deltas: Mapping[str, int], reservation_releases: Mapping[str, int]) -> Dict[str, int]:
    """What each product's change adds to the stock a later event may claim (§5.3.3, §8.7).

    A We Owe reservation this approval releases is stock the reopened event returns, and
    a competing later event is served from that larger pool. The balance row still shows
    the old reservation when the later claims are planned — the release is a write of
    this same transaction — so the release is added to the physical delta here rather
    than left for the balance read that already happened.
    """
    return {product_id: delta + reservation_releases.get(product_id, 0) for product_id, delta in stock_deltas.items()}


def _later_reduction_plans(
    event_row: Mapping[str, Any],
    balances: Mapping[str, Tuple[Optional[Dict[str, Any]], int]],
    sellable_deltas: Mapping[str, int],
    finalization_id: str,
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """Later open allocations, reduced by earlier-event priority in start-time order.

    The sellable stock is the POST-reconciliation one: actual returns are counted
    before any later claim is served, so a shortage cuts a later allocation further
    and an overage lets it keep more. The reads cover every open allocation of the
    touched products, so a concurrent change to any competing event's version
    cancels the whole approval instead of letting one Kernel reduce a stock picture
    another Kernel just changed.

    ``sellable_deltas`` is what this version leaves sellable per product: the net
    physical effect of the first approval or re-finalization (§8.7) PLUS the We Owe
    reservation it frees. A correction that cancels an obligation hands those units
    back to the Unit in the same transaction, so a later event must be served from
    that larger pool, not from the smaller number the physical delta alone describes.
    Each surviving later claim is cut only down to that remaining pool; an overage a
    Kernel saved with a warning is not credited back as stock the re-approval already
    paid for.
    """
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    sections = inventory_models.campaign_product_sections(campaign_id, list(balances))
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
    """The version a reopened event must retire before a new one is published (§8.7).

    A reopen leaves ``latestFinalizationId`` pointing at the version it suspended and
    clears only the approved pointer, so this read is the whole lookup. Anything else —
    no pointer, a version a concurrent approval already retired — means this request
    read a state with no version left to supersede, and publishing anyway would put a
    second APPROVED version beside one and pay the same work twice.
    """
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
    """Immediate quantity per product across the sale set this version approves.

    A reopened event's sales never touched ``soldQty`` (§8.6): the draft corrections
    wrote the sale rows and nothing else. So the approved sale set, not the allocation
    row, is where the new version's sold quantity lives.
    """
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
    """What the new version allocates and expects to hand back for one product (§8.7).

    A product the event already held carries a target, and the approval publishes the
    target the drafts saved for it — or the released row's own target when the drafts
    never answered. A positive target is a CAP: an approval may not sell past what the
    event holds, so a corrected sale set that outgrows the saved target is refused and
    the Kernel raises the target or corrects the sale (§5.11). Zero is the documented
    release answer (§5.8, `allocatedQty`): it releases the unsold remainder and keeps
    exactly the quantity the event already sold, so it never takes stock back from a
    sale. It is not an assignment of new stock, either: draft sales that push the total
    past the published target need that target raised first, or the approval refuses.
    A product that only joined while the event was reopened has no allocation row at
    all, and §8.6 seeds its draft entry at zero: that zero is again the absence of a
    target, so its allocation is what its own draft sales sold.
    """
    draft = draft_targets.get(product_id)
    if allocation is not None:
        row_target = int(allocation[inventory_models.ALLOCATED_QTY])
        if draft is None:
            allocated = row_target
        elif int(draft) == 0:
            allocated = sold
            if sold > row_target:
                # Releasing the remainder must not quietly assign new stock to draft
                # sales the published target never covered (§5.8 + §5.11).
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
    """The version's one stock record for one product, or ``None`` when nothing moved.

    The shortage is refused here rather than on the §4.1 floor at commit time, so the
    Kernel who has to reconcile stock is told which product is short. The floor counts
    the reservation this same approval frees and subtracts the open allocations of
    surviving earlier events: a correction that cancels a We Owe quantity hands back
    the units that quantity was holding, while stock an earlier event still holds is
    not available to this approval. A version whose deltas are both zero writes no
    movement at all: the ledger then says what it means, which is that this approval
    changed nothing.

    ``balance_version`` is the version the balance write of this transaction produces —
    the version after the update, or ``1`` for the row this approval creates — or ``None``
    when this product's balance is only checked, never written. A movement naming a
    version no balance row ever held would break the audit walk the schema promises.
    """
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
    """Is this version's stock move a FIN-03 adjustment, and which balance version names it?

    The stock-only adjustment is classified against the retired version's own return
    baseline (FIN-03): this version's variance moves stock, OR the count it corrects
    undoes a variance that version recorded. Either way the return line that explains
    the move carries its reason and the id of the one net adjustment beside it. A
    version that neither varies nor reverses one is informational and claims no link.

    The balance write this product gets decides the version the movement names: an
    update produces the next one, a first row produces 1, and a bare version check —
    the case where neither the stock nor the reservation moves — produces none.
    """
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
    """One product's new-version allocation target, return line and net adjustment (§8.7).

    The unit of a re-finalization is the *change* between what the suspended version
    settled and what this one settles, measured against that version's own return line:

    ``physical = (actual - allocated) - (previousActual - previousAllocated)``
    ``assigned =  previousExpected - expected``

    Every term comes from a stored row, so an unchanged re-approval computes zero on
    both sides and leaves the balance at the version this request read. A product with
    no prior line has a previous effect of exactly zero, which is what makes its whole
    effect new without counting the boxes the first version already sold twice.

    The return line states this version's own arithmetic. A variance that nets to a
    real stock change is a stock-only adjustment (FIN-03): the line then carries its
    reason and the movement id, so the audit trail can walk from the number to the
    movement that made it true. A variance that nets to zero is informational, because
    the stock consequence lives in the net adjustment beside it, never in a second row.
    The retired version's variance counts too: a re-count that reverses a variance that
    version recorded moves stock back with this version's own variance at zero.
    """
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
            assigned_delta=previous_expected - expected,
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
) -> Tuple[List[Dict[str, Any]], Dict[str, Tuple[Optional[Dict[str, Any]], int]]]:
    """Every product of the new version, planned against the version it replaces (§8.7).

    The suspended version's return lines are its own settlement, read once and keyed by
    product: they are the baseline every delta is measured from, and the only record of
    what the retired version said about a product that has since joined the event.
    ``reservation_releases`` comes from the We Owe reconciliation this same commit makes:
    a product whose reservation is being freed has those units available to its own
    re-finalization delta.
    """
    fm = show_and_sell_finalization_models
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    product_ids = show_and_sell_models.normalize_product_ids(event_row.get(show_and_sell_models.PRODUCT_IDS_ATTRIBUTE))
    baseline = {
        str(line[fm.PRODUCT_ID_ATTRIBUTE]): line
        for line in fm.finalization_return_line_rows(event_id, str(prior_version[fm.FINALIZATION_ID_ATTRIBUTE]))
    }
    sold_by_product = _sold_qty_by_product(active_sales)
    draft_targets = event_row.get(show_and_sell_models.ALLOCATION_DRAFT_ATTRIBUTE) or {}
    releases = dict(reservation_releases)
    sections = inventory_models.campaign_product_sections(campaign_id, product_ids)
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
) -> Tuple[List[Dict[str, Any]], Dict[str, Tuple[Optional[Dict[str, Any]], int]], Dict[str, int], int, Optional[str]]:
    """What this approval does to stock, and which version number it publishes.

    The two approvals differ only in their baseline. A first approval measures every
    product against an allocation that has never been released; a re-approval measures
    it against the settlement of the version the reopen suspended (§8.7). Both answer the
    same three questions — the per-product plans, the balances they read, and the net
    quantity each product leaves the Unit — which is what lets later overlapping
    allocations, totals and warnings be computed by one path instead of two that can
    drift apart. A first approval therefore passes an empty mapping: having no version
    to retire, and no deferred reservation to free, is the whole difference between the
    two baselines.
    """
    if not prior_version:
        plans, balances = _return_plans(event_row, returns, finalization_id, caller_id, idempotency_key, now_iso)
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
    )
    return (
        plans,
        balances,
        {str(entry["productId"]): int(entry["physicalDelta"]) for entry in plans},
        int(prior_version[show_and_sell_finalization_models.VERSION_NUMBER_ATTRIBUTE]) + 1,
        str(prior_version[show_and_sell_finalization_models.FINALIZATION_ID_ATTRIBUTE]),
    )


def _stage_superseded_version(plan: Any, event_id: str, prior_version: Mapping[str, Any], now_iso: str) -> None:
    """Retire the suspended version and every credit it published, in this same transaction.

    Both writes are guarded by the state a reopen alone can write, so two approvals of
    one reopened event cannot both publish: whichever commits first turns the version
    SUPERSEDED and its credits SUPERSEDED, and the other's plan cancels on that. The
    projected totals need no reversal here — the reopen already took the suspended
    credits back, and this transaction adds only the new version's cents.
    """
    fm = show_and_sell_finalization_models
    plan.add(*fm.supersede_finalization_action(prior_version))
    for credit in fm.finalization_credit_rows(event_id, str(prior_version[fm.FINALIZATION_ID_ATTRIBUTE])):
        plan.add(*fm.supersede_credit_action(credit, updated_at=now_iso))


def _re_finalization_obligations(
    event_id: str, active_sales: Sequence[Mapping[str, Any]], now_iso: str
) -> Tuple[List[Tuple[Dict[str, Any], show_and_sell_sale_models.WeOweTarget]], List[Dict[str, Any]], Dict[str, int]]:
    """The We Owe reconciliation a re-finalization commits (§8.6.1 through §8.7).

    A correction or a void made while the event was reopened wrote its new sale row and
    nothing else: the obligations still say what the approved version settled against. So
    each sale's obligations are read against the sale row as it stands now and the same
    target equations run that a live correction uses — an original obligation only ever
    comes down to what its line now owes, a fulfilled quantity is never rewritten, a
    reservation shrinks only by what no longer has anything owed under it, and an added
    We Owe line arrives as its own supplemental obligation instead of a bigger number on
    the old one. A sale voided while reopened is the degenerate case of that same rule:
    every one of its lines now owes zero.

    Nothing is written here. These are targets the approval commits, and the guard that a
    line cannot be taken back below its fulfilled quantity fires before a single action is
    staged, so an impossible correction costs the whole approval rather than half of one.
    """
    corrected_lines = {
        str(sale[show_and_sell_sale_models.SALE_ID_ATTRIBUTE]): cast(
            Sequence[Mapping[str, Any]], sale[show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE]
        )
        for sale in active_sales
    }
    updates: List[Tuple[Dict[str, Any], show_and_sell_sale_models.WeOweTarget]] = []
    created: List[Dict[str, Any]] = []
    releases: Dict[str, int] = {}
    for sale_row in show_and_sell_sale_models.event_sale_rows(event_id):
        sale_id = str(sale_row[show_and_sell_sale_models.SALE_ID_ATTRIBUTE])
        line_items = corrected_lines.get(sale_id, [])
        sale_updates, sale_releases = _correction_obligation_plan(sale_row, line_items)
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
    """Which obligations a version pin guards, and which already carry their own guard.

    An obligation this approval rewrites is written with its read version in the update
    condition; asking for a ``ConditionCheck`` on that item as well is not a second guard,
    it is a transaction DynamoDB refuses, because two actions name one item.
    """
    rewritten = {str(target.we_owe_id) for _row, target in updates}
    return [row for row in obligations if str(row[show_and_sell_sale_models.WE_OWE_ID_ATTRIBUTE]) not in rewritten]


def _re_finalization_balance_writes(
    plan: Any,
    campaign_id: str,
    product_plans: Sequence[Mapping[str, Any]],
    balances: Mapping[str, Tuple[Optional[Dict[str, Any]], int]],
    releases: Mapping[str, int],
    reduced_products: AbstractSet[str],
    now_iso: str,
) -> Dict[str, int]:
    """Move each product's balance by the net stock difference and the reservation it frees.

    §8.7 moves only the net delta: the boxes an earlier version already sold, returned and
    released are not moved again. A reservation a draft correction cancelled is the other
    half of the same write — the units it held in ``soldInPossessionQty`` come back to the
    Kernel exactly once, in the one balance write this transaction makes for that product.
    A product that joins the event with no Unit stock row yet gets one, created by the
    same conditional first-write path a receipt uses, so a positive adjustment reaches
    the ledger AND the balance rather than only one of them. A negative adjustment for
    such a product was already refused upstream: there is nothing on the shelf to take.
    A product whose deltas are both zero still takes a version-only bump when this
    approval reduced one of its later claims: the reduction's ``inventoryVersion`` then
    names a version the balance actually holds, and a position reader sees the derived
    ``assignedOpenQty`` move. Any other product leaves its balance at the version this
    request read, pinned as a condition so the answer still describes the stock picture
    it was computed from.
    """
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
            plan.add(
                *inventory_models.put_inventory_balance_action(
                    inventory_models.build_inventory_balance_item(
                        unit_campaign_id=campaign_id,
                        product_id=product_id,
                        kernel_physical_qty=delta,
                        now_iso=now_iso,
                    )
                )
            )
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
) -> Dict[str, int]:
    """Write the new version's allocation targets, return lines and net stock adjustment.

    The allocation rows carry this version's own sold/returned/expected targets, the return
    line states its own arithmetic, and only the net difference touches a balance
    (:func:`_re_finalization_balance_writes`). A product with no allocation row is a draft
    correction's new product: it joins the table already ``RELEASED``, because the version
    that first acknowledges it is this one. The balance versions this staged are returned:
    the reservation releases that belong to a corrected We Owe obligation are written
    against the version this transaction is producing, not the one it read.
    """
    for entry in product_plans:
        allocation = entry["allocation"]
        if allocation is None:
            plan.add(*_put_new_row(tables.inventory.table_name, entry["allocationRow"]))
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
        plan.add(*_put_new_row(tables.show_and_sells.table_name, entry["line"]))
        if entry["movement"] is not None:
            plan.add(*inventory_models.put_inventory_movement_action(entry["movement"]))
    return _re_finalization_balance_writes(
        plan, campaign_id, product_plans, balances, releases, reduced_products, now_iso
    )


def _finalization_warnings(reductions: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """The earlier-event-priority warnings, in the order the reductions were applied.

    Every number comes from the reduction this approval committed, not from a
    position read afterwards: a later edit to the reduced event must not rewrite
    what this finalization told its caller.
    """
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
    """The committed result, from this approval's plan or the frozen version row.

    The first caller has the exact rows it wrote and the warnings it computed, so
    an eventually consistent replica can never cost it its own credits or warnings.
    The marker back-fill stores that same answer, and a replay returns it verbatim.
    Only a marker whose payload back-fill never happened falls back to the version,
    whose warning facts were committed with it and cannot be rewritten by a later
    assignment edit or sale.
    """
    fm = show_and_sell_finalization_models
    if committed is None:
        event_row = dict(show_and_sell_models.load_show_and_sell_or_not_found(event_id))
        row = fm.read_finalization(event_id, finalization_id)
        if row is None:  # pragma: no cover - the marker only exists after the row committed
            raise AppError(ErrorCode.INTERNAL_ERROR, "the approved finalization is missing after its commit")
        credits = fm.finalization_credit_rows(event_id, finalization_id)
        warnings = [dict(entry) for entry in row.get(fm.WARNINGS_ATTRIBUTE) or []]
    else:
        event_row = dict(committed["eventRow"])
        row = dict(committed["finalization"])
        credits = list(committed["credits"])
        warnings = [dict(entry) for entry in committed["warnings"]]
    product_ids = show_and_sell_models.normalize_product_ids(event_row.get(show_and_sell_models.PRODUCT_IDS_ATTRIBUTE))
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    sections = inventory_models.campaign_product_sections(campaign_id, product_ids)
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
    """Fill the version number into credit rows a marker written before the field never carried.

    ``ScoutSalesAllocation.versionNumber`` arrived after the first approvals committed, and a
    completed marker stores the first answer verbatim — replaying that text is the whole
    idempotency contract (§6.1), so the stored answer is never re-read from live rows. A retry
    that selects the new field would then be refused by the schema for a write that already
    committed. The number is not a fresh fact and not a re-read: it is the stored answer's own
    ``finalization.versionNumber``, the version that approved the credit rows that same answer
    already carries. Everything else in the stored answer comes back exactly as it was written.
    """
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
    """Fill fields a stored marker payload predates without rewriting the rest of the answer.

    ``versionNumber`` comes from the stored finalization itself; a stored ``event``
    written before finalize/reopen used ``_event_detail`` lacks the non-null
    ``allocations`` and ``slots`` fields, so a retry of a committed pre-fix write
    would fail schema validation after its write already succeeded. Those two
    child reads come from the event's own rows; every other stored byte is kept.
    """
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
    """Rebuild the approval answer from its marker handle, ``eventId:finalizationId``."""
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
]:
    """Read the active sales and work once, then normalize the caller's three answers."""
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
    minutes_by_profile, campaign_by_profile = _preview_eligible_work(event_id)
    return active_sales, returns, cash, rounding, minutes_by_profile, campaign_by_profile


def _approved_shares(
    event_row: Mapping[str, Any],
    active_sales: Sequence[Mapping[str, Any]],
    minutes_by_profile: Mapping[str, int],
    rounding: Mapping[str, int],
) -> Tuple[int, Dict[str, int]]:
    """Split the whole pool across confirmed work and require every cent to be routed."""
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
            "a pool with cents needs confirmed work before it can be split (SPLIT-03)",
            details={"subcode": "NO_CONFIRMED_WORK"},
        )
    fm.validate_rounding_draft(rounding, eligible_profile_ids=list(shares), unassigned=unassigned)
    if sum(rounding.values()) != unassigned:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "every unassigned cent must be assigned before approval (SPLIT-10)",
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
    warnings: Sequence[Mapping[str, Any]],
    version_number: int = 1,
    previous_finalization_id: Optional[str] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Build the immutable version, its credit set, and the two input snapshots."""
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
        for row in show_and_sell_models.event_signup_rows(event_id)
        if str(row.get(show_and_sell_models.STATUS_ATTRIBUTE)) == show_and_sell_models.SIGNUP_ACTIVE
        and int(row.get(show_and_sell_models.ACTUAL_MINUTES_ATTRIBUTE) or 0) > 0
    ]
    return finalization, credits, sale_snapshots, work_snapshots


def _scoped_totals(credits: Sequence[Dict[str, Any]], now_iso: str) -> List[Dict[str, Any]]:
    """One running total per Scout Campaign, paired with the version it was read at.

    The arithmetic and the write condition must come from ONE read. Re-reading the
    total while staging would compute this approval's amount from an older row and
    protect it with a newer version, letting a concurrent approval's cents vanish.
    """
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
    """Stage the version row and its two immutable input snapshots."""
    plan.add(*_put_new_row(tables.show_and_sells.table_name, finalization))
    for snapshot in sale_snapshots:
        plan.add(*_put_new_row(tables.show_and_sells.table_name, snapshot))
    for snapshot in work_snapshots:
        plan.add(*_put_new_row(tables.show_and_sells.table_name, snapshot))


def _stage_source_checks(plan: Any, obligations: Sequence[Mapping[str, Any]]) -> None:
    """Pin the sources whose row the approval does NOT write beside the event.

    The frozen snapshots describe sale rows, confirmed work and obligations, and any of
    them moving while the plan is built must cancel the publication. §8.7 settles the
    first two: "every source mutation increments the event version", and the audit of the
    writers holds — a sale create/correct/void stages its ``version`` bump beside the sale
    row it writes, and signup, cancellation, slot-move and work-confirmation each stage a
    conditional ``version`` bump beside the signup they touch. So the event row's version
    pin on this same transaction is the guard for sales and work: a source that moved
    leaves the event one version ahead, the event write's condition fails, and DynamoDB
    cancels the whole transaction — no snapshot, credit or total publishes against a moved
    answer. Keeping a per-row condition for each would spend 21 actions of the 90-action
    budget re-stating it, and an event at the ceiling (§8.10) would then have no approval
    at all.

    We Owe obligations are different: an external-Council fulfillment or reversal writes
    the obligation row without touching the event, so each obligation this approval
    conditions on keeps its own version check.
    """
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
) -> None:
    """Release each assigned remainder, write reasoned adjustments, and pin balances."""
    for plan_line in return_plans:
        allocation = plan_line["allocation"]
        plan.add(
            *show_and_sell_models.release_allocation_action(
                allocation=allocation,
                released_total=int(plan_line["releasedQty"]),
                updated_at=now_iso,
            )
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


def _stage_reductions(
    plan: Any,
    reductions: Sequence[Mapping[str, Any]],
    later_events: Mapping[str, Mapping[str, Any]],
    caller_id: str,
    now_iso: str,
) -> None:
    """Cut later allocations and bump every affected event's version in one write.

    An automatic reduction changed the event's allocation, so its metadata version
    has to move with it: an admin editing with the version they read before this
    approval must conflict, not overwrite the reduction. Unaffected competitors stay
    condition-checked because their stock picture was part of this decision.
    """
    for reduction in reductions:
        allocation = reduction["allocation"]
        plan.add(
            *show_and_sell_models.assignment_allocation_action(
                allocation=allocation,
                allocated_qty=int(reduction["assignedQty"]),
                remaining_qty=int(allocation[inventory_models.REMAINING_QTY]) - int(reduction["reduction"]),
                updated_at=now_iso,
            )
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
    """One versioned projection update; the ConditionCheck is the Update's own."""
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
    """Publish each Scout's immutable credit and its Unit-Campaign-scoped running total."""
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
) -> None:
    """Stage the product, obligation, reduction, credit and event writes of one approval.

    The first approval releases its returns against the balance it read; a re-approval
    writes only the net difference against the version it replaces. Both end with the
    same projections — later claims, Scout credit, scoped totals and the event pointer —
    so the rest of the approval has one shape whatever version it publishes.
    """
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
        )
        _stage_obligation_writes(plan, obligation_updates, new_obligations, now_iso)
        _stage_sale_release_writes(plan, obligation_updates, produced_balances, caller_id, now_iso, idempotency_key)
    else:
        _stage_returns(plan, campaign_id, return_plans, balances, now_iso)
    _stage_reductions(plan, reductions, later_events, caller_id, now_iso)
    _stage_credits_and_totals(plan, credits, totals, now_iso)
    plan.add(*_finalization_event_action(event_id, expected_version, finalization_id, caller_id, now_iso))


def _finalize_show_and_sell(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Approve an ended event in one atomic transaction (§5.2).

    Every source is read before a single action is staged: the event, its active sales
    and confirmed work, its We Owe obligations, every allocated product's balance and
    allocations, and the later events competing for the same stock. All of their
    versions are conditions on the one transaction, so a change to any source cancels
    the whole approval — there is no path that publishes half a version, and no second
    write owner for the approved pointer.

    A reopened event takes the same mutation (§5.3.3): the version the reopen suspended
    is superseded, its credits are retired, and only the net difference between that
    version's settlement and this one moves stock, allocations and later events. It
    publishes a NEW version either way — an approval never rewrites the answers an earlier
    version already published, and §8.10's budget leaves no exception to that.
    """
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _update_fingerprint(payload)
    event_id = _resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    expected_version = _expected_version(payload)
    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    unit_auth.require_unit_admin(caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]))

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
    active_sales, returns, cash, rounding, minutes, campaigns = _finalization_sources(event_id, payload)
    whole_pool, shares = _approved_shares(event_row, active_sales, minutes, rounding)
    obligations = [
        row
        for row in show_and_sell_models.event_we_owe_rows(event_id)
        if str(row.get("entityType")) == show_and_sell_sale_models.WE_OWE_ENTITY_TYPE
    ]
    # A correction or a void made while the event was reopened wrote its sale row and
    # deferred the obligation half to this commit (§8.6.1), and the units its freed
    # reservations hold count as stock this version may sell. The refusal for an
    # impossible correction arrives before a single action is staged.
    obligation_updates, new_obligations, reservation_releases = (
        _re_finalization_obligations(event_id, active_sales, now_iso) if re_finalizing else ([], [], {})
    )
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
    )
    reductions, later_events = _later_reduction_plans(
        event_row,
        balances,
        _sellable_stock_deltas(stock_deltas, reservation_releases),
        finalization_id,
        caller_id,
        key,
        now_iso,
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
        warnings=warnings,
        version_number=version_number,
        previous_finalization_id=previous_finalization_id,
    )
    totals = _scoped_totals(credits, now_iso)

    # The budget is checked against the actions the transaction will really send,
    # not against a parallel estimate that can drift whenever a write is added.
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
    )
    planned_actions = plan.action_count
    committed = {
        "eventRow": _finalized_event_row(event_row, expected_version, finalization_id, caller_id, now_iso),
        "finalization": finalization,
        "credits": credits,
        "warnings": warnings,
    }
    build_result = _once(lambda: _finalization_answer(event_id, finalization_id, committed=committed))

    committed_result = runner.execute(
        keys,
        plan,
        operation=FINALIZE_SHOW_AND_SELL_FIELD,
        fingerprint=fingerprint,
        result_id=result_id,
        load_result=_load_finalization_answer,
        result_payload=build_result,
    )
    if not isinstance(committed_result, str):
        # An identical request won the marker race between this handler's replay
        # check and the transaction. The runner already holds that request's
        # answer; this plan never committed and its generated id names no row.
        return _enrich_replayed_answer(dict(committed_result))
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
    """One projected-total reversal per Scout Campaign, built from this version's credits.

    The arithmetic walks every approved credit of the suspended version through
    :func:`show_and_sell_finalization_models.reverse_approved_credit`, so the cents
    taken back are the exact cents that were published, scoped by the credit's own
    ``unitCampaignId`` rather than a scope the caller supplied. One Update is staged
    per campaign even when several Scouts belong to it: the transaction budget of a
    reopen must be about the credit rows it suspends, not an extra write per row.
    """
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
    """The reopen result: the event, the suspended version and its suspended credits.

    The first caller has the rows this transaction wrote, so an eventually consistent
    replica cannot cost it its own audit fields; a replay reads the same rows back by
    the result id stored on its marker.
    """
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
    """Rebuild the reopen answer from its ``eventId:finalizationId`` marker handle."""
    event_id, _, finalization_id = stored_id.partition(":")
    return _reopen_answer(event_id, finalization_id)


def _reopen_show_and_sell(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Suspend an approved version and return its event to the draft window (§5.3.1).

    The marker is consulted before any domain guard, so an identical retry after the
    commit succeeds is answered from the row it first wrote even though the event no
    longer has an approved pointer to read. Every source — event, approved version,
    its credits and each scoped total — is read before a single action is staged, and
    their own state/version conditions ride the one transaction: a second Kernel or a
    concurrent draft that moved any of them cancels the whole plan rather than taking
    the same cents out of a total twice.

    REOPEN-02 is a negative rule this write obeys literally: no allocation, balance,
    movement, sale, signup, work or obligation row appears in this plan. Returned
    stock stays where the first approval put it, and the effect of any correction is
    deferred until the revised version is approved.

    §8.10 prices a source mutation by the finalization it leaves behind, and a source
    mutation made while REOPENED is priced by the RE-approval, supersede writes included
    (:func:`_re_approval_credit_count`). The reopen itself is deliberately not that guard:
    a FINALIZED event has no draft levers at all, so refusing a reopen on write-set size
    would strand an event that fits its first approval but not its second. The refusal
    belongs at the approval, where §8.10's remedies — void a sale, clear confirmed work,
    shrink an allocation target — are all operations a reopened event accepts.
    """
    fm = show_and_sell_finalization_models
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _update_fingerprint(payload)
    event_id = _resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    expected_version = _expected_version(payload)
    reason = show_and_sell_sale_models.normalize_sale_reason(payload.get("reason"))
    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    unit_auth.require_unit_admin(caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]))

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
    # This answer describes the rows as this reopen leaves them. A later approval
    # rewrites the event, the version and its credits, so a replay that rebuilt the
    # answer from those rows would answer the retry with a different verdict. Put
    # the answer on the marker in the SAME transaction as the suspension: a retry
    # that finds no back-filled payload still replays exactly what the caller got.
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
    committed_result = runner.execute(
        keys,
        plan,
        operation=REOPEN_SHOW_AND_SELL_FIELD,
        fingerprint=fingerprint,
        result_id=result_id,
        load_result=_load_reopen_answer,
        result_payload=build_result,
    )
    if not isinstance(committed_result, str):
        return _enrich_replayed_answer(dict(committed_result))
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
    """One event's finalization history, paginated (§5.1.4).

    Discovery, in version order: the browser walks APPROVED, SUSPENDED and SUPERSEDED
    versions oldest-first, and each summary names its ``previousFinalizationId`` so the
    chain is readable from the list itself without a read per version. A version's
    record is never replaced by the next one — ``finalizeShowAndSell`` appends — so a
    list read after a re-finalization shows both answers, which is what
    current-versus-history reporting reads here to know what to pull detail for.
    An event that has never been finalized answers an empty page rather than an
    error: "has this event been finalized?" is a question a screen asks before it
    knows the answer.
    """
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
    """Shared entry for the version-scoped reads: admin of the event, one named version."""
    event_row = _event_admin_guard(event, caller_id)
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    finalization_id = show_and_sell_finalization_models.normalize_finalization_id(
        _query_argument(event, FINALIZATION_ID_ARGUMENT)
    )
    return event_id, finalization_id


def _show_and_sell_finalization(event: Dict[str, Any], caller_id: str) -> Optional[Dict[str, Any]]:
    """One finalization version's full record, or ``null`` when it does not exist (§5.1.4).

    ``null`` rather than ``NOT_FOUND`` for the absent case because this is the
    detail read behind a screen that first asks whether the event has been
    finalized at all — the empty history from ``showAndSellFinalizations`` and a
    null detail are the same answer, "not yet", delivered without an error path
    the browser would have to special-case. The id itself is validated, so a
    malformed id is still ``INVALID_INPUT`` — only absence is quiet.
    """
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
    """One version's immutable child collection, paginated (PAGE-01, §5.1.4).

    The version row is read first so a child page cannot be answered for an id that
    names nothing: an empty page must mean "this approved version held no such row",
    never "you mistyped the finalization id". The cursor is scoped to event and
    version, so a page token cannot cross from one version's rows to another's.
    """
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
    """The version's frozen sales (§5.16) — the report reproduces the sale as approved, not as amended."""
    return _finalization_child_page(
        event,
        caller_id,
        field=FINALIZATION_SALE_SNAPSHOTS_FIELD,
        load_rows=show_and_sell_finalization_models.finalization_sale_snapshot_rows,
        payload=show_and_sell_finalization_models.finalization_sale_snapshot_payload,
        sort_key=lambda row: str(row[show_and_sell_finalization_models.SALE_ID_ATTRIBUTE]),
    )


def _show_and_sell_finalization_work_snapshots(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """The version's frozen per-slot work (§5.16) — minutes as the approval saw them."""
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
    """The version's return reconciliation (§5.16) — expected, actual, variance, and the linked adjustment."""
    return _finalization_child_page(
        event,
        caller_id,
        field=FINALIZATION_RETURN_LINES_FIELD,
        load_rows=show_and_sell_finalization_models.finalization_return_line_rows,
        payload=show_and_sell_finalization_models.finalization_return_line_payload,
        sort_key=lambda row: str(row[show_and_sell_finalization_models.PRODUCT_ID_ATTRIBUTE]),
    )


def _show_and_sell_finalization_credits(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """The version's credit rows (§5.17) — amounts with the version's own status, never a live re-derivation.

    The version number is asked for per row through the page's cache rather than looked up
    before the page runs: the child-page gate is what answers an id that names nothing, and
    reading the version row first would answer that gate's question with a different error.
    """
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
    """Which approval produced this version, for a read that must name it (§5.4.2).

    A credit row carries ``finalizationId`` and never the version number: the number
    belongs to the version, and a report that guessed it from a row's order would be
    wrong the first time a reopen produced two versions.
    """
    record = show_and_sell_finalization_models.read_finalization(event_id, finalization_id)
    if record is None:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell finalization not found")
    return int(record[show_and_sell_finalization_models.VERSION_NUMBER_ATTRIBUTE])


# --- Credit projections across scopes (§5.4.2-§5.4.4) ------------------------------

#: The four optional filters of ``unitCampaignCreditAllocations``, in cursor-scope order.
_CREDIT_FILTER_ORDER: Tuple[str, ...] = ("campaignId", "profileId", "status", "showAndSellId")


def _credit_allocation_filters(event: Dict[str, Any]) -> Dict[str, Any]:
    """Read ``unitCampaignCreditAllocations``' optional filters, each normalized once.

    An empty string is not "no filter": a blank filter is refused the same way a blank
    id is refused everywhere else, so a form field that cleared itself cannot silently
    widen a scoped report to the whole campaign.
    """
    raw = {name: _optional_argument(event, name) for name in _CREDIT_FILTER_ORDER}
    filters: Dict[str, Any] = {}
    for name in ("campaignId", "profileId", "showAndSellId"):
        value = raw[name]
        filters[name] = (
            None
            if value is None
            else (
                show_and_sell_models.normalize_event_id(value)
                if name == "showAndSellId"
                else inventory_models.normalize_inventory_id(value, name)
            )
        )
    filters["status"] = (
        None
        if raw["status"] is None
        else show_and_sell_finalization_models.normalize_allocation_status(raw["status"], "status")
    )
    return filters


def _credit_admin_guard(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """The addressed Unit Campaign, refused in exactly one shape (§5.4.2, AUTH-U-02/05).

    ``require_unit_admin`` answers an unknown Unit, another tenant's Unit and a revoked
    grant with ``"Unit not found"`` — right at a surface the caller addresses by Unit, where
    the denial must not confirm the Unit exists. This read is addressed by *Unit Campaign*,
    and its row is resolved before the Unit is checked, so that sentence would tell a
    caller holding no grant anywhere that the id they guessed names a real campaign: the
    pair "exists but is not yours" and "does not exist" would be distinguishable on the
    wire. Both ways of missing answer the campaign sentence, and the reason stays in
    ``details``, which the resolver does not forward.
    """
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
    """Every credit row this Unit Campaign's finalizations approved, raw and paginated (§5.4.2).

    This is the admin's raw credit dataset — finalization, event, Scout, base share,
    Kernel rounding, total, minutes, status, and the version chain each row belongs to.
    No seller summary, no per-Scout total, no "credit by campaign" rollup is computed
    here: §9 and DATA-Q-02 put that arithmetic in the browser over exactly these rows,
    so the browser's seller report and the admin's own credit screen cannot drift apart
    by deriving the same number twice, and a saved report keeps reconciling after the
    campaign's credit moves. The pending picture is deliberately absent — a Scout's
    not-yet-approved share comes from ``showAndSellFinalizationPreview`` and nowhere
    near an approved history (SPLIT-06), which is what "pending preview separation" means
    at this surface: an APPROVED/SUSPENDED/SUPERSEDED row set only, never a computed row.

    Tenancy is the Unit Campaign the caller administers, taken from the campaign row
    itself (AUTH-U): a ``showAndSellId`` or ``profileId`` filter narrows the answer, it
    never opens a door. Every filter is part of the cursor scope, so a cursor from a
    one-Scout page cannot walk the campaign's whole credit set (PAGE-01).
    """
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


def _credit_version_number(row: Mapping[str, Any], cache: Dict[str, int]) -> int:
    """The version number behind one credit row, read once per version per page.

    A page of credit rows spans the versions that produced it, so the version is looked
    up by ``finalizationId`` and reused: an admin walking a hundred Scouts across ten
    approvals pays for ten version reads, not a hundred.
    """
    finalization_id = str(row[show_and_sell_finalization_models.FINALIZATION_ID_ATTRIBUTE])
    if finalization_id not in cache:
        cache[finalization_id] = _finalization_version_number(
            str(row[show_and_sell_finalization_models.SHOW_AND_SELL_ID_ATTRIBUTE]), finalization_id
        )
    return cache[finalization_id]


def _credit_event_version(row: Mapping[str, Any], cache: Dict[Tuple[str, str], int]) -> int:
    """The event version a credit row was approved against, read once per version.

    The participant projection carries no ``finalizationId``, so the version it needs is
    the event's own — ``sourceEventVersion`` from the finalization row, which is the
    number the browser already holds from the event read and can therefore match. The
    cache is per request: one finalization row per (event, version) rather than one per
    Scout credited under it.
    """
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


#: The credit states a Scout may ask about. Superseded credit is not a participant
#: state: it is the record of an approval this Scout no longer holds, and it is read
#: through the event's version history, where the version that retired it is named
#: beside it (§5.4.3). A participant read that answered it would hand back a credit the
#: browser cannot tell apart from a live one.
_PARTICIPANT_CREDIT_STATES: Tuple[str, ...] = (
    show_and_sell_finalization_models.ALLOCATION_STATUS_APPROVED,
    show_and_sell_finalization_models.ALLOCATION_STATUS_SUSPENDED,
)


def _credit_state_argument(event: Dict[str, Any]) -> Optional[str]:
    """The ``creditState`` filter a participant read accepts: approved or suspended only."""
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
    """Narrow credit rows to the named Unit Campaign and to the caller's own profiles.

    A Scout Campaign whose credit spans Unit Campaigns answers each scope on its own, and
    a participant caller sees only the rows under their own profile — never another
    Scout's, and never one merged total across scopes (§5.4.3, DATA-Q-04).
    """
    return [row for row in rows if _credit_row_in_scope(row, unit_campaign_id, profiles)]


def _credit_row_in_scope(row: Dict[str, Any], unit_campaign_id: Optional[str], profiles: Optional[set[str]]) -> bool:
    scoped = show_and_sell_finalization_models.UNIT_CAMPAIGN_ID_ATTRIBUTE
    if str(row.get(show_and_sell_finalization_models.STATUS_ATTRIBUTE) or "") not in _PARTICIPANT_CREDIT_STATES:
        return False
    if unit_campaign_id is not None and str(row.get(scoped) or "") != unit_campaign_id:
        return False
    profile = str(row.get(show_and_sell_finalization_models.PROFILE_ID_ATTRIBUTE) or "")
    return profiles is None or profile in profiles


def _pending_event_rows(unit_campaign_id: str) -> List[Dict[str, Any]]:
    """This campaign's events whose credit is still pending, soonest first.

    FINALIZED and CANCELLED are excluded because those are exactly the two states with no
    pending answer to give: a finalized event's credit is approved and lives in the credit
    rows, and a cancelled event never had a pool. Re-finalization moves an event back to
    FINALIZED, which is what removes its stale pending rows on the next read without any
    row to delete — pending was never stored (§5.17), so it cannot go stale in storage.
    """
    return [
        row
        for row in show_and_sell_models.list_campaign_events(unit_campaign_id)
        if str(show_and_sell_models.derive_event_status(row))
        not in (show_and_sell_models.STATUS_FINALIZED, show_and_sell_models.STATUS_CANCELLED)
    ]


def _pending_rows_for_scope(
    unit_campaign_id: str, campaign_id: str, profiles: Optional[set[str]], computed_at: str
) -> List[Dict[str, Any]]:
    """The pending share rows for one Unit Campaign, computed from the preview answer.

    The preview is the only source: it is the same picture the admin's finalization screen
    shows, so the Scout's pending figure and the admin's pending figure cannot disagree,
    and the participant payload takes three fields out of it — the share, the event
    version it was computed against, and when it was computed. The pool, the cash, the
    return lines, the blockers, and the other Scouts' shares stay behind it. The return
    settlement is not run at all here: it is the admin's inventory arithmetic, its
    shortage sentence names a product, what sold and what the event holds, and a Scout's
    pending page has no business carrying any of that (§5.4.4, DATA-Q-04A).
    """
    rows: List[Dict[str, Any]] = []
    for event_row in _pending_event_rows(unit_campaign_id):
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
    """Which Unit Campaigns this caller may read this Scout's commitments in (INV-Q-06-02).

    Two authorizations, never merged into one super-user path:

    - no ``unitId``: the caller must hold READ on the profile, and the answer spans every
      Unit Campaign, because the commitment row is the Scout's own fact and the rule that
      refuses their next overlapping signup spans campaigns too (INV-Q-06-01);
    - a ``unitId``: a caller without profile access must administer that Unit, and the
      answer is filtered to that Unit's Unit Campaigns — so the endpoint is never a window
      onto another Unit's schedule (AUTH-U). A Scout who does hold the profile may name a
      Unit simply to narrow their own read.

    ``None`` means "every campaign", which is why the filter and the authorization branch on
    the same value: a scope that was not applied must not be representable as an empty set
    that silently answers nothing.
    """
    if unit_id is None:
        require_profile_access(caller_id, profile_id, "READ")
        return None
    if not check_profile_access(caller_id, profile_id, "READ"):
        unit_auth.require_unit_admin(caller_id, str(unit_id))
    return {
        str(campaign[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
        for campaign in unit_campaign_models.list_unit_campaigns(str(unit_id))
    }


def _visible_commitments(
    profile_id: str, campaign_ids: Optional[set[str]], include_cancelled: bool
) -> List[Dict[str, Any]]:
    """The commitment rows this read may answer, soonest first (§3.4.4).

    The read is the Scout's own partition — the same authoritative set a signup is refused
    against — so what a Scout sees here and what blocks their next signup cannot disagree
    (SEC-06). Cancelled rows stay only when asked: only an ACTIVE commitment blocks a signup,
    and the cancelled ones are history the caller chooses to look at.
    """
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
    """One sale entry's three guards, in the order that keeps each verdict honest.

    The state matrix is decided first (§4.2.2's live states versus the draft-only
    reopened path), then the caller's event version is pinned to the row this request
    read, then the sale instant is proven to sit inside the event's immutable interval.
    The state comes before the version pin because the state that refuses a sale is a
    property of the row as this request read it: a caller holding a stale version is
    told to re-read the event, not handed a state verdict about a row that has already
    moved on.
    """
    state: str = show_and_sell_sale_models.require_sale_state(event_row)
    live: bool = state == show_and_sell_sale_models.SALE_STATE_LIVE
    _require_read_version(event_row, expected_version)
    show_and_sell_sale_models.require_sale_at_in_event(sale_at, event_row)
    return live


def _sale_payment_snapshot(
    payload: Mapping[str, Any], unit_id: str, *, require_active: bool
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """Resolve one sale's payment to the snapshot to write and the condition to carry.

    §4.1.3's validator answers both, so a sale, a correction and a void cannot disagree
    about what ``CASH`` means or about whether a retired custom method may still be
    named: the condition pins the method row this request read (identity, version and
    active flag), turning the window between the read and the commit into a failed
    transaction instead of a sale against a method the Unit removed mid-flight.
    """
    decision = sale_payment_models.sale_payment_decision(
        unit_id=unit_id,
        method_code=payload.get("paymentMethodCode"),
        other_details=payload.get("otherDetails"),
        require_active=require_active,
    )
    return cast(Dict[str, Any], decision["snapshot"]), decision["condition"]


def _kept_payment_details(payload: Mapping[str, Any], stored_code: str, stored_details: Optional[str]) -> Optional[str]:
    """The otherDetails a correction carries, where the omission keeps the stored one.

    §4.3.1's "an omitted value keeps the one on file" applies to the payment note exactly
    as it does to the buyer fields, and the same otherDetails rule runs either way: a
    detail attached to any method but `OTHER` is a caller mistake, and `OTHER` without one
    is an unreadable record — the write is refused rather than guessing what the payment
    was.
    """
    supplied = payload.get("otherDetails")
    if supplied is None:
        return stored_details
    return cast(Optional[str], sale_payment_models.normalize_other_details(stored_code, supplied))


def _restated_payment_result(
    stored_snapshot: Mapping[str, Any], details: Optional[str]
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """The snapshot a restatement writes: the stored method whole, with the given note.

    ``displayName`` is the one the sale recorded and never the current method row's: a
    rename after the sale does not reach it (PAY-06), and a restatement names no new
    method, so there is no method-row condition for the commit to carry.
    """
    return {
        "methodCode": str(stored_snapshot["methodCode"]),
        "displayName": str(stored_snapshot["displayName"]),
        "otherDetails": details,
    }, None


def _correction_payment(
    payload: Mapping[str, Any], unit_id: str, stored_snapshot: Mapping[str, Any]
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """The corrected payment: a changed method is validated as new, an unchanged one is kept.

    A correction that names the method the sale already carried — even spelled differently
    in case or spacing, because :func:`sale_payment_models.normalize_method_code` decides
    what "names" means — is not choosing a payment method: it is restating history, so
    §4.3.1 lets it keep naming a method the Unit has since deactivated, and the display
    name keeps the one the sale recorded, never the current row's. The only thing a
    restatement may change is the ``OTHER`` explanation.

    An omitted ``paymentMethodCode`` keeps the stored method whole, but an
    ``otherDetails`` that rides along is still validated and, on an ``OTHER`` sale,
    applied — the write is the correction's whole new content, and a note it silently
    discarded would be the kind of partial write this module exists to prevent. The moment
    the code changes, the new method is a fresh choice and must be active like any sale's
    method.
    """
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
    """The buyer name a sale carries, required exactly when a line creates We Owe (§5.14).

    An obligation has no Account, only a name: the name is the buyer's whole identity on
    the Unit's books, so a sale that owes someone something is refused until the admin
    writes down who. Phone and email stay optional contact detail.
    """
    if show_and_sell_sale_models.buyer_name_required(line_items) and buyer is None:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "buyerName is required because at least one line creates We Owe; a We Owe obligation has no Account, only a buyer name",
        )
    return buyer


def _correction_buyer_fields(
    payload: Mapping[str, Any], sale_row: Mapping[str, Any], line_items: Sequence[Mapping[str, Any]]
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """The corrected buyer fields, where an omitted value keeps the one on file (§4.3.1)."""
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
    """Snapshot one sale's lines against the campaign's own catalog (§7.1, SALE-M-01-04)."""
    prices: Dict[str, Dict[str, Any]] = show_and_sell_sale_models.catalog_price_table(
        _catalog_products(_catalog_or_not_found(campaign))
    )
    items: List[Dict[str, Any]] = show_and_sell_sale_models.snapshot_line_items(lines, prices)
    return items


def _correction_line_items(
    sale_row: Mapping[str, Any], payload_lines: Sequence[Mapping[str, Any]], campaign: Mapping[str, Any]
) -> List[Dict[str, Any]]:
    """Map a correction's lines onto the sale's lines by stable identity (§8.6.1 step 2).

    A line that names a ``lineItemId`` is that line's new whole quantity, repriced from
    the snapshot the sale already carries — a correction changes what sold, never what
    the product was called or priced at when it sold, so the input's ``productId`` must
    be the one the line already carries: moving a quantity to another product is an
    omission plus a supplemental line, and silently answering it would have the sale say
    something the admin never typed. A line that names none is supplemental: it is
    snapshotted from the catalog like a new line, minted its own stable identity, and
    gets its own obligation. A named line from another sale is not found here, because a
    line identity is scoped to the sale that minted it.
    """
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
    sale_row: Mapping[str, Any], line_items: Sequence[Mapping[str, Any]]
) -> Tuple[List[Tuple[Dict[str, Any], show_and_sell_sale_models.WeOweTarget]], Dict[str, int]]:
    """The obligation half of one correction: every original obligation's target, and the releases stock must free.

    Each existing obligation is addressed by the corrected quantity of the line it came
    from — zero when the correction omitted that line, which closes it as cancelled —
    and the release map sums, per product, the reservation the correction no longer
    owes. A supplemental line's We Owe quantity never reaches an original obligation:
    it arrives as its own obligation, which is §8.6.1's "an increase is a supplemental
    obligation" as the data flow rather than as a caller's discipline.
    """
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
    for row in show_and_sell_sale_models.sale_obligations(event_id, sale_id):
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
    """One new obligation per supplemental line that owes something (§8.6.1)."""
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
    """The balance and allocation rows for the sale's products, in one consistent read each."""
    return dict(inventory_models.campaign_product_sections(campaign_id, product_ids))


def _create_stock_changes(
    event_row: Mapping[str, Any],
    sections: Mapping[str, Mapping[str, List[Dict[str, Any]]]],
    totals: Mapping[str, int],
) -> List[Optional[show_and_sell_sale_models.SaleStockChange]]:
    """Plan one product set's immediate handoffs, refusing the batch if any product cannot cover them."""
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
    """Plan only the immediate delta between the corrected and original quantities (§8.6.1 step 2)."""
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
    """One balance write per touched product, combining physical and reservation deltas.

    DynamoDB accepts one operation per item in a transaction, so a product whose write
    both hands stock back and frees a reservation gets both effects as one update — one
    version move, one floor set — rather than two operations that could never stage. A
    product whose physical quantity did not move but whose reservation was released
    still takes its own write: ``soldInPossessionQty`` changed and the version has to
    say so. The returned map is each product's produced balance version, which is what
    the audit movements name.
    """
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
    """One product's live-state sale writes: the allocation and the movement that names the balance version."""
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
    """One release audit row per obligation whose reservation this write let go (§8.6.1)."""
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
    """Write the obligations a correction or void leaves behind: targets for the originals, rows for the new."""
    for row, target in updates:
        if target.changed:
            plan.add(*show_and_sell_sale_models.we_owe_update_action(row=row, target=target, updated_at=now_iso))
    for obligation in created:
        plan.add(*show_and_sell_sale_models.put_we_owe_action(obligation))


def _sale_product_ids(event_row: Mapping[str, Any], sale_products: Sequence[str]) -> List[str]:
    """The event's cumulative product list once this sale's products join it (§8.4)."""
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
    """The aggregate half of a sale write: productIds and the version pin, live or reopened.

    Live states write the locator and the bump directly. A reopened event instead
    records its products as draft targets through the assignment's draft action: §8.6 gives
    re-finalization the job of validating and applying what was entered meanwhile. A
    product the event already held keeps its approved allocation — only a genuinely
    new reference takes the zero-baseline draft entry §8.6 requires, because the approved
    net stock effect of a newly referenced product is zero and re-finalization has to see
    the product to walk it.
    """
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
    obligation_delta: int = 0,
) -> None:
    """Refuse a sale write that would leave the event no longer finalizable inside the budget (§8.10).

    §8.10's preflight is over the event, not this write: every allocated product, every
    confirmed work row, every participating Scout, and every active sale is a write the
    finalization has to make, so a sale that pushed the whole set over 90 actions would
    leave an event no version could publish. The participant terms come from the same
    ``active_signups`` count the work confirmation budgets against, which keeps the two
    preflights one arithmetic rather than two that happen to agree today. A sale that
    creates We Owe lines also adds one condition per new obligation, which is why the
    caller supplies ``obligation_delta`` instead of letting this estimate go stale.
    """
    _require_event_finalization_feasible(
        event_row,
        len(product_ids),
        sale_delta=sale_delta,
        obligation_delta=obligation_delta,
    )


def _line_product_ids(row: Mapping[str, Any]) -> set[str]:
    """The products one sale row or one archived revision carries."""
    return {
        str(line[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE])
        for line in cast(Sequence[Mapping[str, Any]], row[show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE])
    }


def _sale_touched_products(
    sale_row: Mapping[str, Any], prior_row: Optional[Mapping[str, Any]], obligations: Sequence[Mapping[str, Any]]
) -> List[str]:
    """Every product this sale write moved, whether or not the sale still names it.

    The corrected sale row alone under-reports the write: a correction that omits a line
    leaves that product out of ``lineItems``, yet its allocation, its balance and any
    reservation on it just moved, and an answer that left it out would claim the handback
    never happened. The revision this write archived is the other half of the set, and the
    obligation rows catch a product whose only surviving trace is the debt it carries.
    """
    products = _line_product_ids(sale_row)
    products |= {str(obligation[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE]) for obligation in obligations}
    if prior_row is not None:
        products |= _line_product_ids(prior_row)
    return sorted(products)


def _sale_stock_answer(answer: Dict[str, Any], campaign_id: str, event_id: str, product_ids: Sequence[str]) -> None:
    """Fill in the allocation, position and warning half of a live sale answer."""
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
    """One sale write's answer, read back from the rows it committed (§8.9).

    Everything here is a fresh read rather than an assembly from the plan, for the
    reason :func:`_once` states: the stored replay answer and the answer the caller
    received have to be one answer. ``priorRevision`` is the whole revision this write
    replaced — §7.1's "``ShowAndSellSaleResult`` including prior revision" — and a create,
    which had no previous revision, answers ``None``. Allocations and positions are
    answered only when the event is live — a reopened write moves no stock, and reporting
    rows that did not move would claim an effect re-finalization has not applied yet — and
    they name every product this write touched (:func:`_sale_touched_products`).
    """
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
    """Rebuild a sale answer from its ``eventId:saleId`` handle, for a marker with no payload."""
    event_id, _, sale_id = stored.partition(":")
    return _sale_answer(show_and_sell_sale_models.load_sale_or_not_found(event_id, sale_id))


def _expected_revision(payload: Mapping[str, Any]) -> int:
    """Read ``saleVersion.expectedVersion`` — the sale's own revision token."""
    nested = payload.get("saleVersion")
    if not isinstance(nested, Mapping) or nested.get("expectedVersion") is None:
        raise AppError(ErrorCode.INVALID_INPUT, "saleVersion.expectedVersion is required")
    return int(nested["expectedVersion"])


def _load_live_sale(event_id: str, sale_id: str, expected_revision: int) -> Dict[str, Any]:
    """The sale a change addresses, refused when already voided or at another revision."""
    sale_row = dict(show_and_sell_sale_models.load_sale_or_not_found(event_id, sale_id))
    show_and_sell_sale_models.require_sale_active(sale_row)
    show_and_sell_sale_models.require_sale_revision(sale_row, expected_revision)
    return sale_row


def _create_show_and_sell_sale(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Record one pooled sale at the table (§4.2.2, SALE-M-01).

    The gate order is the one every Show & Sell write uses: tenancy from the event row,
    replay before the version and state guards, and the caller's event version pinned to
    the row this request read. Only ``immediateQty`` consumes stock — one allocation
    write, one balance move and one ``EVENT_IMMEDIATE_SALE`` movement per product —
    because a We Owe quantity is owed, not sold; the obligations it creates carry no
    stock effect at all. While the event is reopened only the draft sale is written,
    with its products recorded as zero-baseline draft targets, and re-finalization
    applies what the table entered meanwhile (§8.6).
    """
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    event_id = _resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    expected_version = _expected_version(payload)
    sale_at = show_and_sell_sale_models.normalize_sale_at(payload.get(show_and_sell_sale_models.SALE_AT_ATTRIBUTE))
    lines = show_and_sell_sale_models.normalize_sale_lines(payload.get(show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE))

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    unit_id = str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE])
    unit_auth.require_unit_admin(caller_id, unit_id)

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
        obligation_delta=sum(1 for line in line_items if int(line[show_and_sell_sale_models.WE_OWE_QTY_ATTRIBUTE]) > 0),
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
    runner.execute(
        keys,
        plan,
        operation=CREATE_SALE_FIELD,
        fingerprint=fingerprint,
        result_id=f"{event_id}:{sale_id}",
        load_result=_load_sale_answer,
        result_payload=build_result,
    )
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


def _correct_show_and_sell_sale(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Correct a sale without editing away what happened (§4.3.1, SALE-M-02).

    The whole previous revision is archived as an immutable child first — line items,
    total, buyer fields, the payment snapshot and the state — and then the corrected
    lines are written at revision ``expectedRevision + 1``. Lines are addressed by
    their stable ``lineItemId``; a line the correction leaves out is voided and its
    obligation closes as cancelled; a line that names no id is supplemental. Only the
    immediate difference between corrected and original quantities touches stock, so
    an unaffected line spends no movement and no balance version, and quantity the
    buyer already holds is never taken back. While the event is reopened only the
    draft is written and the effects defer to re-finalization.
    """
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
    unit_auth.require_unit_admin(caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]))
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
    _sale_feasible(event_row, product_ids, sale_delta=0, obligation_delta=len(created))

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
                show_and_sell_sale_models.TOTAL_CENTS_ATTRIBUTE: show_and_sell_sale_models.sale_total_cents(line_items),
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
    runner.execute(
        keys,
        plan,
        operation=CORRECT_SALE_FIELD,
        fingerprint=fingerprint,
        result_id=f"{event_id}:{sale_id}",
        load_result=_load_sale_answer,
        result_payload=build_result,
    )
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
    """Void a whole sale, and nothing less (§4.3.2, SALE-M-03).

    The sale goes ``VOIDED`` with its actor, instant and reason; its stock is handed
    back through one ``EVENT_IMMEDIATE_SALE`` movement per product; and each of its We
    Owe obligations closes as cancelled with any reservation released in the same
    transaction — no reservation may survive a corrected remainder of zero. A line
    whose quantity the buyer already holds makes the void impossible, because voiding
    it as unfulfilled would rewrite stock the Unit no longer has. Line-level voiding is
    a correction that omits the line, not a smaller void.
    """
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    event_id = _resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    sale_id = show_and_sell_sale_models.normalize_sale_id(_resource_id(payload, "saleId"))
    expected_version = _expected_version(payload)
    expected_revision = _expected_revision(payload)
    reason = show_and_sell_sale_models.normalize_sale_reason(payload.get(show_and_sell_sale_models.REASON_ATTRIBUTE))

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    unit_auth.require_unit_admin(caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]))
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
    runner.execute(
        keys,
        plan,
        operation=VOID_SALE_FIELD,
        fingerprint=fingerprint,
        result_id=f"{event_id}:{sale_id}",
        load_result=_load_sale_answer,
        result_payload=build_result,
    )
    answer = build_result()
    get_logger(__name__).info(
        "Show & Sell sale voided",
        show_and_sell_id=event_id,
        caller_id=caller_id,
        sale_id=sale_id,
        draft_only=answer["draftOnly"],
    )
    return answer


# --- We Owe obligations: reads, reservation, fulfillment (§4.4.2-§4.4.4) -----------

#: The four We Owe surfaces Wave 5.3 adds. Each is a field on ``unit_operations``, so its
#: name is also the resolver key and the idempotency operation name.
WE_OWE_OBLIGATION_FIELD = "weOweObligation"


WE_OWE_OBLIGATIONS_FIELD = "weOweObligations"


SET_WE_OWE_RESERVATION_FIELD = "setWeOweReservation"


FULFILL_WE_OWE_FIELD = "fulfillWeOwe"


WE_OWE_ID_ARGUMENT = "weOweId"


#: The filters a ``weOweObligations`` cursor is scoped by. Every filter belongs in the scope
#: token, or a cursor taken from a product-filtered page walks the campaign's whole list.
_WE_OWE_FILTER_ORDER: tuple[str, ...] = ("status", "showAndSellId", "productId", "buyerName", "buyerNamePrefix")


def _we_owe_row_for_admin(we_owe_id: str, caller_id: str) -> Dict[str, Any]:
    """The obligation a caller addressed, inside a Unit it administers, or ``NOT_FOUND``.

    Tenancy is derived from the row, never from an id the caller supplies: the obligation
    names its Unit Campaign, the campaign names its Unit, and the admin check runs on that
    Unit. Another Unit's obligation and an id that does not exist answer the same
    ``NOT_FOUND``, so the read is not an oracle for whether some other Unit has an
    obligation by that id (AUTH-U).
    """
    row: Dict[str, Any] = show_and_sell_sale_models.load_we_owe_by_id_or_not_found(we_owe_id)
    campaign = unit_campaign_models.load_unit_campaign_or_not_found(
        str(row[show_and_sell_sale_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    )
    unit_auth.require_unit_admin(caller_id, str(campaign["unitId"]))
    return row


def _obligation_detail(row: Mapping[str, Any]) -> Dict[str, Any]:
    """One obligation together with the fulfillment history that explains it (§7.2).

    The history comes from the rows, not from the obligation's own counters: §5.15 keeps the
    aggregate on the obligation and the records append-only beside it, and a direct read that
    showed only the total could not answer "which of these came from the Kernel and which
    from a Council".
    """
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
    """One obligation by id, with its fulfillment history (§4.4.4, OWE-Q-01).

    Origin links (``saleId`` and ``lineItemId``) and both version and quantity fields are on
    the payload, so a caller can walk from an obligation to the sale that created it and then
    send a reservation or fulfillment that conditions on the version it just read.
    """
    we_owe_id = show_and_sell_sale_models.normalize_we_owe_id(_query_argument(event, WE_OWE_ID_ARGUMENT))
    return _obligation_detail(_we_owe_row_for_admin(we_owe_id, caller_id))


def _we_owe_filters(event: Dict[str, Any]) -> Dict[str, Any]:
    """The validated ``weOweObligations`` filter set (§4.4.4).

    There is no due-date, aging, or assignee filter to validate, because there is no such
    field to filter on: OWE-10 keeps We Owe a list a Unit prioritizes by looking at, and §5.15
    carries no date past the obligation's own ``createdAt``.
    """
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
    """Do the event and product links of one obligation row answer the caller?

    Both are exact: an event or product id is something the caller already has in hand,
    because the list it is filtering carries it on every row (§4.4.4).
    """
    return all(
        filters[name] is None or str(row.get(name) or "") == str(filters[name])
        for name in (SHOW_AND_SELL_ID_ARGUMENT, "productId")
    )


def _we_owe_buyer_match(row: Mapping[str, Any], filters: Mapping[str, Any]) -> bool:
    """Do the buyer filters match the obligation's own name snapshot?

    ``buyerName`` is exact and ``buyerNamePrefix`` is case-insensitive, because the two
    questions are different: the first asks what the entry says, the second is a table
    typing a few letters of a name it does not remember the spelling of. The snapshot is
    the whole search space — there is no Account behind a We Owe buyer to look a name up
    against, and no contact detail to match on (§5.15).
    """
    name = str(row.get(show_and_sell_sale_models.BUYER_NAME_ATTRIBUTE) or "")
    exact = filters["buyerName"]
    if exact is not None and name != str(exact):
        return False
    prefix = filters["buyerNamePrefix"]
    return prefix is None or name.casefold().startswith(str(prefix).casefold())


def _we_owe_filter_match(row: Mapping[str, Any], filters: Mapping[str, Any]) -> bool:
    """Does one obligation row answer the caller's filters (§4.4.4)?"""
    return _we_owe_link_match(row, filters) and _we_owe_buyer_match(row, filters)


def _we_owe_obligations(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """One Unit Campaign's obligations, raw and paginated (§4.4.4, OWE-Q-01, PAGE-01).

    The rows are the report: every quantity the We Owe report shows — original, fulfilled,
    cancelled, reserved, remaining, covered as ``reservedQty``, uncovered — is on the row, and
    so are the event and product links a browser groups by. No total is computed here, for the
    same reason the allocation board computes none: the browser adds up every page it fetched,
    and a second copy of that arithmetic in the server is a second answer that can disagree.

    Fulfillment history is deliberately absent from the list: it is the direct read's answer,
    so a page that wanted each obligation's full trail would pay a per-row read for a screen
    that shows one row per obligation.
    """
    campaign = _campaign_admin_guard(event, caller_id, "unitCampaignId")
    campaign_id = str(campaign["unitCampaignId"])
    filters = _we_owe_filters(event)
    rows = [
        row
        for row in show_and_sell_sale_models.campaign_we_owe_rows(campaign_id, status=filters["status"])
        if _we_owe_filter_match(row, filters)
    ]
    # Canonical JSON over the ordered filter list: a buyer name containing "#" or "," can
    # no longer produce a scope token identical to a different filter combination.
    token = json.dumps([filters[name] for name in _WE_OWE_FILTER_ORDER], separators=(",", ":"))
    page = dict(paginate_page(rows, f"{WE_OWE_OBLIGATIONS_FIELD}#{campaign_id}#{token}", _page_argument(event)))
    page["items"] = [show_and_sell_sale_models.we_owe_payload(row) for row in page["items"]]
    return page


def _we_owe_position(campaign_id: str, product_id: str) -> Dict[str, Any]:
    """The product's position after a We Owe write.

    A We Owe-only sale never receipts the product, so its position may be all zeros with no
    balance row behind it: the same tolerating answer the sale answer gives, never an
    internal fault that poisons a retry.
    """
    return _position_payload(campaign_id, product_id)


def _reservation_answer(stored: str) -> Dict[str, Any]:
    """Rebuild a reservation answer from its ``eventId:weOweId`` handle, for a marker replay."""
    event_id, _, we_owe_id = stored.partition(":")
    return _write_answer(show_and_sell_sale_models.load_we_owe_or_internal(event_id, we_owe_id), position=True)


def _write_answer(
    row: Mapping[str, Any], *, position: bool, fulfillment: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """What a We Owe write answers: the obligation as it now stands, and the stock it moved.

    Every field is read back from the rows the write committed (§8.9), so the retry answer
    stored on the marker and the answer the caller received are one answer.
    ``inventoryPosition`` is present only when the write moved stock — a reservation always
    moves it, an ``EXTERNAL_COUNCIL`` fulfillment never does, and a payload that showed a
    position for a write that changed no quantity would report an effect that did not happen.
    """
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
    """One reservation write: the obligation's target, the possession move, and one movement.

    Physical stock is not touched — a reservation moves stock out of sellable/unassigned by
    counting it as sold product in our possession, and OWE-04 says it stays on the Kernel's
    shelf until it is fulfilled. Exactly one movement per write carries the whole change:
    ``WE_OWE_RESERVE`` when the target holds more than before, ``WE_OWE_RELEASE`` when it
    holds less, and no movement at all when the target is what the obligation already held.
    """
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
    """Set how much stock one obligation has held against it (§4.4.2).

    The Kernel decides whether stock is reserved (OWE-04): nothing here runs on a receipt, no
    new stock is claimed for an old obligation automatically, and an owed quantity with no
    stock held against it stays visible as uncovered until an admin chooses otherwise. A
    target is a decision about the whole reservation, so releasing is the same call with a
    lower number and zero is a complete release.
    """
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
        # A no-op reservation writes nothing: the obligation is already where the caller
        # wants it. It is still pinned to the read version, though — an obligation that
        # moved since the read must lose the whole transaction rather than commit a marker
        # and hand back a stale answer.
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
    runner.execute(
        keys,
        plan,
        operation=SET_WE_OWE_RESERVATION_FIELD,
        fingerprint=fingerprint,
        result_id=f"{event_id}:{we_owe_id}",
        load_result=_reservation_answer,
        result_payload=build_result,
    )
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
    """The obligation write, the audit record, and only the selected source's stock effect.

    ``KERNEL_STOCK`` moves Kernel physical on hand and sold product in our possession
    together, through one ``WE_OWE_FULFILL`` movement that names both the obligation and the
    fulfillment record (§5.15, OWE-07). ``EXTERNAL_COUNCIL`` writes no balance and no
    movement: a Council supplied the quantity, so no Unit quantity changed and an unexplained
    movement row would leave the trail unable to reconcile against the balances.
    """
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
    """Rebuild a fulfillment answer from its ``eventId:weOweId:fulfillmentId`` handle."""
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
    """Deliver part of what the Unit owes one buyer, from one stock source (§4.4.3).

    Partial fulfillment is the normal case (OWE-09): each record says what it delivered and
    where it came from, and the obligation stays open while anything is owed or held. The two
    sources have different bounds because they move different things — Kernel stock only up to
    what stock is reserved for this obligation, Council supply only up to what is not — and the
    second bound is what forces a covered portion to be released first, so no reservation is
    left holding units a Council already handed over (OWE-07). Fulfillment never creates a
    second sale or a second Scout credit (OWE-03): the sale that went in at the table is what
    the pool and the credit already count.
    """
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
    # The marker records the fulfillment's own id, because a replay has to answer with the
    # record that committed rather than a second delivery of the same quantity.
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
    runner.execute(
        keys,
        plan,
        operation=FULFILL_WE_OWE_FIELD,
        fingerprint=fingerprint,
        result_id=result_id,
        load_result=_fulfill_answer,
        result_payload=build_result,
    )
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
    """Route one AppSync request to the resolver that owns ``info.fieldName``."""
    return route_unit_event(event, _SHOW_AND_SELL_RESOLVERS)
