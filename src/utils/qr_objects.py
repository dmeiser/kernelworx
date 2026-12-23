from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Dict

from botocore.exceptions import ClientError

if TYPE_CHECKING:  # pragma: no cover
    from mypy_boto3_s3 import S3Client

from .boto import get_s3_client
from .errors import AppError, ErrorCode
from .logging import get_logger

MAX_QR_BYTES = 5 * 1024 * 1024

QR_CONTENT_TYPES: Dict[str, str] = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}

QR_UPLOAD_TTL_SECONDS = 900

QR_DOWNLOAD_TTL_SECONDS = 900

_MISSING_OBJECT_CODES = frozenset({"404", "NoSuchKey", "NotFound"})

_DENIED_OBJECT_CODES = frozenset({"403", "AccessDenied", "AccessDeniedException"})


def qr_extension_for_content_type(content_type: Any) -> str:
    extension = QR_CONTENT_TYPES.get(content_type.strip().lower()) if isinstance(content_type, str) else None
    if extension is None:
        raise AppError(ErrorCode.INVALID_INPUT, "QR images must be one of: " + ", ".join(sorted(QR_CONTENT_TYPES)))
    return extension


def content_type_for_qr_key(s3_key: str) -> str:
    extension = s3_key.rsplit("/", 1)[-1].rpartition(".")[2]
    for content_type, mapped in QR_CONTENT_TYPES.items():
        if mapped == extension:
            return content_type
    raise AppError(ErrorCode.INVALID_INPUT, "QR image key has an unknown extension")


def qr_key_extension(s3_key: str) -> str:
    return QR_CONTENT_TYPES[content_type_for_qr_key(s3_key)]


def _is_png(body: bytes) -> bool:
    return body.startswith(b"\x89PNG\r\n\x1a\n")


def _is_jpeg(body: bytes) -> bool:
    return body.startswith(b"\xff\xd8\xff")


def _is_webp(body: bytes) -> bool:
    return body.startswith(b"RIFF") and body[8:12] == b"WEBP"


_IMAGE_VALIDATORS_BY_EXTENSION: Dict[str, Any] = {"png": _is_png, "jpg": _is_jpeg, "jpeg": _is_jpeg, "webp": _is_webp}


def image_magic_matches_key(body: bytes, s3_key: str) -> bool:
    extension = s3_key.rsplit("/", 1)[-1].rpartition(".")[2]
    validator = _IMAGE_VALIDATORS_BY_EXTENSION.get(extension)
    return validator is not None and validator(body)


def qr_object_bytes(s3_client: S3Client, bucket: str, s3_key: str) -> bytes:
    return bytes(s3_client.get_object(Bucket=bucket, Key=s3_key)["Body"].read())


def _head_uploaded_qr_object(s3_client: S3Client, bucket: str, s3_key: str, log: Any, *, probe_denied: bool) -> int:
    try:
        head = s3_client.head_object(Bucket=bucket, Key=s3_key)
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code in _MISSING_OBJECT_CODES:
            raise AppError(ErrorCode.NOT_FOUND, "Upload not found. Please upload the file first.") from exc
        if probe_denied and code in _DENIED_OBJECT_CODES:
            raise _refused_read(s3_client, bucket, s3_key, exc, log) from exc
        raise
    return int(head.get("ContentLength", 0) or 0)


def validate_uploaded_qr_object(bucket: str, s3_key: str, expected_digest: str) -> bytes:
    log = get_logger(__name__)
    s3_client = get_s3_client()
    content_length = _head_uploaded_qr_object(s3_client, bucket, s3_key, log, probe_denied=True)
    if content_length > MAX_QR_BYTES:
        _purge_rejected(s3_client, bucket, s3_key, log, content_length)
        raise AppError(ErrorCode.INVALID_INPUT, f"QR image is larger than {MAX_QR_BYTES // (1024 * 1024)} MB")
    body = qr_object_bytes(s3_client, bucket, s3_key)
    if not image_magic_matches_key(body, s3_key):
        _purge_rejected(s3_client, bucket, s3_key, log, content_length)
        raise AppError(ErrorCode.INVALID_INPUT, "Uploaded file is not a valid image")
    if hashlib.sha256(body).hexdigest() != expected_digest:
        _purge_rejected(s3_client, bucket, s3_key, log, content_length)
        raise AppError(ErrorCode.INVALID_INPUT, "Uploaded file does not match the upload request")
    return body


