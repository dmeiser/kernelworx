from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from . import show_and_sell_preview as _preview
from . import unit_common as _uc

with_error_handling = _uc.with_error_handling
AppError = _uc.AppError
ErrorCode = _uc.ErrorCode
SHOW_AND_SELL_ID_ARGUMENT = _uc.SHOW_AND_SELL_ID_ARGUMENT
optional_argument = _uc.optional_argument
optional_boolean = _uc.optional_boolean
query_argument = _uc.query_argument
batch_check_profile_access = _uc.batch_check_profile_access
check_profile_access = _uc.check_profile_access
custody_payload = _uc.custody_payload
ensure_profile_id = _uc.ensure_profile_id
finalization_preview_for_row = _preview.finalization_preview_for_row
get_logger = _uc.get_logger
inventory_models = _uc.inventory_models
cursor_scope = _uc.cursor_scope
decode_string_cursor = _uc.decode_string_cursor
keyset_page_response = _uc.keyset_page_response
paginate_keyset_page = _uc.paginate_keyset_page
parse_page_cursor = _uc.parse_page_cursor
parse_page_limit = _uc.parse_page_limit
require_profile_access = _uc.require_profile_access
route_unit_event = _uc.route_unit_event
scout_campaign_read_scope = _uc.scout_campaign_read_scope
show_and_sell_finalization_models = _uc.show_and_sell_finalization_models
show_and_sell_models = _uc.show_and_sell_models
unit_auth = _uc.unit_auth
unit_campaign_models = _uc.unit_campaign_models
unit_models = _uc.unit_models
utc_now_iso = _uc.utc_now_iso

MY_SCOUT_CUSTODY_FIELD = "myScoutCustody"


MY_SCOUT_CUSTODY_SCOPES_FIELD = "myScoutCustodyScopes"


UNIT_CAMPAIGN_OPPORTUNITIES_FIELD = "unitCampaignOpportunities"


UNIT_CAMPAIGN_SCOPE_NAME_FIELD = "unitCampaignScopeName"


SHOW_AND_SELL_OPPORTUNITY_FIELD = "showAndSellOpportunity"


SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD = "scoutCampaignCreditAllocations"


SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD = "scoutCampaignPendingAllocations"


MY_COMMITMENTS_FIELD = "myScoutCommitments"


SIGNUP_CALENDAR_FIELD = "showAndSellSignupCalendarData"


def _profile_linked_to_unit_campaign(campaign: Mapping[str, Any], profile_id: str, caller_id: str) -> bool:
    """True when the profile has a recorded association with the Unit Campaign."""
    unit_campaign_id = str(campaign["unitCampaignId"])
    if unit_campaign_models.read_membership(unit_campaign_id, profile_id) is not None:
        return True
    if inventory_models.campaign_custody_rows(unit_campaign_id, profile_id=profile_id, consistent=False):
        return True
    return bool(_eligible_scout_ids(caller_id, unit_campaign_id))


def _require_unit_or_profile_access(
    campaign: Mapping[str, Any], profile_id: str, caller_id: str, *, require_campaign_link: bool = False
) -> None:
    try:
        unit_auth.require_unit_admin(caller_id, str(campaign["unitId"]))
    except AppError as admin_refused:
        if admin_refused.error_code != ErrorCode.NOT_FOUND:
            raise
        try:
            require_profile_access(caller_id, profile_id, "READ")
        except AppError as refused:
            if refused.error_code in (ErrorCode.FORBIDDEN, ErrorCode.NOT_FOUND):
                raise AppError(ErrorCode.NOT_FOUND, "Unit Campaign not found") from None
            raise
        if require_campaign_link and not _profile_linked_to_unit_campaign(campaign, profile_id, caller_id):
            raise AppError(ErrorCode.NOT_FOUND, "Unit Campaign not found") from None


def _unit_campaign_scope_name(event: Dict[str, Any], caller_id: str) -> str:
    campaign: Dict[str, Any] = dict(
        unit_campaign_models.load_unit_campaign_or_not_found(query_argument(event, "unitCampaignId"))
    )
    profile_id = str(
        ensure_profile_id(inventory_models.normalize_inventory_id(query_argument(event, "profileId"), "profileId"))
    )
    _require_unit_or_profile_access(campaign, profile_id, caller_id, require_campaign_link=True)
    return str(campaign["campaignName"])


