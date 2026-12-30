"""Show & Sell schedule mutations: slot upsert/delete, scout signup/cancel, work confirmation.

operations -> schedule_ops -> store is the one-way chain; writes commit with their idempotency marker.

Scout self-service writes (signup/cancel) obey the role x state x slot-time
contract in ``_require_self_service_window``: a unit admin operates on any
unlocked event, while a scout's own writes need a SCHEDULED or ACTIVE event
and a slot whose start is still ahead -- the matching windows keep a scout
from signing up into a past slot and from being trapped past one.
"""

import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple, cast

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from domain import show_and_sell as ss_rules
    from handlers import inventory_ledger_ops as ledger
    from handlers import show_and_sell_store as store
    from handlers import unit_payment_ops as payment
    from storage.uow import TransactUnitOfWork
    from utils import errors, ids
except ModuleNotFoundError:  # pragma: no cover
    from ..domain import show_and_sell as ss_rules
    from ..handlers import inventory_ledger_ops as ledger
    from ..handlers import show_and_sell_store as store
    from ..handlers import unit_payment_ops as payment
    from ..storage.uow import TransactUnitOfWork
    from ..utils import errors, ids

AppError, ErrorCode = errors.AppError, errors.ErrorCode
ensure_profile_id, ensure_campaign_id = ids.ensure_profile_id, ids.ensure_campaign_id

Row = Dict[str, Any]
Rows = List[Dict[str, Any]]
OptRow = Optional[Dict[str, Any]]
Entries = List[Tuple[str, str, int]]

_ACTIVE_STATUS = "ACTIVE"
_CANCELLED_STATUS = "CANCELLED"
_MEMBER_SK_SEP = "#MEMBER#"
_UNIT_PK_PREFIX = "UNIT#"

# The effective statuses that admit a scout's own signup/cancel writes. A unit
# admin is not bound by this set: ``require_not_locked`` alone gates the admin.
_SELF_SERVICE_STATUSES = frozenset({ss_rules.STATUS_SCHEDULED, ss_rules.STATUS_ACTIVE})


def _admin_bundle(arguments: Dict[str, Any], caller_id: str) -> Row:
    """The unit-admin event bundle for the mutation's ``showAndSellId`` argument."""
    return cast(Row, store._event_admin_context(payment._clean_text(arguments, "showAndSellId"), caller_id))


def _slot_by_id(slots: Optional[Rows], slot_id: Optional[str]) -> OptRow:
    """The stored slot carrying ``slot_id``, or None."""
    return next((slot for slot in slots or [] if str(slot.get("slotId", "")) == slot_id), None)


def _resolve_slot_edit(event: Row, slots: Rows, arguments: Dict[str, Any], slot_id: Optional[str]) -> Row:
    """Validate one slot create-or-update and return its write shape."""
    write: Row = ss_rules.validate_slot_upsert(
        event_start_at=event.get("startAt"),
        event_end_at=event.get("endAt"),
        existing_slots=slots,
        slot_id=slot_id,
        label=arguments.get("label"),
        start_at=arguments.get("startAt"),
        end_at=arguments.get("endAt"),
        capacity=arguments.get("capacity"),
        expected_slot_version=arguments.get("expectedSlotVersion"),
    )
    return write


def _edit_slot(slot: Row, write: Row) -> Row:
    """The edited slot's stored shape: new window/capacity/label, bumped version."""
    return {**slot, **write, "version": store._int_of(slot.get("version")) + 1}


def _next_slots(slots: Rows, slot_id: Optional[str], write: Row, old: OptRow) -> Rows:
    """The event's slot list after the create or in-place edit."""
    if old is None:
        return slots + [{"slotId": str(uuid.uuid4()), "activeCount": 0, "version": 1, **write}]
    return [_edit_slot(slot, write) if str(slot.get("slotId", "")) == slot_id else slot for slot in slots]


def _active_signups(pk: str, prefix: str) -> Rows:
    """The ACTIVE signup rows under one ledger partition's sort-key prefix."""
    return [row for row in store._prefix_rows(pk, prefix) if row.get("status") == _ACTIVE_STATUS]


