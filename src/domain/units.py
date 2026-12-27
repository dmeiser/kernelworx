"""Pure validation and derivation rules for the Units (show-and-sell) domain.

This module is deliberately dependency-free: no boto3, no botocore, and no
AWS service clients -- only the Python standard library plus the shared
error vocabulary (``utils.errors``), reached through the repo's dual-import
fallback so the module resolves under both the Lambda zip layout (top-level
``utils`` package) and the unit-test layout (``src`` package).

Every function here is a pure rule: validate inputs, derive keys, or mint
codes. The Units handlers compose these rules around storage and S3 I/O;
nothing in this module touches the network or a database.
"""

import hashlib
import hmac
import re
import secrets
import uuid
import zoneinfo
from datetime import datetime, timezone
from typing import Any, Callable

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from utils.errors import AppError, ErrorCode
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.errors import AppError, ErrorCode

# Role stamp carried by unit admin grants.
UNIT_ROLE_ADMIN = "UNIT_ADMIN"

# Invite guard rails.
MAX_ACTIVE_UNIT_INVITES = 20
MAX_UNIT_INVITE_EXPIRY_DAYS = 14
DEFAULT_UNIT_INVITE_EXPIRY_DAYS = 7
MAX_UNIT_INVITE_FAILED_ATTEMPTS = 10

# Custom payment-method guard rails.
MAX_CUSTOM_UNIT_PAYMENT_METHODS = 50
RESERVED_UNIT_PAYMENT_NAMES = frozenset({"cash", "check", "other"})

# Built-in payment methods every unit offers out of the box. They are shared
# vocabulary, never per-unit rows: their ids are refused by the upsert rule.
BUILT_IN_UNIT_PAYMENT_METHODS = (
    {
        "paymentMethodId": "BUILTIN#CASH",
        "displayName": "Cash",
        "isBuiltIn": True,
        "isActive": True,
        "hasQrCode": False,
        "qrCodeUrl": None,
        "version": 1,
        "createdAt": None,
        "updatedAt": None,
    },
    {
        "paymentMethodId": "BUILTIN#CHECK",
        "displayName": "Check",
        "isBuiltIn": True,
        "isActive": True,
        "hasQrCode": False,
        "qrCodeUrl": None,
        "version": 1,
        "createdAt": None,
        "updatedAt": None,
    },
    {
        "paymentMethodId": "BUILTIN#OTHER",
        "displayName": "Other",
        "isBuiltIn": True,
        "isActive": True,
        "hasQrCode": False,
        "qrCodeUrl": None,
        "version": 1,
        "createdAt": None,
        "updatedAt": None,
    },
)

# QR upload rules.
MAX_UNIT_QR_BYTES = 5 * 1024 * 1024
ALLOWED_UNIT_QR_CONTENT_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}

# Unit configuration vocabularies. VALID_UNIT_TYPES records the known
# spellings but is NOT enforced by validate_unit_fields: any trimmed non-empty
# string up to 40 characters is a valid unit type, so fixture casing never
# fails validation.
VALID_SPLIT_METHODS = frozenset({"EQUAL", "TIME_WORKED"})
VALID_COUNCIL_NEED_BASES = frozenset({"PHYSICAL_STOCK", "AFTER_ASSIGNMENTS"})
VALID_UNIT_TYPES = frozenset({"Pack", "Troop", "Crew", "Ship", "Post", "Lab"})

# Invite/join codes draw from an alphabet with no I/O/0/1 look-alike
# characters, so a code read aloud or handwritten never transcribes wrong.
# cspell:ignore ABCDEFGHJKLMNPQRSTUVWXYZ
_INVITE_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_INVITE_CODE_LENGTH = 16
_JOIN_CODE_LENGTH = 8

# Field bounds.
_MAX_UNIT_TYPE_LENGTH = 40
_MAX_CITY_LENGTH = 80
_MAX_DISPLAY_NAME_LENGTH = 120
_MAX_PAYMENT_DISPLAY_NAME_LENGTH = 50
_IDEMPOTENCY_KEY_MAX_LENGTH = 128

