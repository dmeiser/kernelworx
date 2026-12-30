from __future__ import annotations

import hashlib
import re
import secrets
import string
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

if TYPE_CHECKING:  # pragma: no cover
    from src.utils.errors import AppError, ErrorCode
    from src.utils.ids import ensure_catalog_id, strip_prefix
else:  # pragma: no cover
    try:
        from utils.errors import AppError, ErrorCode
        from utils.ids import ensure_catalog_id, strip_prefix
    except ModuleNotFoundError:
        from ..utils.errors import AppError, ErrorCode
        from ..utils.ids import ensure_catalog_id, strip_prefix

UNIT_TYPES: tuple[str, ...] = ("Pack", "Troop", "Crew", "Ship", "Post", "Club", "District", "Council", "Other")

# Authoritative US state list re-exported by utils.ui_helpers so src/domain/ stays free of botocore imports.
US_STATES: tuple[str, ...] = (
    "AL",
    "AK",
    "AZ",
    "AR",
    "CA",
    "CO",
    "CT",
    "DE",
    "FL",
    "GA",
    "HI",
    "ID",
    "IL",
    "IN",
    "IA",
    "KS",
    "KY",
    "LA",
    "ME",
    "MD",
    "MA",
    "MI",
    "MN",
    "MS",
    "MO",
    "MT",
    "NE",
    "NV",
    "NH",
    "NJ",
    "NM",
    "NY",
    "NC",
    "ND",
    "OH",
    "OK",
    "OR",
    "PA",
    "RI",
    "SC",
    "SD",
    "TN",
    "TX",
    "UT",
    "VT",
    "VA",
    "WA",
    "WV",
    "WI",
    "WY",
    "DC",
    "PR",
    "GU",
    "VI",
    "AS",
    "MP",
    "AE",
    "AP",
    "AA",
)

SPLIT_DEFAULTS: tuple[str, ...] = ("EQUAL", "TIME_WORKED")
COUNCIL_NEED_BASES: tuple[str, ...] = ("PHYSICAL_STOCK", "AFTER_ASSIGNMENTS")
BUILTIN_UNIT_PAYMENT_METHODS: tuple[str, ...] = ("Cash", "Check", "Other")
RESERVED_PAYMENT_METHOD_NAMES: frozenset[str] = frozenset({"cash", "check", "other"})

MAX_UNIT_NUMBER = 999_999
MAX_CUSTOM_PAYMENT_METHODS = 50
MAX_ACTIVE_UNIT_INVITES = 20
MAX_UNIT_INVITE_DAYS = 14
DEFAULT_UNIT_INVITE_DAYS = 7
UNIT_INVITE_CODE_LENGTH = 16
UNIT_JOIN_CODE_LENGTH = 8
UNIT_INVITE_MAX_FAILED_PER_HOUR = 10
MAX_QR_BYTES = 5 * 1024 * 1024
ALLOWED_QR_CONTENT_TYPES: dict[str, str] = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}

DEFAULT_UNIT_TIMEZONE = "America/Denver"
DEFAULT_SPLIT_DEFAULT = "EQUAL"
DEFAULT_COUNCIL_NEED_BASIS = "PHYSICAL_STOCK"
MAX_CITY_LENGTH = 100
MAX_DISPLAY_NAME_LENGTH = 120
MAX_UNIT_TYPE_LENGTH = 40
MAX_PAYMENT_METHOD_NAME_LENGTH = 50
MAX_CAMPAIGN_NAME_LENGTH = 120
MIN_CAMPAIGN_YEAR = 2000
MAX_CAMPAIGN_YEAR = 2100

_CODE_ALPHABET = "".join(ch for ch in "23456789" + string.ascii_uppercase if ch not in "ILO")
_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_CODE_RE_CACHE: dict[int, re.Pattern[str]] = {
    UNIT_INVITE_CODE_LENGTH: re.compile(rf"^[A-Z0-9]{{{UNIT_INVITE_CODE_LENGTH}}}$"),
    UNIT_JOIN_CODE_LENGTH: re.compile(rf"^[A-Z0-9]{{{UNIT_JOIN_CODE_LENGTH}}}$"),
}
_ALLOWED_QR_EXTENSIONS = frozenset(f".{ext}" for ext in ALLOWED_QR_CONTENT_TYPES.values())
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC = b"\xff\xd8\xff"


@dataclass(frozen=True)
class UnitInput:
    unit_type: str
    unit_number: int
    city: str
    state: str
    display_name: str
    metadata_key: str
    timezone: str
    split_default: str
    council_need_basis: str


