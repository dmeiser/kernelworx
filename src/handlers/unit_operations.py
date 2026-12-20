"""Unit tenant handler: Units, grants, invites, settings, payment methods, and QR codes.

Owns the 18 Stage 1 Unit and Stage 4.1 payment-method operations behind the
``unit-operations`` Lambda, running under the scoped Unit execution role.
"""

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


# Stage 4.1 — Unit payment methods (§4.1.1).
UNIT_PAYMENT_METHODS_FIELD = "unitPaymentMethods"


CREATE_PAYMENT_METHOD_FIELD = "createUnitPaymentMethod"


UPDATE_PAYMENT_METHOD_FIELD = "updateUnitPaymentMethod"


DEACTIVATE_PAYMENT_METHOD_FIELD = "deactivateUnitPaymentMethod"


REQUEST_PAYMENT_QR_FIELD = "requestUnitPaymentMethodQrUpload"


CONFIRM_PAYMENT_QR_FIELD = "confirmUnitPaymentMethodQrUpload"


DELETE_PAYMENT_QR_FIELD = "deleteUnitPaymentMethodQrCode"


PAYMENT_QR_DOWNLOAD_FIELD = "unitPaymentMethodQrDownloadUrl"


MAX_ACTIVE_UNIT_INVITES = 20


INVITE_FAILURES_PER_HOUR = 10


# The §6.6 counter contract on the existing throttle table: its own key prefix
# and window bucket keep it apart from public-order share-token throttling.
_THROTTLE_KEY_PREFIX = "UNIT_INVITE_REDEMPTION"


_THROTTLE_TTL_SECONDS = 2 * 60 * 60


# The fields ``UpdateUnitInput`` may carry. Anything else in the payload is
# ignored: ``unitId`` and ``adminCount`` are not writable through this surface,
# so a caller must not be able to smuggle them in as extra keys.
_METADATA_FIELDS: tuple[str, ...] = ("unitType", "unitNumber", "city", "state")


_SETTINGS_FIELDS: tuple[str, ...] = ("displayName", "timezone", "splitDefault", "councilNeedBasis")


_WRITABLE_FIELDS: tuple[str, ...] = _METADATA_FIELDS + _SETTINGS_FIELDS


# One normalizer per writable field, so the change set is validated by exactly the
# same rules the create path applies through ``build_unit_item``.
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
    """Create a Unit plus the creator's first admin grant in one transaction.

    The marker's resource scope is the fixed ``BOOTSTRAP`` value rather than the
    new ``unitId``: a bootstrap marker cannot depend on a Unit the transaction
    has not created yet (data model §8.9), so the retry stays answerable even
    though the identity is fresh on every attempt (UNIT-M-01-04). The replay
    check runs before the duplicate gate so a completed retry replays instead of
    tripping over the Unit its own first attempt created.
    """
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
    runner.execute(
        keys,
        plan,
        operation=CREATE_UNIT_FIELD,
        fingerprint=fingerprint,
        result_id=unit_id,
        load_result=lambda stored: _create_payload(str(stored)),
        result_payload=build_result,
    )
    log.info("Unit created", unit_id=unit_id, caller_id=caller_id)
    return build_result()


def _changed_fields(payload: Mapping[str, Any]) -> Dict[str, Any]:
    """Normalize only the writable fields the caller actually sent."""
    changes: Dict[str, Any] = {}
    for field in _WRITABLE_FIELDS:
        if field in payload:
            changes[field] = _NORMALIZERS[field](payload[field])
    if not changes:
        raise AppError(ErrorCode.INVALID_INPUT, "At least one Unit field must change")
    return changes


def _refresh_metadata_key(current: Mapping[str, Any], changes: Dict[str, Any]) -> None:
    """Recompute ``metadataKey`` after a geography change; never rename implicitly.

    The stored display name is left alone: when it was generated the admin can
    regenerate it by sending the field, and when it was chosen by hand a
    geography edit must not rename the Unit behind the admin's back.
    """
    if not _GEOGRAPHY.intersection(changes):
        return
    merged: Dict[str, Any] = {field: current.get(field) for field in _METADATA_FIELDS}
    merged.update({field: changes[field] for field in changes if field in _METADATA_FIELDS})
    changes["metadataKey"] = unit_models.normalized_metadata_key(
        str(merged["unitType"]), int(merged["unitNumber"]), str(merged["city"]), str(merged["state"])
    )


_GEOGRAPHY: frozenset[str] = frozenset(_METADATA_FIELDS)


def _require_stored_unit(unit_id: str) -> Dict[str, Any]:
    """Load a Unit this handler just wrote; a missing row is an internal fault."""
    return _loaded_or_internal(unit_models.read_unit(unit_id), "updated Unit could not be loaded")


def _versioned_unit_update(unit_id: str, changes: Mapping[str, Any], *, expected_version: int) -> Dict[str, Any]:
    """The conditional Unit update: one version guard covering every written field."""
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
    """Apply a Unit Admin's metadata/settings change under ``expectedVersion``.

    Current authorization runs FIRST: a caller whose admin grant was revoked
    since the original attempt gets the same denial here as any other request,
    not a replayed answer. Behind it, the replay check runs before the version
    guard for the same reason the duplicate gate sits behind it: a completed
    retry must return the original result rather than a ``CONFLICT`` against the
    version its own first attempt wrote.
    """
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
    runner.execute(
        keys,
        plan,
        operation=UPDATE_UNIT_FIELD,
        fingerprint=fingerprint,
        result_id=unit_id,
        load_result=lambda stored: unit_payload(_require_stored_unit(str(stored))),
        result_payload=build_result,
    )
    result = build_result()
    log.info("Unit updated", unit_id=unit_id, caller_id=caller_id, version=result["version"])
    return result


