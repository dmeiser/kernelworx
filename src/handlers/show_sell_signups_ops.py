# cspell:ignore pids
from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from boto3.dynamodb.conditions import Key

from . import show_sell_common as common

if TYPE_CHECKING:  # pragma: no cover
    from src.domain import inventory as inv_d
    from src.domain import show_and_sell as ss
    from src.storage import unit_ledger as ledger
    from src.storage.uow import TransactUnitOfWork, expected_version_condition
    from src.utils import unit_auth
    from src.utils.dynamodb import tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, json_response
    from src.utils.pagination import query_all_items
else:  # pragma: no cover
    try:
        from domain import inventory as inv_d
        from domain import show_and_sell as ss
        from storage import unit_ledger as ledger
        from storage.uow import TransactUnitOfWork, expected_version_condition
        from utils import unit_auth
        from utils.dynamodb import tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, json_response
        from utils.pagination import query_all_items
    except ModuleNotFoundError:
        from ..domain import inventory as inv_d
        from ..domain import show_and_sell as ss
        from ..storage import unit_ledger as ledger
        from ..storage.uow import TransactUnitOfWork, expected_version_condition
        from ..utils import unit_auth
        from ..utils.dynamodb import tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, json_response
        from ..utils.pagination import query_all_items

_ADMIN_SIGNUP_STATUSES: frozenset[str] = frozenset({"SCHEDULED", "ACTIVE", "ENDED", "REOPENED"})
_SELF_SERVICE_STATUSES: frozenset[str] = frozenset({"SCHEDULED", "ACTIVE"})
_ALLOC_ALLOWED_STATUSES: frozenset[str] = frozenset({"SCHEDULED", "ACTIVE", "ENDED", "REOPENED"})


def _load_campaign_by_id(raw_cid: str) -> tuple[str, dict[str, Any]]:
    cid = common.normalize_campaign_id_param(raw_cid)
    items = (
        tables.campaigns.query(
            IndexName="campaignId-index", KeyConditionExpression=Key("campaignId").eq(cid), Limit=1
        ).get("Items")
        or []
    )
    if not items or not items[0].get("profileId"):
        raise AppError(ErrorCode.NOT_FOUND, "Campaign not found")
    fresh = tables.campaigns.get_item(
        Key={"profileId": str(items[0]["profileId"]), "campaignId": cid}, ConsistentRead=True
    ).get("Item")
    if not isinstance(fresh, Mapping):
        raise AppError(ErrorCode.NOT_FOUND, "Campaign not found")
    return cid, dict(fresh)


def _require_profile_write(caller_id: str, profile_id: str) -> None:
    level = common.check_profile_access_level(caller_id, profile_id)
    if level == "READ":
        raise AppError(ErrorCode.FORBIDDEN, "WRITE access to this profile is required")
    if level == "NONE":
        raise AppError(ErrorCode.NOT_FOUND, "Campaign not found")


def _opp_slot(slot: Mapping[str, Any], mine: Mapping[str, Any] | None) -> dict[str, Any]:
    cap, cnt = ledger.as_int(slot.get("capacity")), ledger.as_int(slot.get("activeCount"))
    my_row = (
        {"status": str(mine["status"]), "actualMinutes": ledger.as_int(mine.get("actualMinutes"))} if mine else None
    )
    return {
        "slotId": str(slot["slotId"]),
        "label": str(slot.get("label", "")),
        "startAt": str(slot["startAt"]),
        "endAt": str(slot["endAt"]),
        "capacity": cap,
        "activeCount": cnt,
        "isFull": cnt >= cap,
        "mySignup": my_row,
    }


def _is_visible_opp(eff: str, my_by_slot: Mapping[str, Mapping[str, Any]]) -> bool:
    return eff != "CANCELLED" and (eff in ("SCHEDULED", "ACTIVE") or bool(my_by_slot))


def _project_opp_event(
    event: Mapping[str, Any], my_by_slot: Mapping[str, Mapping[str, Any]], now: datetime
) -> dict[str, Any] | None:
    eff = common.effective_status(event, now)
    if not _is_visible_opp(eff, my_by_slot):
        return None
    addr = str(event["address"]) if event.get("address") is not None else None
    return {
        "showAndSellId": str(event["showAndSellId"]),
        "locationName": str(event.get("locationName", "")),
        "address": addr,
        "startAt": str(event["startAt"]),
        "endAt": str(event["endAt"]),
        "status": eff,
        "slots": [_opp_slot(s, my_by_slot.get(str(s["slotId"]))) for s in common.as_list(event, "slots")],
    }


def _active_commit_signup_sks(uc_pk: str, pid: str) -> list[str]:
    cpk = ledger.scout_commit_pk(pid)
    commits = query_all_items(
        tables.unit_campaign_ledger,
        {"KeyConditionExpression": Key("pk").eq(cpk) & Key("sk").begins_with("COMMIT#"), "ConsistentRead": True},
    )
    return [
        ledger.signup_sk(str(r["showAndSellId"]), str(r["slotId"]), pid)
        for r in commits
        if r.get("status") == "ACTIVE" and r.get("unitCampaignId") == uc_pk
    ]


def _my_signups_by_event(uc_pk: str, pid: str) -> dict[str, dict[str, Mapping[str, Any]]]:
    by_ev: dict[str, dict[str, Mapping[str, Any]]] = {}
    for row in ledger.batch_get_ledger_items(uc_pk, _active_commit_signup_sks(uc_pk, pid)):
        if row.get("status") == "ACTIVE":
            by_ev.setdefault(str(row["showAndSellId"]), {})[str(row["slotId"])] = row
    return by_ev


def _collect_opp_events(uc_pk: str, pid: str) -> list[dict[str, Any]]:
    my_by_ev, now = _my_signups_by_event(uc_pk, pid), common.now_utc()
    out: list[dict[str, Any]] = []
    for ev in ledger.query_ledger_prefix(uc_pk, "EVENT#"):
        proj = _project_opp_event(ev, my_by_ev.get(str(ev["showAndSellId"]), {}), now)
        if proj is not None:
            out.append(proj)
    out.sort(key=lambda i: (i["startAt"], i["showAndSellId"]))
    return out


