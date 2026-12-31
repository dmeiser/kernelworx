"""Unit payment-method Lambda handlers (Show & Sell slice 2).

The unit-operations Lambda routes the six payment-method fields here; every
write rides a transactional unit-of-work with an idempotency marker, and every
S3 key stays inside the ``payment-qr-codes/units/`` prefix the role grants.
"""

import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from botocore.exceptions import ClientError

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from domain.units import (
        MAX_UNIT_QR_BYTES,
        build_unit_qr_attachment_key,
        build_unit_qr_upload_key,
        is_valid_unit_qr_attachment_key,
        is_valid_unit_qr_upload_key,
        validate_idempotency_key,
        validate_unit_payment_method_upsert,
        validate_unit_qr_upload_request,
        verify_qr_magic_bytes,
        verify_sha256,
    )
    from storage.uow import (
        TransactUnitOfWork,
        check_idempotency_replay,
        compute_request_fingerprint,
        version_condition,
    )
    from utils.appsync_types import require_str
    from utils.auth import require_profile_access
    from utils.boto import get_s3_client
    from utils.dynamodb import get_required_env, tables
    from utils.errors import AppError, ErrorCode
    from utils.ids import ensure_account_id, ensure_campaign_id
    from utils.logging import get_logger
    from utils.unit_auth import require_unit_admin
except ModuleNotFoundError:  # pragma: no cover
    from ..domain.units import (
        MAX_UNIT_QR_BYTES,
        build_unit_qr_attachment_key,
        build_unit_qr_upload_key,
        is_valid_unit_qr_attachment_key,
        is_valid_unit_qr_upload_key,
        validate_idempotency_key,
        validate_unit_payment_method_upsert,
        validate_unit_qr_upload_request,
        verify_qr_magic_bytes,
        verify_sha256,
    )
    from ..storage.uow import (
        TransactUnitOfWork,
        check_idempotency_replay,
        compute_request_fingerprint,
        version_condition,
    )
    from ..utils.appsync_types import require_str
    from ..utils.auth import require_profile_access
    from ..utils.boto import get_s3_client
    from ..utils.dynamodb import get_required_env, tables
    from ..utils.errors import AppError, ErrorCode
    from ..utils.ids import ensure_account_id, ensure_campaign_id
    from ..utils.logging import get_logger
    from ..utils.unit_auth import require_unit_admin

logger = get_logger(__name__)

# Short-lived pre-signed GET URLs; missing objects can surface as 403/AccessDenied.
_QR_URL_TTL_SECONDS = 3600
_MISSING_OBJECT_CODES = frozenset({"404", "NoSuchKey", "403", "AccessDenied"})
_CONTENT_TYPE_BY_EXT = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}
# The join-guard and unit-metadata key spellings (unit_campaign_ops owns the
# canonical constants but imports this module, so they cannot be shared).
_JOIN_GUARD_PREFIX, _GUARD_SK = "CAMPAIGN_JOIN#", "GUARD"
_UNIT_PK_PREFIX, _METADATA_SK = "UNIT#", "METADATA"


def _db_caller(caller_id: str) -> str:
    """The ACCOUNT#-prefixed caller id (the router already rejected blanks)."""
    db_caller: Optional[str] = ensure_account_id(caller_id)
    assert db_caller is not None  # pragma: no cover — router guards blanks
    return db_caller


def _clean_text(arguments: Dict[str, Any], name: str) -> str:
    """A required, non-blank text argument, trimmed."""
    cleaned: str = require_str(arguments, name).strip()
    if not cleaned:
        raise AppError(ErrorCode.INVALID_INPUT, f"Argument '{name}' must not be blank")
    return cleaned


def _expected_unit_version(arguments: Dict[str, Any]) -> int:
    """The caller-read unit version guarding an optimistic-lock write."""
    value = arguments.get("expectedUnitVersion")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise AppError(ErrorCode.INVALID_INPUT, "expectedUnitVersion must be a non-negative integer")
    return value


def _check_payment_replay(
    db_caller: str, operation: str, arguments: Dict[str, Any]
) -> Tuple[str, str, Optional[Dict[str, Any]]]:
    """Validate the idempotency key; return (key, fingerprint, replay-or-None)."""
    idem_key = validate_idempotency_key(arguments.get("idempotencyKey"))
    fingerprint = compute_request_fingerprint(arguments)
    replay: Optional[Dict[str, Any]] = check_idempotency_replay(
        tables.units, actor_id=db_caller, operation=operation, scope=idem_key, request_fingerprint=fingerprint
    )
    return idem_key, fingerprint, replay