def _grant_count_update(unit_id: str, *, expected_version: int) -> Dict[str, Any]:
    """The conditional decrement that keeps ``adminCount`` authoritative.

    ``adminCount > 1`` rides in the condition, not just in the pre-check, so two
    racing revocations cannot take the Unit below its final admin: the loser's
    transaction is cancelled whole, marker included.
    """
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
    """Delete one grant and decrement ``adminCount`` atomically.

    Revoking the caller's own grant is allowed while another admin remains — the
    product renders no self-removal control, and the direct-API denial of the
    final grant (UNIT-M-06-02) comes from the same guard either way. The caller's
    current admin status is checked first, so a revoked caller cannot use a
    replay to read the answer an earlier attempt produced; behind it, the replay
    check runs before the grant lookup so an identical retry of a completed
    revocation cannot fall over the grant its own first attempt deleted.
    """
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
    runner.execute(
        keys,
        plan,
        operation=REVOKE_GRANT_FIELD,
        fingerprint=fingerprint,
        result_id=unit_id,
        load_result=lambda stored: unit_payload(_require_stored_unit(str(stored))),
        result_payload=build_result,
    )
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
    """Project an invite item onto the ``UnitInvite`` type.

    ``expiresAtEpoch`` is storage/TTL detail and is never returned: the caller
    sees the expiry it acts on, not the moment DynamoDB may delete the row.
    """
    return {
        "inviteCode": invite["inviteCode"],
        "unitId": invite["unitId"],
        "createdByAccountId": invite["createdByAccountId"],
        "createdAt": invite["createdAt"],
        "expiresAt": invite["expiresAt"],
    }


