from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping, Optional, Tuple

from . import unit_common as _uc
from .show_and_sell_common import FINALIZATION_ID_ARGUMENT, event_admin_guard
from .show_and_sell_preview import finalization_preview_for_row

AppError = _uc.AppError
ErrorCode = _uc.ErrorCode
campaign_admin_guard = _uc.campaign_admin_guard
ensure_campaign_id = _uc.ensure_campaign_id
ensure_profile_id = _uc.ensure_profile_id
optional_argument = _uc.optional_argument
query_argument = _uc.query_argument
inventory_models = _uc.inventory_models
cursor_scope = _uc.cursor_scope
decode_string_cursor = _uc.decode_string_cursor
keyset_page_response = _uc.keyset_page_response
paginate_keyset_page = _uc.paginate_keyset_page
parse_page_cursor = _uc.parse_page_cursor
parse_page_limit = _uc.parse_page_limit
show_and_sell_finalization_models = _uc.show_and_sell_finalization_models
show_and_sell_models = _uc.show_and_sell_models
unit_models = _uc.unit_models
utc_now_iso = _uc.utc_now_iso

SHOW_AND_SELL_FINALIZATIONS_FIELD = "showAndSellFinalizations"


SHOW_AND_SELL_FINALIZATION_FIELD = "showAndSellFinalization"


FINALIZATION_SALE_SNAPSHOTS_FIELD = "showAndSellFinalizationSaleSnapshots"


FINALIZATION_WORK_SNAPSHOTS_FIELD = "showAndSellFinalizationWorkSnapshots"


FINALIZATION_RETURN_LINES_FIELD = "showAndSellFinalizationReturnLines"


FINALIZATION_CREDITS_FIELD = "showAndSellFinalizationCredits"


UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD = "unitCampaignCreditAllocations"


UNIT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD = "unitCampaignPendingAllocations"


_CREDIT_FILTER_ORDER: Tuple[str, ...] = ("campaignId", "profileId", "status", "showAndSellId")


