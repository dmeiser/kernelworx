from __future__ import annotations

import time
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, NoReturn, cast

from boto3.dynamodb.conditions import Key

from .unit_campaign_ops import (
    create_unit_campaign as create_unit_campaign,
)
from .unit_campaign_ops import (
    get_join_preview as get_join_preview,
)
from .unit_campaign_ops import (
    get_unit_campaign as get_unit_campaign,
)
from .unit_campaign_ops import (
    get_unit_campaign_credits as get_unit_campaign_credits,
)
from .unit_campaign_ops import (
    join_unit_campaign as join_unit_campaign,
)
from .unit_campaign_ops import (
    list_my_unit_memberships as list_my_unit_memberships,
)
from .unit_campaign_ops import (
    list_unit_campaigns as list_unit_campaigns,
)
from .unit_campaign_ops import (
    remove_unit_campaign_member as remove_unit_campaign_member,
)
from .unit_campaign_ops import (
    update_unit_campaign as update_unit_campaign,
)
from .unit_qr_ops import (
    confirm_unit_qr_upload,
    format_unit_payment_methods,
    get_unit_item,
    list_unit_payment_methods,
    request_unit_qr_upload,
    require_dict_body,
    require_positive_int,
    utc_now_iso,
)
from .unit_qr_ops import (
    create_unit_payment_method as create_unit_payment_method,
)
from .unit_qr_ops import (
    delete_unit_qr as delete_unit_qr,
)
from .unit_qr_ops import (
    update_unit_payment_method as update_unit_payment_method,
)

if TYPE_CHECKING:  # pragma: no cover
    from src.domain import units as ud
    from src.handlers.ui_units import register_ui_routes
    from src.storage.uow import IdempotencyGuard, TransactUnitOfWork, expected_version_condition
    from src.utils import ids, unit_auth
    from src.utils.dynamodb import batch_get_chunked, tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router, json_response
    from src.utils.logging import get_logger
    from src.utils.pagination import query_all_items
else:  # pragma: no cover
    try:
        from domain import units as ud
        from handlers.ui_units import register_ui_routes
        from storage.uow import IdempotencyGuard, TransactUnitOfWork, expected_version_condition
        from utils import ids, unit_auth
        from utils.dynamodb import batch_get_chunked, tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from utils.logging import get_logger
        from utils.pagination import query_all_items
    except ModuleNotFoundError:
        from ..domain import units as ud
        from ..handlers.ui_units import register_ui_routes
        from ..storage.uow import IdempotencyGuard, TransactUnitOfWork, expected_version_condition
        from ..utils import ids, unit_auth
        from ..utils.dynamodb import batch_get_chunked, tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from ..utils.logging import get_logger
        from ..utils.pagination import query_all_items

router = Router()
logger = get_logger(__name__)
_THROTTLE_TTL_SECONDS = 7200
_MAX_IDEMPOTENCY_KEY_LENGTH = 128


def format_unit_summary(meta: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "unitId": str(meta["unitId"]),
        "unitType": str(meta["unitType"]),
        "unitNumber": int(meta["unitNumber"]),
        "city": str(meta["city"]),
        "state": str(meta["state"]),
        "displayName": str(meta["displayName"]),
        "timezone": str(meta["timezone"]),
        "splitDefault": str(meta["splitDefault"]),
        "councilNeedBasis": str(meta["councilNeedBasis"]),
        "adminCount": int(meta.get("adminCount", 1)),
        "version": int(meta.get("version", 1)),
        "createdAt": str(meta.get("createdAt", "")),
        "updatedAt": str(meta.get("updatedAt", "")),
    }


def format_unit_detail(
    meta: Mapping[str, Any], *, sign_qr: bool = True, active_invite_count: int | None = None
) -> dict[str, Any]:
    count = int(meta.get("activeInviteCount", 0)) if active_invite_count is None else active_invite_count
    return {
        **format_unit_summary(meta),
        "activeInviteCount": count,
        "paymentMethods": format_unit_payment_methods(meta, sign_qr=sign_qr),
    }


