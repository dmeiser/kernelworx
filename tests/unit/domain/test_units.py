"""Exhaustive unit tests for the pure Units domain rules (``src.domain.units``).

No boto3 and no moto here on purpose: the module under test is pure Python,
so every rule is exercised directly -- happy paths, refusals, and the exact
error codes the handlers surface.
"""

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import pytest

from src.domain import units
from src.utils.errors import AppError, ErrorCode

# The unambiguous code alphabet, restated so the tests pin the contract
# rather than mirror the module's private constant.
# cspell:ignore ABCDEFGHJKLMNPQRSTUVWXYZ
EXPECTED_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

ACTOR = "ACCOUNT#actor-1"
NOW_ISO = "2026-01-01T00:00:00Z"
SHA_256 = hashlib.sha256(b"qr-bytes").hexdigest()


def _expect_app_error(error_code: str, call: Callable[[], Any]) -> AppError:
    """Run ``call()`` and assert it raises an AppError carrying ``error_code``."""
    with pytest.raises(AppError) as raised:
        call()
    assert raised.value.error_code == error_code
    return raised.value


def _stored_method(
    payment_method_id: str,
    display_name: str,
    *,
    is_active: bool = True,
    version: int = 1,
) -> dict[str, Any]:
    """A stored custom payment-method row in the shape the upsert expects."""
    return {
        "paymentMethodId": payment_method_id,
        "displayName": display_name,
        "isBuiltIn": False,
        "isActive": is_active,
        "hasQrCode": False,
        "qrCodeUrl": None,
        "qrCodeS3Key": None,
        "pendingCleanupS3Keys": [],
        "version": version,
        "createdAt": NOW_ISO,
        "updatedAt": NOW_ISO,
    }


def _active_methods(count: int) -> list[dict[str, Any]]:
    """``count`` active stored methods with distinct names."""
    return [_stored_method(f"PM#{i}", f"Method {i}") for i in range(count)]


def _upsert_create(
    existing: list[dict[str, Any]],
    display_name: str | None = None,
    is_active: bool | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run the upsert on the create path (no payment-method id)."""
    return units.validate_unit_payment_method_upsert(
        existing,
        payment_method_id=None,
        display_name=display_name,
        is_active=is_active,
        actor_account_id=ACTOR,
        now_iso=NOW_ISO,
    )


def _upsert_update(
    existing: list[dict[str, Any]],
    payment_method_id: str,
    display_name: str | None = None,
    is_active: bool | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run the upsert on the update path (an id is present)."""
    return units.validate_unit_payment_method_upsert(
        existing,
        payment_method_id=payment_method_id,
        display_name=display_name,
        is_active=is_active,
        actor_account_id=ACTOR,
        now_iso=NOW_ISO,
    )


class TestConstants:
    def test_invite_guard_rails(self) -> None:
        assert units.MAX_ACTIVE_UNIT_INVITES == 20
        assert units.MAX_UNIT_INVITE_EXPIRY_DAYS == 14
        assert units.DEFAULT_UNIT_INVITE_EXPIRY_DAYS == 7
        assert units.MAX_UNIT_INVITE_FAILED_ATTEMPTS == 10

    def test_payment_method_cap_and_reserved_names(self) -> None:
        assert units.MAX_CUSTOM_UNIT_PAYMENT_METHODS == 50
        assert units.RESERVED_UNIT_PAYMENT_NAMES == frozenset({"cash", "check", "other"})

    def test_built_in_payment_methods(self) -> None:
        ids = [method["paymentMethodId"] for method in units.BUILT_IN_UNIT_PAYMENT_METHODS]
        assert ids == ["BUILTIN#CASH", "BUILTIN#CHECK", "BUILTIN#OTHER"]
        for method in units.BUILT_IN_UNIT_PAYMENT_METHODS:
            assert method["isBuiltIn"] is True
            assert method["isActive"] is True
            assert method["hasQrCode"] is False
            assert method["qrCodeUrl"] is None
            assert method["version"] == 1

    def test_qr_upload_limits(self) -> None:
        assert units.MAX_UNIT_QR_BYTES == 5 * 1024 * 1024
        assert units.ALLOWED_UNIT_QR_CONTENT_TYPES == {
            "image/png": "png",
            "image/jpeg": "jpg",
            "image/webp": "webp",
        }

    def test_unit_configuration_vocabularies(self) -> None:
        assert units.VALID_SPLIT_METHODS == frozenset({"EQUAL", "TIME_WORKED"})
        assert units.VALID_COUNCIL_NEED_BASES == frozenset({"PHYSICAL_STOCK", "AFTER_ASSIGNMENTS"})
        assert units.VALID_UNIT_TYPES == frozenset({"Pack", "Troop", "Crew", "Ship", "Post", "Lab"})


class TestNormalizeMetadataKey:
    def test_joins_lowercased_hash_separated(self) -> None:
        assert units.normalize_metadata_key("Pack", 123, "Boston", "MA") == "pack#123#boston#ma"

    def test_collapses_internal_whitespace(self) -> None:
        assert units.normalize_metadata_key("Pack", 7, "New  York", "NY") == "pack#7#new york#ny"

    def test_strips_outer_whitespace(self) -> None:
        assert units.normalize_metadata_key(" Troop ", 9, " Springfield ", "vt") == "troop#9#springfield#vt"


class TestValidateTimezone:
    def test_accepts_valid_zone(self) -> None:
        assert units.validate_timezone("America/New_York") == "America/New_York"

    def test_strips_surrounding_whitespace(self) -> None:
        assert units.validate_timezone("  Europe/London  ") == "Europe/London"

    def test_rejects_blank(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: units.validate_timezone("   "))

    def test_rejects_unknown_zone(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: units.validate_timezone("Not/AZone"))

    @pytest.mark.parametrize("bad", [None, 7, True, b"America/New_York"])
    def test_rejects_non_string(self, bad: Any) -> None:
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: units.validate_timezone(bad))
        assert error.message == "Timezone must be a string"