def show_and_sell_finalizations(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    # Uses keyset pagination over finalization_rows: finalizationId is a random
    # UUID and the API contract requires oldest-version-first ordering
    # (versionNumber, finalizationId), which has no GSI without schema changes.
    event_row = event_admin_guard(event, caller_id)
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    rows = show_and_sell_finalization_models.finalization_rows(event_id)
    rows.sort(
        key=lambda row: (
            int(row[show_and_sell_finalization_models.VERSION_NUMBER_ATTRIBUTE]),
            str(row[show_and_sell_finalization_models.FINALIZATION_ID_ATTRIBUTE]),
        )
    )
    scope = cursor_scope(f"{SHOW_AND_SELL_FINALIZATIONS_FIELD}#{event_id}")
    page = dict(
        paginate_keyset_page(
            rows,
            key_of=lambda row: [
                int(row[show_and_sell_finalization_models.VERSION_NUMBER_ATTRIBUTE]),
                str(row[show_and_sell_finalization_models.FINALIZATION_ID_ATTRIBUTE]),
            ],
            scope=scope,
            page=_uc.page_argument(event),
            descending=False,
        )
    )
    page["items"] = [show_and_sell_finalization_models.finalization_summary_payload(row) for row in page["items"]]
    return page


def _finalization_address(event: Dict[str, Any], caller_id: str) -> Tuple[str, str]:
    event_row = event_admin_guard(event, caller_id)
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    finalization_id = show_and_sell_finalization_models.normalize_finalization_id(
        query_argument(event, FINALIZATION_ID_ARGUMENT)
    )
    return event_id, finalization_id


def show_and_sell_finalization(event: Dict[str, Any], caller_id: str) -> Optional[Dict[str, Any]]:
    event_id, finalization_id = _finalization_address(event, caller_id)
    row = show_and_sell_finalization_models.read_finalization(event_id, finalization_id)
    return None if row is None else show_and_sell_finalization_models.finalization_detail_payload(row)


def _finalization_child_page(
    event: Dict[str, Any],
    caller_id: str,
    *,
    field: str,
    load_page: Any,
    payload: Any,
) -> Dict[str, Any]:
    event_id, finalization_id = _finalization_address(event, caller_id)
    if show_and_sell_finalization_models.read_finalization(event_id, finalization_id) is None:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell finalization not found")
    page_arg = _uc.page_argument(event)
    limit = parse_page_limit(page_arg)
    scope = cursor_scope(f"{field}#{event_id}#{finalization_id}")
    boundary = decode_string_cursor(scope, parse_page_cursor(page_arg), expected_count=1)
    rows, has_more = load_page(
        event_id,
        finalization_id,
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
    page["items"] = [payload(row) for row in page["items"]]
    return page


def show_and_sell_finalization_sale_snapshots(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    return _finalization_child_page(
        event,
        caller_id,
        field=FINALIZATION_SALE_SNAPSHOTS_FIELD,
        load_page=show_and_sell_finalization_models.finalization_sale_snapshot_rows_page,
        payload=show_and_sell_finalization_models.finalization_sale_snapshot_payload,
    )


def show_and_sell_finalization_work_snapshots(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    return _finalization_child_page(
        event,
        caller_id,
        field=FINALIZATION_WORK_SNAPSHOTS_FIELD,
        load_page=show_and_sell_finalization_models.finalization_work_snapshot_rows_page,
        payload=show_and_sell_finalization_models.finalization_work_snapshot_payload,
    )


def show_and_sell_finalization_return_lines(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    return _finalization_child_page(
        event,
        caller_id,
        field=FINALIZATION_RETURN_LINES_FIELD,
        load_page=show_and_sell_finalization_models.finalization_return_line_rows_page,
        payload=show_and_sell_finalization_models.finalization_return_line_payload,
    )


def show_and_sell_finalization_credits(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    versions: Dict[Tuple[str, str], int] = {}
    return _finalization_child_page(
        event,
        caller_id,
        field=FINALIZATION_CREDITS_FIELD,
        load_page=show_and_sell_finalization_models.finalization_credit_rows_page,
        payload=lambda row: show_and_sell_finalization_models.finalization_credit_payload(
            row, _credit_version_number(row, versions)
        ),
    )


def _finalization_version_number(event_id: str, finalization_id: str) -> int:
    record = show_and_sell_finalization_models.read_finalization(event_id, finalization_id)
    if record is None:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell finalization not found")
    return int(record[show_and_sell_finalization_models.VERSION_NUMBER_ATTRIBUTE])


def _credit_allocation_filters(event: Dict[str, Any]) -> Dict[str, Any]:
    raw = {name: optional_argument(event, name) for name in _CREDIT_FILTER_ORDER}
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
        return campaign_admin_guard(event, caller_id, "unitCampaignId")
    except AppError as refused:
        if refused.error_code != ErrorCode.NOT_FOUND:
            raise
        raise AppError(
            ErrorCode.NOT_FOUND,
            "Unit Campaign not found",
            details={"subcode": "SCOPE_NOT_ANSWERABLE", "unitCampaignId": query_argument(event, "unitCampaignId")},
        ) from refused


def _credit_filter_matches(row: Mapping[str, Any], filters: Mapping[str, Any]) -> bool:
    return all(filters[name] is None or str(row.get(name) or "") == str(filters[name]) for name in _CREDIT_FILTER_ORDER)


def unit_campaign_credit_allocations(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    campaign = _credit_admin_guard(event, caller_id)
    unit_campaign_id = str(campaign["unitCampaignId"])
    filters = _credit_allocation_filters(event)
    token = json.dumps([filters[name] for name in _CREDIT_FILTER_ORDER], separators=(",", ":"))
    scope = cursor_scope(f"{UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD}#{unit_campaign_id}#{token}")
    page_arg = _uc.page_argument(event)
    limit = parse_page_limit(page_arg)
    boundary = decode_string_cursor(scope, parse_page_cursor(page_arg), expected_count=3)
    next_cursor: List[str] = []
    # Walk all status partitions and filter on the ConsistentRead base row status
    # so GSI propagation lag never hides or drops a credit after a status change;
    # cursor_out carries the GSI entry's (pk, sk, status) so resume never rewinds.
    paged_rows, has_more = show_and_sell_finalization_models.unit_campaign_credit_rows_page(
        unit_campaign_id,
        None,
        limit=limit,
        cursor_pk=boundary[0] if boundary else None,
        cursor_sk=boundary[1] if boundary else None,
        cursor_status=boundary[2] if boundary else None,
        allowed_statuses=sorted(show_and_sell_finalization_models.ALLOCATION_STATUSES),
        row_filter=lambda row: _credit_filter_matches(row, filters),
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
        preview = finalization_preview_for_row(event_row, with_returns=False)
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


def unit_campaign_pending_allocations(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    campaign = _credit_admin_guard(event, caller_id)
    unit_campaign_id = str(campaign["unitCampaignId"])
    scope_base = f"{UNIT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD}#{unit_campaign_id}"
    return dict(
        show_and_sell_finalization_models.paginate_unit_campaign_pending(
            scope_base,
            unit_campaign_id,
            _uc.page_argument(event),
            lambda: _unit_campaign_pending_rows(unit_campaign_id, utc_now_iso()),
        )
    )


def _credit_version_number(row: Mapping[str, Any], cache: Dict[Tuple[str, str], int]) -> int:
    key = (
        str(row[show_and_sell_finalization_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
        str(row[show_and_sell_finalization_models.FINALIZATION_ID_ATTRIBUTE]),
    )
    if key not in cache:
        cache[key] = _finalization_version_number(key[0], key[1])
    return cache[key]