def list_campaign_opportunities(
    req: HttpRequest,
    *,
    verified_campaign: tuple[str, dict[str, Any]] | None = None,
) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    if verified_campaign is not None:
        cid, camp = verified_campaign
        pid = str(camp["profileId"])
    else:
        cid, camp = _load_campaign_by_id(req.path_params["campaignId"])
        pid = str(camp["profileId"])
        _require_profile_write(caller_id, pid)
    origin, err = unit_auth.resolve_active_unit_origin_status(cid, camp, use_batch_get=False)
    if err is not None or not origin.get("unitCampaignId"):
        return json_response(
            {
                "joined": False,
                "profileId": pid,
                "campaignId": cid,
                "unitCampaignId": None,
                "unitDisplayName": None,
                "timezone": None,
                "events": [],
            }
        )
    uc_pk, unit_meta = str(origin["unitCampaignId"]), common.get_unit_item(str(origin["unitId"]), "METADATA") or {}
    return json_response(
        {
            "joined": True,
            "profileId": pid,
            "campaignId": cid,
            "unitCampaignId": uc_pk,
            "unitDisplayName": str(unit_meta.get("displayName", "")),
            "timezone": str(unit_meta.get("timezone", "UTC")),
            "events": _collect_opp_events(uc_pk, pid),
        }
    )


def _find_slot_idx(slots: Sequence[Mapping[str, Any]], slot_id: str) -> int:
    for idx, slot in enumerate(slots):
        if str(slot.get("slotId")) == slot_id:
            return idx
    raise AppError(ErrorCode.NOT_FOUND, "Slot not found")


def _find_slot_idx_optional(slots: Sequence[Mapping[str, Any]], slot_id: str) -> int | None:
    for idx, slot in enumerate(slots):
        if str(slot.get("slotId")) == slot_id:
            return idx
    return None


def _parse_utc_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _slot_starts_after_now(slot: Mapping[str, Any] | None, now: datetime) -> bool:
    if slot is None:
        return False
    start_dt = _parse_utc_iso(slot.get("startAt"))
    return start_dt is not None and start_dt > now


def _require_admin_signup_window(eff_status: str, action: str) -> None:
    if action == "signup":
        common.require_status_in(
            eff_status,
            _ADMIN_SIGNUP_STATUSES,
            "Signups are closed for this event status",
            "EVENT_STATUS_DISALLOWS_SIGNUP",
        )
        return
    common.require_status_in(
        eff_status,
        _ADMIN_SIGNUP_STATUSES,
        "Signups cannot be cancelled in the current event status",
        "EVENT_STATUS_DISALLOWS_CANCEL",
    )


def _require_non_admin_signup_window(eff_status: str, slot: Mapping[str, Any] | None) -> None:
    common.require_status_in(
        eff_status,
        _SELF_SERVICE_STATUSES,
        "Signups are closed for this event status",
        "EVENT_STATUS_DISALLOWS_SIGNUP",
    )
    if not _slot_starts_after_now(slot, common.now_utc()):
        raise AppError(
            ErrorCode.CONFLICT,
            "Signups close once the shift starts.",
            details={"subcode": "SLOT_ALREADY_STARTED"},
        )


def _require_non_admin_cancel_window(eff_status: str, slot: Mapping[str, Any] | None) -> None:
    msg = "Signups can only be cancelled before the shift starts."
    common.require_status_in(eff_status, _SELF_SERVICE_STATUSES, msg, "EVENT_ALREADY_STARTED")
    if slot is not None and not _slot_starts_after_now(slot, common.now_utc()):
        raise AppError(ErrorCode.CONFLICT, msg, details={"subcode": "EVENT_ALREADY_STARTED"})


def _require_self_service_window(
    event: Mapping[str, Any],
    slot: Mapping[str, Any] | None,
    *,
    is_admin: bool,
    action: str,
) -> None:
    eff_status = common.effective_status(event)
    if is_admin:
        _require_admin_signup_window(eff_status, action)
    elif action == "signup":
        _require_non_admin_signup_window(eff_status, slot)
    else:
        _require_non_admin_cancel_window(eff_status, slot)


def _check_cross_unit_overlap(pid: str, slot: Mapping[str, Any], *, unit_id: str) -> None:
    cpk = ledger.scout_commit_pk(pid)
    rows = query_all_items(
        tables.unit_campaign_ledger,
        {"KeyConditionExpression": Key("pk").eq(cpk) & Key("sk").begins_with("COMMIT#"), "ConsistentRead": True},
    )
    for r in rows:
        if r.get("status") == "ACTIVE" and ss.intervals_overlap(
            str(slot["startAt"]), str(slot["endAt"]), str(r["startAt"]), str(r["endAt"])
        ):
            details: dict[str, Any] = {"subcode": "SCOUT_SCHEDULE_CONFLICT"}
            if str(r.get("unitId", "")) == unit_id:
                details["conflictEventId"] = str(r.get("showAndSellId", ""))
            raise AppError(ErrorCode.CONFLICT, "Scout already has an overlapping signup", details=details)


def _require_member_write(level: str, uc_pk: str, pid: str) -> dict[str, Any]:
    member = common.get_unit_item(uc_pk, f"MEMBER#{pid}")
    if member is None:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell event not found")
    if level == "READ":
        raise AppError(ErrorCode.FORBIDDEN, "WRITE access to this profile is required")
    if member.get("status") != "ACTIVE":
        raise AppError(ErrorCode.FORBIDDEN, "Scout must be an ACTIVE member of this Unit Campaign")
    return member


def _auth_signup_actor(
    caller_id: str, unit_id: str, uc_pk: str, pid: str, *, participant_only: bool
) -> tuple[bool, dict[str, Any] | None]:
    if not participant_only and common.is_unit_admin(caller_id, unit_id):
        return True, None
    level = common.check_profile_access_level(caller_id, pid)
    if level == "NONE":
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell event not found")
    return False, _require_member_write(level, uc_pk, pid)