def _optional_idempotency_key(raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str) or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        raise AppError(ErrorCode.INVALID_INPUT, "idempotencyKey must be a valid string")
    cleaned = raw.strip()
    if not 1 <= len(cleaned) <= _MAX_IDEMPOTENCY_KEY_LENGTH:
        raise AppError(ErrorCode.INVALID_INPUT, "idempotencyKey must be between 1 and 128 characters")
    return cleaned


def _check_duplicate_metadata(metadata_key: str, *, exclude_unit_pk: str | None = None) -> None:
    rows = query_all_items(
        tables.units,
        {"IndexName": "metadataKey-createdAt-index", "KeyConditionExpression": Key("metadataKey").eq(metadata_key)},
    )
    matches = [
        {
            "unitId": str(r["unitId"]),
            "displayName": str(r.get("displayName", "")),
            "city": str(r.get("city", "")),
            "state": str(r.get("state", "")),
        }
        for r in rows
        if r.get("unitId") != exclude_unit_pk
    ]
    if matches:
        raise AppError(
            ErrorCode.CONFLICT,
            "A similar Unit already exists",
            details={"subcode": "DUPLICATE_UNIT_METADATA", "matches": matches},
        )


def _has_duplicate_metadata(metadata_key: str, *, exclude_unit_pk: str) -> bool:
    if not metadata_key:
        return False
    rows = query_all_items(
        tables.units,
        {"IndexName": "metadataKey-createdAt-index", "KeyConditionExpression": Key("metadataKey").eq(metadata_key)},
    )
    return any(r.get("unitId") != exclude_unit_pk for r in rows)


def _live_unit_invites(unit_pk: str, now_epoch: int) -> list[dict[str, Any]]:
    rows = query_all_items(
        tables.units,
        {"KeyConditionExpression": Key("pk").eq(unit_pk) & Key("sk").begins_with("INVITE#"), "ConsistentRead": True},
    )
    return [dict(row) for row in rows if int(row.get("expiresAtEpoch", 0)) > now_epoch]


def _format_invite(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "inviteCode": str(item["inviteCode"]),
        "unitId": str(item["unitId"]),
        "expiresAt": str(item["expiresAt"]),
        "createdAt": str(item["createdAt"]),
    }


def _optional_bool_flag(body: Mapping[str, Any], key: str) -> bool:
    if key not in body or body[key] is None:
        return False
    value = body[key]
    if not isinstance(value, bool):
        raise AppError(ErrorCode.INVALID_INPUT, f"{key} must be a boolean")
    return value


def _invite_throttle_key(caller_account_id: str) -> tuple[str, str]:
    window = datetime.now(UTC).strftime("%Y-%m-%dT%H")
    return window, f"UNIT_INVITE_REDEMPTION#{caller_account_id}#WINDOW#{window}"


def _increment_invite_throttle(key: str) -> int:
    attrs = tables.public_order_throttles.update_item(
        Key={"key": key},
        UpdateExpression="ADD attempts :one SET expiresAt = if_not_exists(expiresAt, :exp)",
        ExpressionAttributeValues={":one": 1, ":exp": int(time.time()) + _THROTTLE_TTL_SECONDS},
        ReturnValues="UPDATED_NEW",
    ).get("Attributes", {})
    return int(cast(Any, attrs.get("attempts", 0)))


def _raise_invite_throttle_exceeded(caller_account_id: str, window: str, attempts: int) -> NoReturn:
    logger.warning("INVITE_REDEMPTION_THROTTLE", account_id=caller_account_id, window=window, attempts=attempts)
    raise AppError(ErrorCode.RATE_LIMIT_EXCEEDED, "Too many failed invite attempts. Please try again later.")


def _enforce_invite_throttle_preflight(caller_account_id: str) -> None:
    window, key = _invite_throttle_key(caller_account_id)
    item = tables.public_order_throttles.get_item(Key={"key": key}, ConsistentRead=True).get("Item")
    if item and int(cast(Any, item.get("attempts", 0))) >= ud.UNIT_INVITE_MAX_FAILED_PER_HOUR:
        attempts = _increment_invite_throttle(key)
        _raise_invite_throttle_exceeded(caller_account_id, window, attempts)