class TestValidateIdempotencyKey:
    def test_accepts_and_trims(self) -> None:
        assert units.validate_idempotency_key("  key-1  ") == "key-1"

    def test_accepts_max_length(self) -> None:
        assert units.validate_idempotency_key("k" * 128) == "k" * 128

    def test_rejects_over_max(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: units.validate_idempotency_key("k" * 129))

    def test_rejects_blank(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: units.validate_idempotency_key("   "))

    @pytest.mark.parametrize("bad", [None, 7, 7.5, True, b"key"])
    def test_rejects_non_string(self, bad: Any) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: units.validate_idempotency_key(bad))


class TestValidateInviteExpiryDays:
    def test_none_takes_default(self) -> None:
        assert units.validate_invite_expiry_days(None) == 7

    @pytest.mark.parametrize("days", [1, 14])
    def test_accepts_in_range(self, days: int) -> None:
        assert units.validate_invite_expiry_days(days) == days

    @pytest.mark.parametrize("bad", [0, 15, -1, True, False, "7", 7.5])
    def test_rejects_out_of_range_or_wrong_type(self, bad: Any) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: units.validate_invite_expiry_days(bad))


class TestGeneratedCodes:
    def test_invite_code_shape(self) -> None:
        code = units.generate_invite_code()
        assert len(code) == 16
        assert set(code) <= set(EXPECTED_CODE_ALPHABET)

    def test_join_code_shape(self) -> None:
        code = units.generate_join_code()
        assert len(code) == 8
        assert set(code) <= set(EXPECTED_CODE_ALPHABET)

    def test_codes_are_unpredictable(self) -> None:
        assert units.generate_invite_code() != units.generate_invite_code()
        assert units.generate_join_code() != units.generate_join_code()

    def test_alphabet_has_no_ambiguous_characters(self) -> None:
        assert "I" not in EXPECTED_CODE_ALPHABET
        assert "O" not in EXPECTED_CODE_ALPHABET
        assert "0" not in EXPECTED_CODE_ALPHABET
        assert "1" not in EXPECTED_CODE_ALPHABET


class TestNormalizePaymentMethodName:
    def test_canonical_form(self) -> None:
        assert units.normalize_payment_method_name("  Venmo  ") == "venmo"

    def test_collapses_whitespace(self) -> None:
        assert units.normalize_payment_method_name("  Zelle   Pay  ") == "zelle pay"