def _enforce_admin_signup_member(uc_pk: str, pid: str) -> dict[str, Any]:
    member = common.get_unit_item(uc_pk, f"MEMBER#{pid}")
    if member is None or member.get("status") != "ACTIVE":
        raise AppError(
            ErrorCode.CONFLICT,
            "Scout is not an ACTIVE member of this Unit Campaign",
            details={"subcode": "SCOUT_NOT_ACTIVE"},
        )
    return member


def _validate_signup_slot(
    uc_pk: str, uid: str, eid: str, slot_id: str, pid: str, slots: Sequence[Mapping[str, Any]]
) -> tuple[int, dict[str, Any], dict[str, Any] | None]:
    idx = _find_slot_idx(slots, slot_id)
    slot, existing = dict(slots[idx]), ledger.get_ledger_item(uc_pk, ledger.signup_sk(eid, slot_id, pid))
    if existing is not None and existing.get("status") == "ACTIVE":
        raise AppError(
            ErrorCode.CONFLICT, "Scout is already signed up for this slot", details={"subcode": "ALREADY_SIGNED_UP"}
        )
    if ledger.as_int(slot.get("activeCount")) >= ledger.as_int(slot.get("capacity")):
        raise AppError(ErrorCode.CONFLICT, "Slot is full", details={"subcode": "SLOT_FULL"})
    _check_cross_unit_overlap(pid, slot, unit_id=uid)
    return idx, slot, existing


def _append_signup_tx(
    uow: TransactUnitOfWork,
    uc_pk: str,
    event: Mapping[str, Any],
    slots: list[dict[str, Any]],
    signup: dict[str, Any],
    commit: dict[str, Any],
    caller_id: str,
    now: str,
    *,
    require_active_uc: bool = True,
) -> int:
    pid, eid = str(signup["scoutProfileId"]), str(event["showAndSellId"])
    if require_active_uc:
        uow.condition_check(
            tables.units.table_name,
            {"pk": uc_pk, "sk": "METADATA"},
            "isActive = :t",
            expression_attribute_values={":t": True},
        )
    uow.condition_check(
        tables.units.table_name,
        {"pk": uc_pk, "sk": f"MEMBER#{pid}"},
        "#st = :act",
        expression_attribute_names={"#st": "status"},
        expression_attribute_values={":act": "ACTIVE"},
    )
    next_ver = common.append_event_version_bump(
        uow,
        uc_pk,
        eid,
        ledger.as_int(event.get("version"), 1),
        caller_id,
        now,
        extra_clauses=("slots = :s",),
        extra_values={":s": slots},
    )
    common.append_scout_guard_bump(uow, pid, ledger.get_ledger_item(ledger.scout_commit_pk(pid), "GUARD"), now)
    for item in (signup, commit):
        common.ledger_put(
            uow,
            item,
            cond="attribute_not_exists(pk) OR #st = :can",
            names={"#st": "status"},
            vals={":can": "CANCELLED"},
        )
    return next_ver


def _assert_signup_uc_active(uc: Mapping[str, Any], is_admin: bool) -> None:
    if not is_admin and uc.get("isActive", True) is False:
        raise AppError(ErrorCode.CONFLICT, "Unit Campaign is inactive", details={"subcode": "UNIT_CAMPAIGN_INACTIVE"})


def _prepare_signup_target(
    uid: str,
    uc: Mapping[str, Any],
    event: Mapping[str, Any],
    slot_id: str,
    pid: str,
    *,
    is_admin: bool,
    verified_member: dict[str, Any] | None,
) -> tuple[dict[str, Any], list[dict[str, Any]], int, dict[str, Any], dict[str, Any] | None]:
    _assert_signup_uc_active(uc, is_admin)
    member = (
        verified_member if verified_member is not None else _enforce_admin_signup_member(str(uc["unitCampaignId"]), pid)
    )
    slots = [dict(s) for s in common.as_list(event, "slots")]
    slot_idx = _find_slot_idx_optional(slots, slot_id)
    _require_self_service_window(
        event,
        slots[slot_idx] if slot_idx is not None else None,
        is_admin=is_admin,
        action="signup",
    )
    idx, slot, existing = _validate_signup_slot(
        str(uc["unitCampaignId"]), uid, str(event["showAndSellId"]), slot_id, pid, slots
    )
    return member, slots, idx, slot, existing


