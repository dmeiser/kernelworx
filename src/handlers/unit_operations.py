from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Mapping, Optional, Sequence, cast

if TYPE_CHECKING:  # pragma: no cover
    from .unit_common import (
        BOOTSTRAP_SCOPE,
        AppError,
        BotoCoreError,
        ClientError,
        ErrorCode,
        IdempotentMutationRunner,
        WritePlan,
        _create_payload,
        _duplicate_gate,
        _expected_version,
        _fingerprint,
        _idempotency_key,
        _loaded_or_internal,
        _marker,
        _number,
        _once,
        _page_argument,
        _put_action,
        _query_argument,
        _refuse_unless_committed,
        _replay,
        _require_active_admin,
        _require_input,
        _resource_id,
        _unit_from_input,
        _update_fingerprint,
        batch_get_chunked,
        ensure_account_id,
        get_dynamodb_client,
        get_logger,
        get_required_env,
        grant_payload,
        paginate_page,
        qr_objects,
        route_unit_event,
        tables,
        unit_auth,
        unit_models,
        unit_payload,
        unit_payment_models,
        utc_now_iso,
        wire_key,
        wire_value,
    )
else:  # pragma: no cover
    try:  # pragma: no cover
        from handlers.unit_common import (
            BOOTSTRAP_SCOPE,
            AppError,
            BotoCoreError,
            ClientError,
            ErrorCode,
            IdempotentMutationRunner,
            WritePlan,
            _create_payload,
            _duplicate_gate,
            _expected_version,
            _fingerprint,
            _idempotency_key,
            _loaded_or_internal,
            _marker,
            _number,
            _once,
            _page_argument,
            _put_action,
            _query_argument,
            _refuse_unless_committed,
            _replay,
            _require_active_admin,
            _require_input,
            _resource_id,
            _unit_from_input,
            _update_fingerprint,
            batch_get_chunked,
            ensure_account_id,
            get_dynamodb_client,
            get_logger,
            get_required_env,
            grant_payload,
            paginate_page,
            qr_objects,
            route_unit_event,
            tables,
            unit_auth,
            unit_models,
            unit_payload,
            unit_payment_models,
            utc_now_iso,
            wire_key,
            wire_value,
        )
    except ModuleNotFoundError:  # pragma: no cover
        from .unit_common import (
            BOOTSTRAP_SCOPE,
            AppError,
            BotoCoreError,
            ClientError,
            ErrorCode,
            IdempotentMutationRunner,
            WritePlan,
            _create_payload,
            _duplicate_gate,
            _expected_version,
            _fingerprint,
            _idempotency_key,
            _loaded_or_internal,
            _marker,
            _number,
            _once,
            _page_argument,
            _put_action,
            _query_argument,
            _refuse_unless_committed,
            _replay,
            _require_active_admin,
            _require_input,
            _resource_id,
            _unit_from_input,
            _update_fingerprint,
            batch_get_chunked,
            ensure_account_id,
            get_dynamodb_client,
            get_logger,
            get_required_env,
            grant_payload,
            paginate_page,
            qr_objects,
            route_unit_event,
            tables,
            unit_auth,
            unit_models,
            unit_payload,
            unit_payment_models,
            utc_now_iso,
            wire_key,
            wire_value,
        )


if TYPE_CHECKING:  # pragma: no cover
    from ..utils.errors import AppError as AppErrorType
    from ..utils.handlers import lambda_handler as with_error_handling
else:  # pragma: no cover
    try:
        from utils.handlers import lambda_handler as with_error_handling
    except ModuleNotFoundError:
        from ..utils.handlers import lambda_handler as with_error_handling

CREATE_UNIT_FIELD = "createUnit"


UPDATE_UNIT_FIELD = "updateUnit"


REVOKE_GRANT_FIELD = "revokeUnitAccessGrant"


CREATE_INVITE_FIELD = "createUnitInvite"


REDEEM_INVITE_FIELD = "redeemUnitInvite"


REVOKE_INVITE_FIELD = "revokeUnitInvite"


UNIT_INVITES_FIELD = "unitInvites"


MY_UNITS_FIELD = "myUnits"


UNIT_FIELD = "unit"


UNIT_ADMINS_FIELD = "unitAdmins"


UNIT_PAYMENT_METHODS_FIELD = "unitPaymentMethods"


CREATE_PAYMENT_METHOD_FIELD = "createUnitPaymentMethod"


UPDATE_PAYMENT_METHOD_FIELD = "updateUnitPaymentMethod"


DEACTIVATE_PAYMENT_METHOD_FIELD = "deactivateUnitPaymentMethod"


REQUEST_PAYMENT_QR_FIELD = "requestUnitPaymentMethodQrUpload"


CONFIRM_PAYMENT_QR_FIELD = "confirmUnitPaymentMethodQrUpload"


DELETE_PAYMENT_QR_FIELD = "deleteUnitPaymentMethodQrCode"


PAYMENT_QR_DOWNLOAD_FIELD = "unitPaymentMethodQrDownloadUrl"


MAX_ACTIVE_UNIT_INVITES = unit_models.MAX_ACTIVE_UNIT_INVITES


INVITE_FAILURES_PER_HOUR = 10


_THROTTLE_KEY_PREFIX = "UNIT_INVITE_REDEMPTION"


_THROTTLE_TTL_SECONDS = 2 * 60 * 60


_METADATA_FIELDS: tuple[str, ...] = ("unitType", "unitNumber", "city", "state")


_SETTINGS_FIELDS: tuple[str, ...] = ("displayName", "timezone", "splitDefault", "councilNeedBasis")


_WRITABLE_FIELDS: tuple[str, ...] = _METADATA_FIELDS + _SETTINGS_FIELDS


_NORMALIZERS: Dict[str, Callable[[Any], Any]] = {
    "unitType": lambda value: unit_models.normalize_required_text(value, "unitType"),
    "unitNumber": unit_models.normalize_unit_number,
    "city": lambda value: unit_models.normalize_required_text(value, "city"),
    "state": lambda value: unit_models.normalize_required_text(value, "state"),
    "displayName": lambda value: unit_models.normalize_optional_text(value, "displayName"),
    "timezone": unit_models.normalize_timezone,
    "splitDefault": unit_models.normalize_split_default,
    "councilNeedBasis": unit_models.normalize_council_need_basis,
}