def _my_scout_custody(event: Dict[str, Any], caller_id: str) -> List[Dict[str, Any]]:
    profile_id = str(
        ensure_profile_id(inventory_models.normalize_inventory_id(query_argument(event, "profileId"), "profileId"))
    )
    campaign: Dict[str, Any] = dict(
        unit_campaign_models.load_unit_campaign_or_not_found(query_argument(event, "unitCampaignId"))
    )
    _require_unit_or_profile_access(campaign, profile_id, caller_id)
    rows = inventory_models.campaign_custody_rows(
        str(campaign["unitCampaignId"]), profile_id=profile_id, consistent=False
    )
    return [custody_payload(row) for row in rows]


def _my_scout_custody_scopes(event: Dict[str, Any], caller_id: str) -> List[Dict[str, Any]]:
    profile_id = str(
        ensure_profile_id(inventory_models.normalize_inventory_id(query_argument(event, "profileId"), "profileId"))
    )
    try:
        require_profile_access(caller_id, profile_id, "READ")
    except AppError as refused:
        if refused.error_code != ErrorCode.FORBIDDEN:
            raise
        raise AppError(ErrorCode.NOT_FOUND, f"Profile {profile_id} not found") from refused
    return [
        {
            "unitCampaignId": str(row["unitCampaignId"]),
            "profileId": str(row["profileId"]),
            "campaignId": str(row["campaignId"]),
        }
        for row in inventory_models.scout_custody_scopes(profile_id)
    ]


def _unit_campaign_opportunities(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    campaign = unit_campaign_models.load_unit_campaign_or_not_found(query_argument(event, "unitCampaignId"))
    unit_campaign_id = str(campaign["unitCampaignId"])
    include_past = bool((event.get("arguments") or {}).get("includePast"))

    try:
        eligible = _eligible_scout_ids(caller_id, unit_campaign_id)
    except AppError as refused:
        if refused.error_code in (ErrorCode.FORBIDDEN, ErrorCode.NOT_FOUND):
            raise AppError(ErrorCode.NOT_FOUND, "Unit Campaign not found") from None
        raise
    if not eligible:
        raise AppError(ErrorCode.NOT_FOUND, "Unit Campaign not found")

    active_ids, former_ids = _roster_membership_split(eligible)
    all_ids = list(active_ids) + list(former_ids)
    unit = unit_models.load_unit_or_not_found(str(campaign["unitId"]))
    scope = cursor_scope(f"{UNIT_CAMPAIGN_OPPORTUNITIES_FIELD}#{unit_campaign_id}#{caller_id}#{int(include_past)}")
    page_arg = _uc.page_argument(event)
    limit = parse_page_limit(page_arg)
    boundary = decode_string_cursor(scope, parse_page_cursor(page_arg), expected_count=2)
    next_cursor: List[str] = []
    candidates, has_more = show_and_sell_models.list_campaign_events_page(
        unit_campaign_id,
        limit=limit,
        cursor_start_at=boundary[0] if boundary else None,
        cursor_pk=boundary[1] if boundary else None,
        select=lambda row: _select_opportunity(
            row, all_ids=all_ids, active_ids=active_ids, former_ids=former_ids, include_past=include_past
        ),
        cursor_out=next_cursor,
    )
    timezone_name = str(unit.get("timezone") or "")
    page = dict(keyset_page_response(candidates, has_more=has_more, scope=scope, boundary_of=lambda _row: next_cursor))
    page["items"] = [
        _opportunity_answer(event_row, timezone_name=timezone_name, signups=signups)
        for event_row, signups in page["items"]
    ]
    return page


def _show_and_sell_opportunity(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    event_row = show_and_sell_models.load_show_and_sell_or_not_found(query_argument(event, SHOW_AND_SELL_ID_ARGUMENT))
    profile_id = str(ensure_profile_id(query_argument(event, "profileId")))
    unit_campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])

    membership = unit_campaign_models.read_membership(unit_campaign_id, profile_id)
    if membership is None:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell not found")
    is_admin = unit_auth.is_unit_admin(caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]))
    if not is_admin and not check_profile_access(caller_id, profile_id, "READ"):
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell not found")

    if show_and_sell_models.derive_event_status(event_row) == show_and_sell_models.STATUS_CANCELLED:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell not found")

    signups = _signup_rows_for(str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]), [profile_id])
    removed = str(membership.get("status") or "") != unit_campaign_models.MEMBERSHIP_STATUS_ACTIVE
    if removed and not signups:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell not found")

    unit = unit_models.load_unit_or_not_found(str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]))
    timezone_name = str(unit.get("timezone") or "")
    return _opportunity_answer(event_row, timezone_name=timezone_name, signups=signups)


