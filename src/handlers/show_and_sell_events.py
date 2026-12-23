from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from . import unit_common as _uc
from .show_and_sell_common import (
    backfill_event_counts,
    backfill_event_payload_counts,
    event_admin_guard,
    event_detail,
    require_read_version,
)

AppError = _uc.AppError
ErrorCode = _uc.ErrorCode
IdempotentMutationRunner = _uc.IdempotentMutationRunner
SHOW_AND_SELL_ID_ARGUMENT = _uc.SHOW_AND_SELL_ID_ARGUMENT
WritePlan = _uc.WritePlan
campaign_admin_guard = _uc.campaign_admin_guard
idempotency_key = _uc.idempotency_key
once = _uc.once
replay = _uc.replay
require_input = _uc.require_input
require_unit_admin_or_not_found = _uc.require_unit_admin_or_not_found
resource_id = _uc.resource_id
update_fingerprint = _uc.update_fingerprint
get_logger = _uc.get_logger
inventory_models = _uc.inventory_models
cursor_scope = _uc.cursor_scope
decode_string_cursor = _uc.decode_string_cursor
keyset_page_response = _uc.keyset_page_response
parse_page_cursor = _uc.parse_page_cursor
parse_page_limit = _uc.parse_page_limit
show_and_sell_marker = _uc.show_and_sell_marker
show_and_sell_models = _uc.show_and_sell_models
unit_campaign_models = _uc.unit_campaign_models
unit_models = _uc.unit_models
utc_now_iso = _uc.utc_now_iso

CREATE_SHOW_AND_SELL_FIELD = "createShowAndSell"


UPDATE_SHOW_AND_SELL_FIELD = "updateShowAndSell"


CANCEL_SHOW_AND_SELL_FIELD = "cancelShowAndSell"


SHOW_AND_SELL_FIELD = "showAndSell"


SHOW_AND_SELLS_FIELD = "showAndSells"


_EVENT_INPUT_BOOKKEEPING = frozenset({"idempotency", "version", SHOW_AND_SELL_ID_ARGUMENT})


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