@dataclass(frozen=True)
class UnitCampaignInput:
    campaign_name: str
    campaign_year: int
    catalog_id: str


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def _require_mapping(payload: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(payload, Mapping):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be a JSON object")
    return payload


def _require_clean_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or _has_control_chars(value):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be a valid string")
    return value


def _require_int_in_range(value: Any, label: str, *, minimum: int, maximum: int | None = None) -> int:
    # bool subclasses int in Python, so reject it explicitly.
    if isinstance(value, bool) or not isinstance(value, int):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be an integer")
    if value < minimum:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be at most {maximum}")
    return value


def normalize_unit_text(value: str) -> str:
    return " ".join(value.split())


def build_unit_metadata_key(unit_type: str, unit_number: int, city: str, state: str) -> str:
    norm_type = normalize_unit_text(unit_type)
    norm_city = normalize_unit_text(city)
    norm_state = normalize_unit_text(state)
    return f"{norm_type}#{unit_number}#{norm_city}#{norm_state}".casefold()


def default_unit_display_name(unit_type: str, unit_number: int, city: str = "", state: str = "") -> str:
    return f"{normalize_unit_text(unit_type)} {unit_number}"


def _validate_unit_type(value: Any) -> str:
    cleaned = normalize_unit_text(_require_clean_str(value, "unitType"))
    if not 1 <= len(cleaned) <= MAX_UNIT_TYPE_LENGTH:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"unitType must be between 1 and {MAX_UNIT_TYPE_LENGTH} characters",
        )
    return cleaned


def _validate_unit_number(value: Any) -> int:
    return _require_int_in_range(value, "unitNumber", minimum=1, maximum=MAX_UNIT_NUMBER)


def _validate_bounded_text(value: Any, label: str, max_length: int) -> str:
    cleaned = normalize_unit_text(_require_clean_str(value, label))
    if not 1 <= len(cleaned) <= max_length:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be between 1 and {max_length} characters")
    return cleaned


def _validate_city(value: Any) -> str:
    return _validate_bounded_text(value, "city", MAX_CITY_LENGTH)


def _validate_state(value: Any) -> str:
    cleaned = _require_clean_str(value, "state").strip()
    if cleaned not in US_STATES:
        raise AppError(ErrorCode.INVALID_INPUT, "state must be a valid 2-letter uppercase US state code")
    return cleaned


def _validate_display_name(value: Any) -> str:
    return _validate_bounded_text(value, "displayName", MAX_DISPLAY_NAME_LENGTH)


def _validate_display_name_patch(value: Any) -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        return ""
    return _validate_display_name(value)


def _validate_timezone(value: Any) -> str:
    cleaned = _require_clean_str(value, "timezone").strip()
    if (
        not cleaned
        or any(ch.isspace() for ch in cleaned)
        or cleaned.startswith("/")
        or ".." in cleaned
        or "\\" in cleaned
    ):
        raise AppError(ErrorCode.INVALID_INPUT, "timezone must be a valid IANA timezone")
    try:
        ZoneInfo(cleaned)
    except ZoneInfoNotFoundError, ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, "timezone must be a valid IANA timezone") from None
    return cleaned


def _validate_enum(value: Any, label: str, allowed: tuple[str, ...]) -> str:
    cleaned = _require_clean_str(value, label)
    if cleaned not in allowed:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} is invalid")
    return cleaned


def _validate_split_default(value: Any) -> str:
    return _validate_enum(value, "splitDefault", SPLIT_DEFAULTS)


def _validate_council_need_basis(value: Any) -> str:
    return _validate_enum(value, "councilNeedBasis", COUNCIL_NEED_BASES)


def _is_blank_or_none(value: Any, label: str) -> bool:
    if value is None:
        return True
    return not _require_clean_str(value, label).strip()


_UNIT_PATCH_VALIDATORS: dict[str, Callable[[Any], Any]] = {
    "unitType": _validate_unit_type,
    "unitNumber": _validate_unit_number,
    "city": _validate_city,
    "state": _validate_state,
    "displayName": _validate_display_name_patch,
    "timezone": _validate_timezone,
    "splitDefault": _validate_split_default,
    "councilNeedBasis": _validate_council_need_basis,
}


def validate_unit_input(payload: Mapping[str, Any]) -> UnitInput:
    data = _require_mapping(payload, "Unit input")
    unit_type = _validate_unit_type(data.get("unitType"))
    unit_number = _validate_unit_number(data.get("unitNumber"))
    city = _validate_city(data.get("city"))
    state = _validate_state(data.get("state"))
    raw_display = data.get("displayName")
    display_name = (
        default_unit_display_name(unit_type, unit_number, city, state)
        if _is_blank_or_none(raw_display, "displayName")
        else _validate_display_name(raw_display)
    )
    raw_tz = data.get("timezone")
    timezone = DEFAULT_UNIT_TIMEZONE if _is_blank_or_none(raw_tz, "timezone") else _validate_timezone(raw_tz)
    raw_split = data.get("splitDefault")
    split_default = DEFAULT_SPLIT_DEFAULT if raw_split is None else _validate_split_default(raw_split)
    raw_basis = data.get("councilNeedBasis")
    council_need_basis = DEFAULT_COUNCIL_NEED_BASIS if raw_basis is None else _validate_council_need_basis(raw_basis)
    return UnitInput(
        unit_type=unit_type,
        unit_number=unit_number,
        city=city,
        state=state,
        display_name=display_name,
        metadata_key=build_unit_metadata_key(unit_type, unit_number, city, state),
        timezone=timezone,
        split_default=split_default,
        council_need_basis=council_need_basis,
    )