def _commit_row(db_profile_id: str, start_at: str, end_at: str, event_id: str, slot_id: str) -> Row:
    """One ACTIVE commitment row for a scout (the overlap-scan record)."""
    return {
        "pk": store._commit_pk(db_profile_id),
        "sk": store._commit_sk(start_at, event_id, slot_id),
        "status": _ACTIVE_STATUS,
        "startAt": start_at,
        "endAt": end_at,
        "showAndSellId": event_id,
        "slotId": slot_id,
    }


def _require_no_commit_conflict(db_profile_id: str, start_at: str, end_at: str, event_id: str, slot_id: str) -> None:
    """Refuse a window that would overlap one of the scout's other ACTIVE commitments."""
    rows = store._commit_rows(db_profile_id)
    if ss_rules.find_conflicting_commitment(rows, start_at, end_at, exclude_event_id=event_id, exclude_slot_id=slot_id):
        raise AppError(ErrorCode.CONFLICT, f"Scout {db_profile_id} already has a commitment overlapping this window")


def _slot_under_way(slot: OptRow, now: str) -> bool:
    """True when the slot's start instant is at or before ``now`` (both canonical UTC).

    A slot the event no longer carries (``None``) has no start to judge and is
    never under way: the caller's status gate still applies to it.
    """
    if slot is None:
        return False
    return datetime.fromisoformat(str(slot.get("startAt", ""))) <= datetime.fromisoformat(now)


def _require_self_service_window(effective_status: str, slot: OptRow, now: str, action: str, *, is_admin: bool) -> None:
    """The role x state x slot-time gate for scout self-service writes (signup/cancel).

    A unit admin operates on any event that is not FINALIZED/CANCELLED -- the
    caller has already run ``require_not_locked`` -- so the admin path returns
    immediately. A non-admin scout may ``action`` only while the event is
    SCHEDULED or ACTIVE and the slot's start is still ahead of ``now``: an
    ENDED or REOPENED event, or a slot already under way, refuses the write.
    Signup and cancel share this one gate, so a scout who could sign up can
    always cancel while the slot is still ahead, and nobody is trapped past
    the start without an admin able to release them.
    """
    if is_admin:
        return
    if effective_status not in _SELF_SERVICE_STATUSES:
        raise AppError(
            ErrorCode.CONFLICT,
            f"Scouts can only {action} on a SCHEDULED or ACTIVE Show & Sell event, not {effective_status}",
        )
    if _slot_under_way(slot, now):
        raise AppError(ErrorCode.CONFLICT, f"Scouts can only {action} for a slot that has not started yet")


def _guard_versions(signups: Rows) -> Dict[str, int]:
    """The scout guard version of every signup row, keyed by profile id."""
    return {str(s["profileId"]): store._guard_version(str(s["profileId"])) for s in signups}


def _revalidate_edit_window(
    bundle: Row, event_id: str, old: OptRow, new_start: str, new_end: str
) -> Tuple[Rows, Dict[str, int]]:
    """Re-check a moved slot's ACTIVE signups; guard versions are read before the scans.

    The new window must also stay at least as wide as every ACTIVE signup's
    confirmed work (``actualMinutes``): the finalization credit math and the
    work-confirmation validation both assume ``actualMinutes`` never exceeds
    the slot's whole-minute duration, so shrinking below a confirmed signup's
    minutes is a CONFLICT refused before anything is queued.
    """
    if old is None or (new_start == str(old.get("startAt")) and new_end == str(old.get("endAt"))):
        return [], {}
    slot_id = str(old.get("slotId", ""))
    signups = _active_signups(bundle["pk"], f"{store._SIGNUP_PREFIX}{event_id}#{slot_id}#")
    guards = _guard_versions(signups)
    new_minutes = ss_rules.slot_duration_minutes(new_start, new_end)
    for signup_row in signups:
        confirmed = store._int_of(signup_row.get("actualMinutes"))
        if confirmed > new_minutes:
            raise AppError(
                ErrorCode.CONFLICT,
                f"Slot window cannot drop below {confirmed} confirmed work minutes: "
                f"the new window spans {new_minutes} minutes",
            )
    for signup_row in signups:
        _require_no_commit_conflict(str(signup_row["profileId"]), new_start, new_end, event_id, slot_id)
    return signups, guards


