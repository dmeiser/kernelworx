"""Show & Sell operations: campaign reads, event lifecycle writes, and field dispatch.

One-way chain operations -> schedule_ops -> store; schedule mutations delegate unchanged.
"""

import uuid
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, cast

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from domain import show_and_sell as ss_rules
    from domain import show_and_sell_sales as sales_rules
    from domain.units import validate_idempotency_key
    from handlers import inventory_ledger_ops as ledger
    from handlers import reporting_dataset_ops as reporting
    from handlers import show_and_sell_dataset_ops as dataset
    from handlers import show_and_sell_finalize_ops as finalize
    from handlers import show_and_sell_sales_ops as sales
    from handlers import show_and_sell_schedule_ops as schedule
    from handlers import show_and_sell_store as store
    from handlers import show_and_sell_we_owe_ops as we_owe
    from handlers import unit_campaign_ops as campaign
    from handlers import unit_payment_ops as payment
    from storage.uow import _MAX_TRANSACTION_ITEMS, TransactUnitOfWork
    from utils import appsync_types, errors, ids
    from utils.handlers import lambda_handler as with_error_handling
except ModuleNotFoundError:  # pragma: no cover
    from ..domain import show_and_sell as ss_rules
    from ..domain import show_and_sell_sales as sales_rules
    from ..domain.units import validate_idempotency_key
    from ..handlers import inventory_ledger_ops as ledger
    from ..handlers import reporting_dataset_ops as reporting
    from ..handlers import show_and_sell_dataset_ops as dataset
    from ..handlers import show_and_sell_finalize_ops as finalize
    from ..handlers import show_and_sell_sales_ops as sales
    from ..handlers import show_and_sell_schedule_ops as schedule
    from ..handlers import show_and_sell_store as store
    from ..handlers import show_and_sell_we_owe_ops as we_owe
    from ..handlers import unit_campaign_ops as campaign
    from ..handlers import unit_payment_ops as payment
    from ..storage.uow import _MAX_TRANSACTION_ITEMS, TransactUnitOfWork
    from ..utils import appsync_types, errors, ids
    from ..utils.handlers import lambda_handler as with_error_handling

get_caller_id, AppError, ErrorCode = appsync_types.get_caller_id, errors.AppError, errors.ErrorCode
ensure_campaign_id, require_profile_access = ids.ensure_campaign_id, store.require_profile_access
Row = Dict[str, Any]
Rows = List[Dict[str, Any]]
_CANCELLED_STATUS, _VOIDED_STATUS, _REOPENED_STATUS = "CANCELLED", "VOIDED", "REOPENED"
_JOIN_PK, _ACTIVE_UC_ATTR = "CAMPAIGN_JOIN#", "activeUnitCampaignId"
_LIVE_STATUSES = frozenset({ss_rules.STATUS_SCHEDULED, ss_rules.STATUS_ACTIVE})
_RELEASE, _ZERO_DELTAS = ss_rules.MOVEMENT_EVENT_RELEASE, (0, 0, 0, 0)
# The fixed transaction ops every lifecycle write carries: the event-row update plus the idempotency marker.
_FIXED_TX_OPS = 2
# The CONFLICT messages the ARCH-1 financial-state guards raise (the cancel and
# reschedule guards share them, parameterized by the refused action), the
# reschedule's state/work gates, and the oversized-cascade refusals.
_MSG_ACTIVE_SALES = (
    "An event with active sales cannot be {action}: void mistaken sales first, "
    "or finalize the event to settle real sales"
)
_MSG_OPEN_OBLIGATIONS = (
    "An event with open We Owe obligations cannot be {action}: fulfill the obligations "
    "or void the sales that created them first"
)
_MSG_CANCEL_RETURN_VARIANCE = (
    "A reopened event with prior stock return variance cannot be cancelled: "
    "re-finalize the event to settle the return variance first"
)
_MSG_CANCEL_TOO_LARGE = (
    "This event has too many open allocations and active signups to cancel in a single "
    "transaction; cancel some signups or clear allocations first and retry"
)
_MSG_RESCHEDULE_TOO_LARGE = (
    "This event has too many open allocations and active signups to reschedule in a single "
    "transaction; move some signups or clear allocations first and retry"
)
_MSG_RESCHEDULE_DOUBLE_BOOKED = "The scout is already double-booked across the rescheduled event's slots"
_MSG_RESCHEDULE_FINALIZATION = (
    "An event with prior finalization history cannot be rescheduled: re-finalize it before moving its window"
)
_MSG_RESCHEDULE_CONFIRMED_WORK = (
    "An event with confirmed scout work cannot be rescheduled into the future: "
    "the confirmed work anchors the event's current window"
)
_QUERY_FIELDS = frozenset(
    {"unitCampaignShowAndSells", "showAndSellSchedule", "scoutCampaignOpportunities", "showAndSellDataset"}
    | {"unitCampaignWeOweObligations", "unitCampaignCreditSummaries", "unitCampaignDataset"}
    | {"unitCampaignOrderLines", "scoutCampaignDataset"}
)
_event_allocations, _unit_display_name = dataset._event_allocations, dataset._unit_display_name
_seller_campaign_row, _unit_metadata = reporting._seller_campaign_row, reporting._unit_metadata


