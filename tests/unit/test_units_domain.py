from __future__ import annotations

import ast
import hashlib
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from src.domain import units
from src.utils import ui_helpers
from src.utils.errors import AppError, ErrorCode

REPO_ROOT = Path(__file__).resolve().parents[2]
UNITS_PATH = REPO_ROOT / "src" / "domain" / "units.py"

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"payload"
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"payload"
WEBP_BYTES = b"RIFF\x10\x00\x00\x00WEBP" + b"VP8 "


def _valid_unit_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "unitType": "Pack",
        "unitNumber": 149,
        "city": "Denver",
        "state": "CO",
    }
    payload.update(overrides)
    return payload


def test_units_module_has_zero_boto_imports_and_matches_constants() -> None:
    tree = ast.parse(UNITS_PATH.read_text(encoding="utf-8"), filename=str(UNITS_PATH))
    forbidden = {"boto3", "botocore", "ui_helpers"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            parts = set(node.module.split("."))
            assert not (parts & forbidden)

    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; import src.domain.units; "
                "assert 'boto3' not in sys.modules and 'botocore' not in sys.modules"
            ),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    assert units.US_STATES is ui_helpers.US_STATES
    assert units.MAX_UNIT_NUMBER == 999_999
    assert units.UNIT_TYPES == ("Pack", "Troop", "Crew", "Ship", "Post", "Club", "District", "Council", "Other")
    assert units.SPLIT_DEFAULTS == ("EQUAL", "TIME_WORKED")
    assert units.COUNCIL_NEED_BASES == ("PHYSICAL_STOCK", "AFTER_ASSIGNMENTS")
    assert units.BUILTIN_UNIT_PAYMENT_METHODS == ("Cash", "Check", "Other")
    assert units.RESERVED_PAYMENT_METHOD_NAMES == frozenset({"cash", "check", "other"})
    assert units.MAX_CUSTOM_PAYMENT_METHODS == 50
    assert units.MAX_ACTIVE_UNIT_INVITES == 20
    assert units.MAX_UNIT_INVITE_DAYS == 14
    assert units.DEFAULT_UNIT_INVITE_DAYS == 7
    assert units.MAX_UNIT_TYPE_LENGTH == 40
    assert len(units.US_STATES) == len(set(units.US_STATES)) == 59
    for code in ("PR", "GU", "VI", "AS", "MP", "AE", "AP", "AA"):
        assert code in units.US_STATES
    assert units.UNIT_INVITE_CODE_LENGTH == 16
    assert units.UNIT_JOIN_CODE_LENGTH == 8
    assert units.UNIT_INVITE_MAX_FAILED_PER_HOUR == 10
    assert units.MAX_QR_BYTES == 5 * 1024 * 1024
    assert units.ALLOWED_QR_CONTENT_TYPES == {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}


def test_text_normalization_metadata_key_and_display_name() -> None:
    assert units.normalize_unit_text("  Denver   Pack\t149  ") == "Denver Pack 149"
    denver = units.build_unit_metadata_key("Pack", 149, "Denver", "CO")
    denver_spaced = units.build_unit_metadata_key("  pack  ", 149, "  denver   ", " co ")
    boulder = units.build_unit_metadata_key("Pack", 149, "Boulder", "CO")
    assert denver == denver_spaced == "pack#149#denver#co"
    assert denver != boulder
    assert units.default_unit_display_name("  Pack ", 149, "Denver", "CO") == "Pack 149"


def test_validate_unit_input_defaults_and_explicit_values() -> None:
    created = units.validate_unit_input(_valid_unit_payload(city="  Grand   Junction  ", state=" CO "))
    assert created == units.UnitInput(
        unit_type="Pack",
        unit_number=149,
        city="Grand Junction",
        state="CO",
        display_name="Pack 149",
        metadata_key="pack#149#grand junction#co",
        timezone="America/Denver",
        split_default="EQUAL",
        council_need_basis="PHYSICAL_STOCK",
    )

    explicit = units.validate_unit_input(
        _valid_unit_payload(
            displayName="  Mile High   Pack  ",
            timezone="America/New_York",
            splitDefault="TIME_WORKED",
            councilNeedBasis="AFTER_ASSIGNMENTS",
        )
    )
    assert explicit.display_name == "Mile High Pack"
    assert explicit.timezone == "America/New_York"
    assert explicit.split_default == "TIME_WORKED"
    assert explicit.council_need_basis == "AFTER_ASSIGNMENTS"

    blank_defaults = units.validate_unit_input(_valid_unit_payload(displayName="   ", timezone="  "))
    assert blank_defaults.display_name == "Pack 149"
    assert blank_defaults.timezone == "America/Denver"
    assert units.validate_unit_input(_valid_unit_payload(unitNumber=units.MAX_UNIT_NUMBER)).unit_number == 999_999