class TestValidateUnitFields:
    def _valid_call(self, **overrides: Any) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "unit_type": "Pack",
            "unit_number": 123,
            "city": "Boston",
            "state": "MA",
            "timezone_name": "America/New_York",
        }
        kwargs.update(overrides)
        return units.validate_unit_fields(**kwargs)

    def test_returns_cleaned_shape_with_defaults(self) -> None:
        assert self._valid_call() == {
            "unitType": "Pack",
            "unitNumber": 123,
            "city": "Boston",
            "state": "MA",
            "timezoneName": "America/New_York",
            "displayName": "Pack 123",
            "splitDefault": "EQUAL",
            "councilNeedBasis": "PHYSICAL_STOCK",
            "metadataKey": "pack#123#boston#ma",
        }

    def test_strips_and_keeps_flexible_unit_type(self) -> None:
        result = self._valid_call(unit_type="  Crew  ", city=" Boston ")
        assert result["unitType"] == "Crew"
        assert result["city"] == "Boston"
        assert result["metadataKey"] == "crew#123#boston#ma"

    def test_unknown_unit_type_spelling_is_still_valid(self) -> None:
        result = self._valid_call(unit_type="Brigade")
        assert result["unitType"] == "Brigade"

    def test_unit_type_length_bound(self) -> None:
        assert self._valid_call(unit_type="U" * 40)["unitType"] == "U" * 40
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._valid_call(unit_type="U" * 41))

    def test_unit_type_blank_is_rejected(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._valid_call(unit_type="   "))

    def test_city_length_bound(self) -> None:
        assert self._valid_call(city="C" * 80)["city"] == "C" * 80
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._valid_call(city="C" * 81))

    def test_display_name_bound(self) -> None:
        assert self._valid_call(display_name="D" * 120)["displayName"] == "D" * 120
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._valid_call(display_name="D" * 121))

    def test_display_name_blank_is_rejected(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._valid_call(display_name="   "))

    def test_state_must_be_two_uppercase_letters(self) -> None:
        assert self._valid_call(state="MA")["state"] == "MA"
        assert self._valid_call(state=" MA ")["state"] == "MA"
        for bad in ("ma", "Massachusetts", "M1", "M", "MMM"):
            _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._valid_call(state=bad))

    def test_unit_number_must_be_positive_int(self) -> None:
        assert self._valid_call(unit_number=1)["unitNumber"] == 1
        for bad in (0, -5, True, "5", 5.0):
            _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._valid_call(unit_number=bad))

    def test_split_method_vocabulary(self) -> None:
        assert self._valid_call(split_default="TIME_WORKED")["splitDefault"] == "TIME_WORKED"
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._valid_call(split_default="EQUALITY"))

    def test_council_need_basis_vocabulary(self) -> None:
        assert self._valid_call(council_need_basis="AFTER_ASSIGNMENTS")["councilNeedBasis"] == "AFTER_ASSIGNMENTS"
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._valid_call(council_need_basis="VIBES"))

    def test_timezone_is_validated(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._valid_call(timezone_name="Not/AZone"))

    @pytest.mark.parametrize("field, bad", [("unit_type", 7), ("city", None), ("state", True)])
    def test_rejects_non_string(self, field: str, bad: Any) -> None:
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._valid_call(**{field: bad}))
        assert error.message.endswith("must be a string")


class TestPaymentMethodUpsertCreate:
    def test_create_mints_pm_uuid_entry(self) -> None:
        methods, entry = _upsert_create([], display_name="Venmo")
        assert len(methods) == 1
        assert entry["paymentMethodId"].startswith("PM#")
        # The id segment must be a parseable UUID.
        uuid.UUID(entry["paymentMethodId"].removeprefix("PM#"))
        assert entry["displayName"] == "Venmo"
        assert entry["isBuiltIn"] is False
        assert entry["isActive"] is True  # the default is active
        assert entry["hasQrCode"] is False
        assert entry["qrCodeUrl"] is None
        assert entry["qrCodeS3Key"] is None
        assert entry["pendingCleanupS3Keys"] == []
        assert entry["version"] == 1
        assert entry["createdAt"] == NOW_ISO
        assert entry["updatedAt"] == NOW_ISO
        assert entry["createdByAccountId"] == ACTOR
        assert entry["updatedByAccountId"] == ACTOR
        assert entry in methods  # the returned entry is the stored row

    def test_create_can_start_inactive(self) -> None:
        _, entry = _upsert_create([], display_name="Venmo", is_active=False)
        assert entry["isActive"] is False

    def test_create_requires_display_name(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _upsert_create([]))

    def test_create_rejects_blank_or_oversized_name(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _upsert_create([], display_name="   "))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _upsert_create([], display_name="N" * 51))

    def test_create_at_50_char_name_is_allowed(self) -> None:
        _, entry = _upsert_create([], display_name="N" * 50)
        assert entry["displayName"] == "N" * 50

    def test_create_rejects_reserved_names(self) -> None:
        for name in ("cash", "CHECK", " Other "):
            _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _upsert_create([], display_name=name))

    def test_create_rejects_duplicate_active_name(self) -> None:
        existing = [_stored_method("PM#1", "Venmo")]
        _expect_app_error(ErrorCode.ALREADY_EXISTS, lambda: _upsert_create(existing, display_name="Venmo"))

    def test_create_rejects_duplicate_case_insensitively(self) -> None:
        existing = [_stored_method("PM#1", "VENMO")]
        _expect_app_error(ErrorCode.ALREADY_EXISTS, lambda: _upsert_create(existing, display_name=" venmo "))

    def test_create_rejects_duplicate_inactive_name(self) -> None:
        existing = [_stored_method("PM#1", "Venmo", is_active=False)]
        _expect_app_error(ErrorCode.ALREADY_EXISTS, lambda: _upsert_create(existing, display_name="Venmo"))

    def test_create_inactive_at_capacity_is_allowed(self) -> None:
        existing = _active_methods(units.MAX_CUSTOM_UNIT_PAYMENT_METHODS)
        _, entry = _upsert_create(existing, display_name="Fresh Method", is_active=False)
        assert entry["isActive"] is False

    def test_create_active_at_capacity_is_refused(self) -> None:
        existing = _active_methods(units.MAX_CUSTOM_UNIT_PAYMENT_METHODS)
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _upsert_create(existing, display_name="Fresh Method"))

    def test_create_active_below_capacity_is_allowed(self) -> None:
        existing = _active_methods(units.MAX_CUSTOM_UNIT_PAYMENT_METHODS - 1)
        _, entry = _upsert_create(existing, display_name="Fresh Method")
        assert entry["isActive"] is True