def _resolve_arguments(field: str, event: Dict[str, Any]) -> Dict[str, Any]:
    raw: Dict[str, Any] = event.get("arguments") or {}
    if field in _QUERY_FIELDS:
        return raw
    if not isinstance(wrapped := raw.get("input"), dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Missing input")
    return wrapped


def unit_campaign_show_and_sells(arguments: Dict[str, Any], caller_id: str) -> Rows:
    """Every Show & Sell event on the unit campaign, ordered by start time."""
    bundle, now = (
        store._unit_campaign_context(payment._clean_text(arguments, "unitCampaignId"), caller_id),
        store._now_canonical(),
    )
    views = [store._event_view(row, now) for row in store._prefix_rows(bundle["pk"], store._EVENT_PREFIX)]
    views.sort(key=lambda view: view["startAt"])
    return views


def show_and_sell_schedule(arguments: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """The unit admin's schedule view: the event, its allocations, and every signup."""
    bundle = store._event_admin_context(payment._clean_text(arguments, "showAndSellId"), caller_id)
    event, now, pk = bundle["event"], store._now_canonical(), bundle["pk"]
    event_id, names = str(event.get("showAndSellId", "")), ledger._catalog_products(bundle["catalogId"])
    view: Row = {"event": store._event_view(event, now), "unitTimezone": str(bundle["metadata"].get("timezone", ""))}
    view["allocations"] = [store._allocation_view(row, names) for row in _event_allocations(pk, event_id)]
    view["signups"] = [store._signup_view(row) for row in store._prefix_rows(pk, f"{store._SIGNUP_PREFIX}{event_id}#")]
    return view


def _active_uc_id(db_campaign_id: str) -> str:
    guard = store._get_item(store._units(), {"pk": f"{_JOIN_PK}{db_campaign_id}", "sk": store._GUARD_SK})
    return str((guard or {}).get(_ACTIVE_UC_ATTR, ""))


def _live_or_past(row: Row, now: str, include_past: bool) -> bool:
    return str(row.get("status", "")) != _CANCELLED_STATUS and (
        include_past or store._effective_status(row, now) in _LIVE_STATUSES
    )


def _my_signups(pk: str, event_id: str, profile_id: str) -> Rows:
    i, active = store._int_of, schedule._active_signups(pk, f"{store._SIGNUP_PREFIX}{event_id}#")
    rows = [{**r, "actualMinutes": i(r.get("actualMinutes")), "version": i(r.get("version"))} for r in active]
    return [
        cast(Row, ss_rules.project_participant_signup(r)) for r in rows if str(r.get("profileId", "")) == profile_id
    ]


def _opportunity(
    row: Row,
    metadata: Row,
    campaign_name: str,
    now: str,
    pk: str,
    profile_id: str,
    catalog_products: Rows,
    active_methods: Rows,
) -> Row:
    """The participant-safe opportunity projection of one event row."""
    eid, slots = str(row.get("showAndSellId", "")), [store._slot_view(s) for s in row.get("slots") or []]
    kw: Row = {"unit_display_name": _unit_display_name(metadata), "unit_timezone": str(metadata.get("timezone", ""))}
    kw.update({"campaign_name": campaign_name, "effective_status": store._effective_status(row, now)})
    kw["my_signups"] = _my_signups(pk, eid, profile_id)
    kw["catalog_products"] = catalog_products
    kw["unit_payment_methods"] = active_methods
    return cast(Row, ss_rules.project_show_and_sell_opportunity({**row, "slots": slots}, **kw))


def _opportunity_views(uc_id: str, campaign_name: str, profile_id: str, inc_past: bool, catalog_id: str) -> Rows:
    """Participant-safe opportunity projections for one joined unit campaign, ordered by startAt."""
    unit_id, _uc_sk = campaign._split_unit_campaign_id(uc_id)
    metadata, pk, now = _unit_metadata(unit_id), store.ledger_pk(uc_id), store._now_canonical()
    rows = [r for r in store._prefix_rows(pk, store._EVENT_PREFIX) if _live_or_past(r, now, inc_past)]
    if not rows:
        return []
    # The booth-sheet extras load ONCE per call, never once per event: the
    # unit campaign's catalog products, and the hosting unit's STRICTLY
    # ACTIVE payment methods (a participant must never see an inactive or
    # archived method on the sales sheet or the QR sign).
    catalog_products = dataset._product_views(catalog_id)
    active_methods = [m for m in dataset._unit_payment_methods_summary(metadata, unit_id) if m["isActive"]]
    views = [
        _opportunity(r, metadata, campaign_name, now, pk, profile_id, catalog_products, active_methods) for r in rows
    ]
    views.sort(key=lambda view: view["startAt"])
    return views


def scout_campaign_opportunities(arguments: Dict[str, Any], caller_id: str) -> Rows:
    """The participant-safe opportunities the caller's seller campaign can sign up for."""
    db_campaign_id = ensure_campaign_id(payment._clean_text(arguments, "campaignId"))
    assert db_campaign_id is not None  # pragma: no cover
    campaign_row = _seller_campaign_row(db_campaign_id)
    profile_id = str(campaign_row.get("profileId", ""))
    require_profile_access(caller_id, profile_id, "READ")
    uc_id = _active_uc_id(db_campaign_id)
    if not uc_id:
        return []
    # The opportunity's campaignName is the HOSTING UNIT CAMPAIGN's name (schema.graphql),
    # not the seller campaign's own name.
    unit_id, uc_sk = campaign._split_unit_campaign_id(uc_id)
    uc_row = campaign._load_unit_campaign(unit_id, uc_sk)
    name = str(uc_row.get("campaignName", ""))
    catalog_id = str(uc_row.get("catalogId", ""))
    return _opportunity_views(uc_id, name, profile_id, bool(arguments.get("includePast", False)), catalog_id)


def create_show_and_sell(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Schedule a new event: the event row and its lookup pointer land in ONE transaction."""
    bundle = store._unit_campaign_context(payment._clean_text(arguments, "unitCampaignId"), caller_id)
    if (replay := store._check_replay(arguments, caller_id, "createShowAndSell")) is not None:
        return dict(replay)
    event_id, now = str(uuid.uuid4()), store._now_canonical()
    start_at, end_at = ss_rules.validate_event_window(arguments.get("startAt"), arguments.get("endAt"))
    location_name = ss_rules.validate_location_name(arguments.get("locationName"))
    address = ss_rules.validate_optional_address(arguments.get("address"))
    default_split = str(bundle["metadata"].get("splitDefault", ""))
    split_method = ss_rules.validate_split_method(arguments.get("splitMethod"), default_split)
    we_owe, uc_id, uid = bool(arguments.get("weOweEnabled", False)), bundle["ucId"], bundle["unitId"]
    event: Row = {**store._event_key(bundle["pk"], event_id), "showAndSellId": event_id, "unitId": uid}
    event.update({"unitCampaignId": uc_id, "locationName": location_name, "address": address, "startAt": start_at})
    event.update({"endAt": end_at, "status": ss_rules.STATUS_SCHEDULED, "splitMethod": split_method})
    event.update({"weOweEnabled": we_owe, "slots": [], "productIds": [], "version": 1})
    event.update({"createdAt": now, "updatedAt": now})
    ptr: Row = {**store._lookup_key(event_id), "unitId": uid, "unitCampaignId": uc_id}
    ptr.update({"createdAt": now, "updatedAt": now})

    def queue(unit: TransactUnitOfWork) -> Tuple[Optional[Dict[str, Any]], None]:
        unit.put(store._ledger().table_name, event, condition="attribute_not_exists(pk)")
        unit.put(store._ledger().table_name, ptr, condition="attribute_not_exists(pk)")
        return store._event_view(event, now), None

    return store._commit_write(arguments, caller_id, "createShowAndSell", event_id, queue)


def _we_owe_activity(pk: str, event_id: str) -> bool:
    """True when the event still carries We Owe sales or obligations, so disabling the flag is refused."""
    sales = we_owe._event_sales(pk, event_id)
    owed = any(line["weOweQty"] > 0 for sale in sales if sale["status"] != _VOIDED_STATUS for line in sale["lineItems"])
    return owed or bool(we_owe._event_we_owes(pk, event_id))


def _reschedule_window(event: Row, arguments: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    """The validated (startAt, endAt) pair when the caller actually moves the window, else None."""
    window = ss_rules.validate_optional_event_window(arguments.get("startAt"), arguments.get("endAt"))
    if window is None:
        return None
    new_start, new_end = window
    if new_start == str(event.get("startAt", "")) and new_end == str(event.get("endAt", "")):
        return None
    return new_start, new_end


def _moved_slots(old_slots: Rows, new_slots: Rows) -> List[Tuple[Row, Row]]:
    """The (old, new) pairs of the slots whose stored window actually changed."""
    by_id = {str(slot.get("slotId", "")): slot for slot in new_slots}
    pairs: List[Tuple[Row, Row]] = []
    for old in old_slots:
        new = by_id.get(str(old.get("slotId", "")), old)
        start_moved = str(old.get("startAt", "")) != str(new.get("startAt", ""))
        end_moved = str(old.get("endAt", "")) != str(new.get("endAt", ""))
        if start_moved or end_moved:
            pairs.append((old, new))
    return pairs


def _moved_signups(pk: str, event_id: str, moved: Dict[str, Row]) -> Rows:
    """Every ACTIVE signup of the event's moved slots, each carrying its new window.

    ONE event-wide signup scan replaces the per-slot queries (rows of unmoved
    slots are filtered out by slot id), and each moved slot's new window must
    stay at least as wide as the signup's confirmed work -- the same floor
    ``schedule._revalidate_edit_window`` enforces on a slot edit: shrinking a
    moved slot below a confirmed signup's minutes is a CONFLICT.
    """
    rows: Rows = []
    for row in schedule._active_signups(pk, f"{store._SIGNUP_PREFIX}{event_id}#"):
        new_slot = moved.get(str(row.get("slotId", "")))
        if new_slot is None:
            continue
        new_start, new_end = str(new_slot.get("startAt", "")), str(new_slot.get("endAt", ""))
        _require_minutes_fit(row, new_start, new_end)
        rows.append({**row, "newStartAt": new_start, "newEndAt": new_end})
    return rows


def _require_minutes_fit(signup: Row, new_start: str, new_end: str) -> None:
    """The moved slot's new window must span at least the signup's confirmed work minutes."""
    confirmed = store._int_of(signup.get("actualMinutes"))
    new_minutes = ss_rules.slot_duration_minutes(new_start, new_end)
    if confirmed > new_minutes:
        raise AppError(
            ErrorCode.CONFLICT,
            f"Slot window cannot drop below {confirmed} confirmed work minutes: "
            f"the new window spans {new_minutes} minutes",
        )


def _is_moved_commitment(row: Row, event_id: str, moved_ids: Set[str]) -> bool:
    """True when the row is one of this event's moved slots' own commitments.

    The reschedule transaction deletes those rows, so they never conflict
    with the moved windows: a scout holding two moving slots must not see one
    slot's soon-to-be-deleted old window refuse the other's new one.
    """
    return str(row.get("showAndSellId", "")) == event_id and str(row.get("slotId", "")) in moved_ids


def _kept_commitment_rows(profile_id: str, event_id: str, moved_ids: Set[str]) -> Rows:
    """The scout's commitment rows EXCEPT this event's moved slots' own rows."""
    kept: Rows = []
    for row in store._commit_rows(profile_id):
        if not _is_moved_commitment(row, event_id, moved_ids):
            kept.append(row)
    return kept


def _require_no_reschedule_commit_conflicts(event_id: str, signups: Rows, moved_ids: Set[str]) -> None:
    """Each moved signup's new window must clear the scout's other ACTIVE commitments.

    The scout's commitment rows are read ONCE per distinct scout (not once per
    signup), and this event's moved slots' own rows are excluded -- the
    transaction deletes them. The scout's unmoved slots here and every other
    event's commitments stay in the scan; the moved slots' pairwise overlap
    among their NEW windows is ``_require_no_moved_slot_conflicts``' job.
    """
    rows_by_profile: Dict[str, Rows] = {}
    for signup in signups:
        profile_id = str(signup.get("profileId", ""))
        if profile_id not in rows_by_profile:
            rows_by_profile[profile_id] = _kept_commitment_rows(profile_id, event_id, moved_ids)
        rows = rows_by_profile[profile_id]
        conflict = ss_rules.find_conflicting_commitment(rows, signup.get("newStartAt"), signup.get("newEndAt"))
        if conflict is not None:
            raise AppError(ErrorCode.CONFLICT, f"Scout {profile_id} already has a commitment overlapping this window")


def _reschedule_signup_moves(
    bundle: Row, event_id: str, moved_slots: List[Tuple[Row, Row]]
) -> Tuple[Rows, Dict[str, int]]:
    """Every ACTIVE signup of the moved slots, each carrying its new window, plus the guard versions.

    When no slots moved (empty slot list or same-date window edit), skips the
    event signup scan entirely. Otherwise the moved slots' map drives ONE
    event-wide signup scan and the scouts' commitment rows are read once per
    distinct scout. Guard versions are read BEFORE the scans: a concurrent
    commitment write between the two fails the transaction's CAS instead of
    ordering behind it.
    """
    if not moved_slots:
        return [], {}
    moved = {str(old_slot.get("slotId", "")): new_slot for old_slot, new_slot in moved_slots}
    signups = _moved_signups(bundle["pk"], event_id, moved)
    guards = _signup_guard_versions(signups)
    _require_no_reschedule_commit_conflicts(event_id, signups, set(moved))
    _require_no_moved_slot_conflicts(signups)
    return signups, guards


def _moved_slot_commitments(signups: Rows, signup: Row) -> Rows:
    """Synthetic ACTIVE commitment rows for the other moved slots this scout holds."""
    profile_id, slot_id = str(signup.get("profileId", "")), str(signup.get("slotId", ""))
    return [
        {
            "showAndSellId": str(row.get("showAndSellId", "")),
            "slotId": str(row.get("slotId", "")),
            "startAt": row.get("newStartAt"),
            "endAt": row.get("newEndAt"),
            "status": "ACTIVE",
        }
        for row in signups
        if str(row.get("profileId", "")) == profile_id and str(row.get("slotId", "")) != slot_id
    ]


def _require_no_moved_slot_conflicts(signups: Rows) -> None:
    """Refuse a scout whose moved slots' new windows double-book each other."""
    for signup in signups:
        siblings = _moved_slot_commitments(signups, signup)
        conflict = ss_rules.find_conflicting_commitment(siblings, signup.get("newStartAt"), signup.get("newEndAt"))
        if conflict is not None:
            raise AppError(ErrorCode.CONFLICT, _MSG_RESCHEDULE_DOUBLE_BOOKED)


def _require_reschedule_transaction_fits(
    open_allocs: Rows, signups: Rows, guards: Dict[str, int], moved: List[Tuple[Row, Row]]
) -> None:
    """Refuse a reschedule whose transaction would exceed TransactWriteItems' 100-op bound.

    The reschedule queues the event-row update (carrying the new slots) and
    the idempotency marker (2 fixed ops), one ALLOC# rewrite plus one BAL#
    CAS write per OPEN allocation, one commitment put per moved signup plus
    one delete per signup whose slot's start actually moves (an endAt-only
    move reuses the commitment's sort key), and one guard bump per distinct
    profile. An oversized reschedule is refused as a retryable CONFLICT,
    never the uow's internal INVALID_INPUT, so the caller can shed work and
    retry.
    """
    start_moves = {
        str(old_slot.get("slotId", "")): str(old_slot.get("startAt", "")) != str(new_slot.get("startAt", ""))
        for old_slot, new_slot in moved
    }
    moves = sum(2 if start_moves.get(str(signup.get("slotId", "")), False) else 1 for signup in signups)
    total = _FIXED_TX_OPS + 2 * len(open_allocs) + moves + len(guards)
    if total > _MAX_TRANSACTION_ITEMS:
        raise AppError(ErrorCode.CONFLICT, _MSG_RESCHEDULE_TOO_LARGE)


def _reschedule_balance_versions(pk: str, event_id: str, allocs: Rows, new_start: str, new_end: str) -> Dict[str, int]:
    """Each product's BAL# version, refusing concurrent over-capacity windows (ARCH-1).

    Every OPEN allocation's NEW window is evaluated against the product's
    sellable kernel stock: a window that would push CONCURRENT assignments
    past the stock is a CONFLICT (the same sweep-line rule the assignment
    mutation enforces), while sequential over-assignment only warns and
    passes. The BAL# version read here rides the transaction as a delta-0 CAS
    so a concurrent balance write on the same product is ordered behind this
    reschedule instead of racing its capacity decision.
    """
    versions: Dict[str, int] = {}
    for row in allocs:
        pid = str(row.get("productId", ""))
        balance = ledger._read_balance(pk, pid)
        versions[pid] = store._int_of(balance.get("version"))
        remaining = store._int_of(row.get("remainingQty"))
        if remaining > 0:
            sellable = ledger._int_of(balance.get("kernelPhysicalQty"))
            sellable -= ledger._int_of(balance.get("soldInPossessionQty"))
            ss_rules.evaluate_product_allocation_window(
                product_id=pid,
                product_name=pid,
                sellable_kernel_qty=sellable,
                open_allocations=_open_allocs(pk, pid),
                target_event_id=event_id,
                target_start_at=new_start,
                target_end_at=new_end,
                target_remaining_qty=remaining,
            )
    return versions


def _require_reschedule_state_gate(event: Row, effective_status: str) -> None:
    """Refuse rescheduling an event that carries prior finalization history.

    A REOPENED event -- or any event still carrying a finalization id -- has
    unresolved financial history from a prior finalization: it must be
    re-finalized, not rescheduled, or the finalization's stock and credit math
    falls out of sync with the event's new window. Non-window edits stay open on
    every unlocked status; only the window move is gated here.
    """
    if effective_status == _REOPENED_STATUS or event.get("latestFinalizationId"):
        raise AppError(ErrorCode.CONFLICT, _MSG_RESCHEDULE_FINALIZATION)


def _require_reschedule_work_free(pk: str, event_id: str, new_start: str, now: str) -> None:
    """Refuse moving an event with confirmed work back into the future.

    A window starting ahead of ``now`` reverts the event to SCHEDULED, but
    the scouts' confirmed work (``actualMinutes`` or the ``confirmedAt``
    audit stamp) already anchors it: moving such an event into the future
    would strand that confirmation, so it is refused with a CONFLICT. An
    event moving within or past its current window keeps the confirmation.
    """
    if new_start <= now:
        return
    for signup in schedule._active_signups(pk, f"{store._SIGNUP_PREFIX}{event_id}#"):
        if store._int_of(signup.get("actualMinutes")) > 0 or signup.get("confirmedAt") is not None:
            raise AppError(ErrorCode.CONFLICT, _MSG_RESCHEDULE_CONFIRMED_WORK)


def _require_reschedule_preconditions(pk: str, event: Row, event_id: str, now: str, new_start: str) -> None:
    """The reschedule's financial/work-state gate: every refusal rides a retryable CONFLICT.

    A reschedule is refused on a REOPENED event (or one carrying a
    finalization id), on an event with active sales or open We Owe
    obligations, and on an event moving into the future while scouts carry
    confirmed work. Non-window field edits never ride this gate.
    """
    _require_reschedule_state_gate(event, store._effective_status(event, now))
    _require_no_active_sales(pk, event_id, action="rescheduled")
    _require_no_open_obligations(pk, event_id, action="rescheduled")
    _require_reschedule_work_free(pk, event_id, new_start, now)


def _reschedule_plan(bundle: Row, event: Row, arguments: Dict[str, Any], now: str) -> Optional[Dict[str, Any]]:
    """The full reschedule plan when the caller moves the event window, else None.

    The plan carries the new window and slot list (the event-row update rides
    those), the moved slots' ACTIVE signups with their guard versions, and the
    event's OPEN allocation rows with their BAL# versions -- every gate,
    conflict scan, and the transaction-size bound run BEFORE the transaction
    is built.
    """
    window = _reschedule_window(event, arguments)
    if window is None:
        return None
    new_start, new_end = window
    event_id = str(event.get("showAndSellId", ""))
    pk = bundle["pk"]
    _require_reschedule_preconditions(pk, event, event_id, now, new_start)
    old_slots = list(event.get("slots") or [])
    unit_timezone = str(bundle["metadata"].get("timezone") or "UTC")
    next_slots = ss_rules.plan_rescheduled_slots(
        old_slots, str(event.get("startAt", "")), new_start, new_end, unit_timezone
    )
    moved = _moved_slots(old_slots, next_slots)
    signups, guards = _reschedule_signup_moves(bundle, event_id, moved)
    allocs = _open_allocation_rows(pk, event_id)
    balances = _reschedule_balance_versions(pk, event_id, allocs, new_start, new_end)
    _require_reschedule_transaction_fits(allocs, signups, guards, moved)
    plan: Dict[str, Any] = {
        "pk": pk,
        "startAt": new_start,
        "endAt": new_end,
        "slots": next_slots,
        "signups": signups,
        "guards": guards,
        "allocs": allocs,
        "balances": balances,
    }
    return plan


def _queue_moved_commitment(unit: TransactUnitOfWork, event: Row, event_id: str, signup: Row) -> None:
    """Replace one moved signup's commitment: put the new-window row, deleting the old only on a start move.

    A commitment's sort key carries the slot's START instant, so an endAt-only
    move (old_start == new_start) reuses the same key: queueing both a Delete
    and a Put on one key would make TransactWriteItems reject the whole
    transaction, so the delete fires only when the start actually moves.
    """
    db_profile_id, slot_id = str(signup.get("profileId", "")), str(signup.get("slotId", ""))
    old_slot = schedule._slot_by_id(list(event.get("slots") or []), slot_id) or {}
    old_start = str(old_slot.get("startAt", ""))
    new_start = str(signup.get("newStartAt", ""))
    if old_start != new_start:
        schedule._queue_commit_delete(unit, event, event_id, slot_id, db_profile_id)
    unit.put(
        store._ledger().table_name,
        schedule._commit_row(
            db_profile_id, str(signup.get("newStartAt", "")), str(signup.get("newEndAt", "")), event_id, slot_id
        ),
    )


def _queue_reschedule_allocations(unit: TransactUnitOfWork, plan: Dict[str, Any], now: str) -> None:
    """Queue each OPEN allocation's version-guarded window rewrite and its BAL# CAS write.

    The delta-0 BAL# CAS carries the version the capacity read saw, so a
    concurrent balance write on the same product between that read and the
    commit fails this transaction and the admin retries against fresh reads
    (the ARCH-1 serialization on ``BAL#<pid>``).
    """
    table = store._ledger().table_name
    pk = str(plan["pk"])
    for pid, bal_version in plan["balances"].items():
        ledger._queue_balance(unit, pk, pid, "kernelPhysicalQty", 0, bal_version, now)
    new_start, new_end = str(plan["startAt"]), str(plan["endAt"])
    for row in plan["allocs"]:
        expected = store._int_of(row.get("version"))
        rewritten = {**row, "startAt": new_start, "endAt": new_end, "updatedAt": now, "version": expected + 1}
        store._queue_versioned_put(unit, table, rewritten, expected)


def _queue_reschedule_writes(
    unit: TransactUnitOfWork, plan: Dict[str, Any], event: Row, event_id: str, now: str
) -> None:
    """Queue the reschedule's commitment moves, guard bumps, allocation rewrites, and BAL# CAS writes."""
    for signup in plan["signups"]:
        _queue_moved_commitment(unit, event, event_id, signup)
    for profile_id, guard_version in plan["guards"].items():
        store._queue_commit_guard_bump(unit, profile_id, guard_version, now)
    _queue_reschedule_allocations(unit, plan, now)


def update_show_and_sell(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Edit the event's location, window, split method, or we-owe flag under the version guard.

    Non-window edits (location, address, split method, we-owe flag) are open
    on every unlocked status. A reschedule (startAt + endAt together) moves
    the event window and every slot onto it in ONE transaction, but only for
    an event with no financial or work state to strand: a REOPENED event (or
    one carrying a finalization id), an event with active sales or open We Owe
    obligations, and an event moving into the future while scouts carry
    confirmed work all refuse with a CONFLICT. Slots shift by the unit
    timezone's local-date delta, moved slots' ACTIVE signups have their
    commitments replaced, and the event's OPEN allocations are rewritten onto
    the new window -- each product's BAL# version rides the transaction as a
    delta-0 CAS so the concurrency and capacity decisions cannot be raced.
    """
    bundle = store._event_admin_context(payment._clean_text(arguments, "showAndSellId"), caller_id)
    if (replay := store._check_replay(arguments, caller_id, "updateShowAndSell")) is not None:
        return dict(replay)
    event, now = bundle["event"], store._now_canonical()
    ss_rules.require_not_locked(store._effective_status(event, now), "update")
    expected_version = store._require_non_neg_int(arguments.get("expectedVersion"), "expectedVersion")
    updates, event_id = _event_field_updates(event, arguments), str(event.get("showAndSellId", ""))
    if updates.get("weOweEnabled") is False and _we_owe_activity(bundle["pk"], event_id):
        raise AppError(ErrorCode.CONFLICT, "Cannot disable We Owe while the event has We Owe sales or obligations")
    plan = _reschedule_plan(bundle, event, arguments, now)
    if plan is not None:
        updates["startAt"], updates["endAt"], updates["slots"] = plan["startAt"], plan["endAt"], plan["slots"]

    def queue(unit: TransactUnitOfWork) -> Tuple[Optional[Dict[str, Any]], None]:
        if plan is not None:
            _queue_reschedule_writes(unit, plan, event, event_id, now)
        store._queue_event_fields_update(unit, bundle["pk"], event_id, updates, expected_version, now)
        return store._event_view({**event, **updates, "version": expected_version + 1, "updatedAt": now}, now), None

    return store._commit_write(arguments, caller_id, "updateShowAndSell", event_id, queue)


def _event_field_updates(event: Row, arguments: Dict[str, Any]) -> Dict[str, Any]:
    updates: Dict[str, Any] = {}
    if arguments.get("locationName") is not None:
        updates["locationName"] = ss_rules.validate_location_name(arguments["locationName"])
    if "address" in arguments:
        updates["address"] = ss_rules.validate_optional_address(arguments["address"])
    if arguments.get("splitMethod") is not None:
        updates["splitMethod"] = ss_rules.validate_split_method(arguments["splitMethod"], event.get("splitMethod", ""))
    if arguments.get("weOweEnabled") is not None:
        updates["weOweEnabled"] = bool(arguments["weOweEnabled"])
    return updates


def _event_movement(bundle: Row, mid: str, kind: str, pid: str, event_id: str, now: str, actor: str, idem: str) -> Any:
    return ledger._movement_row(bundle, mid, kind, pid, _ZERO_DELTAS, now, actor, idem, showAndSellId=event_id)


def _cancelled_row(row: Row, now: str, **changes: Any) -> Row:
    cancelled: Row = {
        **row,
        "status": _CANCELLED_STATUS,
        "updatedAt": now,
        "version": store._int_of(row.get("version")) + 1,
    }
    cancelled.update(changes)
    return cancelled


def _return_variance_by_product(final_rows: Rows) -> Dict[str, int]:
    """The net stock return variance each product's FINAL# rows applied to its BAL# row.

    Every finalization records the incremental ``varianceQty`` it counted and
    applies that same delta to the product's balance row, so the stranded
    adjustment left on ``BAL#<pid>`` after a suspension is the NET sum across
    all of the event's finalizations -- not any single row's.
    """
    totals: Dict[str, int] = {}
    for row in final_rows:
        for line in row.get("returnLines") or []:
            pid = str(line.get("productId", ""))
            totals[pid] = totals.get(pid, 0) + store._int_of(line.get("varianceQty"))
    return totals


def _require_no_active_sales(pk: str, event_id: str, *, action: str = "cancelled") -> None:
    """Refuse the action on an event that still carries active (non-voided) sales."""
    if dataset._active_sales(we_owe._event_sales(pk, event_id)):
        raise AppError(ErrorCode.CONFLICT, _MSG_ACTIVE_SALES.format(action=action))


def _require_no_open_obligations(pk: str, event_id: str, *, action: str = "cancelled") -> None:
    """Refuse the action on an event that still carries open We Owe obligations.

    Obligations key off ``WE_OWE#<weOweId>`` (not an event-scoped prefix) and
    are matched to the event by their ``showAndSellId`` attribute, so this
    rides the shared ``_event_we_owes`` reader rather than a prefix scan.
    """
    obligations = we_owe._event_we_owes(pk, event_id)
    open_obligations = [view for view in obligations if view["status"] == sales_rules.WE_OWE_STATUS_OPEN]
    if open_obligations:
        raise AppError(ErrorCode.CONFLICT, _MSG_OPEN_OBLIGATIONS.format(action=action))


def _require_no_stranded_variance(pk: str, event_id: str) -> None:
    """Refuse cancelling a reopened event whose finalizations left net BAL# return variance."""
    variances = _return_variance_by_product(dataset._event_finalization_rows(pk, event_id))
    stranded = [pid for pid, total in variances.items() if total != 0]
    if stranded:
        raise AppError(ErrorCode.CONFLICT, _MSG_CANCEL_RETURN_VARIANCE)


def _require_cancellable_ledger(pk: str, event_id: str) -> None:
    """The ARCH-1 precondition: no live sales, open obligations, or stranded return variance.

    Cancellation unwinds only the event's own stock and commitment state; it
    never touches the financial ledger. An event that still carries active
    sales, open We Owe obligations, or net return variance from a suspended
    finalization must have those settled (void or finalize) first, so the
    cancel is refused with a retryable CONFLICT rather than stranding them.
    """
    _require_no_active_sales(pk, event_id)
    _require_no_open_obligations(pk, event_id)
    _require_no_stranded_variance(pk, event_id)


def _open_allocation_rows(pk: str, event_id: str) -> Rows:
    """The event's OPEN allocation rows -- the only ones the cancel cascade releases."""
    return [row for row in _event_allocations(pk, event_id) if row.get("status") == ss_rules.STATUS_OPEN]


def _signup_guard_versions(signups: Rows) -> Dict[str, int]:
    """Each distinct signup profile's current GUARD version (the commitment-race CAS)."""
    return {pid: store._guard_version(pid) for pid in {str(row.get("profileId", "")) for row in signups}}


def _require_cancel_transaction_fits(open_allocs: Rows, signups: Rows, guards: Dict[str, int]) -> None:
    """Refuse a cancel cascade that would exceed TransactWriteItems' 100-op bound.

    The cascade queues two ops per open allocation (the guarded release put
    plus its EVENT_RELEASE movement), two per signup (the cancellation put
    plus its commitment delete), one guard bump per distinct profile, the
    event-row update, and the idempotency marker -- ``2 + 2A + 2S + G`` total.
    A cascade that would exceed the bound is refused as a retryable CONFLICT,
    never the uow's internal INVALID_INPUT, so the caller can shed work and retry.
    """
    total = _FIXED_TX_OPS + 2 * len(open_allocs) + 2 * len(signups) + len(guards)
    if total > _MAX_TRANSACTION_ITEMS:
        raise AppError(ErrorCode.CONFLICT, _MSG_CANCEL_TOO_LARGE)


def _queue_cancel_allocs(
    unit: TransactUnitOfWork, bundle: Row, event_id: str, now: str, actor: str, idem: str, allocs: Rows
) -> None:
    """Queue each OPEN allocation's version-guarded release and its EVENT_RELEASE movement.

    The catalog product names and allocation views are deliberately NOT read
    here: the release movement carries the product id alone, so an in-window
    catalog GetItem would be pure dead weight inside the OCC window.
    """
    table = store._ledger().table_name
    for row in allocs:
        released = store._int_of(row.get("releasedQty")) + store._int_of(row.get("remainingQty"))
        cancelled = _cancelled_row(row, now, remainingQty=0, releasedQty=released)
        pid = str(row.get("productId", ""))
        store._queue_versioned_put(unit, table, cancelled, store._int_of(row.get("version")))
        unit.put(table, _event_movement(bundle, str(uuid.uuid4()), _RELEASE, pid, event_id, now, actor, idem))


def _queue_cancel_signups(
    unit: TransactUnitOfWork, event: Row, event_id: str, now: str, signups: Rows, guards: Dict[str, int]
) -> None:
    """Queue each ACTIVE signup's cancellation, its commitment delete, and each guard bump.

    A cancelled signup clears its work confirmation (``actualMinutes`` and the
    ``confirmedAt``/``confirmedByAccountId`` audit pair) so no stale credit
    survives; the admin signup views that read the seller-name GSI are NOT
    built here, keeping that lookup out of the OCC window.
    """
    table = store._ledger().table_name
    for row in signups:
        cancelled = _cancelled_row(row, now, actualMinutes=0, confirmedAt=None, confirmedByAccountId=None)
        store._queue_versioned_put(unit, table, cancelled, store._int_of(row.get("version")))
        schedule._queue_commit_delete(unit, event, event_id, str(row.get("slotId", "")), str(row.get("profileId", "")))
    for profile_id, expected in guards.items():
        store._queue_commit_guard_bump(unit, profile_id, expected, now)


def cancel_show_and_sell(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Cancel an event that is not FINALIZED/CANCELLED: release allocations, cancel signups, zero slots.

    Cancellation is open to every unlocked status -- SCHEDULED, ACTIVE,
    ENDED, and REOPENED (``validate_cancel_event``; the reason itself is
    optional, None or blank recording no reason) -- and lands as ONE
    transaction: the version-guarded event row, the version-guarded
    allocation releases and signup cancellations (``_queue_versioned_put``),
    the commitment deletes with their guard bumps, and the idempotency
    marker. Any concurrent writer that versioned a row between this read and
    the commit fails the CAS and the whole write retries cleanly.

    Before queuing, the event's ledger state is screened
    (``_require_cancellable_ledger``): active sales, open We Owe obligations,
    or net return variance from a suspended finalization all refuse the
    cancel with a CONFLICT, and a cascade that would exceed the 100-op
    transaction bound is refused before it is built
    (``_require_cancel_transaction_fits``).
    """
    bundle = store._event_admin_context(payment._clean_text(arguments, "showAndSellId"), caller_id)
    if (replay := store._check_replay(arguments, caller_id, "cancelShowAndSell")) is not None:
        return dict(replay)
    event, now = bundle["event"], store._now_canonical()
    reason = ss_rules.validate_cancel_event(store._effective_status(event, now), arguments.get("reason"))
    expected_version = store._require_non_neg_int(arguments.get("expectedVersion"), "expectedVersion")
    idem, event_id = validate_idempotency_key(arguments.get("idempotencyKey")), str(event.get("showAndSellId", ""))
    pk = bundle["pk"]
    _require_cancellable_ledger(pk, event_id)
    open_allocs = _open_allocation_rows(pk, event_id)
    signups = schedule._active_signups(pk, f"{store._SIGNUP_PREFIX}{event_id}#")
    guards = _signup_guard_versions(signups)
    _require_cancel_transaction_fits(open_allocs, signups, guards)
    slots = [{**slot, "activeCount": 0} for slot in event.get("slots") or []]
    changes: Dict[str, Any] = {
        "status": _CANCELLED_STATUS,
        "cancellationReason": reason,
        "slots": slots,
        "roundingDraftByProfileId": {},
    }
    actor = payment._db_caller(caller_id)
    updated: Row = {**event, **changes, "version": expected_version + 1, "updatedAt": now}

    def queue(unit: TransactUnitOfWork) -> Tuple[Optional[Dict[str, Any]], None]:
        _queue_cancel_allocs(unit, bundle, event_id, now, actor, idem, open_allocs)
        _queue_cancel_signups(unit, event, event_id, now, signups, guards)
        store._queue_event_fields_update(unit, pk, event_id, changes, expected_version, now)
        return store._event_view(updated, now), None

    return store._commit_write(arguments, caller_id, "cancelShowAndSell", event_id, queue)


def _open_allocs(pk: str, pid: str) -> Rows:
    rows = [r for r in store._prefix_rows(pk, store._alloc_sk(pid, "")) if r.get("status") == ss_rules.STATUS_OPEN]
    return [{**r, "remainingQty": store._int_of(r.get("remainingQty"))} for r in rows]


def _existing_alloc(pk: str, uc_id: str, eid: str, pid: str, start: str, end: str) -> Row:
    raw = store._get_item(store._ledger(), {"pk": pk, "sk": store._alloc_sk(pid, eid)})
    zero = {"allocatedQty": 0, "soldQty": 0, "releasedQty": 0, "remainingQty": 0, "version": 0}
    if raw is None:
        base = {"unitCampaignId": uc_id, "showAndSellId": eid, "productId": pid, "status": ss_rules.STATUS_RELEASED}
        return {**base, "startAt": start, "endAt": end, **zero}
    return {**raw, **{k: store._int_of(raw.get(k)) for k in zero}}


def _allocation_plans(
    bundle: Row, event: Row, validated: List[Tuple[str, int]], names: Dict[str, str], now: str
) -> Tuple[Rows, Rows]:
    """Plan each product's allocation row, post-write position, and over-assignment warning."""
    a, o, s, u = ledger._demand_sums(bundle)
    pk, uc_id, eid = bundle["pk"], str(bundle["ucId"]), str(event.get("showAndSellId", ""))
    start, end = str(event.get("startAt", "")), str(event.get("endAt", ""))
    out: Rows = []
    warns: Rows = []
    for pid, target in validated:
        name, balance = names.get(pid, pid), ledger._read_balance(pk, pid)
        bal_v = store._int_of(balance.get("version"))
        existing = _existing_alloc(pk, uc_id, eid, pid, start, end)
        sellable = ledger._int_of(balance.get("kernelPhysicalQty")) - ledger._int_of(balance.get("soldInPossessionQty"))
        win: Row = {"product_id": pid, "product_name": name, "sellable_kernel_qty": sellable}
        win.update({"open_allocations": _open_allocs(pk, pid), "target_event_id": eid, "target_start_at": start})
        warning = ss_rules.evaluate_product_allocation_window(**win, target_end_at=end, target_remaining_qty=target)
        planned = ss_rules.plan_allocation_update(existing, target)
        mov = planned.pop("movementType")
        assigned = a.get(pid, 0) + target - store._int_of(existing.get("remainingQty"))
        sums = {"assigned": assigned, "owed": o.get(pid, 0), "scout": s.get(pid, 0), "unfulfilled": u.get(pid, 0)}
        pos = ledger._position_from(pid, name, {**balance, "version": bal_v + 1, "updatedAt": now}, sums)
        entry: Row = {"movement": mov, "pid": pid, "position": pos, "bal_version": bal_v}
        if mov is not None:
            row: Row = {"pk": pk, "sk": store._alloc_sk(pid, eid), "productId": pid, "showAndSellId": eid}
            row.update({**planned, "unitCampaignId": uc_id, "startAt": start, "endAt": end, "updatedAt": now})
            entry["row"] = {**row, "version": store._int_of(existing.get("version")) + 1}
        entry["view"] = store._allocation_view(entry.get("row", existing), names)
        out.append(entry)
        if warning is not None:
            warns.append(warning)
    return out, warns


def assign_show_and_sell_inventory(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Reserve kernel stock for the event's products; concurrent over-assignment conflicts."""
    bundle = store._event_admin_context(payment._clean_text(arguments, "showAndSellId"), caller_id)
    if (replay := store._check_replay(arguments, caller_id, "assignShowAndSellInventory")) is not None:
        return dict(replay)
    event, now, pk = bundle["event"], store._now_canonical(), bundle["pk"]
    ss_rules.require_not_locked(store._effective_status(event, now), "assign inventory")
    expected_version = store._require_non_neg_int(arguments.get("expectedVersion"), "expectedVersion")
    idem, actor = validate_idempotency_key(arguments.get("idempotencyKey")), payment._db_caller(caller_id)
    names = ledger._catalog_products(bundle["catalogId"])
    validated = ss_rules.validate_allocation_batch(arguments.get("items"), names.keys())
    event_id = str(event.get("showAndSellId", ""))
    plans, warns = _allocation_plans(bundle, event, validated, names, now)
    product_ids = sorted(set(event.get("productIds", [])) | {pid for pid, _ in validated})
    updated: Row = {**event, "productIds": product_ids, "version": expected_version + 1, "updatedAt": now}
    result: Row = {"event": store._event_view(updated, now), "warnings": warns}
    result.update({"allocations": [plan["view"] for plan in plans], "positions": [plan["position"] for plan in plans]})

    def queue(unit: TransactUnitOfWork) -> Tuple[Optional[Dict[str, Any]], None]:
        store._queue_event_fields_update(unit, pk, event_id, {"productIds": product_ids}, expected_version, now)
        for plan in plans:
            pid = str(plan["pid"])
            if plan.get("row") is not None:
                unit.put(store._ledger().table_name, plan["row"])
                movement = _event_movement(bundle, str(uuid.uuid4()), plan["movement"], pid, event_id, now, actor, idem)
                unit.put(store._ledger().table_name, movement)
            ledger._queue_balance(unit, pk, pid, "kernelPhysicalQty", 0, plan["bal_version"], now)
        return result, None

    return store._commit_write(arguments, caller_id, "assignShowAndSellInventory", event_id, queue)


_FIELD_HANDLERS: Dict[str, Callable[[Dict[str, Any], str], Any]] = {
    "unitCampaignShowAndSells": unit_campaign_show_and_sells,
    "showAndSellSchedule": show_and_sell_schedule,
    "scoutCampaignOpportunities": scout_campaign_opportunities,
    "showAndSellDataset": dataset.show_and_sell_dataset,
    "unitCampaignWeOweObligations": we_owe.unit_campaign_we_owe_obligations,
    "unitCampaignCreditSummaries": dataset.unit_campaign_credit_summaries,
    "unitCampaignDataset": reporting.unit_campaign_dataset,
    "unitCampaignOrderLines": reporting.unit_campaign_order_lines,
    "scoutCampaignDataset": reporting.scout_campaign_dataset,
    "createShowAndSell": create_show_and_sell,
    "updateShowAndSell": update_show_and_sell,
    "cancelShowAndSell": cancel_show_and_sell,
    "assignShowAndSellInventory": assign_show_and_sell_inventory,
    "createShowAndSellSlots": schedule.create_show_and_sell_slots,
    "upsertShowAndSellSlot": schedule.upsert_show_and_sell_slot,
    "deleteShowAndSellSlot": schedule.delete_show_and_sell_slot,
    "signupScoutForShowAndSellSlot": schedule.signup_scout_for_show_and_sell_slot,
    "cancelShowAndSellSignup": schedule.cancel_show_and_sell_signup,
    "confirmShowAndSellWork": schedule.confirm_show_and_sell_work,
    "createShowAndSellSale": sales.create_show_and_sell_sale,
    "correctShowAndSellSale": sales.correct_show_and_sell_sale,
    "voidShowAndSellSale": sales.void_show_and_sell_sale,
    "setWeOweReservation": we_owe.set_we_owe_reservation,
    "fulfillWeOwe": we_owe.fulfill_we_owe,
    "updateShowAndSellRoundingDraft": dataset.update_show_and_sell_rounding_draft,
    "finalizeShowAndSell": finalize.finalize_show_and_sell,
    "reopenShowAndSell": finalize.reopen_show_and_sell,
}


@with_error_handling  # type: ignore[untyped-decorator]
def lambda_handler(event: Dict[str, Any], context: Any) -> Any:
    """Route one Show & Sell field, enforcing a signed-in caller."""
    caller_id = get_caller_id(event)
    if caller_id is None:
        raise AppError(ErrorCode.UNAUTHORIZED, "You must be signed in to use Show & Sell operations")
    field = str(event.get("info", {}).get("fieldName", ""))
    if (handler := _FIELD_HANDLERS.get(field)) is None:
        raise AppError(ErrorCode.INVALID_INPUT, f"Unsupported operation: {field}")
    return handler(_resolve_arguments(field, event), caller_id)