def validate_uploaded_qr_image(bucket: str, s3_key: str) -> None:
    log = get_logger(__name__)
    s3_client = get_s3_client()
    content_length = _head_uploaded_qr_object(s3_client, bucket, s3_key, log, probe_denied=False)
    if content_length == 0:
        _purge_rejected(s3_client, bucket, s3_key, log, content_length)
        raise AppError(ErrorCode.INVALID_INPUT, "Uploaded file is not a valid image")
    header = bytes(s3_client.get_object(Bucket=bucket, Key=s3_key, Range="bytes=0-11")["Body"].read())
    if not image_magic_matches_key(header, s3_key):
        _purge_rejected(s3_client, bucket, s3_key, log, content_length)
        raise AppError(ErrorCode.INVALID_INPUT, "Uploaded file is not a valid image")


def _refused_read(s3_client: S3Client, bucket: str, s3_key: str, refused: ClientError, log: Any) -> AppError:
    try:
        listed = s3_client.list_objects_v2(Bucket=bucket, Prefix=s3_key, MaxKeys=1)
    except ClientError as exc:
        log.warning("QR object listing refused; reporting the denial", s3_key=s3_key, error=str(exc))
        return AppError(ErrorCode.FORBIDDEN, "The uploaded QR image could not be read.")
    contents = listed.get("Contents") or []
    if any(str(entry.get("Key", "")) == s3_key for entry in contents):
        return AppError(ErrorCode.FORBIDDEN, "The uploaded QR image could not be read.")
    log.warning("HeadObject denied the read and the scoped listing shows no such key", s3_key=s3_key)
    return AppError(ErrorCode.NOT_FOUND, "Upload not found. Please upload the file first.")


def _purge_rejected(s3_client: S3Client, bucket: str, s3_key: str, log: Any, content_length: int) -> None:
    log.warning("Rejected QR upload purged from the exports bucket", s3_key=s3_key, content_length=content_length)
    s3_client.delete_object(Bucket=bucket, Key=s3_key)


def publish_qr_attachment(bucket: str, s3_key: str, body: bytes, content_type: str) -> None:
    get_s3_client().put_object(Bucket=bucket, Key=s3_key, Body=body, ContentType=content_type)


def presigned_qr_upload(bucket: str, s3_key: str, content_type: str) -> Dict[str, Any]:
    post = get_s3_client().generate_presigned_post(
        Bucket=bucket,
        Key=s3_key,
        Fields={"Content-Type": content_type},
        Conditions=[
            {"Content-Type": content_type},
            ["content-length-range", 1, MAX_QR_BYTES],
        ],
        ExpiresIn=QR_UPLOAD_TTL_SECONDS,
    )
    return {"uploadUrl": post["url"], "fields": post["fields"], "s3Key": s3_key}


def presigned_qr_download(bucket: str, s3_key: str) -> Dict[str, str]:
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=QR_DOWNLOAD_TTL_SECONDS)
    params = {
        "Bucket": bucket,
        "Key": s3_key,
        "ResponseContentDisposition": f'attachment; filename="{s3_key.rsplit("/", 1)[-1]}"',
    }
    url = get_s3_client().generate_presigned_url("get_object", Params=params, ExpiresIn=QR_DOWNLOAD_TTL_SECONDS)
    return {"downloadUrl": url, "expiresAt": expires_at.isoformat()}


def delete_qr_object(bucket: str, s3_key: str) -> bool:
    log = get_logger(__name__)
    try:
        get_s3_client().delete_object(Bucket=bucket, Key=s3_key)
    except ClientError as exc:
        log.warning("QR object delete failed", s3_key=s3_key, error=str(exc))
        return False
    return True