@pytest.mark.parametrize(
    "payload",
    [
        "not-a-mapping",
        _valid_unit_payload(unitType=""),
        _valid_unit_payload(unitType="   "),
        _valid_unit_payload(unitType="x" * 41),
        _valid_unit_payload(unitType=123),
        _valid_unit_payload(unitType="Pack\n"),
        _valid_unit_payload(unitNumber=0),
        _valid_unit_payload(unitNumber=-1),
        _valid_unit_payload(unitNumber=units.MAX_UNIT_NUMBER + 1),
        _valid_unit_payload(unitNumber=True),
        _valid_unit_payload(unitNumber="149"),
        _valid_unit_payload(city=""),
        _valid_unit_payload(city="   "),
        _valid_unit_payload(city="x" * 101),
        _valid_unit_payload(city="Denver\x7f"),
        _valid_unit_payload(state="co"),
        _valid_unit_payload(state="ZZ"),
        _valid_unit_payload(state=12),
        _valid_unit_payload(displayName="x" * 121),
        _valid_unit_payload(displayName="Bad\tName"),
        _valid_unit_payload(timezone="Mars/Olympus"),
        _valid_unit_payload(timezone="/America/Denver"),
        _valid_unit_payload(timezone="America/../Denver"),
        _valid_unit_payload(timezone="America\\Denver"),
        _valid_unit_payload(timezone="America /Denver"),
        _valid_unit_payload(timezone="America/Denver\n"),
        _valid_unit_payload(splitDefault="WEIGHTED"),
        _valid_unit_payload(splitDefault=None if False else 1),
        _valid_unit_payload(councilNeedBasis="OTHER"),
    ],
)
def test_validate_unit_input_rejects_invalid(payload: Any) -> None:
    with pytest.raises(AppError) as exc:
        units.validate_unit_input(payload)
    assert exc.value.error_code == ErrorCode.INVALID_INPUT


def test_unit_type_custom_values_and_territory_states() -> None:
    assert (
        units.validate_unit_input(_valid_unit_payload(unitType="  Custom   Troop One ")).unit_type == "Custom Troop One"
    )
    assert units.validate_unit_input(_valid_unit_payload(unitType="Squad")).unit_type == "Squad"
    assert units.validate_unit_input(_valid_unit_payload(unitType="x" * 40)).unit_type == "x" * 40
    for state in ("PR", "GU", "VI", "AS", "MP", "AE", "AP", "AA"):
        assert units.validate_unit_input(_valid_unit_payload(state=state)).state == state


def test_validate_unit_patch() -> None:
    assert units.validate_unit_patch({"displayName": None}) == {"displayName": ""}
    assert units.validate_unit_patch({"displayName": "   "}) == {"displayName": ""}
    assert units.validate_unit_patch({"displayName": ""}) == {"displayName": ""}
    assert units.validate_unit_patch(
        {
            "unitType": "Troop",
            "unitNumber": 7,
            "city": " Boulder ",
            "state": "CO",
            "displayName": " Troop  Seven ",
            "timezone": "UTC",
            "splitDefault": "TIME_WORKED",
            "councilNeedBasis": "AFTER_ASSIGNMENTS",
            "ignored": "value",
        }
    ) == {
        "unitType": "Troop",
        "unitNumber": 7,
        "city": "Boulder",
        "state": "CO",
        "displayName": "Troop Seven",
        "timezone": "UTC",
        "splitDefault": "TIME_WORKED",
        "councilNeedBasis": "AFTER_ASSIGNMENTS",
    }
    assert units.validate_unit_patch({"city": "Aspen"}) == {"city": "Aspen"}

    for bad in (
        "not-dict",
        {},
        {"displayName": 99},
        {"displayName": "x" * 121},
        {"timezone": "  "},
        {"splitDefault": None},
    ):
        with pytest.raises(AppError) as exc:
            units.validate_unit_patch(bad)  # type: ignore[arg-type]
        assert exc.value.error_code == ErrorCode.INVALID_INPUT