class TestPaymentMethodUpsertBuiltIn:
    def test_builtin_ids_are_refused(self) -> None:
        for builtin_id in ("BUILTIN#CASH", "BUILTIN#CHECK", "BUILTIN#OTHER"):
            _expect_app_error(
                ErrorCode.INVALID_INPUT,
                lambda: units.validate_unit_payment_method_upsert(
                    [],
                    payment_method_id=builtin_id,
                    display_name="Whatever",
                    is_active=None,
                    actor_account_id=ACTOR,
                    now_iso=NOW_ISO,
                ),
            )

    def test_builtin_id_with_whitespace_is_still_refused(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: units.validate_unit_payment_method_upsert(
                [],
                payment_method_id="  BUILTIN#CASH  ",
                display_name=None,
                is_active=None,
                actor_account_id=ACTOR,
                now_iso=NOW_ISO,
            ),
        )

    def test_lowercase_builtin_id_is_treated_as_a_stored_id(self) -> None:
        # "builtin#cash" is not the BUILTIN# prefix (case-sensitive), so it
        # resolves as a normal stored-method id and is simply not found.
        _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: units.validate_unit_payment_method_upsert(
                [],
                payment_method_id="builtin#cash",
                display_name=None,
                is_active=None,
                actor_account_id=ACTOR,
                now_iso=NOW_ISO,
            ),
        )