def _build_signup_items(
    uc_pk: str,
    uid: str,
    eid: str,
    slot_id: str,
    pid: str,
    member: Mapping[str, Any],
    slot: Mapping[str, Any],
    existing: Mapping[str, Any] | None,
    now: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    ver = (ledger.as_int(existing.get("version")) + 1) if existing else 1
    signup = {
        "pk": uc_pk,
        "sk": ledger.signup_sk(eid, slot_id, pid),
        "showAndSellId": eid,
        "slotId": slot_id,
        "scoutProfileId": pid,
        "campaignId": str(member.get("campaignId", "")),
        "status": "ACTIVE",
        "actualMinutes": 0,
        "version": ver,
        "createdAt": now,
        "updatedAt": now,
    }
    commit = {
        "pk": ledger.scout_commit_pk(pid),
        "sk": ledger.scout_commit_sk(str(slot["startAt"]), eid, slot_id),
        "scoutProfileId": pid,
        "unitId": uid,
        "unitCampaignId": uc_pk,
        "showAndSellId": eid,
        "slotId": slot_id,
        "startAt": str(slot["startAt"]),
        "endAt": str(slot["endAt"]),
        "status": "ACTIVE",
        "updatedAt": now,
    }
    return signup, commit


def _validate_signup_inputs(req: HttpRequest) -> tuple[str, str, dict[str, Any], str]:
    raw_eid = common.normalize_event_id(req.path_params["showAndSellId"])
    slot_id = common.normalize_slot_id_param(req.path_params["slotId"])
    body = common.require_dict_body(req.json_body)
    pid = common.normalize_profile_id(body.get("profileId"))
    inv_d.validate_optional_idempotency_key(body.get("idempotencyKey"))
    return raw_eid, slot_id, body, pid


def create_slot_signup(
    req: HttpRequest,
    *,
    participant_only: bool = False,
    expected_uc_pk: str | None = None,
) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    raw_eid, slot_id, body, pid = _validate_signup_inputs(req)
    meta, uc, event = common.load_event_context(raw_eid)
    uc_pk, uid, eid = str(uc["unitCampaignId"]), str(meta["unitId"]), str(event["showAndSellId"])
    _assert_expected_uc(uc_pk, expected_uc_pk)
    is_admin, member = _auth_signup_actor(caller_id, uid, uc_pk, pid, participant_only=participant_only)
    scope = f"{eid}#{slot_id}"
    idem_pair = common.check_idempotency(req, "createSlotSignup", uc_pk, body, resource_scope=scope)
    if idem_pair[1] is not None and idem_pair[1].replay is not None:
        return json_response(idem_pair[1].replay, status_code=201)
    resolved_member, slots, idx, slot, existing = _prepare_signup_target(
        uid, uc, event, slot_id, pid, is_admin=is_admin, verified_member=member
    )
    now, slots[idx]["activeCount"] = common.now_iso(), ledger.as_int(slot.get("activeCount")) + 1
    signup, commit = _build_signup_items(uc_pk, uid, eid, slot_id, pid, resolved_member, slot, existing, now)
    uow = TransactUnitOfWork()
    next_ver = _append_signup_tx(
        uow, uc_pk, event, slots, signup, commit, caller_id, now, require_active_uc=not is_admin
    )
    return json_response(
        common.commit_tx(
            uow,
            req,
            "createSlotSignup",
            uc_pk,
            body,
            {"signup": common.format_signup(signup), "eventVersion": next_ver},
            resource_scope=scope,
            idem_pair=idem_pair,
            conflict_msg=common.SIGNUP_VERSION_MISMATCH_MSG,
        ),
        status_code=201,
    )


def _append_cancel_event_bump(
    uow: TransactUnitOfWork,
    event: Mapping[str, Any],
    slots: list[dict[str, Any]],
    idx: int | None,
    caller_id: str,
    now: str,
) -> int:
    extra_clauses: tuple[str, ...] = ()
    extra_values: dict[str, Any] = {}
    if idx is not None:
        slots[idx]["activeCount"] = max(0, ledger.as_int(slots[idx].get("activeCount")) - 1)
        extra_clauses = ("slots = :s",)
        extra_values = {":s": slots}
    return common.append_event_version_bump(
        uow,
        str(event["unitCampaignId"]),
        str(event["showAndSellId"]),
        ledger.as_int(event.get("version"), 1),
        caller_id,
        now,
        extra_clauses=extra_clauses,
        extra_values=extra_values,
    )


def _is_matching_commit_row(row: Mapping[str, Any], eid: str, slot_id: str) -> bool:
    return (
        bool(row.get("sk")) and str(row.get("showAndSellId") or "") == eid and str(row.get("slotId") or "") == slot_id
    )


def _append_cancel_commit_deletes(
    uow: TransactUnitOfWork,
    slot: Mapping[str, Any] | None,
    eid: str,
    slot_id: str,
    pid: str,
) -> None:
    cpk = ledger.scout_commit_pk(pid)
    if slot is not None:
        common.ledger_delete(uow, cpk, ledger.scout_commit_sk(str(slot["startAt"]), eid, slot_id))
        return
    rows = query_all_items(
        tables.unit_campaign_ledger,
        {"KeyConditionExpression": Key("pk").eq(cpk) & Key("sk").begins_with("COMMIT#"), "ConsistentRead": True},
    )
    for row in rows:
        if _is_matching_commit_row(row, eid, slot_id):
            common.ledger_delete(uow, cpk, str(row["sk"]))


def _validate_cancel_inputs(req: HttpRequest) -> tuple[str, str, str]:
    raw_eid = common.normalize_event_id(req.path_params["showAndSellId"])
    slot_id = common.normalize_slot_id_param(req.path_params["slotId"])
    pid = common.normalize_profile_id(req.path_params["profileId"], error_code=ErrorCode.NOT_FOUND)
    return raw_eid, slot_id, pid


def _assert_expected_uc(uc_pk: str, expected_uc_pk: str | None) -> None:
    if expected_uc_pk is not None and uc_pk != expected_uc_pk:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell event not found")


def cancel_slot_signup(
    req: HttpRequest,
    *,
    participant_only: bool = False,
    expected_uc_pk: str | None = None,
) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    raw_eid, slot_id, pid = _validate_cancel_inputs(req)
    meta, uc, event = common.load_event_context(raw_eid)
    uc_pk, eid = str(uc["unitCampaignId"]), str(event["showAndSellId"])
    _assert_expected_uc(uc_pk, expected_uc_pk)
    is_admin, _ = _auth_signup_actor(caller_id, str(meta["unitId"]), uc_pk, pid, participant_only=participant_only)
    slots = [dict(s) for s in common.as_list(event, "slots")]
    idx = _find_slot_idx_optional(slots, slot_id)
    slot = slots[idx] if idx is not None else None
    _require_self_service_window(event, slot, is_admin=is_admin, action="cancel")
    sk = ledger.signup_sk(eid, slot_id, pid)
    existing = ledger.get_ledger_item(uc_pk, sk)
    if existing is None or existing.get("status") != "ACTIVE":
        raise AppError(ErrorCode.NOT_FOUND, "Active signup not found")
    now, uow = common.now_iso(), TransactUnitOfWork()
    next_ver = _append_cancel_event_bump(uow, event, slots, idx, caller_id, now)
    cond, vals = expected_version_condition(ledger.as_int(existing.get("version"), 1))
    common.ledger_update(
        uow,
        uc_pk,
        sk,
        "SET #st = :c, actualMinutes = :z, confirmedAt = :nc, confirmedByAccountId = :nba, version = version + :o, updatedAt = :n",
        cond=f"{cond} AND #st = :a",
        names={"#st": "status"},
        vals={**vals, ":c": "CANCELLED", ":a": "ACTIVE", ":z": 0, ":nc": None, ":nba": None, ":o": 1, ":n": now},
    )
    _append_cancel_commit_deletes(uow, slot, eid, slot_id, pid)
    common.append_scout_guard_bump(uow, pid, ledger.get_ledger_item(ledger.scout_commit_pk(pid), "GUARD"), now)
    cancelled_item = {
        **existing,
        "status": "CANCELLED",
        "actualMinutes": 0,
        "confirmedAt": None,
        "confirmedByAccountId": None,
        "version": ledger.as_int(existing.get("version"), 1) + 1,
    }
    common.commit_tx(
        uow,
        req,
        "cancelSlotSignup",
        uc_pk,
        {},
        {},
        resource_scope=f"{eid}#{slot_id}",
        conflict_msg=common.SIGNUP_VERSION_MISMATCH_MSG,
    )
    return json_response(
        {
            "cancelled": True,
            "signup": common.format_signup(cancelled_item),
            "eventVersion": next_ver,
        }
    )


def confirm_signup_work(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    _, uc, event = common.load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    uc_pk, eid, slot_id = (
        str(uc["unitCampaignId"]),
        str(event["showAndSellId"]),
        common.normalize_slot_id_param(req.path_params["slotId"]),
    )
    pid, slots = (
        common.normalize_profile_id(req.path_params["profileId"], error_code=ErrorCode.NOT_FOUND),
        common.as_list(event, "slots"),
    )
    slot, sk = slots[_find_slot_idx(slots, slot_id)], ledger.signup_sk(eid, slot_id, pid)
    existing = ledger.get_ledger_item(uc_pk, sk)
    if existing is None or existing.get("status") != "ACTIVE":
        raise AppError(ErrorCode.NOT_FOUND, "Active signup not found")
    body, cur_ver = common.require_dict_body(req.json_body), ledger.as_int(existing.get("version"), 1)
    if body.get("expectedVersion") is not None:
        ledger.assert_version_matches(
            cur_ver, inv_d.validate_expected_version(body["expectedVersion"]), common.SIGNUP_VERSION_MISMATCH_MSG
        )
    mins = ss.validate_work_minutes(
        body.get("actualMinutes"), str(slot["startAt"]), str(slot["endAt"]), common.effective_status(event)
    )
    now, uow = common.now_iso(), TransactUnitOfWork()
    ev_cond, ev_vals = expected_version_condition(ledger.as_int(event.get("version"), 1))
    uow.condition_check(
        tables.unit_campaign_ledger.table_name,
        {"pk": uc_pk, "sk": eid},
        f"{ev_cond} AND #st = :ev_st",
        expression_attribute_names={"#st": "status"},
        expression_attribute_values={**ev_vals, ":ev_st": str(event["status"])},
    )
    cond, vals = expected_version_condition(cur_ver)
    common.ledger_update(
        uow,
        uc_pk,
        sk,
        "SET actualMinutes = :m, confirmedAt = :ca, confirmedByAccountId = :a, version = version + :o, updatedAt = :n",
        cond=cond,
        vals={**vals, ":m": mins, ":ca": now, ":a": caller_id, ":o": 1, ":n": now},
    )
    common.commit_tx(
        uow,
        req,
        "confirmSignupWork",
        uc_pk,
        body,
        {},
        resource_scope=f"{eid}#{slot_id}",
        conflict_msg=common.SIGNUP_VERSION_MISMATCH_MSG,
    )
    return json_response(
        {
            "signup": common.format_signup(
                {
                    **existing,
                    "actualMinutes": mins,
                    "confirmedAt": now,
                    "confirmedByAccountId": caller_id,
                    "version": cur_ver + 1,
                }
            )
        }
    )


def _work_signup_key_map(signups: Sequence[Mapping[str, Any]]) -> dict[tuple[str, str], Mapping[str, Any]]:
    return {(common.signup_profile_id(s), str(s["slotId"])): s for s in signups}


def _apply_one_work_entry(
    uow: TransactUnitOfWork,
    uc_pk: str,
    existing: Mapping[str, Any],
    minutes: int,
    caller_id: str,
    now: str,
) -> dict[str, Any]:
    sv = ledger.as_int(existing.get("version"), 1)
    cond, vals = expected_version_condition(sv)
    common.ledger_update(
        uow,
        uc_pk,
        str(existing["sk"]),
        "SET actualMinutes = :m, confirmedAt = :ca, confirmedByAccountId = :cba, version = version + :o, updatedAt = :n",
        cond=cond,
        vals={**vals, ":m": minutes, ":ca": now, ":cba": caller_id, ":o": 1, ":n": now},
    )
    return {
        **existing,
        "actualMinutes": minutes,
        "confirmedAt": now,
        "confirmedByAccountId": caller_id,
        "version": sv + 1,
    }


def _apply_batch_work_updates(
    uow: TransactUnitOfWork,
    uc_pk: str,
    by_key: Mapping[tuple[str, str], Mapping[str, Any]],
    validated: Sequence[Mapping[str, Any]],
    caller_id: str,
    now: str,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for entry in validated:
        existing = by_key[(str(entry["profileId"]), str(entry["slotId"]))]
        out.append(_apply_one_work_entry(uow, uc_pk, existing, ledger.as_int(entry["actualMinutes"]), caller_id, now))
    return out


def _validated_work_entries(
    event: Mapping[str, Any], signups: Sequence[Mapping[str, Any]], body: Mapping[str, Any]
) -> tuple[dict[tuple[str, str], Mapping[str, Any]], tuple[dict[str, Any], ...]]:
    by_key = _work_signup_key_map(signups)
    slots_by_id = {str(s["slotId"]): s for s in common.as_list(event, "slots")}
    raw_entries = body["entries"] if "entries" in body else body.get("workEntries")
    validated = ss.validate_batch_work_entries(
        raw_entries,
        signups_by_key=by_key,
        slots_by_id=slots_by_id,
        max_entries=ss.MAX_WORK_BATCH_ENTRIES,
    )
    return by_key, validated


def confirm_show_and_sell_work(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    _, uc, event = common.load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    uc_pk, eid, body = str(uc["unitCampaignId"]), str(event["showAndSellId"]), common.require_dict_body(req.json_body)
    common.require_status_in(
        common.effective_status(event),
        ss.WORK_ALLOWED_STATUSES,
        "Work minutes cannot be edited in the current event status",
        "EVENT_STATUS_DISALLOWS_WORK",
    )
    exp_ver = inv_d.validate_expected_version(
        body.get("expectedVersion"), default=ledger.as_int(event.get("version"), 1)
    )
    idem_pair = common.check_idempotency(req, "confirmShowAndSellWork", uc_pk, body, resource_scope=eid)
    replay = idem_pair[1].replay if idem_pair[1] is not None else None
    if replay is not None:
        return json_response(replay)
    ledger.assert_version_matches(ledger.as_int(event.get("version"), 1), exp_ver, common.EVENT_VERSION_MISMATCH_MSG)
    by_key, validated = _validated_work_entries(event, ledger.query_ledger_prefix(uc_pk, f"SIGNUP#{eid}#"), body)
    now, uow = common.now_iso(), TransactUnitOfWork()
    updated_items = _apply_batch_work_updates(uow, uc_pk, by_key, validated, caller_id, now)
    next_ver = common.append_event_version_bump(uow, uc_pk, eid, exp_ver, caller_id, now)
    payload = {
        "event": common.format_event({**event, "version": next_ver, "updatedAt": now}),
        "signups": [common.format_signup(r) for r in updated_items],
        "confirmedCount": len(updated_items),
        "eventVersion": next_ver,
    }
    result = common.commit_tx(
        uow, req, "confirmShowAndSellWork", uc_pk, body, payload, resource_scope=eid, idem_pair=idem_pair
    )
    return json_response(result)


def _entry_qty_and_mode(entry: Mapping[str, Any]) -> tuple[int, bool]:
    if "remainingQty" in entry:
        return (
            inv_d.validate_non_negative_qty(entry.get("remainingQty"), label="remainingQty", max_value=ss.MAX_SALE_QTY),
            True,
        )
    return inv_d.validate_non_negative_qty(
        entry.get("allocatedQty"), label="allocatedQty", max_value=ss.MAX_SALE_QTY
    ), False


def _parse_alloc_entry(
    entry: Any,
    valid: Mapping[str, Mapping[str, Any]],
    allowed_product_ids: Collection[str],
    seen: set[str],
) -> tuple[str, int, bool]:
    if not isinstance(entry, Mapping):
        raise AppError(ErrorCode.INVALID_INPUT, "Each allocation must be an object")
    pid = str(entry.get("productId", "")).strip()
    if pid not in valid or pid not in allowed_product_ids or pid in seen:
        raise AppError(ErrorCode.INVALID_INPUT, f"Invalid or duplicate productId: {pid}")
    seen.add(pid)
    qty, is_remaining = _entry_qty_and_mode(entry)
    return pid, qty, is_remaining


def _check_alloc_win(
    pid: str,
    product_name: str,
    event: Mapping[str, Any],
    sellable: int,
    others: Sequence[inv_d.AllocationWindow],
    rem: int,
) -> dict[str, Any] | None:
    chk = inv_d.evaluate_allocation_windows(
        sellable,
        others,
        inv_d.AllocationWindow(str(event["showAndSellId"]), pid, str(event["startAt"]), str(event["endAt"]), rem),
    )
    avail = max(0, sellable)
    if chk.exceeds_concurrent:
        raise AppError(
            ErrorCode.CONFLICT,
            f"Concurrent allocation for {product_name} exceeds sellable stock",
            details={
                "subcode": "CONCURRENT_OVER_ASSIGNMENT",
                "productId": pid,
                "available": avail,
                "concurrentPeak": chk.concurrent_peak_qty,
            },
        )
    if chk.sequential_warning_qty <= 0:
        return None
    return {
        "code": "SEQUENTIAL_OVER_ASSIGNMENT",
        "productId": pid,
        "productName": product_name,
        "available": avail,
        "assigned": chk.sequential_total_qty,
        "overage": chk.sequential_warning_qty,
        "message": f"{product_name}: assigned {chk.sequential_total_qty} across non-overlapping events exceeds available {avail} by {chk.sequential_warning_qty}.",
    }


def _is_noop_alloc(event: Mapping[str, Any], existing: Mapping[str, Any] | None, qty: int) -> bool:
    if existing is None or existing.get("status") != "OPEN":
        return False
    return (
        ledger.as_int(existing.get("allocatedQty")) == qty
        and str(existing.get("startAt", "")) == str(event["startAt"])
        and str(existing.get("endAt", "")) == str(event["endAt"])
    )


def _check_alloc_floor(qty: int, sold: int, pid: str) -> None:
    if qty < sold:
        raise AppError(
            ErrorCode.CONFLICT,
            "Allocated quantity cannot be less than already sold quantity",
            details={"subcode": "ALLOCATION_BELOW_SOLD", "productId": pid},
        )


def _write_alloc_guards(
    uow: TransactUnitOfWork,
    uc_pk: str,
    pid: str,
    bal_item: Mapping[str, Any] | None,
    guard_item: Mapping[str, Any] | None,
    bal_version: int,
    now: str,
) -> None:
    ledger.append_guard_bump(uow, uc_pk, f"ALLOC_GUARD#{pid}", guard_item, now, create_attrs={"productId": pid})
    if bal_item is not None:
        bal_cond, bal_vals = expected_version_condition(bal_version)
        uow.condition_check(
            tables.unit_campaign_ledger.table_name,
            {"pk": uc_pk, "sk": ledger.balance_sk(pid)},
            bal_cond,
            expression_attribute_values=bal_vals,
        )


def _mov_for_delta(delta: int) -> tuple[str, int] | None:
    if delta > 0:
        return "EVENT_ASSIGN", delta
    if delta < 0:
        return "EVENT_RELEASE", delta
    return None


def _existing_int(existing: Mapping[str, Any] | None, key: str) -> int:
    return ledger.as_int(existing.get(key)) if existing is not None else 0


def _open_rem(existing: Mapping[str, Any] | None) -> int:
    if existing is not None and existing.get("status") == "OPEN":
        return ledger.as_int(existing.get("remainingQty"))
    return 0


def _remaining_alloc_plan(target_rem: int, existing: Mapping[str, Any] | None) -> tuple[int, int, int, str] | None:
    old_alloc = _existing_int(existing, "allocatedQty")
    old_rel = _existing_int(existing, "releasedQty")
    delta = target_rem - _open_rem(existing)
    if delta == 0:
        return None
    is_inc = delta > 0
    new_alloc = old_alloc + delta if is_inc else old_alloc
    new_rel = old_rel if is_inc else old_rel - delta
    new_status = "RELEASED" if target_rem == 0 else "OPEN"
    return new_alloc, new_rel, target_rem, new_status


def _legacy_alloc_plan(
    event: Mapping[str, Any], pid: str, qty: int, sold: int, existing: Mapping[str, Any] | None
) -> tuple[int, int, int, str] | None:
    if _is_noop_alloc(event, existing, qty):
        return None
    _check_alloc_floor(qty, sold, pid)
    return qty, 0, qty - sold, "OPEN"


def _synthetic_zero_alloc(uc_pk: str, event: Mapping[str, Any], pid: str, sold: int, now: str) -> dict[str, Any]:
    return {
        "pk": uc_pk,
        "sk": ledger.alloc_sk(pid, str(event["showAndSellId"])),
        "productId": pid,
        "showAndSellId": str(event["showAndSellId"]),
        "startAt": str(event["startAt"]),
        "endAt": str(event["endAt"]),
        "status": "OPEN",
        "allocatedQty": 0,
        "soldQty": sold,
        "releasedQty": 0,
        "remainingQty": 0,
        "version": 1,
        "updatedAt": now,
    }


@dataclass(frozen=True)
class _AllocOutcome:
    row: dict[str, Any]
    warn: dict[str, Any] | None
    over_row: dict[str, Any]


def _other_open_sum_by_pid(others: Sequence[inv_d.AllocationWindow]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for win in others:
        totals[win.product_id] = totals.get(win.product_id, 0) + win.remaining_qty
    return totals


def _over_row(alloc_row: Mapping[str, Any], name: str, sellable: int, *, other_open_sum: int = 0) -> dict[str, Any]:
    own_open = ledger.as_int(alloc_row.get("remainingQty")) if alloc_row.get("status") == "OPEN" else 0
    assigned = other_open_sum + own_open
    return {
        "productId": str(alloc_row["productId"]),
        "productName": name,
        "sellableKernelQty": sellable,
        "assignedOpenQty": assigned,
        "assignmentOverageQty": max(0, assigned - max(0, sellable)),
    }


def _noop_alloc_outcome(
    uc_pk: str,
    event: Mapping[str, Any],
    pid: str,
    product_name: str,
    existing: Mapping[str, Any] | None,
    sold: int,
    sellable: int,
    other_open_sum: int,
    now: str,
) -> _AllocOutcome:
    base = existing if existing is not None else _synthetic_zero_alloc(uc_pk, event, pid, sold, now)
    row = common.format_allocation(base, product_name=product_name, sellable_kernel_qty=sellable)
    return _AllocOutcome(row, None, _over_row(base, product_name, sellable, other_open_sum=other_open_sum))


def _alloc_item_dict(
    uc_pk: str,
    eid: str,
    event: Mapping[str, Any],
    pid: str,
    plan: tuple[int, int, int, str],
    sold: int,
    ver: int,
    now: str,
) -> dict[str, Any]:
    new_alloc, new_rel, new_rem, new_status = plan
    return {
        "pk": uc_pk,
        "sk": ledger.alloc_sk(pid, eid),
        "productId": pid,
        "showAndSellId": eid,
        "startAt": str(event["startAt"]),
        "endAt": str(event["endAt"]),
        "status": new_status,
        "allocatedQty": new_alloc,
        "soldQty": sold,
        "releasedQty": new_rel,
        "remainingQty": new_rem,
        "version": ver,
        "updatedAt": now,
    }


def _sold_for_alloc(existing: Mapping[str, Any] | None, pid: str, seeded_sold: Mapping[str, int]) -> int:
    return ledger.as_int(existing.get("soldQty")) if existing is not None else seeded_sold.get(pid, 0)


def _plan_for_alloc(
    event: Mapping[str, Any],
    pid: str,
    qty: int,
    is_remaining: bool,
    sold: int,
    existing: Mapping[str, Any] | None,
) -> tuple[int, int, int, str] | None:
    return _remaining_alloc_plan(qty, existing) if is_remaining else _legacy_alloc_plan(event, pid, qty, sold, existing)


def _append_alloc_mov(
    uow: TransactUnitOfWork, req: HttpRequest, uc_pk: str, eid: str, pid: str, delta: int, now: str
) -> None:
    mov = _mov_for_delta(delta)
    if mov is not None:
        common.put_ss_movement(uow, uc_pk, mov[0], pid, mov[1], req, "Event allocation updated", now, event_id=eid)


def _apply_one_alloc(
    uow: TransactUnitOfWork,
    req: HttpRequest,
    uc_pk: str,
    event: Mapping[str, Any],
    pid: str,
    product_name: str,
    qty: int,
    is_remaining: bool,
    existing: Mapping[str, Any] | None,
    bal_item: Mapping[str, Any] | None,
    guard_item: Mapping[str, Any] | None,
    others: Sequence[inv_d.AllocationWindow],
    other_open_sum: int,
    seeded_sold: Mapping[str, int],
    now: str,
) -> _AllocOutcome:
    bal, eid = ledger.balance_from_item(pid, bal_item), str(event["showAndSellId"])
    sellable = bal.kernel_physical_qty - bal.sold_in_possession_qty
    sold = _sold_for_alloc(existing, pid, seeded_sold)
    plan = _plan_for_alloc(event, pid, qty, is_remaining, sold, existing)
    if plan is None:
        return _noop_alloc_outcome(uc_pk, event, pid, product_name, existing, sold, sellable, other_open_sum, now)
    warning = _check_alloc_win(pid, product_name, event, sellable, others, plan[2])
    ver = _existing_int(existing, "version") + 1
    item = _alloc_item_dict(uc_pk, eid, event, pid, plan, sold, ver, now)
    common.put_versioned_item(uow, item, existing)
    _write_alloc_guards(uow, uc_pk, pid, bal_item, guard_item, bal.version, now)
    _append_alloc_mov(uow, req, uc_pk, eid, pid, plan[2] - _open_rem(existing), now)
    return _AllocOutcome(
        common.format_allocation(item, product_name=product_name, sellable_kernel_qty=sellable),
        warning,
        _over_row(item, product_name, sellable, other_open_sum=other_open_sum),
    )


def _parse_alloc_list(
    raw: Any, prods: Mapping[str, Mapping[str, Any]], allowed_product_ids: Collection[str]
) -> list[tuple[str, int, bool]]:
    if not isinstance(raw, list) or not raw:
        raise AppError(ErrorCode.INVALID_INPUT, "allocations must be a non-empty list")
    seen: set[str] = set()
    return [_parse_alloc_entry(e, prods, allowed_product_ids, seen) for e in raw]


def _other_open_windows(all_allocs: Sequence[Mapping[str, Any]], event_id: str) -> list[inv_d.AllocationWindow]:
    return [
        inv_d.AllocationWindow(
            str(r["showAndSellId"]),
            str(r["productId"]),
            str(r["startAt"]),
            str(r["endAt"]),
            ledger.as_int(r.get("remainingQty")),
        )
        for r in all_allocs
        if r.get("status") == "OPEN" and r.get("showAndSellId") != event_id
    ]


def _existing_allocs_by_pid(all_allocs: Sequence[Mapping[str, Any]], event_id: str) -> dict[str, Mapping[str, Any]]:
    return {str(r["productId"]): r for r in all_allocs if r.get("showAndSellId") == event_id}


def _store_bal_or_guard(
    row: dict[str, Any], balances: dict[str, dict[str, Any]], guards: dict[str, dict[str, Any]]
) -> None:
    target = balances if str(row.get("sk", "")).startswith("BAL#") else guards
    target[str(row.get("productId", ""))] = row


def _prefetch_balances_and_guards(
    uc_pk: str, product_ids: Sequence[str]
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    sks = [sk for pid in product_ids for sk in (ledger.balance_sk(pid), f"ALLOC_GUARD#{pid}")]
    balances: dict[str, dict[str, Any]] = {}
    guards: dict[str, dict[str, Any]] = {}
    for row in ledger.batch_get_ledger_items(uc_pk, sks):
        _store_bal_or_guard(row, balances, guards)
    return balances, guards


def _active_sold_by_product(uc_pk: str, event_id: str) -> dict[str, int]:
    return common.sold_immediate_by_product(ledger.query_ledger_prefix(uc_pk, f"SALE#{event_id}#"))


def _seeded_sold_for_entries(
    op: common.EventOp, entries: Sequence[tuple[str, int, bool]], by_pid: Mapping[str, Mapping[str, Any]]
) -> dict[str, int]:
    if op.eff_status not in {"ACTIVE", "ENDED", "REOPENED"}:
        return {}
    if not any(pid not in by_pid for pid, _, _ in entries):
        return {}
    return _active_sold_by_product(op.uc_pk, op.event_id)


def _apply_alloc_entries(
    uow: TransactUnitOfWork,
    req: HttpRequest,
    op: common.EventOp,
    prods: Mapping[str, Mapping[str, Any]],
    entries: Sequence[tuple[str, int, bool]],
    all_allocs: Sequence[Mapping[str, Any]],
    now: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    others = _other_open_windows(all_allocs, op.event_id)
    other_sums = _other_open_sum_by_pid(others)
    by_pid = _existing_allocs_by_pid(all_allocs, op.event_id)
    seeded_sold = _seeded_sold_for_entries(op, entries, by_pid)
    balances, guards = _prefetch_balances_and_guards(op.uc_pk, [pid for pid, _, _ in entries])
    warnings: list[dict[str, Any]] = []
    over_rows: list[dict[str, Any]] = []
    out: list[dict[str, Any]] = []
    for pid, qty, is_remaining in entries:
        outcome = _apply_one_alloc(
            uow,
            req,
            op.uc_pk,
            op.event,
            pid,
            str(prods[pid].get("productName") or pid),
            qty,
            is_remaining,
            by_pid.get(pid),
            balances.get(pid),
            guards.get(pid),
            others,
            other_sums.get(pid, 0),
            seeded_sold,
            now,
        )
        out.append(outcome.row)
        over_rows.append(outcome.over_row)
        if outcome.warn is not None:
            warnings.append(outcome.warn)
    return out, warnings, common.build_over_assignment_warnings(over_rows)


def set_event_allocations(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    op = common.begin_event_op(
        req,
        "setEventAllocations",
        allowed=_ALLOC_ALLOWED_STATUSES,
        disallow_msg="Allocations cannot be updated in the current event status",
        disallow_subcode="EVENT_STATUS_DISALLOWS_ALLOCATION",
        idempotent=True,
    )
    if op.replay is not None:
        return json_response(op.replay)
    prods = common.load_catalog_products(str(op.unit_campaign["catalogId"]))
    entries = _parse_alloc_list(op.body.get("allocations"), prods, prods.keys())
    now, uow = common.now_iso(), TransactUnitOfWork()
    out, warnings, over_warnings = _apply_alloc_entries(
        uow, req, op, prods, entries, ledger.query_ledger_prefix(op.uc_pk, "ALLOC#"), now
    )
    union_pids = list(
        dict.fromkeys([*(str(p) for p in common.as_list(op.event, "productIds")), *(pid for pid, _, _ in entries)])
    )
    next_ver = common.append_event_version_bump(
        uow,
        op.uc_pk,
        op.event_id,
        op.expected_version,
        caller_id,
        now,
        extra_clauses=("productIds = :pids",),
        extra_values={":pids": union_pids},
    )
    payload = {
        "event": common.format_event({**op.event, "productIds": union_pids, "version": next_ver, "updatedAt": now}),
        "allocations": out,
        "warnings": warnings,
        "overAssignmentWarnings": over_warnings,
    }
    result = common.commit_tx(
        uow, req, "setEventAllocations", op.uc_pk, op.body, payload, resource_scope=op.event_id, idem_pair=op.idem_pair
    )
    return json_response(result)