def _validate_upload_key(upload_key: str, unit_id: str, method_id: str) -> None:
    """The staged key must bind to this unit's method; a foreign units/ key is refused."""
    if is_valid_unit_qr_upload_key(upload_key, unit_id, method_id):
        return
    if upload_key.startswith("payment-qr-codes/units/"):
        raise AppError(ErrorCode.FORBIDDEN, "Upload S3 key does not belong to this unit payment method")
    raise AppError(ErrorCode.INVALID_INPUT, "Invalid upload S3 key")


def _presigned_get_url(s3_key: str) -> str:
    """A short-lived pre-signed GET URL for one stored QR attachment key."""
    bucket = get_required_env("EXPORTS_BUCKET")
    url: str = get_s3_client().generate_presigned_url(
        "get_object", Params={"Bucket": bucket, "Key": s3_key}, ExpiresIn=_QR_URL_TTL_SECONDS
    )
    return url


def _method_view(method: Dict[str, Any], unit_id: str) -> Dict[str, Any]:
    """The public UnitPaymentMethod projection of one stored method."""
    qr_key = method.get("qrCodeS3Key")
    method_id = str(method.get("paymentMethodId", ""))
    has_qr = bool(qr_key) and is_valid_unit_qr_attachment_key(str(qr_key), unit_id, method_id)
    return {
        "paymentMethodId": method.get("paymentMethodId"),
        "displayName": method.get("displayName"),
        "isBuiltIn": method.get("isBuiltIn", False),
        "isActive": method.get("isActive", False),
        "hasQrCode": has_qr,
        "qrCodeUrl": _presigned_get_url(str(qr_key)) if has_qr else None,
        "version": method.get("version", 0),
        "createdAt": method.get("createdAt"),
        "updatedAt": method.get("updatedAt"),
    }


def _refresh_replay_qr(replay: Dict[str, Any], metadata: Dict[str, Any], unit_id: str) -> Dict[str, Any]:
    """Re-mint a replayed QR view's URL from current metadata; a cached URL can expire."""
    if replay.get("hasQrCode"):
        for method in metadata.get("paymentMethods", []):
            if method.get("paymentMethodId") == replay.get("paymentMethodId"):
                return {**replay, "qrCodeUrl": _method_view(method, unit_id)["qrCodeUrl"]}
    return replay


def _require_custom_method(metadata: Dict[str, Any], payment_method_id: str) -> Dict[str, Any]:
    """The stored custom payment method with this id; built-ins are refused."""
    for method in metadata.get("paymentMethods", []):
        if method.get("paymentMethodId") == payment_method_id:
            if method.get("isBuiltIn"):
                raise AppError(ErrorCode.INVALID_INPUT, "Built-in payment methods cannot be modified")
            return dict(method)
    raise AppError(ErrorCode.NOT_FOUND, "Payment method not found")