class TestPaymentMethodUpsertUpdate:
    def test_update_missing_id_is_not_found(self) -> None:
        _expect_app_error(ErrorCode.NOT_FOUND, lambda: _upsert_update([], "PM#missing"))

    def test_update_bumps_version_and_stamps(self) -> None:
        existing = [_stored_method("PM#1", "Venmo", version=3)]
        methods, updated = _upsert_update(existing, "PM#1")
        assert updated["version"] == 4
        assert updated["updatedAt"] == NOW_ISO
        assert updated["updatedByAccountId"] == ACTOR
        assert updated["displayName"] == "Venmo"
        assert updated["paymentMethodId"] == "PM#1"
        assert methods == [updated]

    def test_update_changes_display_name(self) -> None:
        existing = [_stored_method("PM#1", "Venmo"), _stored_method("PM#2", "Zelle")]
        _, updated = _upsert_update(existing, "PM#1", display_name="Cash App")
        assert updated["displayName"] == "Cash App"

    def test_update_cannot_collide_with_another_method(self) -> None:
        existing = [_stored_method("PM#1", "Venmo"), _stored_method("PM#2", "Zelle")]
        _expect_app_error(ErrorCode.ALREADY_EXISTS, lambda: _upsert_update(existing, "PM#1", display_name="Zelle"))

    def test_update_to_own_name_is_allowed(self) -> None:
        existing = [_stored_method("PM#1", "Venmo")]
        _, updated = _upsert_update(existing, "PM#1", display_name="  Venmo  ")
        assert updated["displayName"] == "Venmo"

    def test_update_rejects_reserved_or_blank_name(self) -> None:
        existing = [_stored_method("PM#1", "Venmo")]
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _upsert_update(existing, "PM#1", display_name="Cash"))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _upsert_update(existing, "PM#1", display_name="   "))

    def test_update_activates_inactive_method(self) -> None:
        existing = [
            _stored_method("PM#1", "Venmo", is_active=False),
            _stored_method("PM#2", "Zelle"),
        ]
        _, updated = _upsert_update(existing, "PM#1", is_active=True)
        assert updated["isActive"] is True

    def test_update_deactivating_is_always_allowed(self) -> None:
        existing = _active_methods(units.MAX_CUSTOM_UNIT_PAYMENT_METHODS)
        target = existing[0]
        _, updated = _upsert_update(existing, target["paymentMethodId"], is_active=False)
        assert updated["isActive"] is False

    def test_update_reactivating_at_ceiling_stays_active(self) -> None:
        # Already active: re-stamping active costs no capacity.
        existing = _active_methods(units.MAX_CUSTOM_UNIT_PAYMENT_METHODS)
        target = existing[0]
        _, updated = _upsert_update(existing, target["paymentMethodId"], is_active=True)
        assert updated["isActive"] is True

    def test_update_activating_at_ceiling_is_refused(self) -> None:
        existing = _active_methods(units.MAX_CUSTOM_UNIT_PAYMENT_METHODS)
        existing.append(_stored_method("PM#off", "Inactive Method", is_active=False))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _upsert_update(existing, "PM#off", is_active=True))

    def test_update_none_is_active_leaves_state_alone(self) -> None:
        existing = [_stored_method("PM#1", "Venmo", is_active=False)]
        _, updated = _upsert_update(existing, "PM#1")
        assert updated["isActive"] is False

    def test_update_passes_other_methods_through_by_identity(self) -> None:
        other = _stored_method("PM#2", "Zelle")
        existing = [_stored_method("PM#1", "Venmo"), other]
        methods, _ = _upsert_update(existing, "PM#1", display_name="Cash App")
        assert methods[0] is not existing[0]  # the updated copy
        assert methods[1] is other  # untouched rows are passed through

    def test_update_missing_version_defaults_to_one(self) -> None:
        bare = {"paymentMethodId": "PM#1", "displayName": "Venmo"}
        _, updated = _upsert_update([bare], "PM#1")
        assert updated["version"] == 1

    def test_blank_id_takes_the_create_path(self) -> None:
        methods, entry = units.validate_unit_payment_method_upsert(
            [],
            payment_method_id="   ",
            display_name="Venmo",
            is_active=None,
            actor_account_id=ACTOR,
            now_iso=NOW_ISO,
        )
        assert len(methods) == 1
        assert entry["paymentMethodId"].startswith("PM#")

    def test_empty_id_takes_the_create_path(self) -> None:
        methods, entry = units.validate_unit_payment_method_upsert(
            [],
            payment_method_id="",
            display_name="Venmo",
            is_active=None,
            actor_account_id=ACTOR,
            now_iso=NOW_ISO,
        )
        assert len(methods) == 1
        assert entry["displayName"] == "Venmo"


class TestQrKeyBuilders:
    def test_upload_key_shape(self) -> None:
        key = units.build_unit_qr_upload_key("U1", "PM#1", SHA_256, "png", "abc-123")
        assert key == f"payment-qr-codes/units/U1/PM#1/uploads/{SHA_256}-abc-123.png"

    def test_attachment_key_shape(self) -> None:
        key = units.build_unit_qr_attachment_key("U1", "PM#1", SHA_256, "jpg", "abc-123")
        assert key == f"payment-qr-codes/units/U1/PM#1/attachments/{SHA_256}-abc-123.jpg"