def test_custom_payment_method_name_validation() -> None:
    assert units.normalize_payment_method_name("  Venmo   QR ") == "venmo qr"
    assert units.validate_custom_payment_method_name("  Venmo   QR ", []) == ("Venmo QR", "venmo qr")

    existing = [
        {"paymentMethodId": "pm-1", "displayName": "Venmo", "normalizedName": "venmo", "isActive": True},
        {"paymentMethodId": "pm-2", "displayName": "Zelle", "isActive": False},
        {"paymentMethodId": "pm-3", "displayName": 123, "normalizedName": ""},
    ]
    assert units.validate_custom_payment_method_name("Venmo", existing, exclude_id="pm-1") == ("Venmo", "venmo")

    for bad_name in (None, 12, "", "   ", "a" * 51, "Ven\nmo", "Cash", "CHECK", " oThEr "):
        with pytest.raises(AppError) as exc:
            units.validate_custom_payment_method_name(bad_name, existing)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    for dup_name in ("VENMO", "zelle"):
        with pytest.raises(AppError) as dup_exc:
            units.validate_custom_payment_method_name(dup_name, existing)
        assert dup_exc.value.error_code == ErrorCode.CONFLICT
        assert dup_exc.value.details == {"subcode": "DUPLICATE_PAYMENT_METHOD_NAME"}

    full = [
        {"paymentMethodId": f"pm-{idx}", "displayName": f"Method {idx}", "isActive": True}
        for idx in range(units.MAX_CUSTOM_PAYMENT_METHODS)
    ]
    with pytest.raises(AppError) as limit_exc:
        units.validate_custom_payment_method_name("One More", full)
    assert limit_exc.value.error_code == ErrorCode.CONFLICT
    assert limit_exc.value.details == {"subcode": "PAYMENT_METHOD_LIMIT_REACHED"}

    assert units.validate_custom_payment_method_name("One More", full, check_active_limit=False) == (
        "One More",
        "one more",
    )
    assert units.validate_custom_payment_method_name("Method 0", full, exclude_id="pm-0") == (
        "Method 0",
        "method 0",
    )


def test_qr_upload_keys_validation_and_magic_bytes() -> None:
    digest = hashlib.sha256(PNG_BYTES).hexdigest()
    assert units.validate_qr_sha256(f"  {digest.upper()}  ") == digest
    for bad_direct_sha in (None, 123, "not-hex", "a" * 63, f"{digest}\n"):
        with pytest.raises(AppError) as sha_exc:
            units.validate_qr_sha256(bad_direct_sha)
        assert sha_exc.value.error_code == ErrorCode.INVALID_INPUT
    assert units.validate_qr_upload_request("IMAGE/PNG") == ("image/png", "png", None)
    assert units.validate_qr_upload_request("image/jpeg", digest.upper()) == ("image/jpeg", "jpg", digest)
    assert units.validate_qr_upload_request("image/webp", digest) == ("image/webp", "webp", digest)

    for bad_mime, bad_sha in (
        ("image/gif", None),
        (123, None),
        ("image/png", "not-hex"),
        ("image/png", "a" * 63),
        ("image/png", 123),
        ("image/png", f"{digest}\n"),
    ):
        with pytest.raises(AppError) as exc:
            units.validate_qr_upload_request(bad_mime, bad_sha)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    upload_key = units.build_unit_qr_upload_key("UNIT#u1", "pm-1", digest, "png", "uuid-1")
    attach_key = units.build_unit_qr_attachment_key("UNIT#u1", "pm-1", digest, "png", "uuid-1")
    hex_upload_key = units.build_unit_qr_upload_key("UNIT#u1", "pm-1", digest, "png", "abcdef012345")
    assert units.extract_unit_qr_upload_sha256(hex_upload_key) == digest
    assert (
        units.extract_unit_qr_upload_sha256(f"payment-qr-codes/units/u1/pm-1/uploads/{digest.upper()}-abcdef012345.png")
        == digest
    )
    assert units.extract_unit_qr_upload_sha256(upload_key) is None
    assert (
        units.extract_unit_qr_upload_sha256("payment-qr-codes/units/u1/pm-1/uploads/0123456789abcdef-abcdef012345.png")
        is None
    )
    assert units.extract_unit_qr_upload_sha256("payment-qr-codes/units/u1/pm-1/uploads/no_hyphen.png") is None
    assert units.extract_unit_qr_upload_sha256(f"{digest}-bare.png") == digest
    assert upload_key == f"payment-qr-codes/units/u1/pm-1/uploads/{digest}-uuid-1.png"
    assert attach_key == f"payment-qr-codes/units/u1/pm-1/attachments/{digest}-uuid-1.png"
    assert units.validate_unit_qr_upload_key("UNIT#u1", "pm-1", upload_key) == upload_key
    assert units.validate_unit_qr_upload_key("u1", "pm-1", upload_key) == upload_key

    for bad_unit, bad_pm, bad_key in (
        ("", "pm-1", upload_key),
        ("UNIT#u1/x", "pm-1", upload_key),
        ("UNIT#u1", "../pm", upload_key),
        ("UNIT#u1", "pm-1", None),
        ("UNIT#u1", "pm-1", attach_key),
        ("UNIT#u1", "pm-1", "payment-qr-codes/units/other/pm-1/uploads/a.png"),
        ("UNIT#u1", "pm-1", "payment-qr-codes/units/u1/pm-2/uploads/a.png"),
        ("UNIT#u1", "pm-1", "payment-qr-codes/units/u1/pm-1/uploads/../a.png"),
        ("UNIT#u1", "pm-1", "payment-qr-codes/units/u1/pm-1/uploads/a\\b.png"),
        ("UNIT#u1", "pm-1", "payment-qr-codes/units/u1/pm-1/uploads/a\n.png"),
        ("UNIT#u1", "pm-1", "payment-qr-codes/units/u1/pm-1/uploads/sub/a.png"),
        ("UNIT#u1", "pm-1", "payment-qr-codes/units/u1/pm-1/uploads/.png"),
        ("UNIT#u1", "pm-1", "payment-qr-codes/units/u1/pm-1/uploads/a.gif"),
        ("UNIT#u1", "pm-1", "payment-qr-codes/units/u1/pm-1/uploads/no-extension"),
    ):
        with pytest.raises(AppError) as exc:
            units.validate_unit_qr_upload_key(bad_unit, bad_pm, bad_key)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    assert units.detect_image_type_from_magic(PNG_BYTES) == ("image/png", "png")
    assert units.detect_image_type_from_magic(JPEG_BYTES) == ("image/jpeg", "jpg")
    assert units.detect_image_type_from_magic(WEBP_BYTES) == ("image/webp", "webp")

    for bad_data in (
        "not-bytes",
        b"",
        b"x" * (units.MAX_QR_BYTES + 1),
        b"GIF89a",
        b"RIFF1234",
        b"RIFF1234WAVE",
    ):
        with pytest.raises(AppError) as exc:
            units.detect_image_type_from_magic(bad_data)  # type: ignore[arg-type]
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    assert units.verify_qr_bytes(PNG_BYTES) == ("image/png", "png", digest)
    assert units.verify_qr_bytes(PNG_BYTES, digest.upper()) == ("image/png", "png", digest)
    for bad_expected in ("0" * 64, 123):
        with pytest.raises(AppError) as exc:
            units.verify_qr_bytes(PNG_BYTES, bad_expected)  # type: ignore[arg-type]
        assert exc.value.error_code == ErrorCode.INVALID_INPUT


