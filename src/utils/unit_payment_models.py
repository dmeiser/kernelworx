from __future__ import annotations

import re
import uuid
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional

from boto3.dynamodb.conditions import Key

from .dynamodb import tables
from .errors import AppError, ErrorCode
from .pagination import query_all_items
from .unit_models import normalize_required_text, unit_pk

PAYMENT_SK_PREFIX = "PAYMENT#"

UNIT_QR_ROOT = "payment-qr-codes/units"

UNIT_QR_UPLOAD_FOLDER = "uploads"
UNIT_QR_ATTACHMENT_FOLDER = "attachments"
UNIT_QR_FOLDERS: frozenset[str] = frozenset({UNIT_QR_UPLOAD_FOLDER, UNIT_QR_ATTACHMENT_FOLDER})

_QR_DIGEST_HEX = re.compile(r"[0-9a-f]{64}")
_QR_OBJECT_NAME = re.compile(r"[0-9a-f]{64}-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.[a-z]{3,4}")

_QR_KEY_SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


MAX_ACTIVE_PAYMENT_METHODS = 50

PAYMENT_CAPACITY_SK = "PAYMENT-CAPACITY"

_PAYMENT_ID_MAX_CHARS = 100


BUILTIN_PAYMENT_METHODS: tuple[Dict[str, str], ...] = (
    {"paymentMethodId": "CASH", "displayName": "Cash"},
    {"paymentMethodId": "CHECK", "displayName": "Check"},
    {"paymentMethodId": "OTHER", "displayName": "Other"},
)

BUILTIN_PAYMENT_METHOD_IDS: frozenset[str] = frozenset(method["paymentMethodId"] for method in BUILTIN_PAYMENT_METHODS)

RESERVED_NORMALIZED_NAMES: frozenset[str] = frozenset(normalized for normalized in ("cash", "check", "other"))


def payment_sk(normalized_name: str) -> str:
    return f"{PAYMENT_SK_PREFIX}{normalized_name}"


def normalized_name_from_sk(sort_key: str) -> str:
    return sort_key[len(PAYMENT_SK_PREFIX) :]


def payment_key(unit_id: str, normalized_name: str) -> Dict[str, str]:
    return {"pk": unit_pk(unit_id), "sk": payment_sk(normalized_name)}


def payment_capacity_key(unit_id: str) -> Dict[str, str]:
    return {"pk": unit_pk(unit_id), "sk": PAYMENT_CAPACITY_SK}


def read_payment_active_count(unit_id: str) -> Optional[int]:
    response = tables.units.get_item(Key=payment_capacity_key(unit_id), ConsistentRead=True)
    item = response.get("Item")
    if not isinstance(item, dict):
        return None
    count = item.get("activeCount")
    return int(count) if isinstance(count, (int, Decimal)) else None


def normalize_qr_digest(value: Any) -> str:
    if not isinstance(value, str):
        raise AppError(ErrorCode.INVALID_INPUT, "sha256 must be a hex digest")
    digest = value.strip().lower()
    if not _QR_DIGEST_HEX.fullmatch(digest):
        raise AppError(ErrorCode.INVALID_INPUT, "sha256 must be 64 hexadecimal digits")
    return digest


def unit_qr_upload_digest(s3_key: str, unit_id: str, payment_method_id: str) -> str:
    folder, name = _qr_object_folder_and_name(s3_key, unit_id, payment_method_id) or ("", "")
    if folder != UNIT_QR_UPLOAD_FOLDER:
        return ""
    declared, _, _ = name.partition("-")
    return declared


def unit_qr_prefix(unit_id: str, payment_method_id: str) -> str:
    for name, segment in (("unitId", unit_id), ("paymentMethodId", payment_method_id)):
        if not _QR_KEY_SEGMENT.fullmatch(segment):
            raise AppError(ErrorCode.INVALID_INPUT, f"{name} cannot address a QR object")
    return f"{UNIT_QR_ROOT}/{unit_id}/{payment_method_id}"


def _qr_object_folder_and_name(s3_key: str, unit_id: str, payment_method_id: str) -> Optional[tuple[str, str]]:
    prefix = f"{unit_qr_prefix(unit_id, payment_method_id)}/"
    if not s3_key.startswith(prefix):
        return None
    folder, _, name = s3_key[len(prefix) :].partition("/")
    if folder not in UNIT_QR_FOLDERS or _QR_OBJECT_NAME.fullmatch(name) is None:
        return None
    return folder, name


def new_unit_qr_upload_key(unit_id: str, payment_method_id: str, digest_hex: str, extension: str) -> str:
    folder = f"{unit_qr_prefix(unit_id, payment_method_id)}/{UNIT_QR_UPLOAD_FOLDER}"
    return f"{folder}/{digest_hex}-{uuid.uuid4()}.{extension}"


def new_unit_qr_attachment_key(unit_id: str, payment_method_id: str, digest_hex: str, extension: str) -> str:
    folder = f"{unit_qr_prefix(unit_id, payment_method_id)}/{UNIT_QR_ATTACHMENT_FOLDER}"
    return f"{folder}/{digest_hex}-{uuid.uuid4()}.{extension}"