class TestQrKeyValidators:
    def _key(
        self,
        *,
        unit: str = "U1",
        method: str = "PM#1",
        sha: str = SHA_256,
        unique: str = "abc-123",
        ext: str = "png",
        section: str = "uploads",
    ) -> str:
        return f"payment-qr-codes/units/{unit}/{method}/{section}/{sha}-{unique}.{ext}"

    def test_well_formed_upload_key_is_valid(self) -> None:
        assert units.is_valid_unit_qr_upload_key(self._key(), "U1", "PM#1") is True

    def test_well_formed_attachment_key_is_valid(self) -> None:
        assert units.is_valid_unit_qr_attachment_key(self._key(section="attachments"), "U1", "PM#1") is True

    def test_upload_key_is_not_a_valid_attachment_key(self) -> None:
        assert units.is_valid_unit_qr_attachment_key(self._key(), "U1", "PM#1") is False

    def test_attachment_key_is_not_a_valid_upload_key(self) -> None:
        assert units.is_valid_unit_qr_upload_key(self._key(section="attachments"), "U1", "PM#1") is False

    def test_wrong_unit_or_method_is_rejected(self) -> None:
        assert units.is_valid_unit_qr_upload_key(self._key(unit="U2"), "U1", "PM#1") is False
        assert units.is_valid_unit_qr_upload_key(self._key(method="PM#2"), "U1", "PM#1") is False

    def test_traversal_is_rejected(self) -> None:
        key = f"payment-qr-codes/units/U1/PM#1/uploads/{SHA_256}-abc..123.png"
        assert units.is_valid_unit_qr_upload_key(key, "U1", "PM#1") is False
        assert units.is_valid_unit_qr_attachment_key(key, "U1", "PM#1") is False

    def test_bad_extension_is_rejected(self) -> None:
        assert units.is_valid_unit_qr_upload_key(self._key(ext="gif"), "U1", "PM#1") is False
        assert units.is_valid_unit_qr_upload_key(self._key(ext="PNG"), "U1", "PM#1") is False

    def test_short_digest_is_rejected(self) -> None:
        assert units.is_valid_unit_qr_upload_key(self._key(sha="a" * 63), "U1", "PM#1") is False

    def test_uppercase_digest_is_rejected(self) -> None:
        assert units.is_valid_unit_qr_upload_key(self._key(sha=SHA_256.upper()), "U1", "PM#1") is False

    def test_missing_unique_segment_is_rejected(self) -> None:
        key = f"payment-qr-codes/units/U1/PM#1/uploads/{SHA_256}.png"
        assert units.is_valid_unit_qr_upload_key(key, "U1", "PM#1") is False

    def test_extra_path_segment_is_rejected(self) -> None:
        key = f"payment-qr-codes/units/U1/PM#1/uploads/extra/{SHA_256}-abc-123.png"
        assert units.is_valid_unit_qr_upload_key(key, "U1", "PM#1") is False

    def test_empty_key_is_rejected(self) -> None:
        assert units.is_valid_unit_qr_upload_key("", "U1", "PM#1") is False
        assert units.is_valid_unit_qr_attachment_key("", "U1", "PM#1") is False

    def test_uuid_unique_segment_is_accepted(self) -> None:
        assert units.is_valid_unit_qr_upload_key(self._key(unique=str(uuid.uuid4())), "U1", "PM#1") is True

    @pytest.mark.parametrize("ext", ["png", "jpg", "webp"])
    def test_all_qr_extensions_are_accepted(self, ext: str) -> None:
        assert units.is_valid_unit_qr_upload_key(self._key(ext=ext), "U1", "PM#1") is True


class TestValidateQrUploadRequest:
    @pytest.mark.parametrize(
        ("content_type", "expected_ext"),
        [("image/png", "png"), ("image/jpeg", "jpg"), ("image/webp", "webp")],
    )
    def test_accepts_allowed_content_types(self, content_type: str, expected_ext: str) -> None:
        ext, sha = units.validate_unit_qr_upload_request(content_type, SHA_256, 1024)
        assert ext == expected_ext
        assert sha == SHA_256

    def test_uppercase_sha_is_normalized(self) -> None:
        _, sha = units.validate_unit_qr_upload_request("image/png", SHA_256.upper(), 1024)
        assert sha == SHA_256

    @pytest.mark.parametrize("content_type", ["image/gif", "application/pdf", ""])
    def test_rejects_unsupported_content_type(self, content_type: str) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: units.validate_unit_qr_upload_request(content_type, SHA_256, 1024),
        )

    @pytest.mark.parametrize("bad_sha", ["", "z" * 64, "a" * 63, None, 123])
    def test_rejects_bad_sha(self, bad_sha: Any) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: units.validate_unit_qr_upload_request("image/png", bad_sha, 1024),
        )

    @pytest.mark.parametrize("bad_size", [0, -1, units.MAX_UNIT_QR_BYTES + 1, True, False, "1024", 10.5])
    def test_rejects_bad_size(self, bad_size: Any) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: units.validate_unit_qr_upload_request("image/png", SHA_256, bad_size),
        )

    @pytest.mark.parametrize("size", [1, units.MAX_UNIT_QR_BYTES])
    def test_accepts_boundary_sizes(self, size: int) -> None:
        ext, _ = units.validate_unit_qr_upload_request("image/png", SHA_256, size)
        assert ext == "png"