def test_codes_expiry_and_unit_campaign_input() -> None:
    ambiguous = set("0O1IL")
    invite = units.generate_invite_code()
    join = units.generate_join_code()
    assert len(invite) == units.UNIT_INVITE_CODE_LENGTH
    assert len(join) == units.UNIT_JOIN_CODE_LENGTH
    assert not (set(invite) & ambiguous)
    assert not (set(join) & ambiguous)
    assert units.validate_invite_code(f"  {invite.lower()}  ") == invite
    assert units.validate_join_code(f" {join.lower()} ") == join

    for bad_invite in (None, "short", "A" * 16 + "B", "A" * 15 + "-", f"{invite}\n"):
        with pytest.raises(AppError) as exc:
            units.validate_invite_code(bad_invite)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    for bad_join in (None, "short", "A" * 9, "A" * 7 + "!"):
        with pytest.raises(AppError) as exc:
            units.validate_join_code(bad_join)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    assert units.validate_invite_expiry_days(None) == 7
    assert units.validate_invite_expiry_days(1) == 1
    assert units.validate_invite_expiry_days(14) == 14
    for bad_days in (0, 15, True, False, "7"):
        with pytest.raises(AppError) as exc:
            units.validate_invite_expiry_days(bad_days)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    camp = units.validate_unit_campaign_input(
        {"campaignName": "  Fall   Popcorn  ", "campaignYear": 2026, "catalogId": " cat-1 "}
    )
    assert camp == units.UnitCampaignInput(
        campaign_name="Fall Popcorn",
        campaign_year=2026,
        catalog_id="CATALOG#cat-1",
    )
    assert (
        units.validate_unit_campaign_input(
            {"campaignName": "Spring", "campaignYear": 2000, "catalogId": "CATALOG#c2"}
        ).catalog_id
        == "CATALOG#c2"
    )

    for bad_camp in (
        "not-mapping",
        {"campaignName": " ", "campaignYear": 2026, "catalogId": "c1"},
        {"campaignName": "x" * 121, "campaignYear": 2026, "catalogId": "c1"},
        {"campaignName": "Fall", "campaignYear": 1999, "catalogId": "c1"},
        {"campaignName": "Fall", "campaignYear": 2101, "catalogId": "c1"},
        {"campaignName": "Fall", "campaignYear": True, "catalogId": "c1"},
        {"campaignName": "Fall", "campaignYear": 2026, "catalogId": ""},
        {"campaignName": "Fall", "campaignYear": 2026, "catalogId": "CATALOG#"},
        {"campaignName": "Fall", "campaignYear": 2026, "catalogId": "c1\n"},
    ):
        with pytest.raises(AppError) as exc:
            units.validate_unit_campaign_input(bad_camp)  # type: ignore[arg-type]
        assert exc.value.error_code == ErrorCode.INVALID_INPUT