def _queue_commit_move(
    unit: TransactUnitOfWork, signup_row: Row, write: Row, event_id: str, old_start: str, guard_version: int, now: str
) -> None:
    """Replace one scout's commitment; the delete fires only when the start actually moves."""
    db_profile_id = str(signup_row.get("profileId"))
    slot_id = str(signup_row.get("slotId"))
    ledger = store._ledger().table_name
    new_start = str(write["startAt"])
    old_key = {"pk": store._commit_pk(db_profile_id), "sk": store._commit_sk(old_start, event_id, slot_id)}
    if old_start != new_start:
        unit.delete(ledger, old_key)
    unit.put(ledger, _commit_row(db_profile_id, new_start, str(write["endAt"]), event_id, slot_id))
    store._queue_commit_guard_bump(unit, db_profile_id, guard_version, now)


def upsert_show_and_sell_slot(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Create or edit one slot; a moved window re-validates every signup's commitments."""
    bundle = _admin_bundle(arguments, caller_id)
    if (replay := store._check_replay(arguments, caller_id, "upsertShowAndSellSlot")) is not None:
        return dict(replay)
    event, now = bundle["event"], store._now_canonical()
    # §4.3: slots are an operational edit — locked only on FINALIZED/CANCELLED.
    ss_rules.require_not_locked(store._effective_status(event, now), "upsert slots on")
    slots = list(event.get("slots") or [])
    slot_id = payment._clean_text(arguments, "slotId") if arguments.get("slotId") is not None else None
    write, old = _resolve_slot_edit(event, slots, arguments, slot_id), _slot_by_id(slots, slot_id)
    new_start, new_end, event_id = str(write["startAt"]), str(write["endAt"]), str(event.get("showAndSellId", ""))
    new_slots = _next_slots(slots, slot_id, write, old)
    signups, guards = _revalidate_edit_window(bundle, event_id, old, new_start, new_end)
    expected_version = store._require_non_neg_int(arguments.get("expectedEventVersion"), "expectedEventVersion")
    result_id = f"{event_id}#{slot_id or 'new'}"

    def queue(unit: TransactUnitOfWork) -> Tuple[OptRow, None]:
        store._queue_event_slots_version(unit, bundle["pk"], event_id, new_slots, expected_version, now)
        if old is not None:
            old_start = str(old.get("startAt", ""))
            for signup_row in signups:
                db_profile_id = str(signup_row["profileId"])
                _queue_commit_move(unit, signup_row, write, event_id, old_start, guards[db_profile_id], now)
        updated = {**event, "slots": new_slots, "version": expected_version + 1, "updatedAt": now}
        return store._event_view(updated, now), None

    return store._commit_write(arguments, caller_id, "upsertShowAndSellSlot", result_id, queue)


def _new_slot_row(write: Row) -> Row:
    """The stored shape of one freshly created slot: a fresh id, zero signups, version 1."""
    return {"slotId": str(uuid.uuid4()), "activeCount": 0, "version": 1, **write}


def create_show_and_sell_slots(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Create several slots on one event in a single atomic, version-guarded write.

    The whole batch validates against the event window and the MAX_SLOTS cap
    before anything is queued, and ONE version-guarded event-row update carries
    every new slot under the caller-read ``expectedEventVersion``: a concurrent
    writer that versioned the event in between fails the transaction and the
    caller retries against a fresh read. No signup or commitment work rides the
    write -- new slots start empty (``activeCount: 0``) and untouched by any
    existing signup's window.
    """
    bundle = _admin_bundle(arguments, caller_id)
    if (replay := store._check_replay(arguments, caller_id, "createShowAndSellSlots")) is not None:
        return dict(replay)
    event, now = bundle["event"], store._now_canonical()
    # §4.3: slots are an operational edit — locked only on FINALIZED/CANCELLED.
    ss_rules.require_not_locked(store._effective_status(event, now), "create slots on")
    slots = list(event.get("slots") or [])
    writes = ss_rules.validate_bulk_slot_create(
        event_start_at=event.get("startAt"),
        event_end_at=event.get("endAt"),
        existing_slots=slots,
        items=arguments.get("slots"),
    )
    new_slots = slots + [_new_slot_row(write) for write in writes]
    expected_version = store._require_non_neg_int(arguments.get("expectedEventVersion"), "expectedEventVersion")
    event_id = str(event.get("showAndSellId", ""))

    def queue(unit: TransactUnitOfWork) -> Tuple[OptRow, None]:
        store._queue_event_slots_version(unit, bundle["pk"], event_id, new_slots, expected_version, now)
        updated = {**event, "slots": new_slots, "version": expected_version + 1, "updatedAt": now}
        return store._event_view(updated, now), None

    return store._commit_write(arguments, caller_id, "createShowAndSellSlots", event_id, queue)


def delete_show_and_sell_slot(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Remove a slot that has no active signups, under the event version guard."""
    bundle = _admin_bundle(arguments, caller_id)
    if (replay := store._check_replay(arguments, caller_id, "deleteShowAndSellSlot")) is not None:
        return dict(replay)
    event, now = bundle["event"], store._now_canonical()
    # §4.3: slots are an operational edit — locked only on FINALIZED/CANCELLED.
    ss_rules.require_not_locked(store._effective_status(event, now), "delete slots from")
    slot_id, slots = payment._clean_text(arguments, "slotId"), list(event.get("slots") or [])
    ss_rules.validate_slot_delete(slots, slot_id)
    expected_version = store._require_non_neg_int(arguments.get("expectedVersion"), "expectedVersion")
    event_id = str(event.get("showAndSellId", ""))
    remaining = [slot for slot in slots if str(slot.get("slotId", "")) != slot_id]

    def queue(unit: TransactUnitOfWork) -> Tuple[OptRow, None]:
        store._queue_event_slots_version(unit, bundle["pk"], event_id, remaining, expected_version, now)
        updated = {**event, "slots": remaining, "version": expected_version + 1, "updatedAt": now}
        return store._event_view(updated, now), None

    return store._commit_write(arguments, caller_id, "deleteShowAndSellSlot", f"{event_id}#{slot_id}", queue)


def _member_key(bundle: Row, db_profile_id: str) -> Row:
    """The base-table key of the scout's membership row under the unit partition."""
    return {"pk": f"{_UNIT_PK_PREFIX}{bundle['unitId']}", "sk": f"{bundle['ucSk']}{_MEMBER_SK_SEP}{db_profile_id}"}


def _require_membership(bundle: Row, db_profile_id: str, db_campaign_id: str) -> None:
    """The scout must hold an ACTIVE membership row tied to the seller campaign."""
    member = store._get_item(store._units(), _member_key(bundle, db_profile_id))
    if member is None or member.get("status") != _ACTIVE_STATUS:
        raise AppError(ErrorCode.NOT_FOUND, "Scout is not an active member of this unit campaign")
    if member.get("campaignId") != db_campaign_id:
        raise AppError(ErrorCode.CONFLICT, "The scout's membership is tied to a different seller campaign")


def _require_signup_free(bundle: Row, event_id: str, slot_id: str, db_profile_id: str) -> int:
    """An existing ACTIVE signup refuses a re-signup; return the row's version for the rewrite."""
    existing = store._get_item(store._ledger(), store._signup_key(bundle["pk"], event_id, slot_id, db_profile_id))
    if existing is not None and existing.get("status") == _ACTIVE_STATUS:
        raise AppError(ErrorCode.CONFLICT, "The scout is already signed up for this slot")
    return cast(int, store._int_of((existing or {}).get("version")))


def _signup_row(
    bundle: Row, event_id: str, slot_id: str, db_profile_id: str, db_campaign_id: str, prev_version: int, now: str
) -> Row:
    """The fresh ACTIVE signup row (or the rewrite of a cancelled one)."""
    return {
        **store._signup_key(bundle["pk"], event_id, slot_id, db_profile_id),
        "status": _ACTIVE_STATUS,
        "actualMinutes": 0,
        "version": prev_version + 1,
        "campaignId": db_campaign_id,
        "profileId": db_profile_id,
        "showAndSellId": event_id,
        "slotId": slot_id,
        "unitCampaignId": bundle["ucId"],
        "createdAt": now,
        "updatedAt": now,
    }


def _slots_with_active_shift(event: Row, slot_id: str, delta: int) -> Rows:
    """The event's slot list with one slot's activeCount shifted, floored at zero."""
    return [
        {**slot, "activeCount": max(0, store._int_of(slot.get("activeCount")) + delta)}
        if str(slot.get("slotId", "")) == slot_id
        else slot
        for slot in event.get("slots") or []
    ]


def _queue_signup_guard(unit: TransactUnitOfWork, bundle: Row, db_profile_id: str, db_campaign_id: str) -> None:
    """Probe the scout's ACTIVE membership inside the transaction (the linearizing guard)."""
    key, vals = _member_key(bundle, db_profile_id), {":active": _ACTIVE_STATUS, ":cid": db_campaign_id}
    expr, names = "#st = :active AND campaignId = :cid", {"#st": "status"}
    unit.condition_check(store._units().table_name, key, expr, expr_names=names, expr_values=vals)


def signup_scout_for_show_and_sell_slot(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Sign one of the caller's profiles up for an event slot."""
    bundle = store._load_event_bundle(payment._clean_text(arguments, "showAndSellId"))
    db_profile_id = ensure_profile_id(payment._clean_text(arguments, "profileId"))
    db_campaign_id = ensure_campaign_id(payment._clean_text(arguments, "campaignId"))
    assert db_profile_id is not None and db_campaign_id is not None  # pragma: no cover
    is_admin = store._authorize_unit_or_profile_write(bundle["unitId"], db_profile_id, caller_id)
    if (replay := store._check_replay(arguments, caller_id, "signupScoutForShowAndSellSlot")) is not None:
        return dict(replay)
    event, now = bundle["event"], store._now_canonical()
    effective = store._effective_status(event, now)
    # §4.3: signups are an operational edit — locked only on FINALIZED/CANCELLED.
    ss_rules.require_not_locked(effective, "sign up for")
    slot_id, event_id = payment._clean_text(arguments, "slotId"), str(event.get("showAndSellId", ""))
    _require_membership(bundle, db_profile_id, db_campaign_id)
    slot = _slot_by_id(event.get("slots"), slot_id)
    if slot is None or store._int_of(slot.get("activeCount")) >= store._int_of(slot.get("capacity")):
        raise AppError(ErrorCode.CONFLICT, "The slot does not exist or is already full")
    # The role x state x slot-time contract: the admin runs any unlocked event;
    # the scout's own signup needs SCHEDULED/ACTIVE and a slot still ahead.
    _require_self_service_window(effective, slot, now, "sign up", is_admin=is_admin)
    prev_version = _require_signup_free(bundle, event_id, slot_id, db_profile_id)
    # The guard version is read BEFORE the conflict scan: a concurrent commitment
    # write between the two fails the transaction's CAS instead of ordering behind it.
    guard_version = store._guard_version(db_profile_id)
    _require_no_commit_conflict(db_profile_id, str(slot["startAt"]), str(slot["endAt"]), event_id, slot_id)
    signup_row = _signup_row(bundle, event_id, slot_id, db_profile_id, db_campaign_id, prev_version, now)
    new_slots = _slots_with_active_shift(event, slot_id, 1)
    event_version, result_id = store._int_of(event.get("version")), f"{event_id}#{slot_id}#{db_profile_id}"

    def queue(unit: TransactUnitOfWork) -> Tuple[OptRow, None]:
        ledger = store._ledger().table_name
        _queue_signup_guard(unit, bundle, db_profile_id, db_campaign_id)
        store._queue_event_slots_version(unit, bundle["pk"], event_id, new_slots, event_version, now)
        store._queue_commit_guard_bump(unit, db_profile_id, guard_version, now)
        unit.put(ledger, _commit_row(db_profile_id, str(slot["startAt"]), str(slot["endAt"]), event_id, slot_id))
        unit.put(ledger, signup_row)
        return ss_rules.project_participant_signup(signup_row), None

    return store._commit_write(arguments, caller_id, "signupScoutForShowAndSellSlot", result_id, queue)


def _require_active_signup(bundle: Row, event_id: str, slot_id: str, db_profile_id: str, expected_version: int) -> Row:
    """The signup row must exist, be ACTIVE, and still carry the caller-read version."""
    signup = store._get_item(store._ledger(), store._signup_key(bundle["pk"], event_id, slot_id, db_profile_id))
    current = store._int_of((signup or {}).get("version"))
    if signup is None or signup.get("status") != _ACTIVE_STATUS or current != expected_version:
        raise AppError(ErrorCode.CONFLICT, "The signup is missing, already cancelled, or its version has changed")
    return cast(Row, signup)


def _queue_commit_delete(unit: TransactUnitOfWork, event: Row, event_id: str, slot_id: str, db_profile_id: str) -> None:
    """Delete the scout's commitment row for the cancelled signup."""
    slot = _slot_by_id(list(event.get("slots") or []), slot_id)
    if slot is None:
        return
    start, table = str(slot.get("startAt", "")), store._ledger().table_name
    unit.delete(table, {"pk": store._commit_pk(db_profile_id), "sk": store._commit_sk(start, event_id, slot_id)})


def cancel_show_and_sell_signup(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Cancel a scout's signup, freeing the slot's capacity and releasing the commitment."""
    bundle = store._load_event_bundle(payment._clean_text(arguments, "showAndSellId"))
    db_profile_id = ensure_profile_id(payment._clean_text(arguments, "profileId"))
    assert db_profile_id is not None  # pragma: no cover
    is_admin = store._authorize_unit_or_profile_write(bundle["unitId"], db_profile_id, caller_id)
    if (replay := store._check_replay(arguments, caller_id, "cancelShowAndSellSignup")) is not None:
        return dict(replay)
    event, now = bundle["event"], store._now_canonical()
    effective = store._effective_status(event, now)
    ss_rules.require_not_locked(effective, "cancel a signup for")
    slot_id, event_id = payment._clean_text(arguments, "slotId"), str(event.get("showAndSellId", ""))
    # The self-cancel window mirrors signup exactly (same gate, same inputs):
    # SCHEDULED/ACTIVE and a slot still ahead. A slot the event no longer
    # carries has no start to judge, so an orphaned signup stays cancellable
    # by its scout rather than trapping it behind an admin.
    _require_self_service_window(
        effective, _slot_by_id(list(event.get("slots") or []), slot_id), now, "cancel a signup", is_admin=is_admin
    )
    expected_version = store._require_non_neg_int(arguments.get("expectedVersion"), "expectedVersion")
    signup = _require_active_signup(bundle, event_id, slot_id, db_profile_id, expected_version)
    guard_version, event_version = store._guard_version(db_profile_id), store._int_of(event.get("version"))
    new_slots = _slots_with_active_shift(event, slot_id, -1)
    result_id = f"{event_id}#{slot_id}#{db_profile_id}"

    def queue(unit: TransactUnitOfWork) -> Tuple[OptRow, None]:
        ledger = store._ledger().table_name
        cond, vals = store._version_clause(expected_version), {":expectedVersion": expected_version}
        cancelled = {**signup, "status": _CANCELLED_STATUS, "actualMinutes": 0, "updatedAt": now}
        cancelled["version"] = expected_version + 1
        unit.put(ledger, cancelled, condition=cond, expr_names={"#v": "version"}, expr_values=vals)
        _queue_commit_delete(unit, event, event_id, slot_id, db_profile_id)
        store._queue_commit_guard_bump(unit, db_profile_id, guard_version, now)
        store._queue_event_slots_version(unit, bundle["pk"], event_id, new_slots, event_version, now)
        return ss_rules.project_participant_signup(cancelled), None

    return store._commit_write(arguments, caller_id, "cancelShowAndSellSignup", result_id, queue)


def _require_work_signups(bundle: Row, event_id: str, entries: Entries, db_caller: str, now: str) -> Rows:
    """Every work entry needs an ACTIVE signup; return the confirmed rows ready to write."""
    confirmed: Rows = []
    for slot_id, profile_id, minutes in entries:
        db_profile_id = ensure_profile_id(profile_id)
        assert db_profile_id is not None  # pragma: no cover
        signup = store._get_item(store._ledger(), store._signup_key(bundle["pk"], event_id, slot_id, db_profile_id))
        if signup is None or signup.get("status") != _ACTIVE_STATUS:
            raise AppError(ErrorCode.NOT_FOUND, f"No active signup for slot {slot_id}")
        updated = {**signup, "actualMinutes": minutes, "confirmedAt": now, "updatedAt": now}
        updated["confirmedByAccountId"] = db_caller
        updated["version"] = store._int_of(signup.get("version")) + 1
        confirmed.append(updated)
    return confirmed


def _work_result_views(pk: str, event_id: str, confirmed: Rows) -> Rows:
    """Every ACTIVE signup view, sorted by (slotId, profileId); seller names are memoized
    per profile: M distinct profiles cost M profile-GSI reads, not N signups."""
    updated_map = {(str(row.get("slotId", "")), str(row.get("profileId", ""))): row for row in confirmed}
    cache: Dict[str, Optional[str]] = {}
    real = ledger._seller_name

    def cached(profile_id: str) -> Optional[str]:
        if profile_id not in cache:
            cache[profile_id] = real(profile_id)
        return cache[profile_id]

    ledger._seller_name = cached
    try:
        views: Rows = []
        for row in _active_signups(pk, f"{store._SIGNUP_PREFIX}{event_id}#"):
            key = (str(row.get("slotId", "")), str(row.get("profileId", "")))
            views.append(store._signup_view(updated_map.get(key, row)))
        views.sort(key=lambda view: (view["slotId"], view["profileId"]))
    finally:
        ledger._seller_name = real
    return views


def confirm_show_and_sell_work(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Confirm the work scouts logged for the event and return every active signup."""
    bundle = _admin_bundle(arguments, caller_id)
    if (replay := store._check_replay(arguments, caller_id, "confirmShowAndSellWork")) is not None:
        return replay["signups"]
    event, now = bundle["event"], store._now_canonical()
    db_caller = payment._db_caller(caller_id)
    ss_rules.require_work_confirmable(store._effective_status(event, now))
    slots_by_id = {str(slot.get("slotId", "")): slot for slot in event.get("slots") or []}
    entries = ss_rules.validate_work_entries(arguments.get("work"), slots_by_id)
    event_id = str(event.get("showAndSellId", ""))
    expected_version = store._require_non_neg_int(arguments.get("expectedVersion"), "expectedVersion")
    confirmed = _require_work_signups(bundle, event_id, entries, db_caller, now)
    result_view = {"signups": _work_result_views(bundle["pk"], event_id, confirmed)}
    result_id = event_id

    def queue(unit: TransactUnitOfWork) -> Tuple[OptRow, None]:
        ledger = store._ledger().table_name
        for row in confirmed:
            unit.put(ledger, row)
        store._queue_event_fields_update(unit, bundle["pk"], event_id, {}, expected_version, now)
        return result_view, None

    return store._commit_write(arguments, caller_id, "confirmShowAndSellWork", result_id, queue)["signups"]