def _replace_method(methods: List[Dict[str, Any]], method_id: str, updated: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The stored list with the target method replaced by its updated entry."""
    return [updated if item.get("paymentMethodId") == method_id else item for item in methods]


def _stamp_updated(method: Dict[str, Any], qr_key: Optional[str], pending: List[str], db_caller: str) -> Dict[str, Any]:
    """The stored method with a new QR state, bumped version, and queued cleanup keys."""
    return {
        **method,
        "qrCodeS3Key": qr_key,
        "hasQrCode": bool(qr_key),
        "version": int(method.get("version", 0)) + 1,
        "pendingCleanupS3Keys": pending,
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "updatedByAccountId": db_caller,
    }


def _drain_pending_cleanup(method: Dict[str, Any], bucket: str, s3_client: Any) -> List[str]:
    """Best-effort delete of a method's queued S3 cleanup objects; returns the keys that failed."""
    failed: List[str] = []
    for key in method.get("pendingCleanupS3Keys", []):
        try:
            s3_client.delete_object(Bucket=bucket, Key=str(key))
        except Exception:  # noqa: BLE001 — cleanup never fails the mutation
            logger.warning("Failed to clean up replaced QR object", s3_key=str(key))
            failed.append(str(key))
    return failed


def _best_effort_delete(s3_client: Any, bucket: str, key: str) -> None:
    """Best-effort delete of one orphaned S3 object; cleanup never fails the mutation."""
    try:
        s3_client.delete_object(Bucket=bucket, Key=key)
    except Exception:  # noqa: BLE001 — cleanup never fails the mutation
        logger.warning("Failed to clean up QR object", s3_key=key)


def _download_upload(upload_key: str) -> bytes:
    """The staged upload's bytes; a missing object is NOT_FOUND."""
    bucket = get_required_env("EXPORTS_BUCKET")
    try:
        response: Dict[str, Any] = get_s3_client().get_object(Bucket=bucket, Key=upload_key)
    except ClientError as error:
        if str(error.response.get("Error", {}).get("Code", "")) in _MISSING_OBJECT_CODES:
            raise AppError(ErrorCode.NOT_FOUND, "Upload not found. Please upload the file first.") from error
        raise
    body: bytes = response["Body"].read()
    return body


def _verify_upload(data: bytes, upload_key: str, expected_sha: str) -> None:
    """Size, magic-bytes, and digest checks on the staged upload."""
    if not 1 <= len(data) <= MAX_UNIT_QR_BYTES:
        raise AppError(ErrorCode.INVALID_INPUT, "QR file size is outside the allowed range")
    if not verify_qr_magic_bytes(data, upload_key.rsplit(".", 1)[-1]):
        raise AppError(ErrorCode.INVALID_INPUT, "Uploaded file does not match its format")
    if not verify_sha256(data, expected_sha):
        raise AppError(ErrorCode.INVALID_INPUT, "Uploaded file does not match the declared digest")


def _commit_methods_update(
    unit_id: str,
    db_caller: str,
    operation: str,
    scope: str,
    fingerprint: str,
    expected_version: int,
    methods: List[Dict[str, Any]],
    result: Dict[str, Any],
) -> None:
    """Version-guarded paymentMethods rewrite plus the idempotency marker."""
    now_iso = datetime.now(timezone.utc).isoformat()
    condition, names, values = version_condition(expected_version)
    unit = TransactUnitOfWork()
    unit.update(
        tables.units.table_name,
        {"pk": f"{_UNIT_PK_PREFIX}{unit_id}", "sk": _METADATA_SK},
        "SET paymentMethods = :methods, updatedAt = :updatedAt, #v = #v + :one",
        condition=condition,
        expr_names=names,
        expr_values={":methods": methods, ":updatedAt": now_iso, ":one": 1, **values},
    )
    unit.add_idempotency_marker(
        tables.units.table_name,
        actor_id=db_caller,
        operation=operation,
        scope=scope,
        request_fingerprint=fingerprint,
        result_id=str(result.get("paymentMethodId", "")),
        result_payload=result,
    )
    unit.commit()


def upsert_unit_payment_method(arguments: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Create or update one custom payment method on the caller's unit."""
    unit_id = _clean_text(arguments, "unitId")
    metadata = require_unit_admin(unit_id, caller_id)
    db_caller = _db_caller(caller_id)
    raw_method_id = arguments.get("paymentMethodId")
    method_id: Optional[str] = raw_method_id if isinstance(raw_method_id, str) else None
    operation = "upsertUnitPaymentMethod"
    idem_key, fingerprint, replay = _check_payment_replay(db_caller, operation, arguments)
    if replay is not None:
        return _refresh_replay_qr(replay, metadata, unit_id)
    expected_version = _expected_unit_version(arguments)
    now_iso = datetime.now(timezone.utc).isoformat()
    methods, entry = validate_unit_payment_method_upsert(
        list(metadata.get("paymentMethods", [])),
        payment_method_id=method_id,
        display_name=arguments.get("displayName"),
        is_active=arguments.get("isActive"),
        actor_account_id=db_caller,
        now_iso=now_iso,
    )
    result = _method_view(entry, unit_id)
    _commit_methods_update(unit_id, db_caller, operation, idem_key, fingerprint, expected_version, methods, result)
    _drain_pending_cleanup(entry, get_required_env("EXPORTS_BUCKET"), get_s3_client())
    return result


def request_unit_payment_method_qr_upload(arguments: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Pre-signed S3 POST credentials for one custom method's QR upload."""
    unit_id = _clean_text(arguments, "unitId")
    metadata = require_unit_admin(unit_id, caller_id)
    method_id = _clean_text(arguments, "paymentMethodId")
    _require_custom_method(metadata, method_id)
    validate_idempotency_key(arguments.get("idempotencyKey"))
    content_type = _clean_text(arguments, "contentType")
    ext, sha256_hex = validate_unit_qr_upload_request(
        content_type, _clean_text(arguments, "sha256Hex"), arguments.get("fileSizeBytes")
    )
    upload_key = build_unit_qr_upload_key(unit_id, method_id, sha256_hex, ext, str(uuid.uuid4()))
    presigned = get_s3_client().generate_presigned_post(
        Bucket=get_required_env("EXPORTS_BUCKET"),
        Key=upload_key,
        Fields={"Content-Type": content_type},
        Conditions=[["content-length-range", 1, MAX_UNIT_QR_BYTES], ["eq", "$Content-Type", content_type]],
        ExpiresIn=900,
    )
    return {
        "uploadUrl": presigned["url"],
        "fields": presigned["fields"],
        "s3Key": upload_key,
        "paymentMethodId": method_id,
    }


def confirm_unit_payment_method_qr_upload(arguments: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Verify an uploaded QR object and point the method at its attachment copy."""
    unit_id = _clean_text(arguments, "unitId")
    metadata = require_unit_admin(unit_id, caller_id)
    db_caller = _db_caller(caller_id)
    method_id = _clean_text(arguments, "paymentMethodId")
    method = _require_custom_method(metadata, method_id)
    operation = "confirmUnitPaymentMethodQrUpload"
    idem_key, fingerprint, replay = _check_payment_replay(db_caller, operation, arguments)
    if replay is not None:
        return _refresh_replay_qr(replay, metadata, unit_id)
    upload_key = _clean_text(arguments, "uploadS3Key")
    _validate_upload_key(upload_key, unit_id, method_id)
    expected_sha = _clean_text(arguments, "expectedSha256Hex")
    expected_version = _expected_unit_version(arguments)
    data = _download_upload(upload_key)
    ext = upload_key.rsplit(".", 1)[-1]
    bucket = get_required_env("EXPORTS_BUCKET")
    s3_client = get_s3_client()
    try:
        _verify_upload(data, upload_key, expected_sha)
    except Exception:  # noqa: BLE001
        _best_effort_delete(s3_client, bucket, upload_key)
        raise
    attachment_key = build_unit_qr_attachment_key(unit_id, method_id, expected_sha.lower(), ext, str(uuid.uuid4()))
    s3_client.put_object(Bucket=bucket, Key=attachment_key, Body=data, ContentType=_CONTENT_TYPE_BY_EXT[ext])
    pending = _drain_pending_cleanup(method, bucket, s3_client)
    pending += [str(method["qrCodeS3Key"])] if method.get("qrCodeS3Key") else []
    pending.append(upload_key)
    updated = _stamp_updated(method, attachment_key, pending, db_caller)
    methods = _replace_method(metadata.get("paymentMethods", []), method_id, updated)
    result = _method_view(updated, unit_id)
    try:
        _commit_methods_update(unit_id, db_caller, operation, idem_key, fingerprint, expected_version, methods, result)
    except Exception:  # noqa: BLE001
        _best_effort_delete(s3_client, bucket, attachment_key)
        raise
    _drain_pending_cleanup(updated, bucket, s3_client)
    return result


def delete_unit_payment_method_qr_code(arguments: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Clear a method's stored QR key, queueing the object for cleanup."""
    unit_id = _clean_text(arguments, "unitId")
    metadata = require_unit_admin(unit_id, caller_id)
    db_caller = _db_caller(caller_id)
    method_id = _clean_text(arguments, "paymentMethodId")
    operation = "deleteUnitPaymentMethodQrCode"
    idem_key, fingerprint, replay = _check_payment_replay(db_caller, operation, arguments)
    if replay is not None:
        return _refresh_replay_qr(replay, metadata, unit_id)
    method = _require_custom_method(metadata, method_id)
    expected_version = _expected_unit_version(arguments)
    bucket = get_required_env("EXPORTS_BUCKET")
    s3_client = get_s3_client()
    pending = _drain_pending_cleanup(method, bucket, s3_client)
    pending += [str(method["qrCodeS3Key"])] if method.get("qrCodeS3Key") else []
    updated = _stamp_updated(method, None, pending, db_caller)
    methods = _replace_method(metadata.get("paymentMethods", []), method_id, updated)
    result = _method_view(updated, unit_id)
    _commit_methods_update(unit_id, db_caller, operation, idem_key, fingerprint, expected_version, methods, result)
    _drain_pending_cleanup(updated, bucket, s3_client)
    return result


def unit_payment_method_qr_download_url(arguments: Dict[str, Any], caller_id: str) -> Optional[str]:
    """A pre-signed GET URL for a method's QR attachment, when it has one."""
    unit_id = _clean_text(arguments, "unitId")
    metadata = require_unit_admin(unit_id, caller_id)
    method_id = _clean_text(arguments, "paymentMethodId")
    method = _require_custom_method(metadata, method_id)
    qr_key = method.get("qrCodeS3Key")
    if qr_key and is_valid_unit_qr_attachment_key(str(qr_key), unit_id, method_id):
        return _presigned_get_url(str(qr_key))
    return None


def _seller_campaign_row(db_campaign_id: str) -> Dict[str, Any]:
    """The seller campaign row behind one campaign id; missing is NOT_FOUND."""
    response = tables.campaigns.query(
        IndexName="campaignId-index",
        KeyConditionExpression="campaignId = :cid",
        ExpressionAttributeValues={":cid": db_campaign_id},
        Limit=1,
    )
    items: List[Dict[str, Any]] = response.get("Items", [])
    if not items:
        raise AppError(ErrorCode.NOT_FOUND, "Campaign not found")
    return items[0]


def _joined_unit_id(db_campaign_id: str) -> str:
    """The unit id the seller campaign is actively joined to; unjoined is NOT_FOUND.

    The join guard's ``activeUnitCampaignId`` carries the ``UC#<unitId>#<uuid>``
    spelling this Lambda's own join path writes; the three-part shape check
    mirrors ``unit_campaign_ops._split_unit_campaign_id``, which cannot be
    imported here because that module imports this one.
    """
    key = {"pk": f"{_JOIN_GUARD_PREFIX}{db_campaign_id}", "sk": _GUARD_SK}
    guard: Optional[Dict[str, Any]] = tables.units.get_item(Key=key, ConsistentRead=True).get("Item")
    uc_id = str((guard or {}).get("activeUnitCampaignId", ""))
    if not uc_id:
        raise AppError(ErrorCode.NOT_FOUND, "Campaign is not joined to a unit campaign")
    parts = uc_id.split("#")
    if len(parts) != 3 or parts[0] != "UC":
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid unit campaign id")
    return parts[1]


def _unit_metadata_strongly(unit_id: str) -> Dict[str, Any]:
    """The hosting unit's METADATA row; missing is NOT_FOUND."""
    key = {"pk": f"{_UNIT_PK_PREFIX}{unit_id}", "sk": _METADATA_SK}
    metadata: Optional[Dict[str, Any]] = tables.units.get_item(Key=key, ConsistentRead=True).get("Item")
    if metadata is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit not found")
    return metadata


def participant_payment_method_qr_download_url(arguments: Dict[str, Any], caller_id: str) -> Optional[str]:
    """A pre-signed GET URL for one ACTIVE method's QR, scoped to a joined scout.

    The caller proves READ access to the seller campaign's profile -- the same
    boundary ``scoutCampaignOpportunities`` enforces -- and the campaign must
    be actively joined to the unit. Only a custom, ACTIVE method with a valid
    attachment key yields a URL; an inactive/archived method, a missing QR, or
    a foreign-section key answer None, never a URL.
    """
    db_campaign_id = ensure_campaign_id(_clean_text(arguments, "campaignId"))
    assert db_campaign_id is not None  # pragma: no cover
    method_id = _clean_text(arguments, "paymentMethodId")
    campaign_row = _seller_campaign_row(db_campaign_id)
    require_profile_access(caller_id, str(campaign_row.get("profileId", "")), "READ")
    unit_id = _joined_unit_id(db_campaign_id)
    method = _require_custom_method(_unit_metadata_strongly(unit_id), method_id)
    if not method.get("isActive", False):
        return None
    qr_key = method.get("qrCodeS3Key")
    if qr_key and is_valid_unit_qr_attachment_key(str(qr_key), unit_id, method_id):
        return _presigned_get_url(str(qr_key))
    return None


PAYMENT_FIELD_HANDLERS: Dict[str, Callable[[Dict[str, Any], str], Any]] = {
    "upsertUnitPaymentMethod": upsert_unit_payment_method,
    "requestUnitPaymentMethodQrUpload": request_unit_payment_method_qr_upload,
    "confirmUnitPaymentMethodQrUpload": confirm_unit_payment_method_qr_upload,
    "deleteUnitPaymentMethodQrCode": delete_unit_payment_method_qr_code,
    "unitPaymentMethodQrDownloadUrl": unit_payment_method_qr_download_url,
    "participantPaymentMethodQrDownloadUrl": participant_payment_method_qr_download_url,
}
