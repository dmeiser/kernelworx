"""Show & Sell operations: campaign reads, event lifecycle writes, and field dispatch.

One-way chain operations -> schedule_ops -> store; schedule mutations delegate unchanged.
"""

import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple, cast

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from domain import show_and_sell as ss_rules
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
    from storage.uow import TransactUnitOfWork
    from utils import appsync_types, errors, ids
    from utils.handlers import lambda_handler as with_error_handling
except ModuleNotFoundError:  # pragma: no cover
    from ..domain import show_and_sell as ss_rules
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
    from ..storage.uow import TransactUnitOfWork
    from ..utils import appsync_types, errors, ids
    from ..utils.handlers import lambda_handler as with_error_handling

get_caller_id, AppError, ErrorCode = appsync_types.get_caller_id, errors.AppError, errors.ErrorCode
ensure_campaign_id, require_profile_access = ids.ensure_campaign_id, store.require_profile_access
Row = Dict[str, Any]
Rows = List[Dict[str, Any]]
_CANCELLED_STATUS, _VOIDED_STATUS = "CANCELLED", "VOIDED"
_JOIN_PK, _ACTIVE_UC_ATTR = "CAMPAIGN_JOIN#", "activeUnitCampaignId"
_LIVE_STATUSES = frozenset({ss_rules.STATUS_SCHEDULED, ss_rules.STATUS_ACTIVE})
_RELEASE, _ZERO_DELTAS = ss_rules.MOVEMENT_EVENT_RELEASE, (0, 0, 0, 0)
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


def _opportunity(row: Row, metadata: Row, campaign_name: str, now: str, pk: str, profile_id: str) -> Row:
    """The participant-safe opportunity projection of one event row."""
    eid, slots = str(row.get("showAndSellId", "")), [store._slot_view(s) for s in row.get("slots") or []]
    kw: Row = {"unit_display_name": _unit_display_name(metadata), "unit_timezone": str(metadata.get("timezone", ""))}
    kw.update({"campaign_name": campaign_name, "effective_status": store._effective_status(row, now)})
    kw["my_signups"] = _my_signups(pk, eid, profile_id)
    return cast(Row, ss_rules.project_show_and_sell_opportunity({**row, "slots": slots}, **kw))


def _opportunity_views(uc_id: str, campaign_name: str, profile_id: str, inc_past: bool) -> Rows:
    """Participant-safe opportunity projections for one joined unit campaign, ordered by startAt."""
    unit_id, _uc_sk = campaign._split_unit_campaign_id(uc_id)
    metadata, pk, now = _unit_metadata(unit_id), store.ledger_pk(uc_id), store._now_canonical()
    rows = [r for r in store._prefix_rows(pk, store._EVENT_PREFIX) if _live_or_past(r, now, inc_past)]
    views = [_opportunity(r, metadata, campaign_name, now, pk, profile_id) for r in rows]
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
    return _opportunity_views(uc_id, name, profile_id, bool(arguments.get("includePast", False)))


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