def unit_qr_key_is_mine(s3_key: str, unit_id: str, payment_method_id: str) -> bool:
    return _qr_object_folder_and_name(s3_key, unit_id, payment_method_id) is not None


def unit_qr_attachment_key_is_mine(s3_key: str, unit_id: str, payment_method_id: str) -> bool:
    folder, _ = _qr_object_folder_and_name(s3_key, unit_id, payment_method_id) or ("", "")
    return folder == UNIT_QR_ATTACHMENT_FOLDER


def version_and_owner_guard(payment_method_id: str, expected_version: int) -> Dict[str, Any]:
    return {
        "ConditionExpression": "#version = :expectedVersion AND #paymentMethodId = :paymentMethodId",
        "ExpressionAttributeNames": {"#version": "version", "#paymentMethodId": "paymentMethodId"},
        "ExpressionAttributeValues": {
            ":expectedVersion": {"N": str(expected_version)},
            ":paymentMethodId": {"S": payment_method_id},
        },
    }


def normalize_payment_display_name(value: Any) -> str:
    return normalize_required_text(value, "displayName")


def normalize_payment_name(display_name: str) -> str:
    return display_name.casefold()


def is_reserved_payment_name(normalized_name: str) -> bool:
    return normalized_name in RESERVED_NORMALIZED_NAMES


def new_payment_method_id() -> str:
    return str(uuid.uuid4())


def build_payment_item(
    *,
    payment_method_id: Any,
    unit_id: Any,
    display_name: Any,
    created_by_account_id: Any,
    now_iso: str,
    created_at: Optional[str] = None,
    is_active: bool = True,
    qr_code_s3_key: Optional[str] = None,
    version: int = 1,
    updated_by_account_id: Optional[Any] = None,
    pending_qr_purge_keys: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    identity = normalize_required_text(payment_method_id, "paymentMethodId", _PAYMENT_ID_MAX_CHARS)
    unit_identity = normalize_required_text(unit_id, "unitId")
    display = normalize_payment_display_name(display_name)
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise AppError(ErrorCode.INVALID_INPUT, "version must be at least 1")
    editor = updated_by_account_id if updated_by_account_id is not None else created_by_account_id
    item: Dict[str, Any] = {
        "pk": unit_pk(unit_identity),
        "sk": payment_sk(normalize_payment_name(display)),
        "paymentMethodId": identity,
        "unitId": unit_identity,
        "displayName": display,
        "normalizedName": normalize_payment_name(display),
        "isActive": bool(is_active),
        "createdAt": created_at if created_at is not None else now_iso,
        "updatedAt": now_iso,
        "createdByAccountId": normalize_required_text(
            created_by_account_id, "createdByAccountId", _PAYMENT_ID_MAX_CHARS
        ),
        "updatedByAccountId": normalize_required_text(editor, "updatedByAccountId", _PAYMENT_ID_MAX_CHARS),
        "version": version,
    }
    if qr_code_s3_key is not None:
        item["qrCodeS3Key"] = qr_code_s3_key
    if pending_qr_purge_keys:
        item["pendingQrPurgeKeys"] = {str(key) for key in pending_qr_purge_keys if str(key)}
    return item


def list_payment_rows(unit_id: str) -> List[Dict[str, Any]]:
    items = query_all_items(
        tables.units,
        {
            "KeyConditionExpression": Key("pk").eq(unit_pk(unit_id)) & Key("sk").begins_with(PAYMENT_SK_PREFIX),
            "ConsistentRead": True,
        },
    )
    return [item for item in items if isinstance(item, dict)]


def find_payment_by_id(unit_id: str, payment_method_id: str) -> Optional[Dict[str, Any]]:
    for row in list_payment_rows(unit_id):
        if str(row.get("paymentMethodId", "")) == payment_method_id:
            return row
    return None


def payment_payload(row: Dict[str, Any]) -> Dict[str, Any]:
    qr_key = row.get("qrCodeS3Key")
    return {
        "paymentMethodId": str(row["paymentMethodId"]),
        "unitId": str(row["unitId"]),
        "displayName": str(row["displayName"]),
        "isActive": bool(row.get("isActive", True)),
        "qrCodeS3Key": str(qr_key) if isinstance(qr_key, str) and qr_key else None,
        "createdAt": row.get("createdAt"),
        "updatedAt": row.get("updatedAt"),
        "createdByAccountId": row.get("createdByAccountId"),
        "updatedByAccountId": row.get("updatedByAccountId"),
        "version": int(row["version"]),
    }


def builtin_payment_payloads(unit_id: str) -> List[Dict[str, Any]]:
    return [
        {
            "paymentMethodId": method["paymentMethodId"],
            "unitId": unit_id,
            "displayName": method["displayName"],
            "isActive": True,
            "qrCodeS3Key": None,
            "createdAt": None,
            "updatedAt": None,
            "createdByAccountId": None,
            "updatedByAccountId": None,
            "version": 0,
        }
        for method in BUILTIN_PAYMENT_METHODS
    ]
