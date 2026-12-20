"""Participant-data handler: participant-safe opportunities, commitments, custody, and credit.

Owns the 8 participant-facing read surfaces behind the ``participant-data``
Lambda under a read-only scoped execution role.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Dict, List, Tuple

if TYPE_CHECKING:  # pragma: no cover
    from .inventory_operations import (
        _custody_payload,
    )
    from .show_and_sell_operations import (
        SHOW_AND_SELL_ID_ARGUMENT,
        _commitment_read_scope,
        _credit_event_version,
        _credit_rows_in_scope,
        _credit_state_argument,
        _eligible_scout_ids,
        _opportunity_answer,
        _pending_rows_for_scope,
        _roster_membership_split,
        _signup_rows_for,
        _visible_commitments,
        _visible_opportunities,
    )
    from .unit_campaign_operations import (
        _scout_campaign_read_scope,
    )
    from .unit_common import (
        AppError,
        ErrorCode,
        _optional_argument,
        _optional_boolean,
        _page_argument,
        _query_argument,
        check_profile_access,
        get_logger,
        inventory_models,
        paginate_page,
        require_profile_access,
        route_unit_event,
        show_and_sell_finalization_models,
        show_and_sell_models,
        unit_auth,
        unit_campaign_models,
        unit_models,
        utc_now_iso,
    )
else:  # pragma: no cover
    try:  # pragma: no cover
        from handlers.inventory_operations import (
            _custody_payload,
        )
        from handlers.show_and_sell_operations import (
            SHOW_AND_SELL_ID_ARGUMENT,
            _commitment_read_scope,
            _credit_event_version,
            _credit_rows_in_scope,
            _credit_state_argument,
            _eligible_scout_ids,
            _opportunity_answer,
            _pending_rows_for_scope,
            _roster_membership_split,
            _signup_rows_for,
            _visible_commitments,
            _visible_opportunities,
        )
        from handlers.unit_campaign_operations import (
            _scout_campaign_read_scope,
        )
        from handlers.unit_common import (
            AppError,
            ErrorCode,
            _optional_argument,
            _optional_boolean,
            _page_argument,
            _query_argument,
            check_profile_access,
            get_logger,
            inventory_models,
            paginate_page,
            require_profile_access,
            route_unit_event,
            show_and_sell_finalization_models,
            show_and_sell_models,
            unit_auth,
            unit_campaign_models,
            unit_models,
            utc_now_iso,
        )
    except ModuleNotFoundError:  # pragma: no cover
        from .inventory_operations import (
            _custody_payload,
        )
        from .show_and_sell_operations import (
            SHOW_AND_SELL_ID_ARGUMENT,
            _commitment_read_scope,
            _credit_event_version,
            _credit_rows_in_scope,
            _credit_state_argument,
            _eligible_scout_ids,
            _opportunity_answer,
            _pending_rows_for_scope,
            _roster_membership_split,
            _signup_rows_for,
            _visible_commitments,
            _visible_opportunities,
        )
        from .unit_campaign_operations import (
            _scout_campaign_read_scope,
        )
        from .unit_common import (
            AppError,
            ErrorCode,
            _optional_argument,
            _optional_boolean,
            _page_argument,
            _query_argument,
            check_profile_access,
            get_logger,
            inventory_models,
            paginate_page,
            require_profile_access,
            route_unit_event,
            show_and_sell_finalization_models,
            show_and_sell_models,
            unit_auth,
            unit_campaign_models,
            unit_models,
            utc_now_iso,
        )


if TYPE_CHECKING:  # pragma: no cover
    from ..utils.handlers import lambda_handler as with_error_handling
else:  # pragma: no cover
    try:
        from utils.handlers import lambda_handler as with_error_handling
    except ModuleNotFoundError:
        from ..utils.handlers import lambda_handler as with_error_handling

MY_SCOUT_CUSTODY_FIELD = "myScoutCustody"


MY_SCOUT_CUSTODY_SCOPES_FIELD = "myScoutCustodyScopes"


UNIT_CAMPAIGN_OPPORTUNITIES_FIELD = "unitCampaignOpportunities"


SHOW_AND_SELL_OPPORTUNITY_FIELD = "showAndSellOpportunity"


SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD = "scoutCampaignCreditAllocations"


SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD = "scoutCampaignPendingAllocations"


MY_COMMITMENTS_FIELD = "myScoutCommitments"


SIGNUP_CALENDAR_FIELD = "showAndSellSignupCalendarData"


def _my_scout_custody(event: Dict[str, Any], caller_id: str) -> List[Dict[str, Any]]:
    """One Scout's own custody in one campaign, for the people who may see that Scout.

    Two doors, and only one of them has to open (§5.1): a Profile READ/Owner/WRITE
    holder acting for their own Scout, or a Unit Admin of the campaign addressed. The
    admin door is checked first because it is the cheaper and more common one, and a
    failed admin check is not the answer on its own — Riley holds READ on Avery's
    profile and needs the read to work without any Unit grant at all (INV-Q-05-01).

    What makes this participant-safe is the scope, not a projection: the rows come
    from one campaign partition and are filtered to one ``profileId``, so no other
    Scout's row can appear, and the payload carries no actor, reason, or movement
    field to begin with. Riley asking for Blake's custody is refused by the profile
    check; a revoked share stops working the day the share row is deleted
    (INV-Q-05's revoked-access case).
    """
    profile_id = inventory_models.normalize_inventory_id(_query_argument(event, "profileId"), "profileId")
    campaign: Dict[str, Any] = dict(
        unit_campaign_models.load_unit_campaign_or_not_found(_query_argument(event, "unitCampaignId"))
    )
    try:
        unit_auth.require_unit_admin(caller_id, str(campaign["unitId"]))
    except AppError:
        require_profile_access(caller_id, profile_id, "READ")
    rows = inventory_models.campaign_custody_rows(str(campaign["unitCampaignId"]), profile_id=profile_id)
    return [_custody_payload(row) for row in rows]


def _my_scout_custody_scopes(event: Dict[str, Any], caller_id: str) -> List[Dict[str, Any]]:
    """Every Unit Campaign where this Scout has a custody record, including prior joins.

    A Scout's custody can outlive the membership it was issued under: removal keeps
    the custody row, and a later join updates ``Campaign.unitCampaignId`` to the new
    campaign. Profile READ/Owner/WRITE is checked before the index read because the
    cross-campaign scope list spans every Unit the Scout sold for, and no Unit
    tenant is named in the request. An existing profile the caller cannot read and a
    missing profile both answer ``NOT_FOUND``, so the query is not an existence
    oracle across tenants (SEC-03).
    """
    profile_id = inventory_models.normalize_inventory_id(_query_argument(event, "profileId"), "profileId")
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
    """The events one campaign is offering to this caller's own Scouts (§6.1, EVT-Q-02).

    Who may ask, and what they are shown, are the same question. The caller is
    eligible through a Profile they can read that holds a roster row on this campaign;
    with no such Scout the answer is ``NOT_FOUND``, because naming a campaign is not an
    access path and the answer must not confirm that the campaign has events at all
    (SEC-03, AUTH-P).

    A Scout removed from the roster keeps visibility of what they already took part in
    and gains no new opportunity (EVT-Q-02-02): their membership row says ``REMOVED``,
    which blocks a new signup, so their events are exactly the ones holding one of
    their signup rows — cancelled ones included, because a cancelled signup is still
    the participation history that visibility is based on.

    A cancelled event is never an opportunity. Its row may still be listed for an
    admin, who reads it through ``showAndSells`` with its reason and actor; on the
    participant surface it would read as a cancelled offer, which is not a thing a
    Scout can act on.
    """
    campaign = unit_campaign_models.load_unit_campaign_or_not_found(_query_argument(event, "unitCampaignId"))
    unit_campaign_id = str(campaign["unitCampaignId"])
    include_past = bool((event.get("arguments") or {}).get("includePast"))

    eligible = _eligible_scout_ids(caller_id, unit_campaign_id)
    if not eligible:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell not found")

    active_ids, former_ids = _roster_membership_split(eligible)
    unit = unit_models.load_unit_or_not_found(str(campaign["unitId"]))
    candidates = _visible_opportunities(
        unit_campaign_id,
        active_ids=active_ids,
        former_ids=former_ids,
        include_past=include_past,
    )
    scope = f"{UNIT_CAMPAIGN_OPPORTUNITIES_FIELD}#{unit_campaign_id}#{caller_id}#{int(include_past)}"
    timezone_name = str(unit.get("timezone") or "")
    page = dict(paginate_page(candidates, scope, _page_argument(event)))
    # Hydration after the slice: only the events on this page pay for their slots.
    page["items"] = [
        _opportunity_answer(event_row, timezone_name=timezone_name, signups=signups)
        for event_row, signups in page["items"]
    ]
    return page


def _show_and_sell_opportunity(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """One event's participant view for one Scout (§6.1, EVT-Q-03).

    Every denial here is ``NOT_FOUND`` and every denial is decided before any
    participant fact is returned: an unjoined Scout, a Scout the caller cannot read,
    and an event in another Unit are answered identically, so nothing about the
    existence of someone else's event or roster row is disclosed (SEC-03, EVT-Q-03-02).

    A Unit Admin may read the same view, which is the one case where the caller is not
    the Scout's Profile holder — and even then the Scout must hold a roster row on the
    event's campaign, because "ineligible Scout receives ``NOT_FOUND``" is about the
    Scout's eligibility, not about who is asking.
    """
    event_row = show_and_sell_models.load_show_and_sell_or_not_found(_query_argument(event, SHOW_AND_SELL_ID_ARGUMENT))
    profile_id = _query_argument(event, "profileId")
    unit_campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])

    membership = unit_campaign_models.read_membership(unit_campaign_id, profile_id)
    if membership is None:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell not found")
    is_admin = unit_auth.is_unit_admin(caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]))
    if not is_admin and not check_profile_access(caller_id, profile_id, "READ"):
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell not found")

    # A cancelled event is answered exactly like an event that was never there. The
    # campaign-level read already drops it, and this field answers the participant type
    # rather than the administrative one: leaving it readable would give a Scout a
    # per-event path to a cancelled offer that the list refuses, so the two surfaces
    # would disagree about the same row (EVT-Q-02-02, EVT-Q-03-02).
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
    """This Scout Campaign's own approved and suspended credit, participant-shaped (§5.4.3).

    The row set is the Scout's: no other Scout's allocation is in the answer for a
    participant caller, and the payload is an allowlist rather than a trimmed copy of the
    admin type — no ``finalizationId``, no actor, no cash reconciliation, no return line,
    no buyer. A Scout answering "what did I earn, and is it still standing" needs the
    amount, the minutes it was measured against, whether a reopen has it suspended, and
    the event version it was approved against so a stale screen says so; everything else
    on the credit row belongs to the Unit's books (DATA-Q-04).

    Two Scout Campaigns' credit stays two answers: rows are read per ``campaignId``, and
    a caller spanning Unit Campaigns gets each scope's rows independently, never one
    merged total. The scoped ``ScoutCampaignShowAndSellTotal`` is what answers a current
    approved total in one Unit Campaign (§5.18); this read is the detail that total
    reconciles against, and it is deliberately not that total.
    """
    campaign_id, unit_campaign_id, profiles = _scout_campaign_read_scope(event, caller_id)
    status = _credit_state_argument(event)
    rows = _credit_rows_in_scope(
        show_and_sell_finalization_models.campaign_credit_rows(campaign_id, status=status), unit_campaign_id, profiles
    )
    token = f"{unit_campaign_id or ''}#{status or ''}"
    page = dict(
        paginate_page(
            rows,
            f"{SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD}#{campaign_id}#{token}",
            _page_argument(event),
        )
    )
    versions: Dict[Tuple[str, str], int] = {}
    page["items"] = [
        show_and_sell_finalization_models.participant_credit_payload(row, _credit_event_version(row, versions))
        for row in page["items"]
    ]
    return page


def _scout_campaign_pending_allocations(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """What this Scout is owed by events nothing has approved yet (§5.4.4).

    Computed on every call, stored nowhere: the pending figure is the preview's share for
    the visible Scout, so ``finalizeShowAndSell`` approving a version is what retires the
    pending row (the event is FINALIZED, so there is nothing to compute) and ``reopenShowAndSell``
    is what brings it back (the event is REOPENED, and the approved credit went SUSPENDED)
    — the lifecycle the checklist names, with no pending record to clean up behind it and
    the approved credit itself untouched in the other read.

    Same two doors as the credit read above, same scope rules, same answer shape: only the
    visible Scout's amount, only that Scout's rows, and never the event's pool, cash,
    returns, or anyone else's share (DATA-Q-04A).
    """
    campaign_id, unit_campaign_id, profiles = _scout_campaign_read_scope(event, caller_id)
    computed_at = utc_now_iso()
    scopes = (
        [unit_campaign_id]
        if unit_campaign_id is not None
        # The scopes this Scout Campaign is joined at, from the roster the authorization
        # just read. A row that names no Unit Campaign contributes no scope: the pending
        # figure is computed per scope, and a scope nobody can name is not a scope to
        # compute in — it is a row of a different shape sharing the index.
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
    page = dict(
        paginate_page(
            rows,
            f"{SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD}#{campaign_id}#{unit_campaign_id or ''}",
            _page_argument(event),
        )
    )
    return page


def _my_scout_commitments(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """One Scout's commitments, across every Unit Campaign (§3.4.4, INV-Q-06, AUTH-P).

    The projection carries no actor, no account, and no other Unit's bookkeeping: a Scout
    refused for an overlap learns that they are already somewhere else, not which other
    Kernel's event that is (INV-Q-06-03). The cursor is pinned to the profile, the Unit
    filter, and the cancelled choice, so a page token from one answer cannot be replayed
    against a wider one (PAGE-01).
    """
    profile_id = show_and_sell_models.normalize_event_id(
        _query_argument(event, "profileId"), show_and_sell_models.PROFILE_ID_ATTRIBUTE
    )
    unit_id = _optional_argument(event, "unitId")
    campaign_ids = _commitment_read_scope(caller_id, profile_id, unit_id)
    include_cancelled = bool(_optional_boolean(event, "includeCancelled"))
    return dict(
        paginate_page(
            [
                show_and_sell_models.participant_commitment_payload(row)
                for row in _visible_commitments(profile_id, campaign_ids, include_cancelled)
            ],
            f"{MY_COMMITMENTS_FIELD}#{profile_id}#{unit_id or 'ALL'}#{'ALL' if include_cancelled else 'ACTIVE'}",
            _page_argument(event),
        )
    )


def _show_and_sell_signup_calendar_data(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """The authorized facts one browser needs to build one slot's invite itself (§3.4.5, DATA-Q-05).

    Data, never an artifact: no serialized VEVENT, no download URL, no notification, and no
    timestamp of its own — ``DTSTAMP`` belongs to the moment the browser generated the file,
    which is a fact about the download (CAL-01, CAL-02, RPT-00). The identity fields are what
    make the ICS UID stable across downloads of one signup, so a re-download updates the
    calendar entry instead of adding a second one.

    Authorization is exact, and the cross-Scout case is the reason it has to be: a Unit Admin
    of this event's Unit, or Owner/WRITE for this Scout — no other combination. A Unit Admin
    of a different Unit is refused before the signup is read, so one caller cannot walk slot
    and profile ids to learn another Unit's schedule (AUTH-P-02).

    The signup must exist. A cancelled signup still answers, because the Scout's calendar
    keeps the entry until it is removed and the caller has to be able to see what they hold;
    a signup that never existed is ``NOT_FOUND``, and there is no empty-but-successful answer
    here to confuse with one.
    """
    log = get_logger(__name__)
    event_id = _query_argument(event, SHOW_AND_SELL_ID_ARGUMENT)
    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    slot_id = show_and_sell_models.normalize_slot_id(_query_argument(event, "slotId"))
    profile_id = show_and_sell_models.normalize_event_id(
        _query_argument(event, "profileId"), show_and_sell_models.PROFILE_ID_ATTRIBUTE
    )
    if not unit_auth.is_unit_admin(caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE])):
        require_profile_access(caller_id, profile_id, "WRITE")
    signup = show_and_sell_models.read_signup(event_id, slot_id, profile_id)
    if signup is None:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell signup not found")
    slot_row = show_and_sell_models.load_slot_or_not_found(event_id, slot_id)
    unit_row = unit_models.load_unit_or_not_found(str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]))
    campaign_row = unit_campaign_models.load_unit_campaign_or_not_found(
        str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    )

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


_PARTICIPANT_DATA_RESOLVERS: Dict[str, Callable[[Dict[str, Any], str], Any]] = {
    MY_SCOUT_CUSTODY_FIELD: _my_scout_custody,
    MY_SCOUT_CUSTODY_SCOPES_FIELD: _my_scout_custody_scopes,
    UNIT_CAMPAIGN_OPPORTUNITIES_FIELD: _unit_campaign_opportunities,
    SHOW_AND_SELL_OPPORTUNITY_FIELD: _show_and_sell_opportunity,
    SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD: _scout_campaign_credit_allocations,
    SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD: _scout_campaign_pending_allocations,
    MY_COMMITMENTS_FIELD: _my_scout_commitments,
    SIGNUP_CALENDAR_FIELD: _show_and_sell_signup_calendar_data,
}


@with_error_handling(error_message="Failed to process the Unit request")
def handle_participant_data(event: Dict[str, Any], context: Any) -> Any:
    """Route one AppSync request to the resolver that owns ``info.fieldName``."""
    return route_unit_event(event, _PARTICIPANT_DATA_RESOLVERS)