# Formats.
_STATE_CODE_PATTERN = re.compile(r"[A-Z]{2}")
_SHA256_HEX_PATTERN = re.compile(r"[0-9a-fA-F]{64}")
_QR_FILE_SEGMENT_PATTERN = re.compile(r"[0-9a-f]{64}-[0-9A-Za-z-]+\.(?:png|jpg|webp)")

# Magic signatures for the QR image formats (webp is checked structurally).
_QR_MAGIC_PREFIXES = {"png": b"\x89PNG\r\n\x1a\n", "jpg": b"\xff\xd8\xff"}


def _collapse_whitespace(value: str) -> str:
    """Collapse every whitespace run to one space and strip the ends."""
    return " ".join(value.split())


def normalize_metadata_key(unit_type: str, unit_number: int, city: str, state: str) -> str:
    """The key that makes a unit's founding location unique: lowercase, #-joined.

    Internal whitespace collapses to single spaces first, so 'New  York' and
    'New York' produce the same key.
    """
    return (
        f"{_collapse_whitespace(unit_type).lower()}"
        f"#{unit_number}"
        f"#{_collapse_whitespace(city).lower()}"
        f"#{_collapse_whitespace(state).lower()}"
    )


def validate_timezone(timezone_name: str) -> str:
    """Return the stripped IANA timezone name; blank or unknown zones are rejected."""
    if not isinstance(timezone_name, str):
        raise AppError(ErrorCode.INVALID_INPUT, "Timezone must be a string")
    name = timezone_name.strip()
    if not name:
        raise AppError(ErrorCode.INVALID_INPUT, "Timezone must not be blank")
    try:
        zoneinfo.ZoneInfo(name)
    except (ValueError, KeyError) as error:
        raise AppError(ErrorCode.INVALID_INPUT, f"Unknown timezone: {name}") from error
    return name


def validate_idempotency_key(key: Any) -> str:
    """Return the trimmed key; it must be a string of 1-128 characters."""
    if not isinstance(key, str):
        raise AppError(ErrorCode.INVALID_INPUT, "Idempotency key must be a string")
    cleaned = key.strip()
    if not 1 <= len(cleaned) <= _IDEMPOTENCY_KEY_MAX_LENGTH:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"Idempotency key must be 1-{_IDEMPOTENCY_KEY_MAX_LENGTH} characters",
        )
    return cleaned


def _require_int_in_range(value: Any, low: int, high: int, field: str) -> int:
    """Require a true int (bool is not one) inside [low, high]; return it."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be an integer")
    if not low <= value <= high:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be between {low} and {high}")
    return value


def validate_invite_expiry_days(days: int | None) -> int:
    """Resolve the invite expiry window; None means the default week."""
    if days is None:
        return DEFAULT_UNIT_INVITE_EXPIRY_DAYS
    return _require_int_in_range(days, 1, MAX_UNIT_INVITE_EXPIRY_DAYS, "Invite expiry days")


def _require_positive_int(value: Any, field: str) -> int:
    """Require a true int (bool is not one) greater than zero; return it."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be an integer")
    if value <= 0:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be positive")
    return value


def _require_bounded_text(value: str, field: str, max_length: int) -> str:
    """Require non-blank text within the length bound; return it stripped."""
    if not isinstance(value, str):
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be a string")
    cleaned = value.strip()
    if not cleaned:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must not be blank")
    if len(cleaned) > max_length:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"{field} must be at most {max_length} characters",
        )
    return cleaned


def _require_state_code(state: str) -> str:
    """Require a two-letter uppercase state code; return it stripped."""
    if not isinstance(state, str):
        raise AppError(ErrorCode.INVALID_INPUT, "State must be a string")
    cleaned = state.strip()
    if not _STATE_CODE_PATTERN.fullmatch(cleaned):
        raise AppError(ErrorCode.INVALID_INPUT, "State must be a two-letter uppercase code")
    return cleaned


def _require_choice(value: str | None, allowed: frozenset[str], default: str, field: str) -> str:
    """Resolve an optional choice against its vocabulary; None takes the default."""
    resolved = default if value is None else value
    if resolved not in allowed:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"{field} must be one of: {', '.join(sorted(allowed))}",
        )
    return resolved