def validate_unit_patch(payload: Mapping[str, Any]) -> dict[str, Any]:
    data = _require_mapping(payload, "Unit patch")
    updates: dict[str, Any] = {}
    for field_name, validator in _UNIT_PATCH_VALIDATORS.items():
        if field_name in data:
            updates[field_name] = validator(data[field_name])
    if not updates:
        raise AppError(ErrorCode.INVALID_INPUT, "At least one unit field must be provided")
    return updates


def normalize_payment_method_name(name: str) -> str:
    return normalize_unit_text(name).casefold()


def _existing_method_normalized_name(entry: Mapping[str, Any]) -> str:
    raw_norm = entry.get("normalizedName")
    if isinstance(raw_norm, str) and raw_norm.strip():
        return normalize_payment_method_name(raw_norm)
    raw_display = entry.get("displayName")
    if isinstance(raw_display, str) and raw_display.strip():
        return normalize_payment_method_name(raw_display)
    return ""


def _check_custom_method_constraints(
    normalized: str,
    existing_methods: Sequence[Mapping[str, Any]],
    *,
    exclude_id: str | None,
    check_active_limit: bool,
) -> None:
    active_count = 0
    for entry in existing_methods:
        if exclude_id is not None and entry.get("paymentMethodId") == exclude_id:
            continue
        if _existing_method_normalized_name(entry) == normalized:
            raise AppError(
                ErrorCode.CONFLICT,
                "Payment method name already exists for this Unit",
                details={"subcode": "DUPLICATE_PAYMENT_METHOD_NAME"},
            )
        if entry.get("isActive", True) is not False:
            active_count += 1
    if check_active_limit and active_count >= MAX_CUSTOM_PAYMENT_METHODS:
        raise AppError(
            ErrorCode.CONFLICT,
            f"Unit cannot have more than {MAX_CUSTOM_PAYMENT_METHODS} active custom payment methods",
            details={"subcode": "PAYMENT_METHOD_LIMIT_REACHED"},
        )


def validate_custom_payment_method_name(
    name: Any,
    existing_methods: Sequence[Mapping[str, Any]],
    *,
    exclude_id: str | None = None,
    check_active_limit: bool = True,
) -> tuple[str, str]:
    display_name = _validate_bounded_text(name, "Payment method name", MAX_PAYMENT_METHOD_NAME_LENGTH)
    normalized = normalize_payment_method_name(display_name)
    if normalized in RESERVED_PAYMENT_METHOD_NAMES:
        raise AppError(ErrorCode.INVALID_INPUT, f"'{display_name}' is a reserved payment method name")
    _check_custom_method_constraints(
        normalized,
        existing_methods,
        exclude_id=exclude_id,
        check_active_limit=check_active_limit,
    )
    return display_name, normalized


def validate_qr_sha256(value: Any) -> str:
    cleaned_sha = _require_clean_str(value, "sha256").strip()
    if not _SHA256_HEX_RE.fullmatch(cleaned_sha):
        raise AppError(ErrorCode.INVALID_INPUT, "sha256 must be a 64-character hex string")
    return cleaned_sha.lower()


def validate_qr_upload_request(content_type: Any, sha256: Any = None) -> tuple[str, str, str | None]:
    mime = _require_clean_str(content_type, "contentType").strip().lower()
    ext = ALLOWED_QR_CONTENT_TYPES.get(mime)
    if ext is None:
        raise AppError(ErrorCode.INVALID_INPUT, "QR code must be image/png, image/jpeg, or image/webp")
    if sha256 is None:
        return mime, ext, None
    return mime, ext, validate_qr_sha256(sha256)


def extract_unit_qr_upload_sha256(s3_key: str) -> str | None:
    filename = s3_key.rsplit("/", 1)[-1]
    token, sep, _ = filename.rpartition("-")
    return token.lower() if sep and _SHA256_HEX_RE.fullmatch(token) else None


def build_unit_qr_upload_key(
    unit_id: str,
    payment_method_id: str,
    sha256_or_token: str,
    ext: str,
    unique_id: str,
) -> str:
    return f"payment-qr-codes/units/{strip_prefix(unit_id)}/{payment_method_id}/uploads/{sha256_or_token}-{unique_id}.{ext}"


