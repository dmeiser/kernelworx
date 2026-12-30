from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

from botocore.exceptions import ClientError

if TYPE_CHECKING:  # pragma: no cover
    from src.domain import units as ud
    from src.storage.uow import TransactUnitOfWork, expected_version_condition
    from src.utils.boto import get_s3_client
    from src.utils.dynamodb import get_required_env, tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, json_response
    from src.utils.ids import strip_prefix
    from src.utils.logging import get_logger
    from src.utils.unit_auth import verify_unit_admin
else:  # pragma: no cover
    try:
        from domain import units as ud
        from storage.uow import TransactUnitOfWork, expected_version_condition
        from utils.boto import get_s3_client
        from utils.dynamodb import get_required_env, tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, json_response
        from utils.ids import strip_prefix
        from utils.logging import get_logger
        from utils.unit_auth import verify_unit_admin
    except ModuleNotFoundError:
        from ..domain import units as ud
        from ..storage.uow import TransactUnitOfWork, expected_version_condition
        from ..utils.boto import get_s3_client
        from ..utils.dynamodb import get_required_env, tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, json_response
        from ..utils.ids import strip_prefix
        from ..utils.logging import get_logger
        from ..utils.unit_auth import verify_unit_admin

logger = get_logger(__name__)
_PRESIGN_GET_EXPIRY_SECONDS = 900
_PRESIGN_POST_EXPIRY_SECONDS = 300
_NOT_FOUND_S3_CODES = frozenset({"NoSuchKey", "404", "NotFound"})
_QR_SIZE_ERROR = "QR code image size must be between 1 byte and 5MB"


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def require_dict_body(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Request body must be a JSON object")
    return body


def require_positive_int(value: Any, label: str) -> int:
    # bool subclasses int in Python, so reject it explicitly.
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be a positive integer")
    return value


def get_unit_item(pk: str, sk: str) -> dict[str, Any] | None:
    item = tables.units.get_item(Key={"pk": pk, "sk": sk}, ConsistentRead=True).get("Item")
    return cast(dict[str, Any], dict(item)) if isinstance(item, Mapping) else None


def _custom_methods(meta: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [dict(item) for item in cast(list[Mapping[str, Any]], meta.get("paymentMethods") or [])]


def _sign_attachment_url(unit_pk: str, method_id: str, stored_key: Any, *, sign_qr: bool) -> str | None:
    prefix = f"payment-qr-codes/units/{strip_prefix(unit_pk)}/{method_id}/attachments/"
    if not sign_qr or not isinstance(stored_key, str) or not stored_key.startswith(prefix):
        return None
    return get_s3_client().generate_presigned_url(
        "get_object",
        Params={"Bucket": get_required_env("EXPORTS_BUCKET"), "Key": stored_key},
        ExpiresIn=_PRESIGN_GET_EXPIRY_SECONDS,
    )


def format_custom_payment_method(unit_pk: str, entry: Mapping[str, Any], *, sign_qr: bool = True) -> dict[str, Any]:
    method_id = str(entry["paymentMethodId"])
    is_active = entry.get("isActive", True) is not False
    return {
        "paymentMethodId": method_id,
        "displayName": str(entry["displayName"]),
        "isBuiltIn": False,
        "isActive": is_active,
        "qrCodeUrl": _sign_attachment_url(unit_pk, method_id, entry.get("qrCodeS3Key"), sign_qr=sign_qr and is_active),
        "version": int(entry.get("version", 1)),
    }


def format_unit_payment_methods(meta: Mapping[str, Any], *, sign_qr: bool = True) -> list[dict[str, Any]]:
    unit_pk = str(meta["unitId"])
    builtins = [
        {
            "paymentMethodId": f"builtin:{n.lower()}",
            "displayName": n,
            "isBuiltIn": True,
            "isActive": True,
            "qrCodeUrl": None,
            "version": 0,
        }
        for n in ud.BUILTIN_UNIT_PAYMENT_METHODS
    ]
    custom = sorted(
        _custom_methods(meta),
        key=lambda m: (str(m.get("normalizedName", "")).casefold(), str(m.get("paymentMethodId", ""))),
    )
    return builtins + [format_custom_payment_method(unit_pk, item, sign_qr=sign_qr) for item in custom]


def _find_method_index(methods: list[dict[str, Any]], method_id: str) -> int:
    for idx, entry in enumerate(methods):
        if entry.get("paymentMethodId") == method_id:
            return idx
    raise AppError(ErrorCode.NOT_FOUND, "Payment method not found")


def _commit_payment_methods(
    unit_pk: str,
    methods: list[dict[str, Any]],
    expected_unit_version: int,
    caller_account_id: str,
    now: str,
) -> int:
    cond_expr, cond_vals = expected_version_condition(expected_unit_version)
    next_version = expected_unit_version + 1
    uow = TransactUnitOfWork()
    uow.update(
        tables.units.table_name,
        {"pk": unit_pk, "sk": "METADATA"},
        "SET paymentMethods = :pm, version = :next_ver, updatedAt = :now, updatedByAccountId = :caller",
        condition_expression=cond_expr,
        expression_attribute_values={
            **cond_vals,
            ":pm": methods,
            ":next_ver": next_version,
            ":now": now,
            ":caller": caller_account_id,
        },
    )
    uow.commit(
        conflict_subcode="VERSION_MISMATCH",
        conflict_message="Payment method was modified concurrently — please refresh and try again",
    )
    return next_version


def _best_effort_delete(s3_client: Any, bucket: str, s3_key: str) -> bool:
    try:
        s3_client.delete_object(Bucket=bucket, Key=s3_key)
        return True
    except ClientError as exc:
        logger.warning("Best-effort S3 QR delete failed", key=s3_key, error=str(exc))
        return False


def _cleanup_pending_qr_keys(
    unit_pk: str,
    methods: list[dict[str, Any]],
    idx: int,
    pending_keys: list[str],
    expected_unit_version: int,
    caller_account_id: str,
) -> None:
    if not pending_keys:
        return
    s3_client = get_s3_client()
    bucket = get_required_env("EXPORTS_BUCKET")
    deleted = {key for key in pending_keys if _best_effort_delete(s3_client, bucket, key)}
    if not deleted:
        return
    methods[idx]["pendingCleanupS3Keys"] = [k for k in pending_keys if k not in deleted]
    try:
        _commit_payment_methods(unit_pk, methods, expected_unit_version, caller_account_id, utc_now_iso())
    except AppError as exc:
        if exc.error_code != ErrorCode.CONFLICT:
            raise


def _queue_cleanup_key(entry: dict[str, Any], old_key: Any, *, exclude_key: str | None = None) -> list[str]:
    pending = list(entry.get("pendingCleanupS3Keys") or [])
    if isinstance(old_key, str) and old_key and old_key != exclude_key and old_key not in pending:
        pending.append(old_key)
    entry["pendingCleanupS3Keys"] = pending
    return pending


def _apply_is_active_patch(
    entry: dict[str, Any], methods: list[dict[str, Any]], is_active: Any, method_id: str
) -> None:
    if not isinstance(is_active, bool):
        raise AppError(ErrorCode.INVALID_INPUT, "isActive must be a boolean")
    if entry.get("isActive", True) is False and is_active:
        active_others = sum(
            1 for m in methods if m.get("paymentMethodId") != method_id and m.get("isActive", True) is not False
        )
        if active_others >= ud.MAX_CUSTOM_PAYMENT_METHODS:
            raise AppError(
                ErrorCode.CONFLICT,
                f"Unit cannot have more than {ud.MAX_CUSTOM_PAYMENT_METHODS} active custom payment methods",
                details={"subcode": "PAYMENT_METHOD_LIMIT_REACHED"},
            )
    entry["isActive"] = is_active


def _apply_method_patch(
    entry: dict[str, Any], methods: list[dict[str, Any]], body: Mapping[str, Any], method_id: str
) -> None:
    if "displayName" not in body and "isActive" not in body:
        raise AppError(ErrorCode.INVALID_INPUT, "At least one payment method field must be provided")
    if "displayName" in body:
        display_name, normalized = ud.validate_custom_payment_method_name(
            body["displayName"], methods, exclude_id=method_id, check_active_limit=False
        )
        entry["displayName"] = display_name
        entry["normalizedName"] = normalized
    if "isActive" in body:
        _apply_is_active_patch(entry, methods, body["isActive"], method_id)


def _validate_qr_size(size: int) -> None:
    if not 1 <= size <= ud.MAX_QR_BYTES:
        raise AppError(ErrorCode.INVALID_INPUT, _QR_SIZE_ERROR)


def _fetch_qr_bytes(s3_client: Any, bucket: str, s3_key: str) -> bytes:
    try:
        obj = s3_client.get_object(Bucket=bucket, Key=s3_key)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code", "") in _NOT_FOUND_S3_CODES:
            raise AppError(ErrorCode.NOT_FOUND, "Uploaded QR image not found") from exc
        raise
    body = obj["Body"]
    try:
        content_len = obj.get("ContentLength")
        if content_len is not None:
            _validate_qr_size(int(content_len))
        data = bytes(body.read(ud.MAX_QR_BYTES + 1))
    finally:
        body.close()
    _validate_qr_size(len(data))
    return data


def _resolve_expected_qr_sha(s3_key: str, expected_sha: str | None) -> str | None:
    embedded_sha = ud.extract_unit_qr_upload_sha256(s3_key)
    if expected_sha is not None and embedded_sha is not None and expected_sha != embedded_sha:
        raise AppError(ErrorCode.INVALID_INPUT, "QR code image checksum mismatch")
    return embedded_sha or expected_sha


def _load_and_verify_qr_upload(
    s3_client: Any,
    bucket: str,
    s3_key: str,
    expected_sha: str | None,
) -> tuple[bytes, str, str, str]:
    try:
        effective_sha = _resolve_expected_qr_sha(s3_key, expected_sha)
        data = _fetch_qr_bytes(s3_client, bucket, s3_key)
        verified_mime, ext, actual_sha = ud.verify_qr_bytes(data, effective_sha)
    except AppError as exc:
        if exc.error_code == ErrorCode.INVALID_INPUT:
            _best_effort_delete(s3_client, bucket, s3_key)
        raise
    return data, verified_mime, ext, actual_sha


def list_unit_payment_methods(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    meta, _ = verify_unit_admin(req.caller_account_id, req.path_params["unitId"])
    return json_response({"paymentMethods": format_unit_payment_methods(meta, sign_qr=True)})


def create_unit_payment_method(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    meta, _ = verify_unit_admin(req.caller_account_id, req.path_params["unitId"])
    unit_pk = str(meta["unitId"])
    body = require_dict_body(req.json_body)
    raw_name = body["displayName"] if "displayName" in body else body.get("name")
    methods = _custom_methods(meta)
    display_name, normalized = ud.validate_custom_payment_method_name(raw_name, methods, check_active_limit=True)
    now = utc_now_iso()
    entry: dict[str, Any] = {
        "paymentMethodId": str(uuid.uuid4()),
        "displayName": display_name,
        "normalizedName": normalized,
        "qrCodeS3Key": None,
        "pendingCleanupS3Keys": [],
        "isActive": True,
        "version": 1,
        "createdAt": now,
        "updatedAt": now,
        "createdByAccountId": req.caller_account_id,
        "updatedByAccountId": req.caller_account_id,
    }
    methods.append(entry)
    _commit_payment_methods(unit_pk, methods, int(meta["version"]), req.caller_account_id, now)
    return json_response(format_custom_payment_method(unit_pk, entry, sign_qr=False), status_code=201)


def update_unit_payment_method(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    meta, _ = verify_unit_admin(req.caller_account_id, req.path_params["unitId"])
    unit_pk, method_id = str(meta["unitId"]), req.path_params["paymentMethodId"]
    body = require_dict_body(req.json_body)
    methods = _custom_methods(meta)
    entry = methods[_find_method_index(methods, method_id)]
    expected_ver = require_positive_int(body.get("expectedVersion"), "expectedVersion")
    if int(entry.get("version", 1)) != expected_ver:
        raise AppError(
            ErrorCode.CONFLICT, "Payment method was modified concurrently", details={"subcode": "VERSION_MISMATCH"}
        )
    _apply_method_patch(entry, methods, body, method_id)
    now = utc_now_iso()
    entry.update(version=expected_ver + 1, updatedAt=now, updatedByAccountId=req.caller_account_id)
    _commit_payment_methods(unit_pk, methods, int(meta["version"]), req.caller_account_id, now)
    return json_response(format_custom_payment_method(unit_pk, entry, sign_qr=True))


def request_unit_qr_upload(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    meta, _ = verify_unit_admin(req.caller_account_id, req.path_params["unitId"])
    unit_pk, method_id = str(meta["unitId"]), req.path_params["paymentMethodId"]
    _find_method_index(_custom_methods(meta), method_id)
    body = require_dict_body(req.json_body)
    mime, ext, cleaned_sha = ud.validate_qr_upload_request(body.get("contentType"), body.get("sha256"))
    s3_key = ud.build_unit_qr_upload_key(
        unit_pk, method_id, cleaned_sha or uuid.uuid4().hex[:16], ext, uuid.uuid4().hex[:12]
    )
    presigned = get_s3_client().generate_presigned_post(
        Bucket=get_required_env("EXPORTS_BUCKET"),
        Key=s3_key,
        Fields={"Content-Type": mime},
        Conditions=[{"Content-Type": mime}, ["content-length-range", 1, ud.MAX_QR_BYTES]],
        ExpiresIn=_PRESIGN_POST_EXPIRY_SECONDS,
    )
    return json_response({"uploadUrl": presigned["url"], "fields": presigned["fields"], "s3Key": s3_key})


def confirm_unit_qr_upload(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    meta, _ = verify_unit_admin(req.caller_account_id, req.path_params["unitId"])
    unit_pk, method_id = str(meta["unitId"]), req.path_params["paymentMethodId"]
    methods = _custom_methods(meta)
    idx = _find_method_index(methods, method_id)
    body = require_dict_body(req.json_body)
    s3_key = ud.validate_unit_qr_upload_key(unit_pk, method_id, body.get("s3Key"))
    raw_sha = body.get("sha256")
    expected_sha = None if raw_sha is None else ud.validate_qr_sha256(raw_sha)
    s3_client, bucket = get_s3_client(), get_required_env("EXPORTS_BUCKET")
    data, verified_mime, ext, actual_sha = _load_and_verify_qr_upload(s3_client, bucket, s3_key, expected_sha)
    attachment_key = ud.build_unit_qr_attachment_key(unit_pk, method_id, actual_sha, ext, uuid.uuid4().hex[:12])
    s3_client.put_object(Bucket=bucket, Key=attachment_key, Body=data, ContentType=verified_mime)
    entry = methods[idx]
    pending = _queue_cleanup_key(entry, entry.get("qrCodeS3Key"), exclude_key=attachment_key)
    now = utc_now_iso()
    entry.update(
        qrCodeS3Key=attachment_key,
        version=int(entry.get("version", 1)) + 1,
        updatedAt=now,
        updatedByAccountId=req.caller_account_id,
    )
    try:
        next_unit_version = _commit_payment_methods(unit_pk, methods, int(meta["version"]), req.caller_account_id, now)
    except AppError:
        _best_effort_delete(s3_client, bucket, attachment_key)
        raise
    _best_effort_delete(s3_client, bucket, s3_key)
    _cleanup_pending_qr_keys(unit_pk, methods, idx, pending, next_unit_version, req.caller_account_id)
    return json_response(format_custom_payment_method(unit_pk, entry, sign_qr=True))


def _optional_expected_version(req: HttpRequest) -> int | None:
    raw: Any = req.query_params.get("expectedVersion")
    if raw is None and isinstance(req.json_body, Mapping):
        raw = req.json_body.get("expectedVersion")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if isinstance(raw, str):
        try:
            raw = int(raw.strip())
        except ValueError as exc:
            raise AppError(ErrorCode.INVALID_INPUT, "expectedVersion must be a positive integer") from exc
    return require_positive_int(raw, "expectedVersion")


def delete_unit_qr(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    meta, _ = verify_unit_admin(req.caller_account_id, req.path_params["unitId"])
    unit_pk, method_id = str(meta["unitId"]), req.path_params["paymentMethodId"]
    methods = _custom_methods(meta)
    idx = _find_method_index(methods, method_id)
    entry = methods[idx]
    expected_ver = _optional_expected_version(req)
    if expected_ver is not None and int(entry.get("version", 1)) != expected_ver:
        raise AppError(
            ErrorCode.CONFLICT,
            "Payment method was updated by another request",
            details={"subcode": "VERSION_MISMATCH"},
        )
    if entry.get("qrCodeS3Key"):
        pending = _queue_cleanup_key(entry, entry["qrCodeS3Key"])
        now = utc_now_iso()
        entry.update(
            qrCodeS3Key=None,
            version=int(entry.get("version", 1)) + 1,
            updatedAt=now,
            updatedByAccountId=req.caller_account_id,
        )
        next_unit_version = _commit_payment_methods(unit_pk, methods, int(meta["version"]), req.caller_account_id, now)
        _cleanup_pending_qr_keys(unit_pk, methods, idx, pending, next_unit_version, req.caller_account_id)
    elif entry.get("pendingCleanupS3Keys"):
        _cleanup_pending_qr_keys(
            unit_pk,
            methods,
            idx,
            list(entry["pendingCleanupS3Keys"]),
            int(meta["version"]),
            req.caller_account_id,
        )
    return json_response({"deleted": True, "paymentMethodId": method_id})