def validate_unit_fields(
    unit_type: str,
    unit_number: int,
    city: str,
    state: str,
    timezone_name: str,
    display_name: str | None = None,
    split_default: str | None = None,
    council_need_basis: str | None = None,
) -> dict[str, Any]:
    """Validate and clean one unit's founding fields.

    ``unit_type`` is deliberately flexible (any trimmed non-empty string up to
    40 characters -- ``VALID_UNIT_TYPES`` records the known spellings but is
    not enforced, so fixture casing never fails validation). The returned dict
    is the cleaned shape callers persist, including the derived
    ``metadataKey``; ``displayName`` defaults to '<type> <number>'.
    """
    clean_type = _require_bounded_text(unit_type, "Unit type", _MAX_UNIT_TYPE_LENGTH)
    number = _require_positive_int(unit_number, "Unit number")
    clean_city = _require_bounded_text(city, "City", _MAX_CITY_LENGTH)
    clean_state = _require_state_code(state)
    resolved_timezone = validate_timezone(timezone_name)
    resolved_display = _require_bounded_text(
        display_name if display_name is not None else f"{clean_type} {number}",
        "Display name",
        _MAX_DISPLAY_NAME_LENGTH,
    )
    split = _require_choice(split_default, VALID_SPLIT_METHODS, "EQUAL", "Split method")
    basis = _require_choice(council_need_basis, VALID_COUNCIL_NEED_BASES, "PHYSICAL_STOCK", "Council need basis")
    return {
        "unitType": clean_type,
        "unitNumber": number,
        "city": clean_city,
        "state": clean_state,
        "timezoneName": resolved_timezone,
        "displayName": resolved_display,
        "splitDefault": split,
        "councilNeedBasis": basis,
        "metadataKey": normalize_metadata_key(clean_type, number, clean_city, clean_state),
    }


def _random_code(length: int) -> str:
    """Mint a code from the unambiguous alphabet with secure randomness."""
    return "".join(secrets.choice(_INVITE_CODE_ALPHABET) for _ in range(length))


def generate_invite_code() -> str:
    """Mint a 16-character redemption invite code."""
    return _random_code(_INVITE_CODE_LENGTH)


def generate_join_code() -> str:
    """Mint an 8-character unit join code."""
    return _random_code(_JOIN_CODE_LENGTH)


def normalize_payment_method_name(name: str) -> str:
    """The canonical comparison form: trimmed, whitespace-collapsed, case-folded."""
    return _collapse_whitespace(name).casefold()


def _find_payment_method(methods: list[dict[str, Any]], payment_method_id: str) -> dict[str, Any] | None:
    """Locate one stored method by id, or None when the list does not hold it."""
    for method in methods:
        if method.get("paymentMethodId") == payment_method_id:
            return method
    return None


def _assert_payment_name_available(methods: list[dict[str, Any]], name: str, *, exclude_id: str | None) -> None:
    """Reject a name another stored method already owns (comparison is normalized).

    On create ``exclude_id`` is None, so EVERY stored method counts -- active
    or not -- which is what keeps a later reactivation from colliding with an
    inactive method's name.
    """
    normalized = normalize_payment_method_name(name)
    for method in methods:
        if method.get("paymentMethodId") == exclude_id:
            continue
        if normalize_payment_method_name(str(method.get("displayName", ""))) == normalized:
            raise AppError(ErrorCode.ALREADY_EXISTS, "A payment method with this name already exists")


def _assert_payment_name_not_reserved(name: str) -> None:
    """Reject the names the built-in methods already own."""
    if normalize_payment_method_name(name) in RESERVED_UNIT_PAYMENT_NAMES:
        raise AppError(ErrorCode.INVALID_INPUT, "Payment method name is reserved")


def _active_payment_method_count(methods: list[dict[str, Any]]) -> int:
    """Count the active methods in a stored list."""
    return sum(1 for method in methods if method.get("isActive"))