def _create_unit(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    runner = IdempotentMutationRunner()

    keys = _marker(caller_id=caller_id, operation=CREATE_UNIT_FIELD, scope=BOOTSTRAP_SCOPE, idempotency_key=key)
    replayed = _replay(runner, keys, fingerprint, CREATE_UNIT_FIELD, lambda stored: _create_payload(str(stored)))
    if replayed is not None:
        return replayed

    unit_id = str(unit_models.new_unit_id())
    now_iso = utc_now_iso()
    unit_item = _unit_from_input(payload, unit_id=unit_id, caller_id=caller_id, now_iso=now_iso)
    _duplicate_gate(str(unit_item["metadataKey"]), payload.get("duplicateConfirmed"))

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=unit_id)
    plan.add("Put", _put_action(unit_item))
    plan.add(
        "Put",
        _put_action(
            unit_models.build_grant_item(
                unit_id=unit_id, account_id=caller_id, created_by_account_id=caller_id, now_iso=now_iso
            )
        ),
    )
    build_result = _once(lambda: _create_payload(unit_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=CREATE_UNIT_FIELD,
        fingerprint=fingerprint,
        result_id=unit_id,
        load_result=lambda stored: _create_payload(str(stored)),
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    log.info("Unit created", unit_id=unit_id, caller_id=caller_id)
    return build_result()


def _changed_fields(payload: Mapping[str, Any]) -> Dict[str, Any]:
    changes: Dict[str, Any] = {}
    for field in _WRITABLE_FIELDS:
        if field in payload:
            changes[field] = _NORMALIZERS[field](payload[field])
    if not changes:
        raise AppError(ErrorCode.INVALID_INPUT, "At least one Unit field must change")
    return changes


def _refresh_metadata_key(current: Mapping[str, Any], changes: Dict[str, Any]) -> None:
    if not _GEOGRAPHY.intersection(changes):
        return
    merged: Dict[str, Any] = {field: current.get(field) for field in _METADATA_FIELDS}
    merged.update({field: changes[field] for field in changes if field in _METADATA_FIELDS})
    changes["metadataKey"] = unit_models.normalized_metadata_key(
        str(merged["unitType"]), int(merged["unitNumber"]), str(merged["city"]), str(merged["state"])
    )


_GEOGRAPHY: frozenset[str] = frozenset(_METADATA_FIELDS)


def _require_stored_unit(unit_id: str) -> Dict[str, Any]:
    return _loaded_or_internal(unit_models.read_unit(unit_id), "updated Unit could not be loaded")


def _versioned_unit_update(unit_id: str, changes: Mapping[str, Any], *, expected_version: int) -> Dict[str, Any]:
    names: Dict[str, str] = {"#version": "version", "#updatedAt": "updatedAt"}
    values: Dict[str, Any] = {
        ":expectedVersion": {"N": str(expected_version)},
        ":one": {"N": "1"},
        ":updatedAt": {"S": utc_now_iso()},
    }
    sets: List[str] = ["#version = #version + :one", "#updatedAt = :updatedAt"]
    for field, value in changes.items():
        names[f"#{field}"] = field
        values[f":{field}"] = wire_value(value)
        sets.append(f"#{field} = :{field}")
    return {
        "TableName": tables.units.table_name,
        "Key": wire_key(unit_models.unit_metadata_key(unit_id)),
        "UpdateExpression": "SET " + ", ".join(sets),
        "ExpressionAttributeNames": names,
        "ExpressionAttributeValues": values,
        "ConditionExpression": "#version = :expectedVersion",
        "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
    }


def _update_unit(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    unit_id = _resource_id(payload, "unitId")
    expected_version = _expected_version(payload)
    runner = IdempotentMutationRunner()

    keys = _marker(caller_id=caller_id, operation=UPDATE_UNIT_FIELD, scope=unit_id, idempotency_key=key)
    unit_auth.require_unit_admin(caller_id, unit_id)
    replayed = _replay(
        runner, keys, fingerprint, UPDATE_UNIT_FIELD, lambda stored: unit_payload(_require_stored_unit(str(stored)))
    )
    if replayed is not None:
        return replayed

    current = unit_models.load_unit_or_not_found(unit_id)
    changes = _changed_fields(payload)
    _refresh_metadata_key(current, changes)
    if "metadataKey" in changes:
        _duplicate_gate(str(changes["metadataKey"]), payload.get("duplicateConfirmed"), exclude_unit_id=unit_id)

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=unit_id)
    plan.add("Update", _versioned_unit_update(unit_id, changes, expected_version=expected_version))
    build_result = _once(lambda: unit_payload(_require_stored_unit(unit_id)))
    outcome = runner.execute(
        keys,
        plan,
        operation=UPDATE_UNIT_FIELD,
        fingerprint=fingerprint,
        result_id=unit_id,
        load_result=lambda stored: unit_payload(_require_stored_unit(str(stored))),
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    result = build_result()
    log.info("Unit updated", unit_id=unit_id, caller_id=caller_id, version=result["version"])
    return result


def _grant_count_update(unit_id: str, *, expected_version: int) -> Dict[str, Any]:
    return {
        "TableName": tables.units.table_name,
        "Key": wire_key(unit_models.unit_metadata_key(unit_id)),
        "UpdateExpression": "SET #adminCount = #adminCount - :one, #version = #version + :one, #updatedAt = :updatedAt",
        "ExpressionAttributeNames": {"#adminCount": "adminCount", "#version": "version", "#updatedAt": "updatedAt"},
        "ExpressionAttributeValues": {
            ":one": {"N": "1"},
            ":expectedVersion": {"N": str(expected_version)},
            ":floor": {"N": "1"},
            ":updatedAt": {"S": utc_now_iso()},
        },
        "ConditionExpression": "#version = :expectedVersion AND #adminCount > :floor",
        "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
    }


def _revoke_grant(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    unit_id = _resource_id(payload, "unitId")
    target_account_id = _resource_id(payload, "accountId")
    expected_version = _expected_version(payload)
    runner = IdempotentMutationRunner()

    keys = _marker(caller_id=caller_id, operation=REVOKE_GRANT_FIELD, scope=unit_id, idempotency_key=key)
    unit_auth.require_unit_admin(caller_id, unit_id)
    replayed = _replay(
        runner, keys, fingerprint, REVOKE_GRANT_FIELD, lambda stored: unit_payload(_require_stored_unit(str(stored)))
    )
    if replayed is not None:
        return replayed

    unit = unit_models.load_unit_or_not_found(unit_id)
    if unit_auth.read_grant(unit_id, target_account_id) is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit access grant not found")
    if _number(unit.get("adminCount")) <= 1:
        raise AppError(ErrorCode.CONFLICT, "This is the last Unit admin; grant another admin before revoking one.")

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=unit_id)
    plan.add(
        "Delete",
        {
            "TableName": tables.units.table_name,
            "Key": wire_key(unit_models.grant_key(unit_id, target_account_id)),
            "ConditionExpression": "attribute_exists(#pk) AND attribute_exists(#sk)",
            "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )
    plan.add("Update", _grant_count_update(unit_id, expected_version=expected_version))
    build_result = _once(lambda: unit_payload(_require_stored_unit(unit_id)))
    outcome = runner.execute(
        keys,
        plan,
        operation=REVOKE_GRANT_FIELD,
        fingerprint=fingerprint,
        result_id=unit_id,
        load_result=lambda stored: unit_payload(_require_stored_unit(str(stored))),
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    result = build_result()
    log.info(
        "Unit access grant revoked",
        unit_id=unit_id,
        caller_id=caller_id,
        revoked_account_id=target_account_id,
        admin_count=result["adminCount"],
    )
    return result


def invite_payload(invite: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "inviteCode": invite["inviteCode"],
        "unitId": invite["unitId"],
        "createdByAccountId": invite["createdByAccountId"],
        "createdAt": invite["createdAt"],
        "expiresAt": invite["expiresAt"],
    }


_ADMIN_GRANT_CHECK_ACTION_INDEX = 1
_INVITE_SLOT_ACTION_INDEX = 2


def _admin_grant_check(unit_id: str, account_id: str) -> Dict[str, Any]:
    return {
        "TableName": tables.units.table_name,
        "Key": wire_key(unit_models.grant_key(unit_id, account_id)),
        "ConditionExpression": "attribute_exists(#pk) AND attribute_exists(#sk)",
        "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
        "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
    }


def _invite_limit_error() -> "AppErrorType":
    return cast(
        "AppErrorType",
        AppError(
            ErrorCode.CONFLICT,
            f"This Unit already has {MAX_ACTIVE_UNIT_INVITES} active invites. Revoke one before creating another.",
            details={"subcode": "INVITE_LIMIT_REACHED", "activeInvites": MAX_ACTIVE_UNIT_INVITES},
        ),
    )


def _find_free_invite_slot(unit_id: str, now_epoch: int) -> Optional[int]:
    occupied = {str(slot["sk"]): slot for slot in unit_models.list_invite_slots(unit_id)}
    # Legacy (pre-slot) invites are discovered via the eventually consistent GSI,
    # which lags both creation and deletion; re-read each candidate strongly
    # consistently so revoked/redeemed rows lingering in the GSI do not block.
    legacy_active = sum(
        1
        for invite in unit_models.list_active_invites(unit_id)
        if invite.get("slotIndex") is None and unit_models.read_invite(str(invite["inviteCode"])) is not None
    )
    free_slots = [
        slot_index
        for slot_index in range(MAX_ACTIVE_UNIT_INVITES)
        if (existing := occupied.get(unit_models.invite_slot_sk(slot_index))) is None
        or int(existing["expiresAtEpoch"]) < now_epoch
    ]
    if len(free_slots) <= legacy_active:
        return None
    return free_slots[0]


def _put_invite_slot_action(slot_item: Mapping[str, Any], *, now_epoch: int) -> Dict[str, Any]:
    action = _put_action(slot_item)
    action["ConditionExpression"] = "attribute_not_exists(#pk) OR #expiresAtEpoch < :nowEpoch"
    action["ExpressionAttributeNames"] = {"#pk": "pk", "#expiresAtEpoch": "expiresAtEpoch"}
    action["ExpressionAttributeValues"] = {":nowEpoch": {"N": str(now_epoch)}}
    return action


def _slot_condition_rejected(exc: "AppErrorType") -> bool:
    return _condition_check_rejected(exc, _INVITE_SLOT_ACTION_INDEX)


def _retryable_slot_contention(exc: "AppErrorType") -> bool:
    if exc.error_code == ErrorCode.CONFLICT:
        return _slot_condition_rejected(exc)
    return exc.error_code == ErrorCode.RESOURCE_BUSY and exc.details.get("subcode") != "IDEMPOTENCY_KEY_RACE"


def _create_invite(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    unit_id = _resource_id(payload, "unitId")
    runner = IdempotentMutationRunner()

    keys = _marker(caller_id=caller_id, operation=CREATE_INVITE_FIELD, scope=unit_id, idempotency_key=key)
    _require_active_admin(caller_id, unit_id)
    replayed = _replay(runner, keys, fingerprint, CREATE_INVITE_FIELD, lambda stored: _loaded_invite(str(stored)))
    if replayed is not None:
        return replayed

    invite_code = unit_models.new_invite_code()
    build_result = _once(lambda: _loaded_invite(invite_code))
    for _ in range(MAX_ACTIVE_UNIT_INVITES):
        now = datetime.now(timezone.utc)
        now_epoch = int(now.timestamp())
        slot_index = _find_free_invite_slot(unit_id, now_epoch)
        if slot_index is None:
            replayed = _replay(
                runner, keys, fingerprint, CREATE_INVITE_FIELD, lambda stored: _loaded_invite(str(stored))
            )
            if replayed is not None:
                return replayed
            raise _invite_limit_error()

        item = unit_models.build_invite_item(
            invite_code=invite_code,
            unit_id=unit_id,
            created_by_account_id=caller_id,
            created_at=now,
            slot_index=slot_index,
        )
        slot_item = unit_models.build_invite_slot_item(
            unit_id=unit_id,
            slot_index=slot_index,
            invite_code=invite_code,
            expires_at=str(item["expiresAt"]),
            expires_at_epoch=int(item["expiresAtEpoch"]),
        )
        plan = WritePlan()
        runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=invite_code)
        plan.add("ConditionCheck", _admin_grant_check(unit_id, caller_id))
        plan.add("Put", _put_invite_slot_action(slot_item, now_epoch=now_epoch))
        plan.add("Put", _put_action(item))
        try:
            outcome = runner.execute(
                keys,
                plan,
                operation=CREATE_INVITE_FIELD,
                fingerprint=fingerprint,
                result_id=invite_code,
                load_result=lambda stored: _loaded_invite(str(stored)),
                result_payload=build_result,
                skip_replay=True,
            )
        except AppError as exc:
            if exc.error_code == ErrorCode.CONFLICT and _condition_check_rejected(exc, _ADMIN_GRANT_CHECK_ACTION_INDEX):
                raise AppError(ErrorCode.NOT_FOUND, "Unit not found") from exc
            if _retryable_slot_contention(exc):
                continue
            raise
        if outcome.replayed:
            return dict(outcome.result)
        log.info("Unit invite created", unit_id=unit_id, caller_id=caller_id, invite_expires_at=item["expiresAt"])
        return build_result()
    raise AppError(ErrorCode.RESOURCE_BUSY, "Temporarily unable to create an invite. Please retry.")


def _loaded_invite(invite_code: str) -> Dict[str, Any]:
    return invite_payload(_loaded_or_internal(unit_models.read_invite(invite_code), "unit invite could not be loaded"))


def _current_redemption_window() -> tuple[str, int]:
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    return now.strftime("%Y-%m-%dT%H"), int(now.timestamp())


def _throttle_key(account_id: str, window_start: str) -> str:
    return f"{_THROTTLE_KEY_PREFIX}#{account_id}#WINDOW#{window_start}"


_INVITE_REDEMPTION_THROTTLE = "INVITE_REDEMPTION_THROTTLE"


def _log_redemption_throttle(
    *, account_id: str, window_start: str, reason: str, attempts: Optional[int] = None
) -> None:
    get_logger(__name__).warning(
        "Invite redemption throttled",
        subcode=_INVITE_REDEMPTION_THROTTLE,
        account_id=account_id,
        window=window_start,
        reason=reason,
        attempts=attempts,
    )


def _record_failed_redemption(account_id: str) -> None:
    window_start, window_epoch = _current_redemption_window()
    throttle_key = _throttle_key(account_id, window_start)
    now_iso = utc_now_iso()
    try:
        updated = get_dynamodb_client().update_item(
            TableName=tables.public_order_throttles.table_name,
            Key={"key": {"S": throttle_key}},
            UpdateExpression=(
                "SET #attempts = if_not_exists(#attempts, :zero) + :one, "
                "#accountId = :accountId, #windowStart = :windowStart, "
                "#createdAt = if_not_exists(#createdAt, :now), #updatedAt = :now, #expiresAt = :expiresAt"
            ),
            ExpressionAttributeNames={
                "#attempts": "attempts",
                "#accountId": "accountId",
                "#windowStart": "windowStart",
                "#createdAt": "createdAt",
                "#updatedAt": "updatedAt",
                "#expiresAt": "expiresAt",
            },
            ExpressionAttributeValues={
                ":zero": {"N": "0"},
                ":one": {"N": "1"},
                ":accountId": {"S": account_id},
                ":windowStart": {"S": window_start},
                ":now": {"S": now_iso},
                ":expiresAt": {"N": str(window_epoch + _THROTTLE_TTL_SECONDS)},
            },
            ReturnValues="UPDATED_NEW",
        )
    except ClientError as exc:
        raise _attempt_counter_failure(exc) from exc
    attempts = _counter_attempts(updated)
    if attempts > INVITE_FAILURES_PER_HOUR:
        _log_redemption_throttle(
            account_id=account_id,
            window_start=window_start,
            reason="failed_attempt_exceeded_limit",
            attempts=attempts,
        )
        raise _window_refusal(window_start)


def _window_refusal(window_start: str) -> "AppErrorType":
    return cast(
        "AppErrorType",
        AppError(
            ErrorCode.RATE_LIMIT_EXCEEDED,
            "Too many failed invite redemptions. Try again later.",
            details={"subcode": _INVITE_REDEMPTION_THROTTLE, "window": window_start},
        ),
    )


def _enforce_redemption_window(account_id: str) -> None:
    window_start = _current_redemption_window()[0]
    throttle_key = _throttle_key(account_id, window_start)
    response = get_dynamodb_client().get_item(
        TableName=tables.public_order_throttles.table_name,
        Key={"key": {"S": throttle_key}},
        ConsistentRead=True,
    )
    attempts = _counter_attempts(response)
    if attempts >= INVITE_FAILURES_PER_HOUR:
        _log_redemption_throttle(
            account_id=account_id,
            window_start=window_start,
            reason="window_exhausted",
            attempts=attempts,
        )
        raise _window_refusal(window_start)


def _window_capacity_check(account_id: str, window_start: str) -> Dict[str, Any]:
    return {
        "TableName": tables.public_order_throttles.table_name,
        "Key": wire_key({"key": _throttle_key(account_id, window_start)}),
        "ConditionExpression": "attribute_not_exists(#attempts) OR #attempts < :cap",
        "ExpressionAttributeNames": {"#attempts": "attempts"},
        "ExpressionAttributeValues": {":cap": {"N": str(INVITE_FAILURES_PER_HOUR)}},
    }


_WINDOW_CHECK_ACTION_INDEX = 1


def _condition_check_rejected(exc: "AppErrorType", action_index: int) -> bool:
    cause = exc.__cause__
    if not isinstance(cause, ClientError):
        return False
    if cause.response.get("Error", {}).get("Code") != "TransactionCanceledException":
        return False
    reasons = cause.response.get("CancellationReasons") or []
    if not isinstance(reasons, list) or len(reasons) <= action_index:
        return False
    reason = reasons[action_index]
    return isinstance(reason, Mapping) and reason.get("Code") == "ConditionalCheckFailed"


def _window_condition_rejected(exc: "AppErrorType") -> bool:
    return _condition_check_rejected(exc, _WINDOW_CHECK_ACTION_INDEX)


_RETRYABLE_COUNTER_ERRORS: frozenset[str] = frozenset(
    {"ProvisionedThroughputExceededException", "ThrottlingException", "TooManyRequestsException"}
)


def _counter_attempts(updated: Mapping[str, Any]) -> int:
    value = (updated.get("Attributes") or updated.get("Item") or {}).get("attempts", {})
    raw = value.get("N") if isinstance(value, Mapping) else None
    try:
        return int(raw) if raw is not None else 0
    except TypeError, ValueError:
        raise AppError(ErrorCode.DATABASE_ERROR, "failed to read the invite attempt counter") from None


def _attempt_counter_failure(exc: ClientError) -> "AppErrorType":
    code = str(exc.response.get("Error", {}).get("Code", ""))
    if code in _RETRYABLE_COUNTER_ERRORS:
        return cast(
            "AppErrorType", AppError(ErrorCode.RESOURCE_BUSY, "The invite attempt counter is busy. Try again shortly.")
        )
    return cast("AppErrorType", AppError(ErrorCode.DATABASE_ERROR, "failed to record the invite attempt"))


def _redeemed_payload(unit_id: str, account_id: str) -> Dict[str, Any]:
    grant = _loaded_or_internal(
        unit_auth.read_grant(unit_id, account_id), "redeemed Unit access grant could not be loaded"
    )
    return grant_payload(grant)


def _redeem_invite(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    invite_code = str(payload.get("inviteCode") or "")
    runner = IdempotentMutationRunner()

    if not unit_models.is_valid_invite_code(invite_code):
        _record_failed_redemption(caller_id)
        raise AppError(ErrorCode.NOT_FOUND, "Invite not found")

    keys = _marker(caller_id=caller_id, operation=REDEEM_INVITE_FIELD, scope=invite_code, idempotency_key=key)
    replayed = _replay(
        runner,
        keys,
        fingerprint,
        REDEEM_INVITE_FIELD,
        lambda stored: _redeemed_payload(str(stored), caller_id),
    )
    if replayed is not None:
        return replayed

    invite = _load_redeemable_invite(invite_code, caller_id)
    unit_id = str(invite["unitId"])

    _enforce_redemption_window(caller_id)

    window_start = _current_redemption_window()[0]
    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=unit_id)
    plan.add("ConditionCheck", _window_capacity_check(caller_id, window_start))
    _stage_invite_delete(plan, invite)
    existing = unit_auth.read_grant(unit_id, caller_id)
    if existing is None:
        grant = unit_models.build_grant_item(
            unit_id=unit_id,
            account_id=caller_id,
            created_by_account_id=str(invite["createdByAccountId"]),
            now_iso=utc_now_iso(),
        )
        plan.add("Put", _put_action(grant))
        plan.add("Update", _grant_count_increment(unit_id))
    build_result = _once(lambda: _redeemed_payload(unit_id, caller_id))
    try:
        outcome = runner.execute(
            keys,
            plan,
            operation=REDEEM_INVITE_FIELD,
            fingerprint=fingerprint,
            result_id=unit_id,
            load_result=lambda stored: _redeemed_payload(str(stored), caller_id),
            result_payload=build_result,
            skip_replay=True,
        )
    except AppError as exc:
        if exc.error_code == ErrorCode.CONFLICT and _window_condition_rejected(exc):
            _log_redemption_throttle(
                account_id=caller_id,
                window_start=window_start,
                reason="window_race_exhausted",
            )
            raise _window_refusal(window_start) from exc
        raise
    if outcome.replayed:
        return dict(outcome.result)
    log.info("Unit invite redeemed", unit_id=unit_id, caller_id=caller_id, already_admin=existing is not None)
    return build_result()


def _stage_invite_delete(plan: WritePlan, invite: Mapping[str, Any]) -> None:
    plan.add("Delete", _delete_invite_action(invite))
    slot_delete = _delete_invite_slot_action(invite)
    if slot_delete is not None:
        plan.add("Delete", slot_delete)


def _load_redeemable_invite(invite_code: str, caller_id: str) -> Dict[str, Any]:
    invite = unit_models.read_invite(invite_code)
    if invite is None or unit_models.read_unit(str(invite["unitId"])) is None:
        _record_failed_redemption(caller_id)
        raise AppError(ErrorCode.NOT_FOUND, "Invite not found")
    return dict(invite)


def _delete_invite_action(invite: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "TableName": tables.units.table_name,
        "Key": wire_key({"pk": str(invite["pk"]), "sk": str(invite["sk"])}),
        "ConditionExpression": "attribute_exists(#pk) AND attribute_exists(#sk)",
        "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
        "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
    }


def _delete_invite_slot_action(invite: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    raw_slot = invite.get("slotIndex")
    if raw_slot is None:
        return None
    return {
        "TableName": tables.units.table_name,
        "Key": wire_key(unit_models.invite_slot_key(str(invite["unitId"]), int(raw_slot))),
        "ConditionExpression": "attribute_exists(#pk) AND #inviteCode = :inviteCode",
        "ExpressionAttributeNames": {"#pk": "pk", "#inviteCode": "inviteCode"},
        "ExpressionAttributeValues": {":inviteCode": {"S": str(invite["inviteCode"])}},
        "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
    }


def _grant_count_increment(unit_id: str) -> Dict[str, Any]:
    return {
        "TableName": tables.units.table_name,
        "Key": wire_key(unit_models.unit_metadata_key(unit_id)),
        "UpdateExpression": "SET #adminCount = if_not_exists(#adminCount, :zero) + :one, #version = if_not_exists(#version, :zero) + :one, #updatedAt = :updatedAt",
        "ExpressionAttributeNames": {
            "#pk": "pk",
            "#adminCount": "adminCount",
            "#version": "version",
            "#updatedAt": "updatedAt",
        },
        "ExpressionAttributeValues": {
            ":zero": {"N": "0"},
            ":one": {"N": "1"},
            ":updatedAt": {"S": utc_now_iso()},
        },
        "ConditionExpression": "attribute_exists(#pk)",
        "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
    }


def _revoke_invite(event: Dict[str, Any], caller_id: str) -> bool:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    unit_id = _resource_id(payload, "unitId")
    invite_code = str(payload.get("inviteCode") or "")
    runner = IdempotentMutationRunner()

    keys = _marker(caller_id=caller_id, operation=REVOKE_INVITE_FIELD, scope=unit_id, idempotency_key=key)
    _require_active_admin(caller_id, unit_id)
    replayed = _replay(runner, keys, fingerprint, REVOKE_INVITE_FIELD, lambda stored: True)
    if replayed is not None:
        return True

    invite = unit_models.read_invite(invite_code) if unit_models.is_valid_invite_code(invite_code) else None
    if invite is None or str(invite["unitId"]) != unit_id:
        raise AppError(ErrorCode.NOT_FOUND, "Invite not found")

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=invite_code)
    _stage_invite_delete(plan, invite)
    outcome = runner.execute(
        keys,
        plan,
        operation=REVOKE_INVITE_FIELD,
        fingerprint=fingerprint,
        result_id=invite_code,
        load_result=lambda stored: True,
        result_payload=lambda: True,
        skip_replay=True,
    )
    if outcome.replayed:
        return bool(outcome.result)
    log.info("Unit invite revoked", unit_id=unit_id, caller_id=caller_id)
    return True


def _list_invites(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    unit_id = _query_argument(event, "unitId")
    _require_active_admin(caller_id, unit_id)
    items = [invite_payload(invite) for invite in unit_models.list_active_invites(unit_id)]
    return dict(paginate_page(items, f"{UNIT_INVITES_FIELD}#{unit_id}", _page_argument(event)))


def _my_units(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    unit_ids = unit_auth.list_unit_ids_for_account(caller_id)
    items = [unit_payload(unit) for unit_id in unit_ids if (unit := unit_models.read_unit(unit_id)) is not None]
    return dict(paginate_page(items, f"{MY_UNITS_FIELD}#{caller_id}", _page_argument(event)))


def _get_unit(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    unit_id = _query_argument(event, "unitId")
    unit = _require_active_admin(caller_id, unit_id)
    return unit_payload(unit)


def _account_directory(account_ids: list[str]) -> Dict[str, Dict[str, Any]]:
    directory: Dict[str, Dict[str, Any]] = {}
    keys = [{"accountId": ensure_account_id(account_id)} for account_id in account_ids]
    batch_get_chunked(tables.accounts.table_name, keys, on_item=lambda item: _remember_account(directory, item))
    return directory


def _remember_account(directory: Dict[str, Dict[str, Any]], item: Dict[str, Any]) -> None:
    directory[str(item.get("accountId", "")).split("#", 1)[-1]] = item


def _account_name(account: Optional[Mapping[str, Any]]) -> Optional[str]:
    if account is None:
        return None
    parts = [str(part) for part in (account.get("givenName"), account.get("familyName")) if part]
    return " ".join(parts) if parts else None


def _list_admins(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    unit_id = _query_argument(event, "unitId")
    _require_active_admin(caller_id, unit_id)
    grants = unit_auth.list_unit_grants(unit_id)
    directory = _account_directory([str(grant["accountId"]) for grant in grants])
    items = []
    for grant in grants:
        account = directory.get(str(grant["accountId"]))
        admin = grant_payload(grant)
        admin["email"] = account.get("email") if account is not None else None
        admin["name"] = _account_name(account)
        items.append(admin)
    return dict(paginate_page(items, f"{UNIT_ADMINS_FIELD}#{unit_id}", _page_argument(event)))


def _loaded_payment_method(unit_id: str, payment_method_id: str) -> Dict[str, Any]:
    row = unit_payment_models.find_payment_by_id(unit_id, payment_method_id)
    return dict(
        unit_payment_models.payment_payload(_loaded_or_internal(row, "Unit payment method could not be loaded"))
    )


def _payment_loader(unit_id: str) -> Callable[[str], Dict[str, Any]]:

    def load(stored: str) -> Dict[str, Any]:
        return _loaded_payment_method(unit_id, str(stored))

    return load


def _refuse_reserved_payment_name(normalized_name: str) -> None:
    if unit_payment_models.is_reserved_payment_name(normalized_name):
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "Cash, Check, and Other are built-in payment methods; choose a different name.",
            details={"subcode": "RESERVED_PAYMENT_METHOD_NAME"},
        )


def _refuse_builtin_mutation(payment_method_id: str, action: str) -> None:
    if payment_method_id in unit_payment_models.BUILTIN_PAYMENT_METHOD_IDS:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"Built-in payment methods are computed and cannot be {action}.",
            details={"subcode": "BUILTIN_PAYMENT_METHOD_IMMUTABLE"},
        )


def _payment_method_collection_payload(unit_id: str, *, include_inactive: bool) -> List[Dict[str, Any]]:
    rows = unit_payment_models.list_payment_rows(unit_id)
    if not include_inactive:
        rows = [row for row in rows if row.get("isActive", True)]
    rows.sort(key=lambda row: str(row.get("displayName", "")).casefold())
    return [
        *unit_payment_models.builtin_payment_payloads(unit_id),
        *(unit_payment_models.payment_payload(row) for row in rows),
    ]


def _list_payment_methods(event: Dict[str, Any], caller_id: str) -> List[Dict[str, Any]]:
    unit_id = _query_argument(event, "unitId")
    _require_active_admin(caller_id, unit_id)
    arguments = event.get("arguments")
    include_inactive = bool(arguments.get("includeInactive")) if isinstance(arguments, Mapping) else False
    return _payment_method_collection_payload(unit_id, include_inactive=include_inactive)


def _create_payment_method(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    unit_id = _resource_id(payload, "unitId")
    runner = IdempotentMutationRunner()

    keys = _marker(caller_id=caller_id, operation=CREATE_PAYMENT_METHOD_FIELD, scope=unit_id, idempotency_key=key)
    _require_active_admin(caller_id, unit_id)
    load_payment = _payment_loader(unit_id)
    replayed = _replay(runner, keys, fingerprint, CREATE_PAYMENT_METHOD_FIELD, load_payment)
    if replayed is not None:
        return replayed
    refuse = _refuse_unless_committed(runner, keys, fingerprint, CREATE_PAYMENT_METHOD_FIELD, load_payment)

    display_name = unit_payment_models.normalize_payment_display_name(payload.get("displayName"))
    normalized = unit_payment_models.normalize_payment_name(display_name)
    _refuse_reserved_payment_name(normalized)

    rows = unit_payment_models.list_payment_rows(unit_id)
    if any(str(row.get("sk", "")) == unit_payment_models.payment_sk(normalized) for row in rows):
        return refuse(
            AppError(
                ErrorCode.CONFLICT,
                "This Unit already has a payment method with this name.",
                details={"subcode": "DUPLICATE_PAYMENT_METHOD_NAME"},
            )
        )
    active_count = sum(1 for row in rows if row.get("isActive", True))
    if active_count >= unit_payment_models.MAX_ACTIVE_PAYMENT_METHODS:
        return refuse(
            AppError(
                ErrorCode.CONFLICT,
                f"This Unit already has {unit_payment_models.MAX_ACTIVE_PAYMENT_METHODS} active payment methods. "
                "Deactivate one before adding another.",
                details={"subcode": "PAYMENT_METHOD_LIMIT_REACHED", "activeMethods": active_count},
            )
        )

    payment_method_id = unit_payment_models.new_payment_method_id()
    item = unit_payment_models.build_payment_item(
        payment_method_id=payment_method_id,
        unit_id=unit_id,
        display_name=display_name,
        created_by_account_id=caller_id,
        now_iso=utc_now_iso(),
    )

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=payment_method_id)
    _stage_capacity_change(plan, unit_id, delta=1, counted_active=active_count, caller_id=caller_id)
    plan.add("Put", _put_action(item))
    build_result = _once(lambda: _loaded_payment_method(unit_id, payment_method_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=CREATE_PAYMENT_METHOD_FIELD,
        fingerprint=fingerprint,
        result_id=payment_method_id,
        load_result=load_payment,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    result = build_result()
    log.info(
        "Unit payment method created",
        unit_id=unit_id,
        payment_method_id=payment_method_id,
        caller_id=caller_id,
        version=result["version"],
    )
    return result


def _version_and_owner_condition(row_owner_id: str, expected_version: int) -> Dict[str, Any]:
    return dict(unit_payment_models.version_and_owner_guard(row_owner_id, expected_version))


def _stage_capacity_change(plan: Any, unit_id: str, *, delta: int, counted_active: int, caller_id: str) -> None:
    counter = unit_payment_models.read_payment_active_count(unit_id)
    if counter is None:
        seeded = max(counted_active + delta, 0)
        plan.add("Put", _capacity_seed_action(unit_id, active_count=seeded, caller_id=caller_id))
        return
    plan.add("Update", _capacity_move_action(unit_id, delta=delta, caller_id=caller_id))


def _capacity_seed_action(unit_id: str, *, active_count: int, caller_id: str) -> Dict[str, Any]:
    return _put_action(
        {
            **unit_payment_models.payment_capacity_key(unit_id),
            "activeCount": active_count,
            "updatedAt": utc_now_iso(),
            "updatedByAccountId": caller_id,
        }
    )


def _capacity_move_action(unit_id: str, *, delta: int, caller_id: str) -> Dict[str, Any]:
    rising = delta > 0
    bound = unit_payment_models.MAX_ACTIVE_PAYMENT_METHODS if rising else 0
    return {
        "TableName": tables.units.table_name,
        "Key": wire_key(unit_payment_models.payment_capacity_key(unit_id)),
        "UpdateExpression": "SET #activeCount = #activeCount + :delta, #updatedAt = :updatedAt, "
        "#updatedBy = :updatedBy",
        "ExpressionAttributeNames": {
            "#activeCount": "activeCount",
            "#updatedAt": "updatedAt",
            "#updatedBy": "updatedByAccountId",
        },
        "ExpressionAttributeValues": {
            ":delta": {"N": str(delta)},
            ":bound": {"N": str(bound)},
            ":updatedAt": {"S": utc_now_iso()},
            ":updatedBy": {"S": caller_id},
        },
        "ConditionExpression": "#activeCount < :bound" if rising else "#activeCount > :bound",
        "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
    }


def _rename_update_action(
    unit_id: str,
    *,
    normalized_name: str,
    payment_method_id: str,
    display_name: str,
    caller_id: str,
    expected_version: int,
) -> Dict[str, Any]:
    condition = _version_and_owner_condition(payment_method_id, expected_version)
    return {
        "TableName": tables.units.table_name,
        "Key": wire_key(unit_payment_models.payment_key(unit_id, normalized_name)),
        "UpdateExpression": "SET #displayName = :displayName, #updatedAt = :updatedAt, "
        "#updatedBy = :updatedBy, #version = #version + :one",
        "ExpressionAttributeNames": {
            "#displayName": "displayName",
            "#updatedAt": "updatedAt",
            "#updatedBy": "updatedByAccountId",
            **condition["ExpressionAttributeNames"],
        },
        "ExpressionAttributeValues": {
            ":displayName": {"S": display_name},
            ":updatedAt": {"S": utc_now_iso()},
            ":updatedBy": {"S": caller_id},
            ":one": {"N": "1"},
            **condition["ExpressionAttributeValues"],
        },
        "ConditionExpression": condition["ConditionExpression"],
        "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
    }


def _update_payment_method(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _update_fingerprint(payload)
    unit_id = _resource_id(payload, "unitId")
    payment_method_id = _resource_id(payload, "paymentMethodId")
    expected_version = _expected_version(payload)
    runner = IdempotentMutationRunner()

    keys = _marker(caller_id=caller_id, operation=UPDATE_PAYMENT_METHOD_FIELD, scope=unit_id, idempotency_key=key)
    _require_active_admin(caller_id, unit_id)
    load_payment = _payment_loader(unit_id)
    replayed = _replay(runner, keys, fingerprint, UPDATE_PAYMENT_METHOD_FIELD, load_payment)
    if replayed is not None:
        _drain_payment_qr_ledger(unit_id, payment_method_id)
        return replayed
    refuse = _refuse_unless_committed(runner, keys, fingerprint, UPDATE_PAYMENT_METHOD_FIELD, load_payment)

    display_name = unit_payment_models.normalize_payment_display_name(payload.get("displayName"))
    normalized = unit_payment_models.normalize_payment_name(display_name)
    _refuse_reserved_payment_name(normalized)
    _refuse_builtin_mutation(payment_method_id, "renamed")

    row = unit_payment_models.find_payment_by_id(unit_id, payment_method_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit payment method not found")
    old_normalized = unit_payment_models.normalized_name_from_sk(str(row["sk"]))

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=payment_method_id)
    if normalized == old_normalized:
        plan.add(
            "Update",
            _rename_update_action(
                unit_id,
                normalized_name=old_normalized,
                payment_method_id=payment_method_id,
                display_name=display_name,
                caller_id=caller_id,
                expected_version=expected_version,
            ),
        )
    else:
        rows = unit_payment_models.list_payment_rows(unit_id)
        target_sk = unit_payment_models.payment_sk(normalized)
        if any(str(other.get("sk", "")) == target_sk for other in rows):
            return refuse(
                AppError(
                    ErrorCode.CONFLICT,
                    "This Unit already has a payment method with this name.",
                    details={"subcode": "DUPLICATE_PAYMENT_METHOD_NAME"},
                )
            )
        renamed_item = unit_payment_models.build_payment_item(
            payment_method_id=payment_method_id,
            unit_id=unit_id,
            display_name=display_name,
            created_by_account_id=str(row["createdByAccountId"]),
            now_iso=utc_now_iso(),
            created_at=str(row["createdAt"]),
            is_active=bool(row.get("isActive", True)),
            qr_code_s3_key=row.get("qrCodeS3Key") if isinstance(row.get("qrCodeS3Key"), str) else None,
            pending_qr_purge_keys=_pending_qr_purge_keys(row),
            version=int(row["version"]) + 1,
            updated_by_account_id=caller_id,
        )
        condition = _version_and_owner_condition(payment_method_id, expected_version)
        plan.add("Put", _put_action(renamed_item))
        plan.add(
            "Delete",
            {
                "TableName": tables.units.table_name,
                "Key": wire_key(unit_payment_models.payment_key(unit_id, old_normalized)),
                **condition,
                "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
            },
        )
    build_result = _once(lambda: _loaded_payment_method(unit_id, payment_method_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=UPDATE_PAYMENT_METHOD_FIELD,
        fingerprint=fingerprint,
        result_id=payment_method_id,
        load_result=load_payment,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        _drain_payment_qr_ledger(unit_id, payment_method_id)
        return dict(outcome.result)
    result = build_result()
    _drain_payment_qr_ledger(unit_id, payment_method_id)
    log.info(
        "Unit payment method renamed",
        unit_id=unit_id,
        payment_method_id=payment_method_id,
        caller_id=caller_id,
        version=result["version"],
    )
    return result


def _deactivate_payment_method(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _update_fingerprint(payload)
    unit_id = _resource_id(payload, "unitId")
    payment_method_id = _resource_id(payload, "paymentMethodId")
    expected_version = _expected_version(payload)
    runner = IdempotentMutationRunner()

    keys = _marker(caller_id=caller_id, operation=DEACTIVATE_PAYMENT_METHOD_FIELD, scope=unit_id, idempotency_key=key)
    _require_active_admin(caller_id, unit_id)
    load_payment = _payment_loader(unit_id)
    replayed = _replay(runner, keys, fingerprint, DEACTIVATE_PAYMENT_METHOD_FIELD, load_payment)
    if replayed is not None:
        _drain_payment_qr_ledger(unit_id, payment_method_id)
        return replayed
    refuse = _refuse_unless_committed(runner, keys, fingerprint, DEACTIVATE_PAYMENT_METHOD_FIELD, load_payment)

    _refuse_builtin_mutation(payment_method_id, "deactivated")
    rows = unit_payment_models.list_payment_rows(unit_id)
    row = next(
        (candidate for candidate in rows if str(candidate.get("paymentMethodId", "")) == payment_method_id), None
    )
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit payment method not found")
    if not row.get("isActive", True):
        return refuse(
            AppError(
                ErrorCode.CONFLICT,
                "This payment method is already inactive.",
                details={"subcode": "PAYMENT_METHOD_NOT_ACTIVE"},
            )
        )
    active_count = sum(1 for candidate in rows if candidate.get("isActive", True))

    old_normalized = unit_payment_models.normalized_name_from_sk(str(row["sk"]))

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=payment_method_id)
    _stage_capacity_change(plan, unit_id, delta=-1, counted_active=active_count, caller_id=caller_id)
    condition = _version_and_owner_condition(payment_method_id, expected_version)
    plan.add(
        "Update",
        {
            "TableName": tables.units.table_name,
            "Key": wire_key(unit_payment_models.payment_key(unit_id, old_normalized)),
            "UpdateExpression": "SET #isActive = :false, #updatedAt = :updatedAt, "
            "#updatedBy = :updatedBy, #version = #version + :one",
            "ExpressionAttributeNames": {
                "#isActive": "isActive",
                "#updatedAt": "updatedAt",
                "#updatedBy": "updatedByAccountId",
                **condition["ExpressionAttributeNames"],
            },
            "ExpressionAttributeValues": {
                ":false": {"BOOL": False},
                ":updatedAt": {"S": utc_now_iso()},
                ":updatedBy": {"S": caller_id},
                ":one": {"N": "1"},
                **condition["ExpressionAttributeValues"],
            },
            "ConditionExpression": condition["ConditionExpression"],
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )
    build_result = _once(lambda: _loaded_payment_method(unit_id, payment_method_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=DEACTIVATE_PAYMENT_METHOD_FIELD,
        fingerprint=fingerprint,
        result_id=payment_method_id,
        load_result=load_payment,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        _drain_payment_qr_ledger(unit_id, payment_method_id)
        return dict(outcome.result)
    result = build_result()
    _drain_payment_qr_ledger(unit_id, payment_method_id)
    log.info(
        "Unit payment method deactivated",
        unit_id=unit_id,
        payment_method_id=payment_method_id,
        caller_id=caller_id,
        version=result["version"],
    )
    return result


def _exports_bucket() -> str:
    return str(get_required_env("EXPORTS_BUCKET"))


def _require_payment_method_row(unit_id: str, payment_method_id: str) -> Dict[str, Any]:
    row = unit_payment_models.find_payment_by_id(unit_id, payment_method_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit payment method not found")
    return dict(row)


def _stored_qr_key(row: Mapping[str, Any]) -> Optional[str]:
    stored = row.get("qrCodeS3Key")
    return str(stored) if isinstance(stored, str) and stored else None


def _qr_upload_payload(s3_key: str) -> Dict[str, Any]:
    return dict(qr_objects.presigned_qr_upload(_exports_bucket(), s3_key, qr_objects.content_type_for_qr_key(s3_key)))


def _signed_once(signed: Dict[str, Any]) -> Callable[[str], Dict[str, Any]]:

    def sign(s3_key: str) -> Dict[str, Any]:
        if not signed:
            signed.update(_qr_upload_payload(s3_key))
        return dict(signed)

    return sign


def _request_unit_payment_qr_upload(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    unit_id = _resource_id(payload, "unitId")
    payment_method_id = _resource_id(payload, "paymentMethodId")
    runner = IdempotentMutationRunner()

    keys = _marker(caller_id=caller_id, operation=REQUEST_PAYMENT_QR_FIELD, scope=unit_id, idempotency_key=key)
    _require_active_admin(caller_id, unit_id)
    signed: Dict[str, Any] = {}
    sign = _signed_once(signed)
    replayed = _replay(runner, keys, fingerprint, REQUEST_PAYMENT_QR_FIELD, lambda stored: sign(str(stored)))
    if replayed is not None:
        return replayed

    _refuse_builtin_mutation(payment_method_id, "given a QR image")
    _require_payment_method_row(unit_id, payment_method_id)
    digest = unit_payment_models.normalize_qr_digest(payload.get("sha256"))
    extension = qr_objects.qr_extension_for_content_type(payload.get("contentType"))
    s3_key = unit_payment_models.new_unit_qr_upload_key(unit_id, payment_method_id, digest, extension)

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=s3_key)
    outcome = runner.execute(
        keys,
        plan,
        operation=REQUEST_PAYMENT_QR_FIELD,
        fingerprint=fingerprint,
        result_id=s3_key,
        load_result=lambda stored: sign(str(stored)),
        result_payload=lambda: sign(s3_key),
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    log.info(
        "Unit payment method QR upload requested",
        unit_id=unit_id,
        payment_method_id=payment_method_id,
        s3_key=s3_key,
        caller_id=caller_id,
    )
    return sign(s3_key)


def _qr_reference_update_action(
    row: Mapping[str, Any],
    *,
    caller_id: str,
    expected_version: int,
    qr_code_s3_key: Optional[str],
    retired: Sequence[str],
) -> Dict[str, Any]:
    assigning = qr_code_s3_key is not None
    condition = _version_and_owner_condition(str(row["paymentMethodId"]), expected_version)
    ledger = sorted(set(retired))
    sets = ["#updatedAt = :updatedAt", "#updatedBy = :updatedBy", "#version = #version + :one"]
    if assigning:
        sets.insert(0, "#qr = :qr")
    if ledger:
        sets.append("#pending = :pending")
    removes = ([] if assigning else ["#qr"]) + ([] if ledger else ["#pending"])
    return {
        "TableName": tables.units.table_name,
        "Key": wire_key({"pk": str(row["pk"]), "sk": str(row["sk"])}),
        "UpdateExpression": "SET " + ", ".join(sets) + (f" REMOVE {', '.join(removes)}" if removes else ""),
        "ExpressionAttributeNames": {
            "#qr": "qrCodeS3Key",
            "#updatedAt": "updatedAt",
            "#updatedBy": "updatedByAccountId",
            "#pending": "pendingQrPurgeKeys",
            **condition["ExpressionAttributeNames"],
        },
        "ExpressionAttributeValues": {
            **({":qr": {"S": str(qr_code_s3_key)}} if assigning else {}),
            **({":pending": {"SS": ledger}} if ledger else {}),
            ":updatedAt": {"S": utc_now_iso()},
            ":updatedBy": {"S": caller_id},
            ":one": {"N": "1"},
            **condition["ExpressionAttributeValues"],
        },
        "ConditionExpression": condition["ConditionExpression"],
        "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
    }


def _pending_qr_purge_keys(row: Mapping[str, Any]) -> list[str]:
    stored = row.get("pendingQrPurgeKeys")
    if not isinstance(stored, (set, frozenset, list, tuple)):
        return []
    return [str(key) for key in stored if isinstance(key, str) and key]


def _retired_qr_keys(
    row: Mapping[str, Any],
    unit_id: str,
    payment_method_id: str,
    *newly_retired: Optional[str],
    keep: Optional[str] = None,
) -> list[str]:
    log = get_logger(__name__)
    owed: list[str] = []
    for key in [*_pending_qr_purge_keys(row), *newly_retired]:
        if not key or key == keep:
            continue
        if not unit_payment_models.unit_qr_key_is_mine(key, unit_id, payment_method_id):
            log.warning("QR object left in place: key is outside this method's prefix", s3_key=key)
            continue
        owed.append(key)
    return sorted(set(owed))


def _retire_qr_objects(
    row: Mapping[str, Any],
    unit_id: str,
    payment_method_id: str,
    ledger: Sequence[str],
    *,
    cleared_version: Optional[int] = None,
) -> None:
    if not ledger:
        return
    failed = [key for key in ledger if not qr_objects.delete_qr_object(_exports_bucket(), key)]
    if failed:
        get_logger(__name__).warning(
            "QR objects still owed; the next write on this method retries them", keys=failed, unit_id=unit_id
        )
        return
    _clear_qr_purge_ledger(
        row,
        payment_method_id=payment_method_id,
        version=int(row["version"]) + 1 if cleared_version is None else cleared_version,
    )


def _drain_payment_qr_ledger(unit_id: str, payment_method_id: str) -> None:
    row = unit_payment_models.find_payment_by_id(unit_id, payment_method_id) or {}
    owed = _retired_qr_keys(row, unit_id, payment_method_id, keep=_stored_qr_key(row))
    if not owed:
        return
    _retire_qr_objects(row, unit_id, payment_method_id, owed, cleared_version=int(row["version"]))


def _clear_qr_purge_ledger(row: Mapping[str, Any], *, payment_method_id: str, version: int) -> None:
    try:
        tables.units.update_item(
            Key={"pk": str(row["pk"]), "sk": str(row["sk"])},
            UpdateExpression="REMOVE #pending",
            ExpressionAttributeNames={
                "#pending": "pendingQrPurgeKeys",
                "#version": "version",
                "#paymentMethodId": "paymentMethodId",
            },
            ExpressionAttributeValues={":expectedVersion": version, ":paymentMethodId": payment_method_id},
            ConditionExpression="#version = :expectedVersion AND #paymentMethodId = :paymentMethodId",
        )
    except (ClientError, BotoCoreError) as exc:
        get_logger(__name__).warning("QR cleanup ledger could not be cleared", error=str(exc))


def _publish_confirmed_qr(
    unit_id: str, payment_method_id: str, s3_key: str, row: Mapping[str, Any]
) -> tuple[str, List[str]]:
    declared = unit_payment_models.unit_qr_upload_digest(s3_key, unit_id, payment_method_id)
    if not declared:
        raise AppError(ErrorCode.FORBIDDEN, "Invalid S3 key - access denied")
    if s3_key in _pending_qr_purge_keys(row):
        raise AppError(
            ErrorCode.CONFLICT,
            "This upload has already been used and is being removed. Start the upload again.",
            details={"subcode": "QR_UPLOAD_RETIRED"},
        )
    body = qr_objects.validate_uploaded_qr_object(_exports_bucket(), s3_key, declared)
    content_type = qr_objects.content_type_for_qr_key(s3_key)
    attachment_key = unit_payment_models.new_unit_qr_attachment_key(
        unit_id, payment_method_id, declared, qr_objects.qr_key_extension(s3_key)
    )
    qr_objects.publish_qr_attachment(_exports_bucket(), attachment_key, body, content_type)
    displaced = _stored_qr_key(row)
    return attachment_key, _retired_qr_keys(row, unit_id, payment_method_id, displaced, s3_key, keep=attachment_key)


def _confirm_unit_payment_qr_upload(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _update_fingerprint(payload)
    unit_id = _resource_id(payload, "unitId")
    payment_method_id = _resource_id(payload, "paymentMethodId")
    s3_key = _resource_id(payload, "s3Key")
    expected_version = _expected_version(payload)
    runner = IdempotentMutationRunner()

    keys = _marker(caller_id=caller_id, operation=CONFIRM_PAYMENT_QR_FIELD, scope=unit_id, idempotency_key=key)
    _require_active_admin(caller_id, unit_id)
    load_payment = _payment_loader(unit_id)
    replayed = _replay(runner, keys, fingerprint, CONFIRM_PAYMENT_QR_FIELD, load_payment)
    if replayed is not None:
        _drain_payment_qr_ledger(unit_id, payment_method_id)
        return replayed

    _refuse_builtin_mutation(payment_method_id, "given a QR image")
    row = _require_payment_method_row(unit_id, payment_method_id)
    refuse = _refuse_unless_committed(runner, keys, fingerprint, CONFIRM_PAYMENT_QR_FIELD, load_payment)
    try:
        attachment_key, retired = _publish_confirmed_qr(unit_id, payment_method_id, s3_key, row)
    except AppError as refused:
        replayed = refuse(refused)
        _drain_payment_qr_ledger(unit_id, payment_method_id)
        return replayed

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=payment_method_id)
    plan.add(
        "Update",
        _qr_reference_update_action(
            row,
            caller_id=caller_id,
            expected_version=expected_version,
            qr_code_s3_key=attachment_key,
            retired=retired,
        ),
    )
    build_result = _once(lambda: _loaded_payment_method(unit_id, payment_method_id))
    try:
        outcome = runner.execute(
            keys,
            plan,
            operation=CONFIRM_PAYMENT_QR_FIELD,
            fingerprint=fingerprint,
            result_id=payment_method_id,
            load_result=load_payment,
            result_payload=build_result,
            skip_replay=True,
        )
    except AppError:
        qr_objects.delete_qr_object(_exports_bucket(), attachment_key)
        raise
    if outcome.replayed:
        qr_objects.delete_qr_object(_exports_bucket(), attachment_key)
        _drain_payment_qr_ledger(unit_id, payment_method_id)
        return dict(outcome.result)
    _retire_qr_objects(row, unit_id, payment_method_id, retired)
    result = build_result()
    log.info(
        "Unit payment method QR image confirmed",
        unit_id=unit_id,
        payment_method_id=payment_method_id,
        s3_key=attachment_key,
        upload_key=s3_key,
        caller_id=caller_id,
        version=result["version"],
    )
    return result


def _delete_unit_payment_qr_code(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _update_fingerprint(payload)
    unit_id = _resource_id(payload, "unitId")
    payment_method_id = _resource_id(payload, "paymentMethodId")
    expected_version = _expected_version(payload)
    runner = IdempotentMutationRunner()

    keys = _marker(caller_id=caller_id, operation=DELETE_PAYMENT_QR_FIELD, scope=unit_id, idempotency_key=key)
    _require_active_admin(caller_id, unit_id)
    load_payment = _payment_loader(unit_id)
    replayed = _replay(runner, keys, fingerprint, DELETE_PAYMENT_QR_FIELD, load_payment)
    if replayed is not None:
        _drain_payment_qr_ledger(unit_id, payment_method_id)
        return replayed
    refuse = _refuse_unless_committed(runner, keys, fingerprint, DELETE_PAYMENT_QR_FIELD, load_payment)

    _refuse_builtin_mutation(payment_method_id, "have a QR image removed")
    row = _require_payment_method_row(unit_id, payment_method_id)
    stored = _stored_qr_key(row)
    if stored is None:
        return refuse(AppError(ErrorCode.INVALID_INPUT, "This payment method has no QR image to remove"))
    retired = _retired_qr_keys(row, unit_id, payment_method_id, stored)

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=payment_method_id)
    plan.add(
        "Update",
        _qr_reference_update_action(
            row, caller_id=caller_id, expected_version=expected_version, qr_code_s3_key=None, retired=retired
        ),
    )
    build_result = _once(lambda: _loaded_payment_method(unit_id, payment_method_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=DELETE_PAYMENT_QR_FIELD,
        fingerprint=fingerprint,
        result_id=payment_method_id,
        load_result=load_payment,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        _drain_payment_qr_ledger(unit_id, payment_method_id)
        return dict(outcome.result)
    _retire_qr_objects(row, unit_id, payment_method_id, retired)
    result = build_result()
    log.info(
        "Unit payment method QR image removed",
        unit_id=unit_id,
        payment_method_id=payment_method_id,
        s3_key=stored,
        caller_id=caller_id,
        version=result["version"],
    )
    return result


def _unit_payment_qr_download_url(event: Dict[str, Any], caller_id: str) -> Dict[str, str]:
    unit_id = _query_argument(event, "unitId")
    payment_method_id = _query_argument(event, "paymentMethodId")
    _require_active_admin(caller_id, unit_id)
    row = _require_payment_method_row(unit_id, payment_method_id)
    stored = _stored_qr_key(row)
    if stored is None or not unit_payment_models.unit_qr_attachment_key_is_mine(stored, unit_id, payment_method_id):
        raise AppError(ErrorCode.NOT_FOUND, "Unit payment method has no QR image")
    return dict(qr_objects.presigned_qr_download(_exports_bucket(), stored))


_RESOLVERS: Dict[str, Callable[[Dict[str, Any], str], Any]] = {
    CREATE_UNIT_FIELD: _create_unit,
    UPDATE_UNIT_FIELD: _update_unit,
    REVOKE_GRANT_FIELD: _revoke_grant,
    CREATE_INVITE_FIELD: _create_invite,
    REDEEM_INVITE_FIELD: _redeem_invite,
    REVOKE_INVITE_FIELD: _revoke_invite,
    UNIT_INVITES_FIELD: _list_invites,
    MY_UNITS_FIELD: _my_units,
    UNIT_FIELD: _get_unit,
    UNIT_ADMINS_FIELD: _list_admins,
    UNIT_PAYMENT_METHODS_FIELD: _list_payment_methods,
    CREATE_PAYMENT_METHOD_FIELD: _create_payment_method,
    UPDATE_PAYMENT_METHOD_FIELD: _update_payment_method,
    DEACTIVATE_PAYMENT_METHOD_FIELD: _deactivate_payment_method,
    REQUEST_PAYMENT_QR_FIELD: _request_unit_payment_qr_upload,
    CONFIRM_PAYMENT_QR_FIELD: _confirm_unit_payment_qr_upload,
    DELETE_PAYMENT_QR_FIELD: _delete_unit_payment_qr_code,
    PAYMENT_QR_DOWNLOAD_FIELD: _unit_payment_qr_download_url,
}


@with_error_handling(error_message="Failed to process the Unit request")
def handle_unit_operation(event: Dict[str, Any], context: Any) -> Any:
    return route_unit_event(event, _RESOLVERS)