def _scout_campaign_credit_allocations(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    campaign_id, unit_campaign_id, profiles = scout_campaign_read_scope(event, caller_id)
    status = _credit_state_argument(event)
    token = f"{unit_campaign_id or ''}#{status or ''}"
    scope = cursor_scope(f"{SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD}#{campaign_id}#{token}")
    page_arg = _uc.page_argument(event)
    limit = parse_page_limit(page_arg)
    boundary = decode_string_cursor(scope, parse_page_cursor(page_arg), expected_count=3)
    next_cursor: List[str] = []
    # Walk all status partitions and filter on the ConsistentRead base row status
    # so GSI propagation lag never hides or drops a Scout's credit after reopen or
    # re-finalization; cursor_out carries the GSI entry key so resume never rewinds.
    paged_rows, has_more = show_and_sell_finalization_models.campaign_credit_rows_page(
        campaign_id,
        None,
        limit=limit,
        cursor_pk=boundary[0] if boundary else None,
        cursor_sk=boundary[1] if boundary else None,
        cursor_status=boundary[2] if boundary else None,
        allowed_statuses=sorted(show_and_sell_finalization_models.ALLOCATION_STATUSES),
        row_filter=lambda row: _scout_credit_row_matches(row, unit_campaign_id, profiles, status),
        authoritative_status=True,
        cursor_out=next_cursor,
    )
    page = dict(
        keyset_page_response(
            paged_rows,
            has_more=has_more,
            scope=scope,
            boundary_of=lambda row: (
                next_cursor
                or [
                    str(row["pk"]),
                    str(row["sk"]),
                    str(row[show_and_sell_finalization_models.STATUS_ATTRIBUTE]),
                ]
            ),
        )
    )
    versions: Dict[Tuple[str, str], int] = {}
    page["items"] = [
        show_and_sell_finalization_models.participant_credit_payload(row, _credit_event_version(row, versions))
        for row in page["items"]
    ]
    return page


def _scout_campaign_pending_allocations(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    # Uses keyset pagination over computed preview rows: pending allocations are
    # derived dynamically from memberships and finalization_preview_for_row with
    # no backing DynamoDB items or index without schema changes.
    campaign_id, unit_campaign_id, profiles = scout_campaign_read_scope(event, caller_id)
    computed_at = utc_now_iso()
    scopes = (
        [unit_campaign_id]
        if unit_campaign_id is not None
        else sorted(
            {
                str(scope)
                for row in unit_campaign_models.list_memberships_for_campaign(campaign_id)
                if (scope := row.get("unitCampaignId")) is not None
            }
        )
    )
    rows: List[Dict[str, Any]] = []
    for scope in scopes:
        rows.extend(_pending_rows_for_scope(str(scope), campaign_id, profiles, computed_at))
    rows.sort(
        key=lambda row: (
            str(row[show_and_sell_finalization_models.UNIT_CAMPAIGN_ID_ATTRIBUTE]),
            str(row[show_and_sell_finalization_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
            str(row[show_and_sell_finalization_models.PROFILE_ID_ATTRIBUTE]),
        )
    )
    scope = cursor_scope(f"{SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD}#{campaign_id}#{unit_campaign_id or ''}")
    page = dict(
        paginate_keyset_page(
            rows,
            key_of=lambda row: [
                str(row[show_and_sell_finalization_models.UNIT_CAMPAIGN_ID_ATTRIBUTE]),
                str(row[show_and_sell_finalization_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
                str(row[show_and_sell_finalization_models.PROFILE_ID_ATTRIBUTE]),
            ],
            scope=scope,
            page=_uc.page_argument(event),
            descending=False,
        )
    )
    return page


def _my_scout_commitments(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    profile_id = str(
        ensure_profile_id(
            show_and_sell_models.normalize_event_id(
                query_argument(event, "profileId"), show_and_sell_models.PROFILE_ID_ATTRIBUTE
            )
        )
    )
    unit_id = optional_argument(event, "unitId")
    campaign_ids = _commitment_read_scope(caller_id, profile_id, unit_id)
    include_cancelled = bool(optional_boolean(event, "includeCancelled"))
    page_arg = _uc.page_argument(event)
    limit = parse_page_limit(page_arg)
    scope = cursor_scope(
        f"{MY_COMMITMENTS_FIELD}#{profile_id}#{unit_id or 'ALL'}#{'ALL' if include_cancelled else 'ACTIVE'}"
    )
    boundary = decode_string_cursor(scope, parse_page_cursor(page_arg), expected_count=1)
    rows, has_more = show_and_sell_models.commitment_rows_page(
        profile_id,
        campaign_ids=campaign_ids,
        include_cancelled=include_cancelled,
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
    page["items"] = [show_and_sell_models.participant_commitment_payload(row) for row in page["items"]]
    return page


def _show_and_sell_signup_calendar_data(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    event_id = query_argument(event, SHOW_AND_SELL_ID_ARGUMENT)
    slot_id = show_and_sell_models.normalize_slot_id(query_argument(event, "slotId"))
    profile_id = str(
        ensure_profile_id(
            show_and_sell_models.normalize_event_id(
                query_argument(event, "profileId"), show_and_sell_models.PROFILE_ID_ATTRIBUTE
            )
        )
    )
    if not caller_id:
        raise AppError(ErrorCode.UNAUTHORIZED, "A signed-in account is required")
    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    if not unit_auth.is_unit_admin(caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE])):
        try:
            require_profile_access(caller_id, profile_id, "WRITE")
        except AppError as refused:
            if refused.error_code in (ErrorCode.FORBIDDEN, ErrorCode.NOT_FOUND):
                raise AppError(ErrorCode.NOT_FOUND, "Show & Sell not found") from None
            raise
    signup = show_and_sell_models.read_signup(event_id, slot_id, profile_id)
    if signup is None:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell not found")
    try:
        slot_row = show_and_sell_models.load_slot_or_not_found(event_id, slot_id)
        unit_row = unit_models.load_unit_or_not_found(str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]))
        campaign_row = unit_campaign_models.load_unit_campaign_or_not_found(
            str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
        )
    except AppError as refused:
        if refused.error_code == ErrorCode.NOT_FOUND:
            raise AppError(ErrorCode.NOT_FOUND, "Show & Sell not found") from None
        raise

    log.info(
        "Show & Sell calendar data read",
        show_and_sell_id=str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
        slot_id=slot_id,
        profile_id=profile_id,
        caller_id=caller_id,
    )
    return dict(
        show_and_sell_models.calendar_invite_payload(
            event_row=event_row, slot_row=slot_row, signup_row=signup, unit_row=unit_row, unit_campaign_row=campaign_row
        )
    )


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


def _select_opportunity(
    event_row: Dict[str, Any],
    *,
    all_ids: Sequence[str],
    active_ids: Sequence[str],
    former_ids: Sequence[str],
    include_past: bool,
) -> Optional[Tuple[Dict[str, Any], List[Dict[str, Any]]]]:
    state = show_and_sell_models.derive_event_status(event_row)
    if state == show_and_sell_models.STATUS_CANCELLED:
        return None
    if not include_past and state not in show_and_sell_models.OPEN_STATUSES:
        return None
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    signups = _signup_rows_for(event_id, all_ids)
    if not active_ids and not any(str(row.get("profileId") or "") in former_ids for row in signups):
        return None
    return (dict(event_row), signups)


_PARTICIPANT_CREDIT_STATES: Tuple[str, ...] = (
    show_and_sell_finalization_models.ALLOCATION_STATUS_APPROVED,
    show_and_sell_finalization_models.ALLOCATION_STATUS_SUSPENDED,
)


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


def _credit_state_argument(event: Dict[str, Any]) -> Optional[str]:
    raw_state = optional_argument(event, "creditState")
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


def _scout_credit_row_matches(
    row: Dict[str, Any], unit_campaign_id: Optional[str], profiles: Optional[set[str]], status: Optional[str]
) -> bool:
    if not _credit_row_in_scope(row, unit_campaign_id, profiles):
        return False
    return status is None or str(row.get(show_and_sell_finalization_models.STATUS_ATTRIBUTE) or "") == status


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
        preview = finalization_preview_for_row(event_row, with_returns=False)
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


_PARTICIPANT_DATA_RESOLVERS: Dict[str, Callable[[Dict[str, Any], str], Any]] = {
    MY_SCOUT_CUSTODY_FIELD: _my_scout_custody,
    MY_SCOUT_CUSTODY_SCOPES_FIELD: _my_scout_custody_scopes,
    UNIT_CAMPAIGN_SCOPE_NAME_FIELD: _unit_campaign_scope_name,
    UNIT_CAMPAIGN_OPPORTUNITIES_FIELD: _unit_campaign_opportunities,
    SHOW_AND_SELL_OPPORTUNITY_FIELD: _show_and_sell_opportunity,
    SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD: _scout_campaign_credit_allocations,
    SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD: _scout_campaign_pending_allocations,
    MY_COMMITMENTS_FIELD: _my_scout_commitments,
    SIGNUP_CALENDAR_FIELD: _show_and_sell_signup_calendar_data,
}


@with_error_handling(error_message="Failed to process the Unit request")
def handle_participant_data(event: Dict[str, Any], context: Any) -> Any:
    return route_unit_event(event, _PARTICIPANT_DATA_RESOLVERS)