def create_show_and_sell(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = require_input(event)
    key = idempotency_key(payload)
    fingerprint = _uc.fingerprint(payload)
    unit_campaign_id = resource_id(payload, "unitCampaignId")

    campaign = unit_campaign_models.load_unit_campaign_or_not_found(unit_campaign_id)
    try:
        unit = unit_models.load_unit_or_not_found(str(campaign["unitId"]))
    except AppError as refused:
        if refused.error_code == ErrorCode.NOT_FOUND:
            raise AppError(ErrorCode.NOT_FOUND, "Unit Campaign not found") from None
        raise
    require_unit_admin_or_not_found(caller_id, str(campaign["unitId"]), "Unit Campaign not found")

    runner = IdempotentMutationRunner()
    keys = show_and_sell_marker(
        caller_id=caller_id, operation=CREATE_SHOW_AND_SELL_FIELD, scope=unit_campaign_id, idempotency_key=key
    )
    replayed = replay(runner, keys, fingerprint, CREATE_SHOW_AND_SELL_FIELD, _load_event_answer)
    if replayed is not None:
        return backfill_event_counts(replayed)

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
    build_result = once(lambda: event_detail(item))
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
        return backfill_event_counts(dict(outcome.result))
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
    return event_detail(show_and_sell_models.load_show_and_sell_or_not_found(stored_id))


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


def update_show_and_sell(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = require_input(event)
    key = idempotency_key(payload)
    fingerprint = update_fingerprint(payload)
    event_id = resource_id(payload, show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE)
    expected_version = _uc.expected_version(payload)

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )

    runner = IdempotentMutationRunner()
    keys = show_and_sell_marker(
        caller_id=caller_id, operation=UPDATE_SHOW_AND_SELL_FIELD, scope=event_id, idempotency_key=key
    )
    replayed = replay(runner, keys, fingerprint, UPDATE_SHOW_AND_SELL_FIELD, _load_event_answer)
    if replayed is not None:
        return backfill_event_counts(replayed)

    require_read_version(event_row, expected_version)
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
    build_result = once(lambda: _load_event_answer(event_id))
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
        return backfill_event_counts(dict(outcome.result))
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
    return {"event": event_detail(event_row), "releasedAllocations": released, "cancelledSignups": signups}


def _written_by_this_commit(row: Mapping[str, Any], cancelled_at: str) -> bool:
    status = str(row.get(show_and_sell_models.STATUS_ATTRIBUTE) or "")
    if status not in (inventory_models.ALLOCATION_CANCELLED, show_and_sell_models.SIGNUP_CANCELLED):
        return False
    return str(row.get(show_and_sell_models.UPDATED_AT_ATTRIBUTE) or "") == cancelled_at


def cancel_show_and_sell(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = require_input(event)
    key = idempotency_key(payload)
    fingerprint = _uc.fingerprint(payload)
    event_id = resource_id(payload, show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE)
    expected_version = _uc.expected_version(payload)
    reason = show_and_sell_models.normalize_cancellation_reason(payload.get("reason"))

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )

    runner = IdempotentMutationRunner()
    keys = show_and_sell_marker(
        caller_id=caller_id, operation=CANCEL_SHOW_AND_SELL_FIELD, scope=event_id, idempotency_key=key
    )
    replayed = replay(runner, keys, fingerprint, CANCEL_SHOW_AND_SELL_FIELD, _cancellation_answer)
    if replayed is not None:
        return backfill_event_payload_counts(replayed)

    require_read_version(event_row, expected_version)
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
    build_result = once(lambda: _cancellation_answer(event_id))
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
        return backfill_event_payload_counts(dict(outcome.result))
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


def show_and_sell(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    return event_detail(event_admin_guard(event, caller_id))


_GQL_SELECTION_TOKEN = re.compile(
    r"""
    (?P<skip>[\s,]+|\#[^\r\n]*)
    |(?P<block_string>\"\"\"(?:\\\"\"\"|.)*?\"\"\")
    |(?P<string>\"(?:\\.|[^\"\\\r\n])*\")
    |(?P<spread>\.\.\.)
    |(?P<symbol>[{}():@])
    |(?P<name>[_A-Za-z][_0-9A-Za-z]*)
    |(?P<other>[^\s,{}():@\"\#.]+)
    """,
    re.VERBOSE | re.DOTALL,
)


def _match_token_kind(match: re.Match[str]) -> Optional[str]:
    for kind, value in match.groupdict().items():
        if value is not None:
            return kind
    return None  # pragma: no cover


def _tokenize_selection_graphql(source: str) -> Optional[List[Tuple[str, str]]]:
    tokens: List[Tuple[str, str]] = []
    pos = 0
    for match in _GQL_SELECTION_TOKEN.finditer(source):
        if match.start() != pos:
            return None
        pos = match.end()
        kind = _match_token_kind(match)
        if kind is not None and kind != "skip":
            tokens.append((kind, match.group()))
    return tokens if pos == len(source) else None


def _skip_gql_parens(tokens: Sequence[Tuple[str, str]], index: int) -> Optional[int]:
    depth = 1
    index += 1
    while index < len(tokens):
        token = tokens[index]
        if token == ("symbol", "("):
            depth += 1
        elif token == ("symbol", ")"):
            depth -= 1
            if depth == 0:
                return index + 1
        index += 1
    return None


def _skip_gql_directives(tokens: Sequence[Tuple[str, str]], index: int) -> Optional[int]:
    while index < len(tokens) and tokens[index] == ("symbol", "@"):
        index += 1
        if index >= len(tokens) or tokens[index][0] != "name":
            return None
        index += 1
        if index < len(tokens) and tokens[index] == ("symbol", "("):
            skipped = _skip_gql_parens(tokens, index)
            if skipped is None:
                return None
            index = skipped
    return index


def _consume_gql_spread(
    tokens: Sequence[Tuple[str, str]], index: int, parent: str
) -> Optional[Tuple[Optional[str], int]]:
    inline = True
    if index < len(tokens) and tokens[index][0] == "name":
        if tokens[index][1] == "on":
            index += 1
            if index >= len(tokens) or tokens[index][0] != "name":
                return None
        else:
            inline = False
        index += 1
    skipped = _skip_gql_directives(tokens, index)
    if skipped is None:
        return None
    return (parent if inline else None), skipped


def _consume_gql_field(tokens: Sequence[Tuple[str, str]], index: int, parent: str) -> Optional[Tuple[str, int]]:
    field_name = tokens[index][1]
    index += 1
    if index < len(tokens) and tokens[index] == ("symbol", ":"):
        index += 1
        if index >= len(tokens) or tokens[index][0] != "name":
            return None
        field_name = tokens[index][1]
        index += 1
    if index < len(tokens) and tokens[index] == ("symbol", "("):
        skipped = _skip_gql_parens(tokens, index)
        if skipped is None:
            return None
        index = skipped
    skipped = _skip_gql_directives(tokens, index)
    if skipped is None:
        return None
    path = f"{parent}/{field_name}" if parent else field_name
    return path, skipped


def _step_selection_token(
    tokens: Sequence[Tuple[str, str]],
    index: int,
    stack: List[str],
    paths: set[str],
    spread_parents: set[str],
) -> Optional[int]:
    token = tokens[index]
    if token == ("spread", "..."):
        consumed = _consume_gql_spread(tokens, index + 1, stack[-1])
        if consumed is None:
            return None
        next_parent, index = consumed
        if next_parent is None:
            spread_parents.add(stack[-1])
            return index
        if index >= len(tokens) or tokens[index] != ("symbol", "{"):
            return None
        stack.append(next_parent)
        return index + 1
    if token[0] == "name":
        field = _consume_gql_field(tokens, index, stack[-1])
        if field is None:
            return None
        path, index = field
        paths.add(path)
        if index < len(tokens) and tokens[index] == ("symbol", "{"):
            stack.append(path)
            return index + 1
        return index
    return None


def _parse_gql_selection_set(source: str) -> Optional[Tuple[set[str], set[str]]]:
    tokens = _tokenize_selection_graphql(source)
    if not tokens or tokens[0] != ("symbol", "{"):
        return None
    stack: List[str] = [""]
    paths: set[str] = set()
    spread_parents: set[str] = set()
    index = 1
    while index < len(tokens):
        if tokens[index] == ("symbol", "}"):
            stack.pop()
            index += 1
            if not stack:
                return (paths, spread_parents) if index == len(tokens) else None
            continue
        next_index = _step_selection_token(tokens, index, stack, paths, spread_parents)
        if next_index is None:
            return None
        index = next_index
    return None


def _strip_selection_prefix(entries: set[str], root_field: str) -> set[str]:
    prefix = f"{root_field}/"
    stripped: set[str] = set()
    for entry in entries:
        if entry == root_field:
            stripped.add("")
        elif entry.startswith(prefix):
            stripped.add(entry[len(prefix) :])
        else:
            stripped.add(entry)
    return stripped


def _normalize_selection_root(paths: set[str], spread_parents: set[str], root_field: Any) -> Tuple[set[str], set[str]]:
    if not isinstance(root_field, str) or not root_field or "" in spread_parents:
        return paths, spread_parents
    prefix = f"{root_field}/"
    if root_field not in paths and not any(path.startswith(prefix) for path in paths):
        return paths, spread_parents
    normalized_paths = _strip_selection_prefix(paths, root_field)
    normalized_paths.discard("")
    return normalized_paths, _strip_selection_prefix(spread_parents, root_field)


def _selection_includes_field(paths: set[str], spread_parents: set[str], target: str) -> bool:
    if target in paths:
        return True
    parts = target.split("/")[:-1]
    ancestors = [""]
    for depth in range(len(parts)):
        ancestors.append("/".join(parts[: depth + 1]))
    return any(ancestor in spread_parents for ancestor in ancestors)


def _selected_event_children(event: Mapping[str, Any]) -> tuple[bool, bool, bool, bool]:
    info = event.get("info")
    graphql_selection = info.get("selectionSetGraphQL") if isinstance(info, Mapping) else None
    if not isinstance(graphql_selection, str):
        return True, True, True, True
    parsed = _parse_gql_selection_set(graphql_selection)
    if parsed is None:
        return True, True, True, True
    root_field = info.get("fieldName") if isinstance(info, Mapping) else None
    paths, spread_parents = _normalize_selection_root(parsed[0], parsed[1], root_field)
    if (not isinstance(root_field, str) or not root_field) and "items" not in paths and "" not in spread_parents:
        return True, True, True, True
    return (
        _selection_includes_field(paths, spread_parents, "items/allocations"),
        _selection_includes_field(paths, spread_parents, "items/slots"),
        _selection_includes_field(paths, spread_parents, "items/openAllocationCount"),
        _selection_includes_field(paths, spread_parents, "items/slotCount"),
    )


def _hydrate_event_page(event: Mapping[str, Any], page_items: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    include_allocations, include_slots, include_open_allocation_count, include_slot_count = _selected_event_children(
        event
    )
    allocations_by_event = (
        show_and_sell_models.batch_event_allocations(page_items)
        if page_items and (include_allocations or include_open_allocation_count)
        else {}
    )
    return [
        event_detail(
            row,
            include_allocations=include_allocations,
            include_slots=include_slots,
            include_open_allocation_count=include_open_allocation_count,
            include_slot_count=include_slot_count,
            allocation_rows=allocations_by_event.get(str(row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]), ()),
        )
        for row in page_items
    ]


def show_and_sells(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    campaign = campaign_admin_guard(event, caller_id, "unitCampaignId")
    unit_campaign_id = str(campaign["unitCampaignId"])
    filters = _event_list_filters(event)
    token = "#".join("" if filters[name] is None else str(filters[name]) for name in ("status", "startAt", "endAt"))
    scope = cursor_scope(f"{SHOW_AND_SELLS_FIELD}#{unit_campaign_id}#{token}")
    page_arg = _uc.page_argument(event)
    limit = parse_page_limit(page_arg)
    boundary = decode_string_cursor(scope, parse_page_cursor(page_arg), expected_count=2)
    next_cursor: List[str] = []
    rows, has_more = show_and_sell_models.list_campaign_events_page(
        unit_campaign_id,
        limit=limit,
        start_at=filters["startAt"],
        end_at=filters["endAt"],
        cursor_start_at=boundary[0] if boundary else None,
        cursor_pk=boundary[1] if boundary else None,
        select=lambda row: row if _event_in_window(row, filters) and _event_has_state(row, filters["status"]) else None,
        cursor_out=next_cursor,
    )
    page = dict(
        keyset_page_response(
            rows,
            has_more=has_more,
            scope=scope,
            boundary_of=lambda _row: next_cursor,
        )
    )
    page["items"] = _hydrate_event_page(event, page["items"])
    return page