class TestVerifyQrMagicBytes:
    def test_png_signature(self) -> None:
        assert units.verify_qr_magic_bytes(b"\x89PNG\r\n\x1a\nrest", "png") is True

    def test_jpeg_signature(self) -> None:
        assert units.verify_qr_magic_bytes(b"\xff\xd8\xff\xe0data", "jpg") is True

    def test_webp_container(self) -> None:
        assert units.verify_qr_magic_bytes(b"RIFF\x00\x00\x00\x00WEBPdata", "webp") is True

    def test_wrong_bytes_for_png(self) -> None:
        assert units.verify_qr_magic_bytes(b"\xff\xd8\xff\xe0data", "png") is False

    def test_short_data_fails(self) -> None:
        assert units.verify_qr_magic_bytes(b"ab", "png") is False
        assert units.verify_qr_magic_bytes(b"RIFF", "webp") is False

    def test_unknown_extension_fails_closed(self) -> None:
        assert units.verify_qr_magic_bytes(b"\x89PNG\r\n\x1a\nrest", "gif") is False
        assert units.verify_qr_magic_bytes(b"\x89PNG\r\n\x1a\nrest", "") is False


class TestVerifySha256:
    def test_matching_digest(self) -> None:
        assert units.verify_sha256(b"qr-bytes", SHA_256) is True

    def test_uppercase_expected_is_accepted(self) -> None:
        assert units.verify_sha256(b"qr-bytes", SHA_256.upper()) is True

    def test_mismatch_is_rejected(self) -> None:
        assert units.verify_sha256(b"other-bytes", SHA_256) is False

    def test_empty_data(self) -> None:
        assert units.verify_sha256(b"", "") is False
        assert units.verify_sha256(b"", hashlib.sha256(b"").hexdigest()) is True

    @pytest.mark.parametrize("bad", [None, 7, b"abc"])
    def test_non_string_expected_fails_closed(self, bad: Any) -> None:
        assert units.verify_sha256(b"qr-bytes", bad) is False

    def test_non_ascii_expected_fails_closed(self) -> None:
        # hmac.compare_digest raises TypeError on non-ASCII str, so the guard
        # must fail closed before the comparison is ever reached.
        assert units.verify_sha256(b"qr-bytes", SHA_256 + "\u00e9") is False