def _record_failed_invite_attempt(caller_account_id: str) -> NoReturn:
    window, key = _invite_throttle_key(caller_account_id)
    attempts = _increment_invite_throttle(key)
    if attempts > ud.UNIT_INVITE_MAX_FAILED_PER_HOUR:
        _raise_invite_throttle_exceeded(caller_account_id, window, attempts)
    raise AppError(ErrorCode.NOT_FOUND, "Invite not found or expired")


def _append_invite_count_update(
    uow: TransactUnitOfWork, unit_pk: str, count: int, expected_version: int, now_iso: str, caller: str
) -> None:
    cond_expr, cond_vals = expected_version_condition(expected_version)
    uow.update(
        tables.units.table_name,
        {"pk": unit_pk, "sk": "METADATA"},
        "SET activeInviteCount = :cnt, version = version + :one, updatedAt = :now, updatedByAccountId = :caller",
        condition_expression=cond_expr,
        expression_attribute_values={**cond_vals, ":cnt": count, ":one": 1, ":now": now_iso, ":caller": caller},
    )


def _update_unit_metadata_tx(
    unit_pk: str, updates: Mapping[str, Any], expected_version: int, caller: str, now: str
) -> dict[str, Any]:
    cond_expr, cond_vals = expected_version_condition(expected_version)
    next_version = expected_version + 1
    names = {"#ver": "version", "#updatedAt": "updatedAt", "#updatedBy": "updatedByAccountId"}
    values: dict[str, Any] = {**cond_vals, ":next_ver": next_version, ":now": now, ":caller": caller}
    clauses = ["#ver = :next_ver", "#updatedAt = :now", "#updatedBy = :caller"]
    for idx, (field, value) in enumerate(updates.items()):
        names[f"#f{idx}"], values[f":f{idx}"] = field, value
        clauses.append(f"#f{idx} = :f{idx}")
    uow = TransactUnitOfWork()
    uow.update(
        tables.units.table_name,
        {"pk": unit_pk, "sk": "METADATA"},
        f"SET {', '.join(clauses)}",
        condition_expression=cond_expr,
        expression_attribute_names=names,
        expression_attribute_values=values,
    )
    uow.commit(
        conflict_subcode="VERSION_MISMATCH",
        conflict_message="Unit was modified concurrently — please refresh and try again",
    )
    return {**dict(updates), "version": next_version, "updatedAt": now, "updatedByAccountId": caller}


def _fetch_live_invite_context(code: str, caller: str) -> tuple[str, dict[str, Any], dict[str, Any] | None] | None:
    pointer = get_unit_item(f"INVITE#{code}", "POINTER")
    if pointer is None or int(pointer.get("expiresAtEpoch", 0)) <= int(time.time()):
        return None
    unit_pk = str(pointer["unitId"])
    meta = get_unit_item(unit_pk, "METADATA")
    if meta is None:
        return None
    return unit_pk, meta, get_unit_item(unit_pk, str(ids.unit_grant_sk(caller)))


def _load_redeem_context(code: str, caller: str) -> tuple[str, dict[str, Any], dict[str, Any] | None]:
    context = _fetch_live_invite_context(code, caller)
    if context is None:
        _record_failed_invite_attempt(caller)
    return context