def _assert_active_capacity(methods: list[dict[str, Any]], *, adding_active: bool) -> None:
    """Enforce the custom-method ceiling before one more active method lands."""
    if adding_active and _active_payment_method_count(methods) >= MAX_CUSTOM_UNIT_PAYMENT_METHODS:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"A unit cannot hold more than {MAX_CUSTOM_UNIT_PAYMENT_METHODS} active payment methods",
        )


def _validate_payment_display_name(display_name: str | None) -> str:
    """Clean a payment-method display name: required, bounded, not reserved."""
    if display_name is None:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "Display name is required when creating a payment method",
        )
    name = _require_bounded_text(display_name, "Payment method display name", _MAX_PAYMENT_DISPLAY_NAME_LENGTH)
    _assert_payment_name_not_reserved(name)
    return name


def _create_payment_method_entry(
    existing_methods: list[dict[str, Any]],
    display_name: str | None,
    is_active: bool | None,
    actor_account_id: str,
    now_iso: str,
) -> dict[str, Any]:
    """Mint one new custom payment-method entry: a PM# uuid at version 1."""
    name = _validate_payment_display_name(display_name)
    _assert_payment_name_available(existing_methods, name, exclude_id=None)
    resolved_active = True if is_active is None else is_active
    _assert_active_capacity(existing_methods, adding_active=resolved_active)
    return {
        "paymentMethodId": f"PM#{uuid.uuid4()}",
        "displayName": name,
        "isBuiltIn": False,
        "isActive": resolved_active,
        "hasQrCode": False,
        "qrCodeUrl": None,
        "qrCodeS3Key": None,
        "pendingCleanupS3Keys": [],
        "version": 1,
        "createdAt": now_iso,
        "updatedAt": now_iso,
        "createdByAccountId": actor_account_id,
        "updatedByAccountId": actor_account_id,
    }


def _apply_display_name_update(
    updated: dict[str, Any],
    methods: list[dict[str, Any]],
    display_name: str,
    payment_method_id: str,
) -> None:
    """Validate and stamp a new display name onto the updated entry."""
    name = _validate_payment_display_name(display_name)
    _assert_payment_name_available(methods, name, exclude_id=payment_method_id)
    updated["displayName"] = name


def _apply_active_update(
    updated: dict[str, Any],
    methods: list[dict[str, Any]],
    target: dict[str, Any],
    is_active: bool | None,
) -> None:
    """Stamp the activation intent; activating an INACTIVE method needs capacity.

    A method that is already active costs no capacity when re-stamped active,
    and deactivation (False) always lands. None leaves the stored state alone.
    """
    if is_active is None:
        return
    if is_active and not target.get("isActive"):
        _assert_active_capacity(methods, adding_active=True)
    updated["isActive"] = bool(is_active)


def _replace_method(
    methods: list[dict[str, Any]], payment_method_id: str, updated: dict[str, Any]
) -> list[dict[str, Any]]:
    """Return the list with the target method replaced by its updated entry."""
    return [updated if method.get("paymentMethodId") == payment_method_id else method for method in methods]


