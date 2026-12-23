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
        ensure_profile_id,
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
            ensure_profile_id,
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
            ensure_profile_id,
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
    profile_id = str(
        ensure_profile_id(inventory_models.normalize_inventory_id(_query_argument(event, "profileId"), "profileId"))
    )
    campaign: Dict[str, Any] = dict(
        unit_campaign_models.load_unit_campaign_or_not_found(_query_argument(event, "unitCampaignId"))
    )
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
    rows = inventory_models.campaign_custody_rows(
        str(campaign["unitCampaignId"]), profile_id=profile_id, consistent=False
    )
    return [_custody_payload(row) for row in rows]


def _my_scout_custody_scopes(event: Dict[str, Any], caller_id: str) -> List[Dict[str, Any]]:
    profile_id = str(
        ensure_profile_id(inventory_models.normalize_inventory_id(_query_argument(event, "profileId"), "profileId"))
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
    campaign = unit_campaign_models.load_unit_campaign_or_not_found(_query_argument(event, "unitCampaignId"))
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
    page["items"] = [
        _opportunity_answer(event_row, timezone_name=timezone_name, signups=signups)
        for event_row, signups in page["items"]
    ]
    return page


def _show_and_sell_opportunity(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    event_row = show_and_sell_models.load_show_and_sell_or_not_found(_query_argument(event, SHOW_AND_SELL_ID_ARGUMENT))
    profile_id = str(ensure_profile_id(_query_argument(event, "profileId")))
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
    campaign_id, unit_campaign_id, profiles = _scout_campaign_read_scope(event, caller_id)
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
    page = dict(
        paginate_page(
            rows,
            f"{SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD}#{campaign_id}#{unit_campaign_id or ''}",
            _page_argument(event),
        )
    )
    return page


def _my_scout_commitments(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    profile_id = str(
        ensure_profile_id(
            show_and_sell_models.normalize_event_id(
                _query_argument(event, "profileId"), show_and_sell_models.PROFILE_ID_ATTRIBUTE
            )
        )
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
    log = get_logger(__name__)
    event_id = _query_argument(event, SHOW_AND_SELL_ID_ARGUMENT)
    slot_id = show_and_sell_models.normalize_slot_id(_query_argument(event, "slotId"))
    profile_id = str(
        ensure_profile_id(
            show_and_sell_models.normalize_event_id(
                _query_argument(event, "profileId"), show_and_sell_models.PROFILE_ID_ATTRIBUTE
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
    return route_unit_event(event, _PARTICIPANT_DATA_RESOLVERS)