def _create_invite(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Issue a 16-character, 14-day, single-use admin invite (§1.3.1).

    The 20-active-invite ceiling is counted over invites that are still
    redeemable: an expired row the TTL has not collected yet, and a redeemed or
    revoked row (deleted), do not consume a slot. The ceiling is checked before
    the marker is staged, so a rejected request leaves no idempotency marker
    behind and the caller's next attempt is a real attempt.
    """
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

    active = unit_models.list_active_invites(unit_id)
    if len(active) >= MAX_ACTIVE_UNIT_INVITES:
        raise AppError(
            ErrorCode.CONFLICT,
            f"This Unit already has {MAX_ACTIVE_UNIT_INVITES} active invites. Revoke one before creating another.",
            details={"subcode": "INVITE_LIMIT_REACHED", "activeInvites": len(active)},
        )

    invite_code = unit_models.new_invite_code()
    item = unit_models.build_invite_item(
        invite_code=invite_code,
        unit_id=unit_id,
        created_by_account_id=caller_id,
        created_at=datetime.now(timezone.utc),
    )
    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=invite_code)
    plan.add("Put", _put_action(item))
    build_result = _once(lambda: _loaded_invite(invite_code))
    runner.execute(
        keys,
        plan,
        operation=CREATE_INVITE_FIELD,
        fingerprint=fingerprint,
        result_id=invite_code,
        load_result=lambda stored: _loaded_invite(str(stored)),
        result_payload=build_result,
    )
    log.info("Unit invite created", unit_id=unit_id, caller_id=caller_id, invite_expires_at=item["expiresAt"])
    # The invite this call created is stored on the marker, so a retry of it is
    # answered even after the code is redeemed or revoked and the row is gone.
    return build_result()


def _loaded_invite(invite_code: str) -> Dict[str, Any]:
    """Load the invite a request just created or must replay."""
    return invite_payload(_loaded_or_internal(unit_models.read_invite(invite_code), "unit invite could not be loaded"))


def _current_redemption_window() -> tuple[str, int]:
    """The UTC hour bucket the §6.6 counter is keyed on, and its start instant."""
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    return now.strftime("%Y-%m-%dT%H"), int(now.timestamp())


def _throttle_key(account_id: str, window_start: str) -> str:
    """The §6.6 counter key shared by the failure writer and the enforcing read."""
    return f"{_THROTTLE_KEY_PREFIX}#{account_id}#WINDOW#{window_start}"


def _record_failed_redemption(account_id: str) -> None:
    """Count one failed redemption and reject attempt 11 in the current UTC hour.

    Increment-then-read is the atomic check the data model asks for: two racing
    failures cannot both believe they were the tenth. A successful redemption and
    a replay never call this, and the window expires on its own TTL rather than
    needing a cleanup path.
    """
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
    if _counter_attempts(updated) > INVITE_FAILURES_PER_HOUR:
        raise _window_refusal(window_start)


def _window_refusal(window_start: str) -> "AppErrorType":
    """The refusal an exhausted §6.6 window answers every new attempt with.

    Both paths raise the same refusal: same error code, same message, same
    subcode, and the hour the failures earned it.
    """
    return cast(
        "AppErrorType",
        AppError(
            ErrorCode.RATE_LIMIT_EXCEEDED,
            "Too many failed invite redemptions. Try again later.",
            details={"subcode": "INVITE_REDEMPTION_THROTTLE", "window": window_start},
        ),
    )


def _enforce_redemption_window(account_id: str) -> None:
    """Refuse a new redemption once this Account's current UTC hour is spent.

    §6.6 bounds guessing at ``INVITE_FAILURES_PER_HOUR`` failed attempts in one
    UTC hour, and only failures write the counter — so this reads the counter
    without incrementing it. It runs after the replay is resolved and before
    any grant is written, so a valid code cannot grant an admin through a spent
    window. The refusal leaves the window where the failures put it, rather
    than extending the ban by one guess.
    """
    window_start = _current_redemption_window()[0]
    throttle_key = _throttle_key(account_id, window_start)
    response = get_dynamodb_client().get_item(
        TableName=tables.public_order_throttles.table_name,
        Key={"key": {"S": throttle_key}},
        # Strongly consistent: an eventually consistent read could miss the
        # failures just written above and admit a valid code into a spent hour.
        ConsistentRead=True,
    )
    attempts = _counter_attempts(response)
    if attempts >= INVITE_FAILURES_PER_HOUR:
        raise _window_refusal(window_start)


def _window_capacity_check(account_id: str, window_start: str) -> Dict[str, Any]:
    """The in-transaction guard that keeps a spent window from granting an admin.

    The pre-check answers an already-spent hour without paying for a
    transaction; this condition settles the race where the tenth failure
    commits after that read. The counter row may not exist yet, and when it
    does its count must still be below the cap, so the whole transaction
    cancels when the tenth failure wins the race. The bucket is pinned when
    the transaction is built so a clock rollover cannot change which window
    the commit guarded.
    """
    return {
        "TableName": tables.public_order_throttles.table_name,
        "Key": wire_key({"key": _throttle_key(account_id, window_start)}),
        "ConditionExpression": "attribute_not_exists(#attempts) OR #attempts < :cap",
        "ExpressionAttributeNames": {"#attempts": "attempts"},
        "ExpressionAttributeValues": {":cap": {"N": str(INVITE_FAILURES_PER_HOUR)}},
    }


# Staging order in ``_redeem_invite``: [0] the idempotency marker Put, [1] the
# window ConditionCheck. DynamoDB reports CancellationReasons in plan order.
_WINDOW_CHECK_ACTION_INDEX = 1


def _window_condition_rejected(exc: "AppErrorType") -> bool:
    """True when the grant transaction cancelled on the window ConditionCheck.

    The runner classifies a failed transaction as ``CONFLICT`` and chains the
    original ``ClientError`` as ``__cause__``. Reading the failed action's own
    reason — rather than re-reading the counter — means a cancellation that
    happened just before the UTC hour rolled over is still answered with the
    throttle refusal and the window it actually guarded, while a cancellation
    on the invite's single-use Delete keeps its ``CONFLICT`` verdict.
    """
    cause = exc.__cause__
    if not isinstance(cause, ClientError):
        return False
    if cause.response.get("Error", {}).get("Code") != "TransactionCanceledException":
        return False
    reasons = cause.response.get("CancellationReasons") or []
    if not isinstance(reasons, list) or len(reasons) <= _WINDOW_CHECK_ACTION_INDEX:
        return False
    reason = reasons[_WINDOW_CHECK_ACTION_INDEX]
    return isinstance(reason, Mapping) and reason.get("Code") == "ConditionalCheckFailed"


_RETRYABLE_COUNTER_ERRORS: frozenset[str] = frozenset(
    {"ProvisionedThroughputExceededException", "ThrottlingException", "TooManyRequestsException"}
)


def _counter_attempts(updated: Mapping[str, Any]) -> int:
    """Read this attempt's count from ``UPDATED_NEW`` (``Attributes``) or a read (``Item``)."""
    value = (updated.get("Attributes") or updated.get("Item") or {}).get("attempts", {})
    raw = value.get("N") if isinstance(value, Mapping) else None
    try:
        return int(raw) if raw is not None else 0
    except TypeError, ValueError:
        # A counter that cannot be read is a counter that did not count: fail the
        # request rather than silently allowing unlimited attempts.
        raise AppError(ErrorCode.DATABASE_ERROR, "failed to read the invite attempt counter") from None


def _attempt_counter_failure(exc: ClientError) -> "AppErrorType":
    """A busy counter is retryable; anything else is a storage fault.

    The distinction matters to the caller: ``RESOURCE_BUSY`` means the same
    redemption may be retried, while a failed counter write must not be reported
    as a bad invite code.
    """
    code = str(exc.response.get("Error", {}).get("Code", ""))
    if code in _RETRYABLE_COUNTER_ERRORS:
        return cast(
            "AppErrorType", AppError(ErrorCode.RESOURCE_BUSY, "The invite attempt counter is busy. Try again shortly.")
        )
    return cast("AppErrorType", AppError(ErrorCode.DATABASE_ERROR, "failed to record the invite attempt"))


def _redeemed_payload(unit_id: str, account_id: str) -> Dict[str, Any]:
    """Load the grant a redemption produced (or must replay)."""
    grant = _loaded_or_internal(
        unit_auth.read_grant(unit_id, account_id), "redeemed Unit access grant could not be loaded"
    )
    return grant_payload(grant)


def _redeem_invite(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Redeem a single-use invite into a Unit Admin grant (§1.3.2).

    Ordering carries the contract:

    1. the idempotency replay is answered first, so a retry of a completed
       redemption is never throttled or re-validated (UNIT-M-05-04);
    2. the marker is scoped to the ``inviteCode`` because redemption deletes the
       invite and the marker has to outlive it (§3.1);
    3. an unusable code — unknown, malformed, expired, already consumed — is
       counted and answered ``NOT_FOUND`` identically, so the caller learns
       nothing about which case it hit;
    4. an already-held grant returns that grant without touching ``adminCount``
       (§5.2) and still consumes the code, so a code cannot be banked;
    5. otherwise the grant, the ``adminCount`` increment, the invite deletion and
       the marker commit as one transaction. Two redeemers of one code: the
       loser's delete condition fails and the whole transaction is cancelled;
    6. a new attempt — one that is not a replay — is refused with the §6.6
       throttle error once the current UTC hour's failed-attempt window is
       spent, before the transaction that would write the grant. The same cap
       rides as a ``ConditionCheck`` inside the transaction, so a tenth failure
       landing after the pre-check cancels the grant whole.
    """
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    invite_code = str(payload.get("inviteCode") or "")
    runner = IdempotentMutationRunner()

    # A malformed code cannot have a completed attempt behind it, so it is
    # answered before the marker work — and counted, because code guessing is
    # exactly what the §6.6 window exists to bound.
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

    invite = unit_models.read_invite(invite_code)
    if invite is None:
        _record_failed_redemption(caller_id)
        raise AppError(ErrorCode.NOT_FOUND, "Invite not found")
    unit_id = str(invite["unitId"])
    if unit_models.read_unit(unit_id) is None:
        _record_failed_redemption(caller_id)
        raise AppError(ErrorCode.NOT_FOUND, "Invite not found")

    # The window is enforced on every new attempt before the transaction: the
    # invite is valid and the Unit exists, but a spent hour refuses the code
    # instead of granting it. This is a read, so the refusal never counts.
    _enforce_redemption_window(caller_id)

    window_start = _current_redemption_window()[0]
    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=unit_id)
    plan.add("ConditionCheck", _window_capacity_check(caller_id, window_start))
    plan.add("Delete", _delete_invite_action(invite))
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
        runner.execute(
            keys,
            plan,
            operation=REDEEM_INVITE_FIELD,
            fingerprint=fingerprint,
            result_id=unit_id,
            load_result=lambda stored: _redeemed_payload(str(stored), caller_id),
            result_payload=build_result,
        )
    except AppError as exc:
        if exc.error_code == ErrorCode.CONFLICT and _window_condition_rejected(exc):
            # The window ConditionCheck cancels the whole commit when the tenth
            # failure lands after the pre-check. Answer with the window the
            # failed action guarded, even if the UTC hour has since rolled over.
            raise _window_refusal(window_start) from exc
        raise
    log.info("Unit invite redeemed", unit_id=unit_id, caller_id=caller_id, already_admin=existing is not None)
    # The grant the redemption produced rides on the marker: the invite row is
    # deleted by this very transaction, and the grant can be revoked afterwards,
    # so neither is a reliable place to re-derive the answer from.
    return build_result()


def _delete_invite_action(invite: Mapping[str, Any]) -> Dict[str, Any]:
    """Delete the invite only if it is still there — the single-use guard."""
    return {
        "TableName": tables.units.table_name,
        "Key": wire_key({"pk": str(invite["pk"]), "sk": str(invite["sk"])}),
        "ConditionExpression": "attribute_exists(#pk) AND attribute_exists(#sk)",
        "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
        "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
    }


def _grant_count_increment(unit_id: str) -> Dict[str, Any]:
    """The conditional ``adminCount`` increment that rides beside the grant Put."""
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
    """Revoke an unused invite (§1.3.3).

    A redeemed, revoked, or expired code is already gone and answers
    ``NOT_FOUND``; only an identical retry of the caller's own completed
    revocation replays to ``true``, because the marker is consulted before the
    code is looked up.
    """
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
    plan.add("Delete", _delete_invite_action(invite))
    runner.execute(
        keys,
        plan,
        operation=REVOKE_INVITE_FIELD,
        fingerprint=fingerprint,
        result_id=invite_code,
        load_result=lambda stored: True,
        result_payload=lambda: True,
    )
    log.info("Unit invite revoked", unit_id=unit_id, caller_id=caller_id)
    return True


def _list_invites(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """The Unit's active, unused invites — codes included for admins only."""
    unit_id = _query_argument(event, "unitId")
    _require_active_admin(caller_id, unit_id)
    items = [invite_payload(invite) for invite in unit_models.list_active_invites(unit_id)]
    return dict(paginate_page(items, f"{UNIT_INVITES_FIELD}#{unit_id}", _page_argument(event)))


def _my_units(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """The Units the caller holds a grant on — never a Unit they were not granted."""
    unit_ids = unit_auth.list_unit_ids_for_account(caller_id)
    items = [unit_payload(unit) for unit_id in unit_ids if (unit := unit_models.read_unit(unit_id)) is not None]
    return dict(paginate_page(items, f"{MY_UNITS_FIELD}#{caller_id}", _page_argument(event)))


def _get_unit(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """One Unit's settings and authoritative admin count, for its admins."""
    unit_id = _query_argument(event, "unitId")
    unit = _require_active_admin(caller_id, unit_id)
    return unit_payload(unit)


def _account_directory(account_ids: list[str]) -> Dict[str, Dict[str, Any]]:
    """Batch-read the Account rows behind a roster, keyed by bare sub.

    Read only for the fields administration needs (email and name); a missing
    Account still appears in the roster with those fields null, because the grant
    — not the Account row — is what makes someone an admin.
    """
    directory: Dict[str, Dict[str, Any]] = {}
    # ``batch_get_chunked`` makes no call for an empty key list, so no special case.
    keys = [{"accountId": ensure_account_id(account_id)} for account_id in account_ids]
    batch_get_chunked(tables.accounts.table_name, keys, on_item=lambda item: _remember_account(directory, item))
    return directory


def _remember_account(directory: Dict[str, Dict[str, Any]], item: Dict[str, Any]) -> None:
    """Index one Account row by its bare sub for the roster join."""
    directory[str(item.get("accountId", "")).split("#", 1)[-1]] = item


def _account_name(account: Optional[Mapping[str, Any]]) -> Optional[str]:
    """The display name a roster shows, from the Account's Cognito name parts."""
    if account is None:
        return None
    parts = [str(part) for part in (account.get("givenName"), account.get("familyName")) if part]
    return " ".join(parts) if parts else None


def _list_admins(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """The Unit's current grants; a revoked admin is gone from the next read."""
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
    """Project the stored method this mutation just committed (or is replaying).

    Absent after a committed write — or for a marker whose result id names a row
    a later tenant-wide cleanup removed — is the internal fault, never
    ``NOT_FOUND``: the handler cannot say what its own write produced.
    """
    row = unit_payment_models.find_payment_by_id(unit_id, payment_method_id)
    return dict(
        unit_payment_models.payment_payload(_loaded_or_internal(row, "Unit payment method could not be loaded"))
    )


def _payment_loader(unit_id: str) -> Callable[[str], Dict[str, Any]]:
    """One loader for every replay of this request's payment-method mutation.

    The same function answers the pre-flight replay, the marker whose payload
    back-fill never happened, and the late replay a state-dependent refusal has to
    try first, so all three answers come from the same read.
    """

    def load(stored: str) -> Dict[str, Any]:
        return _loaded_payment_method(unit_id, str(stored))

    return load


def _refuse_reserved_payment_name(normalized_name: str) -> None:
    """Refuse a name that would masquerade as a built-in (§5.4, PAY-M-01-02)."""
    if unit_payment_models.is_reserved_payment_name(normalized_name):
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "Cash, Check, and Other are built-in payment methods; choose a different name.",
            details={"subcode": "RESERVED_PAYMENT_METHOD_NAME"},
        )


def _refuse_builtin_mutation(payment_method_id: str, action: str) -> None:
    """Refuse to rename or deactivate a computed built-in method (§5.4).

    The built-ins have no row to version, so this refusal runs before any row
    lookup: an id of ``CASH`` is not a stale read of a method, it is a request
    the model cannot honor at all.
    """
    if payment_method_id in unit_payment_models.BUILTIN_PAYMENT_METHOD_IDS:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"Built-in payment methods are computed and cannot be {action}.",
            details={"subcode": "BUILTIN_PAYMENT_METHOD_IMMUTABLE"},
        )


def _payment_method_collection_payload(unit_id: str, *, include_inactive: bool) -> List[Dict[str, Any]]:
    """The read's list: computed built-ins first, then this Unit's customs."""
    rows = unit_payment_models.list_payment_rows(unit_id)
    if not include_inactive:
        rows = [row for row in rows if row.get("isActive", True)]
    rows.sort(key=lambda row: str(row.get("displayName", "")).casefold())
    return [
        *unit_payment_models.builtin_payment_payloads(unit_id),
        *(unit_payment_models.payment_payload(row) for row in rows),
    ]


def _list_payment_methods(event: Dict[str, Any], caller_id: str) -> List[Dict[str, Any]]:
    """Built-in Cash/Check/Other plus the Unit's custom methods (§4.1.1).

    ``includeInactive`` defaults to false — what a new sale may select; true also
    names the deactivated methods history still references (PAY-M-03-01). A
    caller without a grant is answered ``NOT_FOUND`` exactly as for an unknown
    Unit, so the read never confirms that a Unit exists (AUTH-U).
    """
    unit_id = _query_argument(event, "unitId")
    _require_active_admin(caller_id, unit_id)
    arguments = event.get("arguments")
    include_inactive = bool(arguments.get("includeInactive")) if isinstance(arguments, Mapping) else False
    return _payment_method_collection_payload(unit_id, include_inactive=include_inactive)


def _create_payment_method(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Create one named custom method under the reserved-name, duplicate, and cap rules.

    Authorization runs first, then the replay check, then the domain refusals —
    the same order as every other mutation here: a completed retry answers with
    its original method even though that method now occupies the name and one of
    the 50 slots the fresh attempt would fail on. Uniqueness has two guards on
    purpose: the collection read produces the clean refusal, and the Put's
    ``attribute_not_exists`` condition (see ``_put_action``) settles the race —
    two concurrent creates of the same name resolve by the write, not by the
    read that preceded it.
    """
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
    committed = runner.execute(
        keys,
        plan,
        operation=CREATE_PAYMENT_METHOD_FIELD,
        fingerprint=fingerprint,
        result_id=payment_method_id,
        load_result=load_payment,
        result_payload=build_result,
    )
    if not isinstance(committed, str):
        # A concurrent identical request committed between this handler's replay
        # check and the transaction, and the runner replayed ITS answer. That row
        # is the one this idempotency key produced; the uuid minted here was never
        # written, so returning it would hand the caller a method that does not
        # exist and log a creation that did not happen.
        return dict(committed)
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
    """The condition every write to a name-keyed payment row must carry.

    The fragment is shared with the sale transaction's ``ConditionCheck``
    (:func:`src.utils.sale_payment_models.payment_method_condition_action`), so
    the two cannot drift: identity plus version, never version alone.
    """
    return dict(unit_payment_models.version_and_owner_guard(row_owner_id, expected_version))


def _stage_capacity_change(plan: Any, unit_id: str, *, delta: int, counted_active: int, caller_id: str) -> None:
    """Stage the counter move that settles the 50-active-method ceiling (§4.1.1).

    The collection count a mutation reads first cannot settle the ceiling: it is
    read outside the transaction, so two differently named creates both see 49
    and both write. DynamoDB evaluates this action's condition inside the
    transaction, so exactly one of the two commits and the other refuses whole
    and re-reads. A Unit with no counter yet is seeded from the count just read,
    not from an assumption, so a collection that predates the counter still
    starts under the ceiling.
    """
    counter = unit_payment_models.read_payment_active_count(unit_id)
    if counter is None:
        seeded = max(counted_active + delta, 0)
        plan.add("Put", _capacity_seed_action(unit_id, active_count=seeded, caller_id=caller_id))
        return
    plan.add("Update", _capacity_move_action(unit_id, delta=delta, caller_id=caller_id))


def _capacity_seed_action(unit_id: str, *, active_count: int, caller_id: str) -> Dict[str, Any]:
    """First write of the ceiling counter for a Unit that has never had one.

    The Put's ``attribute_not_exists`` guard is the race: two first creates on one
    Unit settle by the write, and the loser retries against a counter that exists.
    """
    return _put_action(
        {
            **unit_payment_models.payment_capacity_key(unit_id),
            "activeCount": active_count,
            "updatedAt": utc_now_iso(),
            "updatedByAccountId": caller_id,
        }
    )


def _capacity_move_action(unit_id: str, *, delta: int, caller_id: str) -> Dict[str, Any]:
    """One atomic counter move, with the ceiling or the floor as its condition.

    The floor on the way down is the same guard as a non-negative inventory
    balance: a counter that would drop below zero is already inconsistent, and the
    write refuses rather than making it worse.
    """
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
    """The single-key rename for a case-only name change.

    When the normalized name does not move, the row is not key-changing and one
    conditional Update carries the display rename; ``expectedVersion`` rides in
    the condition, not just the pre-check, so two racing renames leave exactly
    one winner.
    """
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
    """Rename a custom method under ``expectedVersion`` (§4.1.1).

    A rename whose normalized name moves is a key-changing update (data model
    §5.4): the plan Puts the new key — carrying the SAME ``paymentMethodId``,
    creation audit, active state, and QR reference — and Deletes the old key
    conditioned on ``expectedVersion``, atomically with the marker. The version
    guard on the Delete is what refuses a stale rename after another mutation
    moved the row, and the Put's ``attribute_not_exists`` guard is what refuses
    a concurrent rename onto a name another write just claimed. ``paymentMethodId``
    resolves through a consistent read of the Unit's payment collection — the
    only consistent resolution path (PAY-M-02-02), and the reason a
    ``paymentMethodId`` from another Unit reads as ``NOT_FOUND`` (AUTH-U-05).
    Historical sale snapshots are untouched: nothing here writes a sale, and the
    snapshot contract copies the name at sale time (PAY-06).
    """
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
        # The rename this key already performed may have moved the row onto a new
        # name key, and that row can carry a cleanup ledger its own write owed S3.
        # Replaying must not strand it, so the replay path pays the debt too.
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
            # The rename carries the creation audit onto the new key AND names the
            # admin who renamed: `createdByAccountId` stays who made the method,
            # `updatedByAccountId` is this writer. Copying the creator into both
            # would misattribute the last editor to someone who may have left the Unit.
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
    committed = runner.execute(
        keys,
        plan,
        operation=UPDATE_PAYMENT_METHOD_FIELD,
        fingerprint=fingerprint,
        result_id=payment_method_id,
        load_result=load_payment,
        result_payload=build_result,
    )
    if not isinstance(committed, str):
        # A concurrent identical request committed between this handler's replay
        # check and the transaction, so the rename the caller asked for is
        # already in the table and the runner holds its answer.
        _drain_payment_qr_ledger(unit_id, payment_method_id)
        return dict(committed)
    result = build_result()
    # A rename moves the row, and the row it moves carries whatever cleanup an
    # earlier QR write owed. Draining it here is the retry path that does not
    # require anyone to touch a QR image again.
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
    """Soft-deactivate one custom method under ``expectedVersion`` (§4.1.1).

    Deactivation flips ``isActive`` and the audit fields on the same key and
    writes nothing else: the row, its ``paymentMethodId``, its QR reference, and
    every historical sale snapshot that names it all stay readable
    (PAY-M-03-01, PAY-06). The version rides in the Update condition, so a
    concurrent rename or QR mutation makes this one fail whole with
    ``CONFLICT`` and no partial write.
    """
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
        # The collection count is the counter's seed, and one deactivation is
        # allowed to move it by exactly one. A second flip of an inactive method
        # would take a slot that was never given back, so it refuses rather than
        # re-stamping a row that is already down. The exception is the retry whose
        # own first attempt is what made it inactive: that one replays.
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
    committed = runner.execute(
        keys,
        plan,
        operation=DEACTIVATE_PAYMENT_METHOD_FIELD,
        fingerprint=fingerprint,
        result_id=payment_method_id,
        load_result=load_payment,
        result_payload=build_result,
    )
    if not isinstance(committed, str):
        _drain_payment_qr_ledger(unit_id, payment_method_id)
        return dict(committed)
    result = build_result()
    # A deactivated method keeps its QR reference, and it keeps whatever deletion
    # an earlier QR write could not finish. Deactivation is a write on this method
    # like any other, so it is a chance to pay that debt.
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
    """The one bucket every QR image lives in (no CloudFront exposure)."""
    return str(get_required_env("EXPORTS_BUCKET"))


def _require_payment_method_row(unit_id: str, payment_method_id: str) -> Dict[str, Any]:
    """The Unit's stored custom method, or NOT_FOUND.

    A built-in id resolves to no row here, which is why every QR path refuses it
    before this call: the built-ins have nowhere to carry a QR reference.
    """
    row = unit_payment_models.find_payment_by_id(unit_id, payment_method_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit payment method not found")
    return dict(row)


def _stored_qr_key(row: Mapping[str, Any]) -> Optional[str]:
    """The QR object a stored method points at, or None."""
    stored = row.get("qrCodeS3Key")
    return str(stored) if isinstance(stored, str) and stored else None


def _qr_upload_payload(s3_key: str) -> Dict[str, Any]:
    """The pre-signed POST for one already-minted Unit QR key.

    The fresh issue and the replay both go through here, so a retry hands back
    credentials for the SAME object name the first attempt minted rather than
    minting a second orphan in the bucket. The key itself carries the Unit and
    method it belongs to, so nothing else has to be re-derived to sign it.
    """
    return dict(qr_objects.presigned_qr_upload(_exports_bucket(), s3_key, qr_objects.content_type_for_qr_key(s3_key)))


def _signed_once(signed: Dict[str, Any]) -> Callable[[str], Dict[str, Any]]:
    """One signer per request, so the marker and the response carry the SAME credentials.

    Signing is not a pure read: each call mints a fresh signature. Answering the
    stored result and the response from different signatures would make a replay
    of this request hand back a POST that no attempt ever used, and the caller
    would upload bytes to a key the marker never named.
    """

    def sign(s3_key: str) -> Dict[str, Any]:
        if not signed:
            signed.update(_qr_upload_payload(s3_key))
        return dict(signed)

    return sign


def _request_unit_payment_qr_upload(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Mint one scoped upload target for a Unit payment method's QR image.

    Nothing is written but the marker: the object does not exist yet, and the
    reference on the row is what the confirm mutation moves. The key carries the
    Unit id, the paymentMethodId, and the SHA-256 the browser declares for the
    bytes it is about to POST, so a key that arrives later on confirm is checkable
    both against the method it claims to belong to and against the bytes it
    claims to hold, and the execution role's single S3 grant stays scoped to the
    Unit QR prefix.
    """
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
    committed = runner.execute(
        keys,
        plan,
        operation=REQUEST_PAYMENT_QR_FIELD,
        fingerprint=fingerprint,
        result_id=s3_key,
        load_result=lambda stored: sign(str(stored)),
        result_payload=lambda: sign(s3_key),
    )
    if not isinstance(committed, str):
        # A concurrent identical request finished between this handler's replay
        # check and the transaction, and the runner replayed its credentials.
        # Signing a second key here would answer the same idempotencyKey twice
        # with two different upload targets, and only one of them is named by a
        # marker that any confirm can satisfy.
        return dict(committed)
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
    """The one conditional Update that moves or clears the QR reference.

    ``expectedVersion`` and ``paymentMethodId`` both ride in the condition, so a
    confirm or delete that read a stale revision cannot displace an image another
    admin attached in the meantime — which is also what keeps a replacement from
    deleting the wrong object, and stops a stale request from re-attaching a
    method that is no longer the one it read.

    The cleanup ledger for the objects this write retires is written by the SAME
    action, atomically with the reference swap. Nothing else can hold that work:
    a post-commit S3 delete that fails has to leave a record behind, and a record
    written after the swap commits is a record a crash can lose.
    """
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
        # The row's own key pair, never a rebuilt one: the sort key is the
        # normalized name as it was stored, and re-deriving it here could address
        # a different row than the one whose version this condition checks.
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
    """QR objects an earlier write retired but could not delete."""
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
    """What this write owes S3: what it just retired, plus what an earlier one owed.

    Two exclusions. The object that is current after the write is never in the
    list — that is what stops a key still sitting in the retry ledger from taking
    down the image a reader can still see, even when a competing confirm put that
    same key back on the row. And a key outside this method's own prefix is never
    in it either: an object under another Unit, another method, or the legacy
    account scheme is somebody else's bytes, and owing their deletion would let a
    later write reach across tenants.
    """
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
    """Delete what the committed write's ledger owes, and clear it once paid (4.1.2).

    The ledger rode in the SAME transaction as the reference swap, so a delete S3
    refused is already recorded on the row before this function runs, and the next
    write on this method retries it: a bucket no sweeper walks only stays clean if
    the row that made the orphan remembers it. Clearing after the deletes succeed
    is what keeps the ledger from growing forever, and it is safe in both
    directions — crash before the clear and the next write deletes already-gone
    objects (S3 DeleteObject is idempotent), lose the clear to a concurrent write
    and that write carried the ledger forward itself.

    ``cleared_version`` is the revision the clear is valid at. A write that just
    bumped the row leaves its own version as the answer, which is one past the row
    this handler read; a drain that changed nothing clears at the version the row
    already has.
    """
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
    """Retry the QR deletions this method still owes, from whatever the row says now.

    A cleanup list written by a failed S3 delete has to be retryable by something
    other than another QR edit: the admin who replaced an image and then renamed or
    deactivated the method is done with QRs, and the orphan would live forever in a
    bucket nothing sweeps. Reading the row here rather than carrying a list through
    also means the drain can never delete an object a later write made current — the
    ledger that names it is gone by then — and it re-checks the prefix rule, so a
    key belonging to another tenant is still never deleted.

    The current image is excluded explicitly as well: it is what a reader can still
    see, and no cleanup list is ever permission to remove it. A method with no row
    is not a fault here — this runs after another request's answer was replayed, so
    raising would turn a committed write into an error — and it owes nothing to the
    bucket either, because the row was the only thing that could name a debt.
    """
    row = unit_payment_models.find_payment_by_id(unit_id, payment_method_id) or {}
    owed = _retired_qr_keys(row, unit_id, payment_method_id, keep=_stored_qr_key(row))
    if not owed:
        return
    _retire_qr_objects(row, unit_id, payment_method_id, owed, cleared_version=int(row["version"]))


def _clear_qr_purge_ledger(row: Mapping[str, Any], *, payment_method_id: str, version: int) -> None:
    """Drop a cleanup ledger this write drained to nothing.

    Same guard as :func:`_version_and_owner_condition`, written in the native
    types the table-resource client takes rather than the wire types the
    transaction plan carries: this is a follow-up write of its own, and the two
    encodings are not interchangeable. Conditioning it on the revision this write
    produced is what makes losing the race harmless — the write that moved the row
    past it carried the ledger forward itself.
    """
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
        # Either another write owns the row now — it carried the ledger forward,
        # so nothing is lost — or the record of a debt already paid lingers. Both
        # end the same way: the next write retries the deletes, which is free.
        get_logger(__name__).warning("QR cleanup ledger could not be cleared", error=str(exc))


def _publish_confirmed_qr(
    unit_id: str, payment_method_id: str, s3_key: str, row: Mapping[str, Any]
) -> tuple[str, List[str]]:
    """Prove the uploaded bytes and publish them under this method's next attachment key.

    Three refusals happen here, before a byte is copied anywhere. The key must be
    one of THIS method's upload targets, which is what makes an attachment key
    impossible to attach a second time — a retired image cannot come back, and no
    caller can hand back an object the server published. The key must not sit in
    the row's cleanup ledger: that list is a queue of objects being destroyed, and
    building an attachment from one would race the delete that is already owed on
    it. And the object's bytes must be the image the key's extension claims and the
    digest its name declares.

    Only then is the object that passed written a second time, under a name no
    pre-signed POST ever handed out, so what the row is about to reference cannot
    move under a reader.

    Returns:
        ``(attachment_key, retired_keys)`` — what to reference, and what this write
        retires: the image it displaces, what an earlier write still owed, and the
        upload target the browser wrote to.

    Raises:
        AppError: FORBIDDEN for a key that is not this method's upload target,
            CONFLICT for one already being retired, and whatever the object
            validation reports for a missing, unreadable, or bad upload.
    """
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
    """Attach an uploaded QR image to a Unit payment method (4.1.2).

    The upload is proved first — this method's own upload target, not a retired
    object, the image its key claims, the bytes its digest declares — and only then
    published under a fresh attachment key the browser never saw. That is what makes
    the stored reference immutable: no pre-signed POST names the object a row
    references, so a later upload cannot change the image an admin displays. Then the
    versioned, identity-conditioned reference swap commits, and the objects this
    write retired — the image it displaced, anything an earlier write still owed, and
    the browser's upload target — are removed after it.

    A refusal from that proof is the one place the confirm path can answer a caller
    whose own request already succeeded, because the object it is refusing may be
    gone for exactly that reason. So the refusal is the fallback, as it is for the
    other six mutations: :func:`_refuse_unless_committed` looks at the marker once
    more and returns the committed result when this identical request is what
    published the attachment and retired the upload the attempt is now missing.
    """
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
        # The upload this attempt cannot prove may be missing, or already queued for
        # removal, because this very request already confirmed it: the twin that won
        # published the attachment and retired the browser's upload target in the
        # same commit. Refusing here would tell a caller their write failed while the
        # image they attached is on the method, and every retry would fail the same
        # way, because the object it wants is never coming back.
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
        committed = runner.execute(
            keys,
            plan,
            operation=CONFIRM_PAYMENT_QR_FIELD,
            fingerprint=fingerprint,
            result_id=payment_method_id,
            load_result=load_payment,
            result_payload=build_result,
        )
    except AppError:
        # Nothing committed, so the attachment this attempt published is an orphan
        # with no row and no ledger that names it. This is the only place it can be
        # removed: the bucket has no sweeper, and the upload target that would
        # otherwise have led to it is retired by the write that won.
        qr_objects.delete_qr_object(_exports_bucket(), attachment_key)
        raise
    if not isinstance(committed, str):
        # A concurrent identical request committed first, so the reference swap
        # and its cleanup ledger belong to that attempt, and the attachment this
        # attempt published is an orphan the winner's ledger cannot name.
        qr_objects.delete_qr_object(_exports_bucket(), attachment_key)
        _drain_payment_qr_ledger(unit_id, payment_method_id)
        return dict(committed)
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
    """Remove a Unit payment method's QR reference and its object (4.1.2).

    The DynamoDB removal commits first, because the reference is the only handle
    on the object: clearing it and then failing the delete leaves an orphan,
    while deleting first and failing the versioned write would leave the row
    naming an object that is gone. Sale history is untouched either way -- no
    sale row is read or written here, and every snapshot carries its own copy of
    the name it was sold under.
    """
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
        # The delete this key already performed may have owed an S3 delete it could
        # not finish, and that debt is still on the row. An identical retry is the
        # caller's next attempt, so it pays it rather than returning early.
        _drain_payment_qr_ledger(unit_id, payment_method_id)
        return replayed
    refuse = _refuse_unless_committed(runner, keys, fingerprint, DELETE_PAYMENT_QR_FIELD, load_payment)

    _refuse_builtin_mutation(payment_method_id, "have a QR image removed")
    row = _require_payment_method_row(unit_id, payment_method_id)
    stored = _stored_qr_key(row)
    if stored is None:
        # No reference is the honest answer for a method that never had an image,
        # but not for a retry whose own first attempt is what removed it: that one
        # replays with the delete it still owes.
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
    committed = runner.execute(
        keys,
        plan,
        operation=DELETE_PAYMENT_QR_FIELD,
        fingerprint=fingerprint,
        result_id=payment_method_id,
        load_result=load_payment,
        result_payload=build_result,
    )
    if not isinstance(committed, str):
        _drain_payment_qr_ledger(unit_id, payment_method_id)
        return dict(committed)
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
    """Sign a short-lived GET for one Unit method's QR image, and nothing else.

    The key is read from the row -- never from the caller -- so this field cannot
    be pointed at another tenant's object, and a stored key that is not a
    well-formed object under the method's own prefix is not signed either. This
    is the only pre-signed URL Show & Sell issues, and only so a browser can
    embed the image an admin uploaded; it is never a report download, which is
    why it expires.
    """
    unit_id = _query_argument(event, "unitId")
    payment_method_id = _query_argument(event, "paymentMethodId")
    _require_active_admin(caller_id, unit_id)
    row = _require_payment_method_row(unit_id, payment_method_id)
    stored = _stored_qr_key(row)
    if stored is None or not unit_payment_models.unit_qr_attachment_key_is_mine(stored, unit_id, payment_method_id):
        # The stored reference is the only handle on the object, and it is signed
        # only if it is the attachment this server published from validated bytes.
        # An upload target still sitting on a row would be an image a browser could
        # overwrite with the same credentials, so it is served never.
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
    """Route one AppSync request to the resolver that owns ``info.fieldName``."""
    return route_unit_event(event, _RESOLVERS)