class TestPublicPaymentMethods:
    def _stored(self, payment_method_id: str = "PM#1", display_name: str = "Venmo", **extra: Any) -> dict[str, Any]:
        method = _stored_method(payment_method_id, display_name)
        method.update(extra)
        return method

    def test_builtins_come_first_and_are_copies(self) -> None:
        stored = [self._stored("PM#1", "Zelle")]
        result = units.build_public_unit_payment_methods(stored)
        assert len(result) == 4
        ids = [method["paymentMethodId"] for method in result[:3]]
        assert ids == ["BUILTIN#CASH", "BUILTIN#CHECK", "BUILTIN#OTHER"]
        assert result[3]["paymentMethodId"] == "PM#1"
        # The module's vocabulary is not handed out by reference.
        result[0]["displayName"] = "Mutated"
        assert units.BUILT_IN_UNIT_PAYMENT_METHODS[0]["displayName"] == "Cash"

    def test_customs_sort_by_display_name_casefold(self) -> None:
        stored = [
            self._stored("PM#1", "zebra"),
            self._stored("PM#2", "Apple"),
            self._stored("PM#3", "banana"),
        ]
        result = units.build_public_unit_payment_methods(stored)
        names = [method["displayName"] for method in result[3:]]
        assert names == ["Apple", "banana", "zebra"]

    def test_public_view_has_exactly_the_public_keys(self) -> None:
        method = self._stored("PM#1", "Venmo", unitId="U1")
        result = units.build_public_unit_payment_methods([method])
        view = result[3]
        assert set(view) == {
            "paymentMethodId",
            "displayName",
            "isBuiltIn",
            "isActive",
            "hasQrCode",
            "qrCodeUrl",
            "version",
            "createdAt",
            "updatedAt",
        }
        assert view["hasQrCode"] is False
        assert view["qrCodeUrl"] is None
        # No internal keys leak into the public shape.
        assert "qrCodeS3Key" not in view
        assert "createdByAccountId" not in view

    def test_valid_attachment_key_advertises_qr_and_calls_resolver(self) -> None:
        key = units.build_unit_qr_attachment_key("U1", "PM#1", SHA_256, "png", "abc-123")
        method = self._stored("PM#1", "Venmo", unitId="U1", qrCodeS3Key=key)
        calls: list[str] = []

        def resolver(qr_key: str) -> str:
            calls.append(qr_key)
            return f"https://example.test/{qr_key}"

        result = units.build_public_unit_payment_methods([method], resolver)
        assert result[3]["hasQrCode"] is True
        assert result[3]["qrCodeUrl"] == f"https://example.test/{key}"
        assert calls == [key]

    def test_resolver_may_return_none(self) -> None:
        key = units.build_unit_qr_attachment_key("U1", "PM#1", SHA_256, "png", "abc-123")
        method = self._stored("PM#1", "Venmo", unitId="U1", qrCodeS3Key=key)
        result = units.build_public_unit_payment_methods([method], lambda qr_key: None)
        assert result[3]["hasQrCode"] is True
        assert result[3]["qrCodeUrl"] is None

    def test_uploads_key_never_counts_as_public(self) -> None:
        key = units.build_unit_qr_upload_key("U1", "PM#1", SHA_256, "png", "abc-123")
        method = self._stored("PM#1", "Venmo", unitId="U1", qrCodeS3Key=key)
        calls: list[str] = []
        result = units.build_public_unit_payment_methods([method], lambda qr_key: calls.append(qr_key) or "url")
        assert result[3]["hasQrCode"] is False
        assert calls == []  # the resolver is never asked for a staging key

    def test_missing_unit_id_fails_closed(self) -> None:
        key = units.build_unit_qr_attachment_key("U1", "PM#1", SHA_256, "png", "abc-123")
        method = self._stored("PM#1", "Venmo", qrCodeS3Key=key)  # no unitId
        result = units.build_public_unit_payment_methods([method], lambda qr_key: "url")
        assert result[3]["hasQrCode"] is False

    def test_mismatched_method_id_fails_closed(self) -> None:
        key = units.build_unit_qr_attachment_key("U1", "PM#2", SHA_256, "png", "abc-123")
        method = self._stored("PM#1", "Venmo", unitId="U1", qrCodeS3Key=key)
        result = units.build_public_unit_payment_methods([method], lambda qr_key: "url")
        assert result[3]["hasQrCode"] is False

    def test_malformed_key_fails_closed(self) -> None:
        method = self._stored("PM#1", "Venmo", unitId="U1", qrCodeS3Key="not/a/qr/key.png")
        result = units.build_public_unit_payment_methods([method], lambda qr_key: "url")
        assert result[3]["hasQrCode"] is False

    def test_missing_qr_key_is_no_qr(self) -> None:
        method = self._stored("PM#1", "Venmo", unitId="U1")  # no qrCodeS3Key at all
        result = units.build_public_unit_payment_methods([method], lambda qr_key: "url")
        assert result[3]["hasQrCode"] is False
        assert result[3]["qrCodeUrl"] is None

    def test_inactive_methods_are_included(self) -> None:
        method = self._stored("PM#1", "Venmo", isActive=False)
        result = units.build_public_unit_payment_methods([method])
        assert result[3]["isActive"] is False

    def test_no_resolver_still_projects(self) -> None:
        key = units.build_unit_qr_attachment_key("U1", "PM#1", SHA_256, "png", "abc-123")
        method = self._stored("PM#1", "Venmo", unitId="U1", qrCodeS3Key=key)
        result = units.build_public_unit_payment_methods([method])
        assert result[3]["hasQrCode"] is True
        assert result[3]["qrCodeUrl"] is None


class TestUnitInviteThrottleKey:
    def test_utc_now(self) -> None:
        now = datetime(2026, 1, 1, 13, 45, tzinfo=timezone.utc)
        assert units.unit_invite_throttle_key("acct-1", now) == "UNIT_INVITE_REDEMPTION#acct-1#WINDOW#2026-01-01T13"

    def test_offset_timezone_is_converted_to_utc(self) -> None:
        now = datetime(2026, 1, 1, 8, 30, tzinfo=timezone(timedelta(hours=-5)))
        assert units.unit_invite_throttle_key("acct-1", now) == "UNIT_INVITE_REDEMPTION#acct-1#WINDOW#2026-01-01T13"

    def test_hour_window_boundary(self) -> None:
        before = datetime(2026, 1, 1, 12, 59, tzinfo=timezone.utc)
        after = datetime(2026, 1, 1, 13, 0, tzinfo=timezone.utc)
        assert units.unit_invite_throttle_key("a", before).endswith("T12")
        assert units.unit_invite_throttle_key("a", after).endswith("T13")