def build_unit_qr_attachment_key(
    unit_id: str,
    payment_method_id: str,
    sha256: str,
    ext: str,
    unique_id: str,
) -> str:
    return f"payment-qr-codes/units/{strip_prefix(unit_id)}/{payment_method_id}/attachments/{sha256}-{unique_id}.{ext}"


def _is_safe_path_segment(value: str) -> bool:
    return (
        bool(value)
        and not _has_control_chars(value)
        and "/" not in value
        and "\\" not in value
        and ".." not in value
        and value != "."
    )


def _validate_qr_upload_filename(filename: str) -> None:
    stem, dot, ext = filename.rpartition(".")
    if "/" in filename or not dot or not stem or f".{ext}" not in _ALLOWED_QR_EXTENSIONS:
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid QR upload filename")


def _is_clean_s3_key(s3_key: Any) -> bool:
    return isinstance(s3_key, str) and not _has_control_chars(s3_key) and ".." not in s3_key and "\\" not in s3_key


def validate_unit_qr_upload_key(unit_id: str, payment_method_id: str, s3_key: Any) -> str:
    bare_unit = strip_prefix(unit_id)
    if not _is_safe_path_segment(bare_unit) or not _is_safe_path_segment(payment_method_id):
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid QR upload key scope")
    if not _is_clean_s3_key(s3_key):
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid QR upload S3 key")
    prefix = f"payment-qr-codes/units/{bare_unit}/{payment_method_id}/uploads/"
    if not s3_key.startswith(prefix):
        raise AppError(ErrorCode.INVALID_INPUT, "QR upload S3 key does not match the Unit upload prefix")
    _validate_qr_upload_filename(s3_key[len(prefix) :])
    return str(s3_key)


def detect_image_type_from_magic(data: bytes) -> tuple[str, str]:
    if not isinstance(data, bytes) or not 1 <= len(data) <= MAX_QR_BYTES:
        raise AppError(ErrorCode.INVALID_INPUT, "QR code image size must be between 1 byte and 5MB")
    if data.startswith(_PNG_MAGIC):
        return "image/png", "png"
    if data.startswith(_JPEG_MAGIC):
        return "image/jpeg", "jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    raise AppError(ErrorCode.INVALID_INPUT, "QR code image must be a valid PNG, JPEG, or WEBP file")


def verify_qr_bytes(data: bytes, expected_sha256: str | None = None) -> tuple[str, str, str]:
    content_type, ext = detect_image_type_from_magic(data)
    actual_sha256 = hashlib.sha256(data).hexdigest()
    if expected_sha256 is not None:
        if not isinstance(expected_sha256, str) or actual_sha256 != expected_sha256.strip().lower():
            raise AppError(ErrorCode.INVALID_INPUT, "QR code image checksum mismatch")
    return content_type, ext, actual_sha256


def _generate_code(length: int) -> str:
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(length))


def _validate_code(code: Any, length: int, label: str) -> str:
    cleaned = _require_clean_str(code, label).strip().upper()
    if not _CODE_RE_CACHE[length].fullmatch(cleaned):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be a {length}-character alphanumeric code")
    return cleaned


def generate_invite_code() -> str:
    return _generate_code(UNIT_INVITE_CODE_LENGTH)


def validate_invite_code(code: Any) -> str:
    return _validate_code(code, UNIT_INVITE_CODE_LENGTH, "inviteCode")


def validate_invite_expiry_days(days: Any) -> int:
    if days is None:
        return DEFAULT_UNIT_INVITE_DAYS
    return _require_int_in_range(days, "expiresInDays", minimum=1, maximum=MAX_UNIT_INVITE_DAYS)


def generate_join_code() -> str:
    return _generate_code(UNIT_JOIN_CODE_LENGTH)


def validate_join_code(code: Any) -> str:
    return _validate_code(code, UNIT_JOIN_CODE_LENGTH, "joinCode")


def validate_unit_campaign_input(payload: Mapping[str, Any]) -> UnitCampaignInput:
    data = _require_mapping(payload, "Unit Campaign input")
    campaign_name = _validate_bounded_text(data.get("campaignName"), "campaignName", MAX_CAMPAIGN_NAME_LENGTH)
    campaign_year = _require_int_in_range(
        data.get("campaignYear"),
        "campaignYear",
        minimum=MIN_CAMPAIGN_YEAR,
        maximum=MAX_CAMPAIGN_YEAR,
    )
    raw_catalog = _require_clean_str(data.get("catalogId"), "catalogId").strip()
    catalog_id = ensure_catalog_id(raw_catalog)
    if not catalog_id or not strip_prefix(catalog_id):
        raise AppError(ErrorCode.INVALID_INPUT, "catalogId is required")
    return UnitCampaignInput(campaign_name=campaign_name, campaign_year=campaign_year, catalog_id=catalog_id)