def _update_payment_method_entry(
    existing_methods: list[dict[str, Any]],
    payment_method_id: str,
    display_name: str | None,
    is_active: bool | None,
    actor_account_id: str,
    now_iso: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Apply one update to a stored method; an absent id is NOT_FOUND."""
    target = _find_payment_method(existing_methods, payment_method_id)
    if target is None:
        raise AppError(ErrorCode.NOT_FOUND, "Payment method not found")
    updated = dict(target)
    if display_name is not None:
        _apply_display_name_update(updated, existing_methods, display_name, payment_method_id)
    _apply_active_update(updated, existing_methods, target, is_active)
    updated["version"] = int(target.get("version", 0)) + 1
    updated["updatedAt"] = now_iso
    updated["updatedByAccountId"] = actor_account_id
    return _replace_method(existing_methods, payment_method_id, updated), updated


def validate_unit_payment_method_upsert(
    existing_methods: list[dict[str, Any]],
    *,
    payment_method_id: str | None,
    display_name: str | None,
    is_active: bool | None,
    actor_account_id: str,
    now_iso: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Create or update one custom unit payment method.

    A ``BUILTIN#`` id is refused outright: built-ins are shared vocabulary,
    never per-unit rows. An absent/blank id CREATES -- the display name is
    required, bounded to 50 characters, not reserved, and not a duplicate
    among ALL stored methods (active or not, so a later reactivation cannot
    collide) -- and lands as a fresh ``PM#<uuid>`` entry at version 1. A
    present id UPDATES: NOT_FOUND when the id is absent, the display name
    (when provided) is validated against every OTHER method, activating an
    inactive method enforces the 50-active ceiling, and the entry gains
    version, timestamp, and actor stamps. Returns ``(method_list, entry)``.
    """
    target_id = payment_method_id.strip() if payment_method_id else ""
    if target_id.startswith("BUILTIN#"):
        raise AppError(ErrorCode.INVALID_INPUT, "Built-in payment methods cannot be modified")
    if target_id:
        return _update_payment_method_entry(
            existing_methods, target_id, display_name, is_active, actor_account_id, now_iso
        )
    entry = _create_payment_method_entry(existing_methods, display_name, is_active, actor_account_id, now_iso)
    return [*existing_methods, entry], entry


def build_unit_qr_upload_key(unit_id: str, payment_method_id: str, sha256_hex: str, ext: str, unique_id: str) -> str:
    """The S3 key a browser's pre-signed POST upload targets for one QR image."""
    return f"payment-qr-codes/units/{unit_id}/{payment_method_id}/uploads/{sha256_hex}-{unique_id}.{ext}"


def build_unit_qr_attachment_key(
    unit_id: str, payment_method_id: str, sha256_hex: str, ext: str, unique_id: str
) -> str:
    """The S3 key the confirmed-attachment copy of one QR image lives under."""
    return f"payment-qr-codes/units/{unit_id}/{payment_method_id}/attachments/{sha256_hex}-{unique_id}.{ext}"


def _require_qr_sha256(sha256_hex: str) -> str:
    """Require a 64-character hex digest and return it lower-cased."""
    if not isinstance(sha256_hex, str):
        raise AppError(ErrorCode.INVALID_INPUT, "QR sha256 must be a string")
    if not _SHA256_HEX_PATTERN.fullmatch(sha256_hex):
        raise AppError(ErrorCode.INVALID_INPUT, "QR sha256 must be 64 hexadecimal characters")
    return sha256_hex.lower()


def validate_unit_qr_upload_request(content_type: str, sha256_hex: str, file_size_bytes: int) -> tuple[str, str]:
    """Validate one QR upload request; return ``(extension, lower-cased sha256)``.

    The content type must be one the unit QR contract allows, the digest a
    64-character hex string (any case, normalized to lower), and the size a
    true int (bool is not one) between 1 byte and the 5 MB ceiling.
    """
    ext = ALLOWED_UNIT_QR_CONTENT_TYPES.get(content_type)
    if ext is None:
        raise AppError(ErrorCode.INVALID_INPUT, f"Unsupported QR content type: {content_type}")
    normalized_sha = _require_qr_sha256(sha256_hex)
    _require_int_in_range(file_size_bytes, 1, MAX_UNIT_QR_BYTES, "QR file size")
    return ext, normalized_sha


def _matches_unit_qr_key(s3_key: str, section: str, unit_id: str, payment_method_id: str) -> bool:
    """Strict match: no traversal, the exact unit/method prefix, one QR file segment.

    The file segment is ``<64-lowercase-hex>-<uuid-or-alphanumeric>.<png|jpg|webp>``
    and nothing else, so a key for a DIFFERENT unit or method, an
    ``uploads/`` key where an attachment is required, or any ``..`` segment
    fails here.
    """
    if ".." in s3_key:
        return False
    prefix = f"payment-qr-codes/units/{unit_id}/{payment_method_id}/{section}/"
    if not s3_key.startswith(prefix):
        return False
    return _QR_FILE_SEGMENT_PATTERN.fullmatch(s3_key[len(prefix) :]) is not None


def is_valid_unit_qr_upload_key(s3_key: str, unit_id: str, payment_method_id: str) -> bool:
    """True only for a well-formed ``uploads/`` key for exactly this unit+method."""
    return _matches_unit_qr_key(s3_key, "uploads", unit_id, payment_method_id)


def is_valid_unit_qr_attachment_key(s3_key: str, unit_id: str, payment_method_id: str) -> bool:
    """True only for a well-formed ``attachments/`` key for exactly this unit+method."""
    return _matches_unit_qr_key(s3_key, "attachments", unit_id, payment_method_id)


def _is_webp(data: bytes) -> bool:
    """A RIFF container whose format chunk says WEBP."""
    return data[:4] == b"RIFF" and data[8:12] == b"WEBP"


def verify_qr_magic_bytes(data: bytes, ext: str) -> bool:
    """True when the bytes really start with the format's magic signature.

    An extension outside the QR contract fails closed: no signature is
    accepted for it.
    """
    if ext == "webp":
        return _is_webp(data)
    prefix = _QR_MAGIC_PREFIXES.get(ext)
    return prefix is not None and data.startswith(prefix)


def verify_sha256(data: bytes, expected_hex: str) -> bool:
    """Constant-time comparison of the bytes' digest against the expected hex.

    A non-string or non-ASCII expected digest fails closed as False: only
    ASCII hex reaches ``hmac.compare_digest``, which rejects non-ASCII input.
    """
    if not isinstance(expected_hex, str) or not expected_hex.isascii():
        return False
    return hmac.compare_digest(hashlib.sha256(data).hexdigest(), expected_hex.lower())


def _payment_display_sort_key(method: dict[str, Any]) -> str:
    """Sort key for public listing: the display name, case-folded."""
    return str(method.get("displayName", "")).casefold()


def _is_public_attachment_key(qr_key: Any, method: dict[str, Any]) -> bool:
    """A stored QR key is public only as a well-formed attachment for this method.

    The stored method must carry its ``unitId`` and ``paymentMethodId`` for
    the strict key check to bind the key to this exact method; a missing id
    fails closed (no QR advertised).
    """
    return is_valid_unit_qr_attachment_key(
        str(qr_key), str(method.get("unitId", "")), str(method.get("paymentMethodId", ""))
    )


def _public_payment_method_view(
    method: dict[str, Any], url_resolver: Callable[[str], str | None] | None
) -> dict[str, Any]:
    """Project one stored method to its public shape (no internal S3 keys).

    ``hasQrCode`` is True only when the stored key passes the attachment-key
    contract -- an ``uploads/`` key (a browser's in-flight staging object)
    never counts -- and the resolver is asked only for keys that pass.
    """
    qr_key = method.get("qrCodeS3Key")
    has_qr_code = bool(qr_key) and _is_public_attachment_key(qr_key, method)
    view: dict[str, Any] = {
        "paymentMethodId": method.get("paymentMethodId"),
        "displayName": method.get("displayName"),
        "isBuiltIn": method.get("isBuiltIn", False),
        "isActive": method.get("isActive", False),
        "hasQrCode": has_qr_code,
        "qrCodeUrl": None,
        "version": method.get("version", 0),
        "createdAt": method.get("createdAt"),
        "updatedAt": method.get("updatedAt"),
    }
    if has_qr_code and url_resolver is not None:
        view["qrCodeUrl"] = url_resolver(str(qr_key))
    return view


def build_public_unit_payment_methods(
    stored_methods: list[dict[str, Any]],
    url_resolver: Callable[[str], str | None] | None = None,
) -> list[dict[str, Any]]:
    """Built-ins first, then the unit's custom methods sorted by display name.

    The built-in constants are copied, never handed out by reference, so a
    caller cannot mutate the module's vocabulary.
    """
    methods = [dict(builtin) for builtin in BUILT_IN_UNIT_PAYMENT_METHODS]
    for method in sorted(stored_methods, key=_payment_display_sort_key):
        methods.append(_public_payment_method_view(method, url_resolver))
    return methods


def unit_invite_throttle_key(account_id: str, now_utc: datetime) -> str:
    """The per-account, per-hour redemption throttle window key."""
    return f"UNIT_INVITE_REDEMPTION#{account_id}#WINDOW#{now_utc.astimezone(timezone.utc).strftime('%Y-%m-%dT%H')}"