def _build_invite_redeem_uow(
    code: str,
    caller: str,
    unit_pk: str,
    idem: IdempotencyGuard,
    fingerprint: str,
    result: dict[str, Any],
) -> TransactUnitOfWork:
    now = utc_now_iso()
    uow = TransactUnitOfWork()
    uow.delete(
        tables.units.table_name, {"pk": f"INVITE#{code}", "sk": "POINTER"}, condition_expression="attribute_exists(pk)"
    )
    uow.delete(
        tables.units.table_name, {"pk": unit_pk, "sk": f"INVITE#{code}"}, condition_expression="attribute_exists(pk)"
    )
    uow.put(
        tables.units.table_name,
        {
            "pk": unit_pk,
            "sk": str(ids.unit_grant_sk(caller)),
            "unitId": unit_pk,
            "accountId": caller,
            "role": unit_auth.UNIT_ADMIN_ROLE,
            "createdByAccountId": caller,
            "createdAt": now,
        },
        condition_expression="attribute_not_exists(pk)",
    )
    uow.update(
        tables.units.table_name,
        {"pk": unit_pk, "sk": "METADATA"},
        "SET adminCount = adminCount + :one, activeInviteCount = activeInviteCount - :one, "
        "version = version + :one, updatedAt = :now, updatedByAccountId = :caller",
        condition_expression="attribute_exists(pk)",
        expression_attribute_values={":one": 1, ":now": now, ":caller": caller},
    )
    idem.attach_put(
        uow, actor_id=caller, op="redeemUnitInvite", scope=code, fingerprint=fingerprint, result_payload=result
    )
    return uow


def _commit_invite_redeem(
    code: str,
    caller: str,
    unit_pk: str,
    meta: Mapping[str, Any],
    existing_grant: Mapping[str, Any] | None,
    idem: IdempotencyGuard,
    fingerprint: str,
    *,
    retry_allowed: bool = True,
) -> dict[str, Any]:
    if existing_grant is not None:
        raise AppError(
            ErrorCode.CONFLICT,
            "You are already a Unit Admin for this unit",
            details={"subcode": "ALREADY_EXISTS"},
        )
    result = {
        "unitId": unit_pk,
        "displayName": str(meta.get("displayName", "")),
        "role": unit_auth.UNIT_ADMIN_ROLE,
        "alreadyAdmin": False,
    }
    uow = _build_invite_redeem_uow(code, caller, unit_pk, idem, fingerprint, result)
    try:
        uow.commit()
    except AppError as exc:
        if exc.error_code != ErrorCode.CONFLICT:
            raise
        if not retry_allowed:
            _record_failed_invite_attempt(caller)
        return _recover_failed_invite_redeem(code, caller, idem, fingerprint)
    logger.info(
        "UNIT_ADMIN_INVITE_REDEEMED",
        unit_id=unit_pk,
        account_id=caller,
        already_admin=False,
    )
    return result


def _recover_failed_invite_redeem(code: str, caller: str, idem: IdempotencyGuard, fingerprint: str) -> dict[str, Any]:
    _, saved = idem.check(actor_id=caller, op="redeemUnitInvite", scope=code, payload={"inviteCode": code})
    if saved is not None:
        return saved
    retry_context = _fetch_live_invite_context(code, caller)
    if retry_context is not None:
        fresh_unit_pk, fresh_meta, fresh_grant = retry_context
        return _commit_invite_redeem(
            code, caller, fresh_unit_pk, fresh_meta, fresh_grant, idem, fingerprint, retry_allowed=False
        )
    _record_failed_invite_attempt(caller)