def update_show_and_sell(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Edit the event's location, split method, or we-owe flag under the version guard."""
    bundle = store._event_admin_context(payment._clean_text(arguments, "showAndSellId"), caller_id)
    if (replay := store._check_replay(arguments, caller_id, "updateShowAndSell")) is not None:
        return dict(replay)
    event, now = bundle["event"], store._now_canonical()
    ss_rules.require_not_locked(store._effective_status(event, now), "update")
    expected_version = store._require_non_neg_int(arguments.get("expectedVersion"), "expectedVersion")
    updates, event_id = _event_field_updates(event, arguments), str(event.get("showAndSellId", ""))
    if updates.get("weOweEnabled") is False and _we_owe_activity(bundle["pk"], event_id):
        raise AppError(ErrorCode.CONFLICT, "Cannot disable We Owe while the event has We Owe sales or obligations")

    def queue(unit: TransactUnitOfWork) -> Tuple[Optional[Dict[str, Any]], None]:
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


def _queue_cancelled_put(unit: TransactUnitOfWork, table: str, row: Row, expected_version: int) -> None:
    """Put a rewritten ledger row, refused when its version moved since the read.

    The cancel cascade rewrites allocation and signup rows it read moments
    earlier; under the new any-unlocked-event contract a concurrent sale or
    signup write may have versioned one of them in between, so every rewrite
    carries its read version as a CAS. A lost CAS fails the whole
    TransactWriteItems, and the admin retries against a fresh read.
    """
    unit.put(
        table,
        row,
        condition=store._version_clause(expected_version),
        expr_names={"#v": "version"},
        expr_values={":expectedVersion": expected_version},
    )


def _queue_cancel_allocs(unit: TransactUnitOfWork, bundle: Row, event_id: str, now: str, actor: str, idem: str) -> Rows:
    names, table, views = ledger._catalog_products(bundle["catalogId"]), store._ledger().table_name, []
    for row in _event_allocations(bundle["pk"], event_id):
        if row.get("status") == ss_rules.STATUS_OPEN:
            released = store._int_of(row.get("releasedQty")) + store._int_of(row.get("remainingQty"))
            cancelled = _cancelled_row(row, now, remainingQty=0, releasedQty=released)
            pid = str(row.get("productId", ""))
            _queue_cancelled_put(unit, table, cancelled, store._int_of(row.get("version")))
            unit.put(table, _event_movement(bundle, str(uuid.uuid4()), _RELEASE, pid, event_id, now, actor, idem))
            views.append(store._allocation_view(cancelled, names))
    return views


def _queue_cancel_signups(unit: TransactUnitOfWork, pk: str, event: Row, event_id: str, now: str) -> Rows:
    signups = schedule._active_signups(pk, f"{store._SIGNUP_PREFIX}{event_id}#")
    guards = {pid: store._guard_version(pid) for pid in {str(row.get("profileId", "")) for row in signups}}
    views: Rows = []
    for row in signups:
        cancelled = _cancelled_row(row, now, actualMinutes=0)
        _queue_cancelled_put(unit, store._ledger().table_name, cancelled, store._int_of(row.get("version")))
        schedule._queue_commit_delete(unit, event, event_id, str(row.get("slotId", "")), str(row.get("profileId", "")))
        views.append(store._signup_view(cancelled))
    for profile_id, expected in guards.items():
        store._queue_commit_guard_bump(unit, profile_id, expected, now)
    return views


def cancel_show_and_sell(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Cancel an event that is not FINALIZED/CANCELLED: release allocations, cancel signups, zero slots.

    Cancellation is open to every unlocked status -- SCHEDULED, ACTIVE,
    ENDED, and REOPENED (``validate_cancel_event``) -- and lands as ONE
    transaction: the version-guarded event row, the version-guarded
    allocation releases and signup cancellations (``_queue_cancelled_put``),
    the commitment deletes with their guard bumps, and the idempotency
    marker. Any concurrent writer that versioned a row between this read and
    the commit fails the CAS and the whole write retries cleanly.
    """
    bundle = store._event_admin_context(payment._clean_text(arguments, "showAndSellId"), caller_id)
    if (replay := store._check_replay(arguments, caller_id, "cancelShowAndSell")) is not None:
        return dict(replay)
    event, now = bundle["event"], store._now_canonical()
    reason = ss_rules.validate_cancel_event(store._effective_status(event, now), arguments.get("reason"))
    expected_version = store._require_non_neg_int(arguments.get("expectedVersion"), "expectedVersion")
    idem, event_id = validate_idempotency_key(arguments.get("idempotencyKey")), str(event.get("showAndSellId", ""))
    slots = [{**slot, "activeCount": 0} for slot in event.get("slots") or []]
    changes: Dict[str, Any] = {"status": _CANCELLED_STATUS, "cancellationReason": reason, "slots": slots}
    actor = payment._db_caller(caller_id)
    updated: Row = {**event, **changes, "version": expected_version + 1, "updatedAt": now}

    def queue(unit: TransactUnitOfWork) -> Tuple[Optional[Dict[str, Any]], None]:
        _queue_cancel_allocs(unit, bundle, event_id, now, actor, idem)
        _queue_cancel_signups(unit, bundle["pk"], event, event_id, now)
        store._queue_event_fields_update(unit, bundle["pk"], event_id, changes, expected_version, now)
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