def list_units(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    grants = unit_auth.list_caller_unit_grants(req.caller_account_id)
    return json_response({"units": [format_unit_summary(meta) for meta, _ in grants]})


def create_unit(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    body = require_dict_body(req.json_body)
    unit_input = ud.validate_unit_input(body)
    idem_key = _optional_idempotency_key(body.get("idempotencyKey"))
    idem = IdempotencyGuard(tables.units.table_name)
    idem_scope = f"BOOTSTRAP#{idem_key}" if idem_key is not None else ""
    if idem_key is not None:
        # Check replay before duplicate-metadata detection so retries succeed cleanly.
        _, replay = idem.check(actor_id=req.caller_account_id, op="createUnit", scope=idem_scope, payload=body)
        if replay is not None:
            return json_response(replay, status_code=201)
    if not _optional_bool_flag(body, "duplicateConfirmed"):
        _check_duplicate_metadata(unit_input.metadata_key)
    unit_id, now = str(ids.ensure_unit_id(str(uuid.uuid4()))), utc_now_iso()
    meta_item: dict[str, Any] = {
        "pk": unit_id,
        "sk": "METADATA",
        "unitId": unit_id,
        "unitType": unit_input.unit_type,
        "unitNumber": unit_input.unit_number,
        "city": unit_input.city,
        "state": unit_input.state,
        "displayName": unit_input.display_name,
        "metadataKey": unit_input.metadata_key,
        "timezone": unit_input.timezone,
        "splitDefault": unit_input.split_default,
        "councilNeedBasis": unit_input.council_need_basis,
        "adminCount": 1,
        "activeInviteCount": 0,
        "paymentMethods": [],
        "version": 1,
        "createdAt": now,
        "updatedAt": now,
        "createdByAccountId": req.caller_account_id,
        "updatedByAccountId": req.caller_account_id,
    }
    grant_item: dict[str, Any] = {
        "pk": unit_id,
        "sk": str(ids.unit_grant_sk(req.caller_account_id)),
        "unitId": unit_id,
        "accountId": req.caller_account_id,
        "role": unit_auth.UNIT_ADMIN_ROLE,
        "createdByAccountId": req.caller_account_id,
        "createdAt": now,
    }
    result = format_unit_detail(meta_item, sign_qr=False)
    uow = TransactUnitOfWork()
    uow.put(tables.units.table_name, meta_item, condition_expression="attribute_not_exists(pk)")
    uow.put(tables.units.table_name, grant_item, condition_expression="attribute_not_exists(pk)")
    if idem_key is not None:
        result = idem.commit_idempotent(
            uow, actor_id=req.caller_account_id, op="createUnit", scope=idem_scope, payload=body, result_payload=result
        )
    else:
        uow.commit()
    return json_response(result, status_code=201)


def _unit_detail_response(meta: Mapping[str, Any], *, sign_qr: bool = True) -> HttpResponse:
    live_count = len(_live_unit_invites(str(meta["unitId"]), int(time.time())))
    detail = format_unit_detail(meta, sign_qr=sign_qr, active_invite_count=live_count)
    detail["duplicateMetadataWarning"] = _has_duplicate_metadata(
        str(meta.get("metadataKey", "")), exclude_unit_pk=str(meta["unitId"])
    )
    return json_response(detail)


def get_unit(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    meta, _ = unit_auth.verify_unit_admin(req.caller_account_id, req.path_params["unitId"])
    return _unit_detail_response(meta, sign_qr=True)


def _validate_unit_update_payload(body: Any, meta: Mapping[str, Any]) -> tuple[dict[str, Any], str, int, bool]:
    unit_pk, data = str(meta["unitId"]), require_dict_body(body)
    if "unitId" in data:
        body_uid = ids.ensure_unit_id(data["unitId"].strip()) if isinstance(data["unitId"], str) else None
        if body_uid != unit_pk:
            raise AppError(ErrorCode.INVALID_INPUT, "unitId in body does not match path")
    expected_version = require_positive_int(data.get("expectedVersion"), "expectedVersion")
    updates = ud.validate_unit_patch(data)
    merged_type = str(updates.get("unitType", meta["unitType"]))
    merged_number = int(updates.get("unitNumber", meta["unitNumber"]))
    if updates.get("displayName") == "":
        updates["displayName"] = ud.default_unit_display_name(merged_type, merged_number)
    new_meta_key = ud.build_unit_metadata_key(
        merged_type,
        merged_number,
        str(updates.get("city", meta["city"])),
        str(updates.get("state", meta["state"])),
    )
    duplicate_confirmed = _optional_bool_flag(data, "duplicateConfirmed")
    return updates, new_meta_key, expected_version, duplicate_confirmed


def update_unit(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    meta, _ = unit_auth.verify_unit_admin(req.caller_account_id, req.path_params["unitId"])
    unit_pk = str(meta["unitId"])
    updates, new_meta_key, expected_version, duplicate_confirmed = _validate_unit_update_payload(req.json_body, meta)
    if new_meta_key != meta.get("metadataKey") and not duplicate_confirmed:
        _check_duplicate_metadata(new_meta_key, exclude_unit_pk=unit_pk)
    updates["metadataKey"] = new_meta_key
    applied = _update_unit_metadata_tx(unit_pk, updates, expected_version, req.caller_account_id, utc_now_iso())
    return _unit_detail_response({**meta, **applied}, sign_qr=True)


def list_unit_admins(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    meta, _ = unit_auth.verify_unit_admin(req.caller_account_id, req.path_params["unitId"])
    grants = query_all_items(
        tables.units,
        {
            "KeyConditionExpression": Key("pk").eq(str(meta["unitId"])) & Key("sk").begins_with("GRANT#"),
            "ConsistentRead": True,
        },
    )
    accounts: dict[str, dict[str, Any]] = {}
    batch_get_chunked(
        tables.accounts.table_name,
        [{"accountId": str(g["accountId"])} for g in grants if g.get("accountId")],
        lambda item: accounts.__setitem__(str(item["accountId"]), dict(item)),
        consistent_read=True,
    )
    admins = [
        {
            "accountId": str(g["accountId"]),
            "role": str(g.get("role", unit_auth.UNIT_ADMIN_ROLE)),
            "email": str(accounts.get(str(g["accountId"]), {}).get("email", "")),
            "givenName": str(accounts.get(str(g["accountId"]), {}).get("givenName", "")),
            "familyName": str(accounts.get(str(g["accountId"]), {}).get("familyName", "")),
            "createdAt": str(g.get("createdAt", "")),
        }
        for g in grants
    ]
    admins.sort(key=lambda a: (a["email"].casefold(), a["accountId"]))
    return json_response({"admins": admins, "adminCount": int(meta.get("adminCount", len(admins)))})


def _resolve_revoke_target(unit_pk: str, raw_target: str) -> tuple[str, str]:
    if raw_target.startswith("GRANT#"):
        raise AppError(ErrorCode.NOT_FOUND, "Unit Admin not found")
    target_account_id, target_grant_sk = ids.ensure_account_id(raw_target), ids.unit_grant_sk(raw_target)
    if not target_account_id or not ids.strip_prefix(target_account_id) or not target_grant_sk:
        raise AppError(ErrorCode.NOT_FOUND, "Unit Admin not found")
    if get_unit_item(unit_pk, target_grant_sk) is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit Admin not found")
    return target_account_id, target_grant_sk


def _handle_revoke_conflict(
    exc: AppError,
    unit_pk: str,
    caller_account_id: str,
    target_account_id: str,
    target_grant_sk: str,
) -> NoReturn:
    if exc.error_code != ErrorCode.CONFLICT:
        raise exc
    if (
        target_account_id != caller_account_id
        and get_unit_item(unit_pk, str(ids.unit_grant_sk(caller_account_id))) is None
    ):
        raise AppError(ErrorCode.NOT_FOUND, "Unit not found") from exc
    if get_unit_item(unit_pk, target_grant_sk) is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit Admin not found") from exc
    raise exc


def revoke_unit_admin(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    meta, _ = unit_auth.verify_unit_admin(req.caller_account_id, req.path_params["unitId"])
    unit_pk, raw_target = str(meta["unitId"]), req.path_params["accountId"].strip()
    target_account_id, target_grant_sk = _resolve_revoke_target(unit_pk, raw_target)
    if int(meta.get("adminCount", 1)) <= 1:
        raise AppError(ErrorCode.CONFLICT, "Cannot remove the sole Unit Admin", details={"subcode": "SOLE_UNIT_ADMIN"})
    uow = TransactUnitOfWork()
    if target_account_id != req.caller_account_id:
        uow.condition_check(
            tables.units.table_name,
            {"pk": unit_pk, "sk": str(ids.unit_grant_sk(req.caller_account_id))},
            "attribute_exists(pk)",
        )
    uow.delete(
        tables.units.table_name, {"pk": unit_pk, "sk": target_grant_sk}, condition_expression="attribute_exists(pk)"
    )
    uow.update(
        tables.units.table_name,
        {"pk": unit_pk, "sk": "METADATA"},
        "SET adminCount = adminCount - :one, version = version + :one, updatedAt = :now, updatedByAccountId = :caller",
        condition_expression="adminCount > :one",
        expression_attribute_values={":one": 1, ":now": utc_now_iso(), ":caller": req.caller_account_id},
    )
    try:
        uow.commit(conflict_subcode="SOLE_UNIT_ADMIN", conflict_message="Cannot remove the sole Unit Admin")
    except AppError as exc:
        _handle_revoke_conflict(exc, unit_pk, req.caller_account_id, target_account_id, target_grant_sk)
    logger.info(
        "UNIT_ADMIN_REVOKED",
        unit_id=unit_pk,
        actor_account_id=req.caller_account_id,
        target_account_id=target_account_id,
    )
    return json_response({"deleted": True, "accountId": target_account_id})


def list_unit_invites(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    meta, _ = unit_auth.verify_unit_admin(req.caller_account_id, req.path_params["unitId"])
    invites = _live_unit_invites(str(meta["unitId"]), int(time.time()))
    invites.sort(key=lambda i: str(i.get("createdAt", "")), reverse=True)
    return json_response({"invites": [_format_invite(item) for item in invites]})


def create_unit_invite(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    meta, _ = unit_auth.verify_unit_admin(req.caller_account_id, req.path_params["unitId"])
    unit_pk = str(meta["unitId"])
    days = ud.validate_invite_expiry_days(
        require_dict_body({} if req.json_body is None else req.json_body).get("expiresInDays")
    )
    now_dt = datetime.now(UTC)
    live = _live_unit_invites(unit_pk, int(now_dt.timestamp()))
    if len(live) >= ud.MAX_ACTIVE_UNIT_INVITES:
        raise AppError(
            ErrorCode.CONFLICT,
            f"Maximum of {ud.MAX_ACTIVE_UNIT_INVITES} active invites reached",
            details={"subcode": "INVITE_LIMIT_REACHED"},
        )
    code, now_iso = ud.generate_invite_code(), now_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    expires_dt = now_dt + timedelta(days=days)
    expires_iso, expires_epoch = expires_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ"), int(expires_dt.timestamp())
    invite_item = {
        "pk": unit_pk,
        "sk": f"INVITE#{code}",
        "inviteCode": code,
        "unitId": unit_pk,
        "createdByAccountId": req.caller_account_id,
        "createdAt": now_iso,
        "expiresAt": expires_iso,
        "expiresAtEpoch": expires_epoch,
    }
    pointer_item = {
        "pk": f"INVITE#{code}",
        "sk": "POINTER",
        "unitId": unit_pk,
        "expiresAt": expires_iso,
        "expiresAtEpoch": expires_epoch,
    }
    uow = TransactUnitOfWork()
    uow.put(tables.units.table_name, invite_item, condition_expression="attribute_not_exists(pk)")
    uow.put(tables.units.table_name, pointer_item, condition_expression="attribute_not_exists(pk)")
    _append_invite_count_update(uow, unit_pk, len(live) + 1, int(meta["version"]), now_iso, req.caller_account_id)
    uow.commit(
        conflict_subcode="VERSION_MISMATCH",
        conflict_message="Unit was modified concurrently — please try again",
    )
    return json_response(_format_invite(invite_item), status_code=201)


def revoke_unit_invite(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    meta, _ = unit_auth.verify_unit_admin(req.caller_account_id, req.path_params["unitId"])
    unit_pk, code = str(meta["unitId"]), ud.validate_invite_code(req.path_params["inviteCode"])
    if get_unit_item(unit_pk, f"INVITE#{code}") is None:
        raise AppError(ErrorCode.NOT_FOUND, "Invite not found")
    new_count = sum(1 for item in _live_unit_invites(unit_pk, int(time.time())) if item.get("inviteCode") != code)
    uow = TransactUnitOfWork()
    uow.delete(
        tables.units.table_name, {"pk": unit_pk, "sk": f"INVITE#{code}"}, condition_expression="attribute_exists(pk)"
    )
    uow.delete(tables.units.table_name, {"pk": f"INVITE#{code}", "sk": "POINTER"})
    _append_invite_count_update(uow, unit_pk, new_count, int(meta["version"]), utc_now_iso(), req.caller_account_id)
    uow.commit(
        conflict_subcode="VERSION_MISMATCH",
        conflict_message="Unit was modified concurrently — please try again",
    )
    return json_response({"deleted": True, "inviteCode": code})


def redeem_unit_invite(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    code = ud.validate_invite_code(require_dict_body(req.json_body).get("inviteCode"))
    idem = IdempotencyGuard(tables.units.table_name)
    fp, replay = idem.check(
        actor_id=req.caller_account_id, op="redeemUnitInvite", scope=code, payload={"inviteCode": code}
    )
    if replay is not None:
        return json_response(replay)
    _enforce_invite_throttle_preflight(req.caller_account_id)
    unit_pk, meta, existing_grant = _load_redeem_context(code, req.caller_account_id)
    return json_response(_commit_invite_redeem(code, req.caller_account_id, unit_pk, meta, existing_grant, idem, fp))


_ROUTE_TABLE = (
    ("GET", "/api/v1/units", list_units),
    ("POST", "/api/v1/units", create_unit),
    ("POST", "/api/v1/units/invites/redeem", redeem_unit_invite),
    ("GET", "/api/v1/units/join/{joinCode}", get_join_preview),
    ("POST", "/api/v1/units/join", join_unit_campaign),
    ("GET", "/api/v1/units/memberships", list_my_unit_memberships),
    ("GET", "/api/v1/units/{unitId}", get_unit),
    ("PATCH", "/api/v1/units/{unitId}", update_unit),
    ("GET", "/api/v1/units/{unitId}/admins", list_unit_admins),
    ("DELETE", "/api/v1/units/{unitId}/admins/{accountId}", revoke_unit_admin),
    ("GET", "/api/v1/units/{unitId}/invites", list_unit_invites),
    ("POST", "/api/v1/units/{unitId}/invites", create_unit_invite),
    ("DELETE", "/api/v1/units/{unitId}/invites/{inviteCode}", revoke_unit_invite),
    ("GET", "/api/v1/units/{unitId}/payment-methods", list_unit_payment_methods),
    ("POST", "/api/v1/units/{unitId}/payment-methods", create_unit_payment_method),
    ("PATCH", "/api/v1/units/{unitId}/payment-methods/{paymentMethodId}", update_unit_payment_method),
    ("POST", "/api/v1/units/{unitId}/payment-methods/{paymentMethodId}/qr-upload", request_unit_qr_upload),
    ("POST", "/api/v1/units/{unitId}/payment-methods/{paymentMethodId}/qr-confirm", confirm_unit_qr_upload),
    ("DELETE", "/api/v1/units/{unitId}/payment-methods/{paymentMethodId}/qr", delete_unit_qr),
    ("GET", "/api/v1/units/{unitId}/campaigns", list_unit_campaigns),
    ("POST", "/api/v1/units/{unitId}/campaigns", create_unit_campaign),
    ("GET", "/api/v1/units/{unitId}/campaigns/{unitCampaignId}", get_unit_campaign),
    ("PATCH", "/api/v1/units/{unitId}/campaigns/{unitCampaignId}", update_unit_campaign),
    ("GET", "/api/v1/units/{unitId}/campaigns/{unitCampaignId}/credits", get_unit_campaign_credits),
    ("DELETE", "/api/v1/units/{unitId}/campaigns/{unitCampaignId}/members/{profileId}", remove_unit_campaign_member),
)

for _method, _pattern, _handler in _ROUTE_TABLE:
    router.route(_method, _pattern, auth="cognito", require_mfa=False, cache_control="no-store")(_handler)

register_ui_routes(router)

lambda_handler = router.as_lambda_handler()
