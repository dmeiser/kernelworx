from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict

import pytest
from botocore.exceptions import ClientError

from src.utils.errors import AppError, ErrorCode
from src.utils.unit_models import (
    COUNCIL_NEED_BASES,
    DEFAULT_COUNCIL_NEED_BASIS,
    DEFAULT_SPLIT_METHOD,
    INVITE_CODE_ALPHABET,
    INVITE_CODE_LENGTH,
    INVITE_TTL_DAYS,
    SPLIT_METHODS,
    build_grant_item,
    build_invite_item,
    build_unit_item,
    find_units_with_metadata,
    generated_display_name,
    grant_key,
    invalid_input,
    invite_is_active,
    invite_pk,
    is_valid_invite_code,
    list_active_invites,
    load_unit_or_not_found,
    new_invite_code,
    new_unit_id,
    normalize_enum,
    normalize_key_id,
    normalize_optional_text,
    normalize_required_text,
    normalize_timezone,
    normalize_unit_number,
    normalized_metadata_key,
    parse_timestamp,
    read_invite,
    read_unit,
    unit_metadata_key,
    unit_pk,
)

PACK_ID = "unit-pack-3149-aurora"
CREW_ID = "unit-crew-529-denver"
AVERY = "11111111-1111-4111-8111-111111111111"

CREATED_AT = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)

CODE_ACTIVE = INVITE_CODE_ALPHABET[:16]
CODE_UNKNOWN = INVITE_CODE_ALPHABET[16:]
CODE_FRESH = INVITE_CODE_ALPHABET[1:17]
CODE_STALE = INVITE_CODE_ALPHABET[2:18]
CODE_NEWEST = INVITE_CODE_ALPHABET[3:19]
CODE_OTHER_UNIT = INVITE_CODE_ALPHABET[4:20]
CODE_WITH_DIGITS = f"{CODE_ACTIVE[:9]}01234567"
CODE_TOO_LONG = f"{CODE_ACTIVE}A"


def _unit_item(unit_id: str = PACK_ID, **overrides: Any) -> Dict[str, Any]:
    args: Dict[str, Any] = {
        "unit_id": unit_id,
        "unit_type": "Pack",
        "unit_number": 3149,
        "city": "Aurora",
        "state": "CO",
        "timezone_name": "America/Denver",
        "created_by_account_id": AVERY,
        "now_iso": CREATED_AT.isoformat(),
    }
    args.update(overrides)
    return build_unit_item(**args)


def _put(units_table: Any, item: Dict[str, Any]) -> None:
    units_table.put_item(Item=item)


def _live_created_at() -> datetime:
    return datetime.now(timezone.utc)


def test_key_layout_matches_the_documented_shapes() -> None:
    assert unit_pk(PACK_ID) == f"UNIT#{PACK_ID}"
    assert unit_metadata_key(PACK_ID) == {"pk": f"UNIT#{PACK_ID}", "sk": "METADATA"}
    assert grant_key(PACK_ID, AVERY) == {"pk": f"UNIT#{PACK_ID}", "sk": f"GRANT#{AVERY}"}
    assert grant_key(PACK_ID, f"ACCOUNT#{AVERY}") == {"pk": f"UNIT#{PACK_ID}", "sk": f"GRANT#{AVERY}"}
    assert invite_pk(CODE_ACTIVE) == f"INVITE#{CODE_ACTIVE}"


def test_unit_item_persists_every_required_field(units_table: Any) -> None:
    item = _unit_item()
    _put(units_table, item)

    stored = read_unit(PACK_ID)
    assert stored is not None
    assert stored["unitId"] == PACK_ID
    assert stored["unitType"] == "Pack"
    assert stored["unitNumber"] == 3149
    assert stored["city"] == "Aurora"
    assert stored["state"] == "CO"
    assert stored["timezone"] == "America/Denver"
    assert stored["splitDefault"] == DEFAULT_SPLIT_METHOD
    assert stored["councilNeedBasis"] == DEFAULT_COUNCIL_NEED_BASIS
    assert stored["adminCount"] == 1
    assert stored["version"] == 1
    assert stored["createdAt"] == CREATED_AT.isoformat()
    assert stored["updatedAt"] == CREATED_AT.isoformat()
    assert stored["createdByAccountId"] == AVERY


def test_unit_identity_is_generated_and_never_derived_from_metadata(units_table: Any) -> None:
    first_id, second_id = new_unit_id(), new_unit_id()
    assert first_id != second_id

    _put(units_table, _unit_item(first_id))
    _put(units_table, _unit_item(second_id))

    first, second = read_unit(first_id), read_unit(second_id)
    assert first is not None and second is not None
    assert first["metadataKey"] == second["metadataKey"]
    assert first["unitId"] == first_id
    assert second["unitId"] == second_id
    assert PACK_ID not in first_id and "3149" not in first_id


def test_generated_display_name_and_explicit_display_name(units_table: Any) -> None:
    generated = _unit_item(CREW_ID, unit_type="Crew", unit_number=529, city="Denver")
    explicit = _unit_item(PACK_ID, display_name="Aurora Cub Scouts")
    _put(units_table, generated)
    _put(units_table, explicit)

    assert generated["displayName"] == generated_display_name("Crew", 529, "Denver", "CO")
    assert generated["displayName"] == "Crew 529 - Denver, CO"
    stored_explicit = read_unit(PACK_ID)
    assert stored_explicit is not None
    assert stored_explicit["displayName"] == "Aurora Cub Scouts"


def test_equal_unit_numbers_in_different_cities_are_distinct_metadata() -> None:
    aurora = normalized_metadata_key("Pack", 3149, "Aurora", "CO")
    boulder = normalized_metadata_key("Pack", 3149, "Boulder", "CO")
    assert aurora != boulder
    assert aurora == "pack#3149#aurora#co"
    assert normalized_metadata_key("Pack", 3149, "Aurora", "co") == aurora


def test_duplicate_metadata_lookup_finds_the_matching_unit_only(units_table: Any) -> None:
    _put(units_table, _unit_item(PACK_ID))
    _put(units_table, _unit_item(CREW_ID, unit_type="Crew", unit_number=529, city="Denver"))

    matches = find_units_with_metadata(normalized_metadata_key("Pack", 3149, "Aurora", "CO"))
    assert [match["unitId"] for match in matches] == [PACK_ID]
    assert find_units_with_metadata(normalized_metadata_key("Pack", 3149, "Boulder", "CO")) == []


def test_metadata_key_never_grants_access_shape(units_table: Any) -> None:
    item = _unit_item()
    _put(units_table, item)
    _put(
        units_table,
        build_grant_item(
            unit_id=PACK_ID, account_id=AVERY, created_by_account_id=AVERY, now_iso=CREATED_AT.isoformat()
        ),
    )

    matches = find_units_with_metadata(item["metadataKey"])
    assert [match["sk"] for match in matches] == ["METADATA"]


@pytest.mark.parametrize("field", ["unit_type", "city", "state"])
def test_required_geography_fields_reject_blank_values(field: str) -> None:
    with pytest.raises(AppError) as excinfo:
        normalize_required_text(None if field == "unit_type" else "   ", field)
    assert excinfo.value.error_code == ErrorCode.INVALID_INPUT


def test_text_fields_reject_oversize_values() -> None:
    with pytest.raises(AppError) as excinfo:
        normalize_required_text("x" * 101, "unitType")
    assert excinfo.value.error_code == ErrorCode.INVALID_INPUT
    assert "100" in excinfo.value.message


def test_optional_text_treats_blank_as_absent() -> None:
    assert normalize_optional_text(None, "displayName") is None
    assert normalize_optional_text("   ", "displayName") is None
    assert normalize_optional_text(" Aurora Pack ", "displayName") == "Aurora Pack"
    with pytest.raises(AppError) as excinfo:
        normalize_optional_text(7, "displayName")
    assert excinfo.value.error_code == ErrorCode.INVALID_INPUT
    with pytest.raises(AppError) as oversize:
        normalize_optional_text("x" * 101, "displayName")
    assert oversize.value.error_code == ErrorCode.INVALID_INPUT


@pytest.mark.parametrize("value", [None, "", 0, -4, "abc", "  "])
def test_unit_number_must_be_a_positive_integer(value: Any) -> None:
    with pytest.raises(AppError) as excinfo:
        normalize_unit_number(value)
    assert excinfo.value.error_code == ErrorCode.INVALID_INPUT


def test_unit_number_accepts_a_numeric_string() -> None:
    assert normalize_unit_number("42") == 42


@pytest.mark.parametrize(
    "value", ["Mars/Olympus", "America", "denver", "America/Denver Extra", "a/b/c/d", "1America/Denver"]
)
def test_timezone_must_be_an_iana_name(value: Any) -> None:
    with pytest.raises(AppError) as excinfo:
        normalize_timezone(value)
    assert excinfo.value.error_code == ErrorCode.INVALID_INPUT


@pytest.mark.parametrize(
    "value", ["America/Denver", "UTC", "Etc/GMT+5", "America/Argentina/Buenos_Aires", "Europe/London"]
)
def test_accepted_iana_timezones(value: Any) -> None:
    assert normalize_timezone(value) == value


@pytest.mark.parametrize("value", ["SPLIT", "equal", 5, ""])
def test_invalid_split_default_is_rejected(value: Any) -> None:
    with pytest.raises(AppError) as excinfo:
        normalize_enum(value, "splitDefault", SPLIT_METHODS, DEFAULT_SPLIT_METHOD)
    assert excinfo.value.error_code == ErrorCode.INVALID_INPUT


def test_enum_defaults_apply_when_absent() -> None:
    assert normalize_enum(None, "splitDefault", SPLIT_METHODS, DEFAULT_SPLIT_METHOD) == "EQUAL"
    assert normalize_enum("TIME_WORKED", "splitDefault", SPLIT_METHODS, DEFAULT_SPLIT_METHOD) == "TIME_WORKED"
    assert normalize_enum(None, "councilNeedBasis", COUNCIL_NEED_BASES, DEFAULT_COUNCIL_NEED_BASIS) == "PHYSICAL_STOCK"
    assert (
        normalize_enum("AFTER_ASSIGNMENTS", "councilNeedBasis", COUNCIL_NEED_BASES, DEFAULT_COUNCIL_NEED_BASIS)
        == "AFTER_ASSIGNMENTS"
    )


def test_read_unit_absent_and_load_unit_errors(units_table: Any) -> None:
    assert read_unit("unit-does-not-exist") is None
    with pytest.raises(AppError) as excinfo:
        load_unit_or_not_found("unit-does-not-exist")
    assert excinfo.value.error_code == ErrorCode.NOT_FOUND
    _put(units_table, _unit_item())
    assert load_unit_or_not_found(PACK_ID)["unitId"] == PACK_ID


def test_unit_builder_normalizes_text_and_number() -> None:
    item = _unit_item(city="  Aurora  ", state=" co ", unit_number="3149", display_name="  Aurora Pack  ")
    assert item["city"] == "Aurora"
    assert item["state"] == "co"
    assert item["unitNumber"] == 3149
    assert item["displayName"] == "Aurora Pack"
    assert item["metadataKey"] == "pack#3149#aurora#co"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("unit_id", ""),
        ("unit_type", "   "),
        ("city", None),
        ("state", ""),
        ("timezone_name", "Mars/Olympus"),
        ("created_by_account_id", ""),
        ("now_iso", ""),
    ],
)
def test_unit_builder_rejects_invalid_metadata(field: str, value: Any) -> None:
    with pytest.raises(AppError) as excinfo:
        _unit_item(**{field: value})
    assert excinfo.value.error_code == ErrorCode.INVALID_INPUT


@pytest.mark.parametrize("field", ["unit_number", "split_default", "council_need_basis"])
def test_unit_builder_rejects_invalid_settings(field: str) -> None:
    invalid = {"unit_number": 0, "split_default": "SPLIT", "council_need_basis": "COUNCIL"}[field]
    with pytest.raises(AppError) as excinfo:
        _unit_item(**{field: invalid})
    assert excinfo.value.error_code == ErrorCode.INVALID_INPUT


@pytest.mark.parametrize(("field", "value"), [("admin_count", 0), ("version", 0), ("admin_count", True)])
def test_unit_builder_rejects_counts_below_one(field: str, value: Any) -> None:
    with pytest.raises(AppError) as excinfo:
        _unit_item(**{field: value})
    assert excinfo.value.error_code == ErrorCode.INVALID_INPUT


def test_grant_builder_rejects_a_missing_identity() -> None:
    with pytest.raises(AppError) as excinfo:
        build_grant_item(unit_id=PACK_ID, account_id="", created_by_account_id=AVERY, now_iso=CREATED_AT.isoformat())
    assert excinfo.value.error_code == ErrorCode.INVALID_INPUT
    with pytest.raises(AppError) as missing_creator:
        build_grant_item(unit_id=PACK_ID, account_id=AVERY, created_by_account_id=None, now_iso=CREATED_AT.isoformat())
    assert missing_creator.value.error_code == ErrorCode.INVALID_INPUT


def test_invite_builder_rejects_a_missing_identity() -> None:
    with pytest.raises(AppError) as excinfo:
        build_invite_item(invite_code=CODE_ACTIVE, unit_id="", created_by_account_id=AVERY, created_at=CREATED_AT)
    assert excinfo.value.error_code == ErrorCode.INVALID_INPUT


def test_invite_code_shape_and_alphabet() -> None:
    codes = {new_invite_code() for _ in range(25)}
    assert len(codes) == 25
    for code in codes:
        assert len(code) == INVITE_CODE_LENGTH
        assert all(character in INVITE_CODE_ALPHABET for character in code)
    for ambiguous in "IO01":
        assert ambiguous not in INVITE_CODE_ALPHABET


@pytest.mark.parametrize("value", ["SHORT", CODE_TOO_LONG, CODE_ACTIVE.lower(), CODE_WITH_DIGITS, None, 16])
def test_invite_code_shape_predicate(value: Any) -> None:
    assert is_valid_invite_code(value) is False
    assert read_invite(value) is None


def test_invite_is_active_at_or_after_expiry() -> None:
    item = build_invite_item(
        invite_code=CODE_ACTIVE, unit_id=PACK_ID, created_by_account_id=AVERY, created_at=CREATED_AT
    )
    assert item["expiresAt"] == (CREATED_AT + timedelta(days=INVITE_TTL_DAYS)).isoformat()
    assert invite_is_active(item, now=CREATED_AT) is True
    assert invite_is_active(item, now=CREATED_AT + timedelta(days=INVITE_TTL_DAYS, seconds=1)) is False
    assert invite_is_active(item, now=CREATED_AT + timedelta(days=INVITE_TTL_DAYS)) is False


def test_invite_ttl_attribute_maps_to_the_expiry_instant() -> None:
    item = build_invite_item(
        invite_code=CODE_ACTIVE, unit_id=PACK_ID, created_by_account_id=AVERY, created_at=CREATED_AT
    )
    assert item["expiresAtEpoch"] == int(datetime.fromisoformat(item["expiresAt"]).timestamp())
    assert item["expiresAtEpoch"] == int((CREATED_AT + timedelta(days=14)).timestamp())
    assert item["pk"].startswith("INVITE#") and item["sk"] == unit_pk(PACK_ID)


def test_build_invite_item_rejects_a_malformed_code() -> None:
    with pytest.raises(AppError) as excinfo:
        build_invite_item(invite_code="nope", unit_id=PACK_ID, created_by_account_id=AVERY, created_at=CREATED_AT)
    assert excinfo.value.error_code == ErrorCode.INVALID_INPUT


def test_invite_reads_by_code_alone(units_table: Any) -> None:
    _put(
        units_table,
        build_invite_item(
            invite_code=CODE_ACTIVE, unit_id=PACK_ID, created_by_account_id=AVERY, created_at=_live_created_at()
        ),
    )
    found = read_invite(CODE_ACTIVE)
    assert found is not None
    assert found["unitId"] == PACK_ID
    assert found["inviteCode"] == CODE_ACTIVE
    assert read_invite(CODE_UNKNOWN) is None


def test_revoked_and_consumed_invites_read_identically(units_table: Any) -> None:
    item = build_invite_item(
        invite_code=CODE_ACTIVE, unit_id=PACK_ID, created_by_account_id=AVERY, created_at=_live_created_at()
    )
    _put(units_table, item)
    assert read_invite(CODE_ACTIVE) is not None

    units_table.delete_item(Key={"pk": item["pk"], "sk": item["sk"]})
    revoked = read_invite(CODE_ACTIVE)
    consumed = read_invite(CODE_UNKNOWN)
    assert revoked is None and consumed is None


def test_expired_invite_is_unreadable_before_the_ttl_collects_it(units_table: Any) -> None:
    stale = build_invite_item(
        invite_code=CODE_STALE, unit_id=PACK_ID, created_by_account_id=AVERY, created_at=CREATED_AT
    )
    _put(units_table, stale)
    raw = units_table.get_item(Key={"pk": stale["pk"], "sk": stale["sk"]})["Item"]
    assert raw["inviteCode"] == CODE_STALE
    assert invite_is_active(raw, now=CREATED_AT + timedelta(days=15)) is False


def test_malformed_expiry_reads_as_expired(units_table: Any) -> None:
    assert invite_is_active({"expiresAt": "not-a-time"}, now=CREATED_AT) is False
    assert invite_is_active({}, now=CREATED_AT) is False
    assert parse_timestamp("nope") is None
    assert parse_timestamp(None) is None
    assert parse_timestamp("2026-11-01T12:00:00") == datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)


def test_active_invites_exclude_expired_units_and_other_row_types(units_table: Any) -> None:
    _put(units_table, _unit_item())
    _put(
        units_table,
        build_grant_item(
            unit_id=PACK_ID, account_id=AVERY, created_by_account_id=AVERY, now_iso=CREATED_AT.isoformat()
        ),
    )
    fresh = build_invite_item(
        invite_code=CODE_FRESH, unit_id=PACK_ID, created_by_account_id=AVERY, created_at=CREATED_AT
    )
    stale = build_invite_item(
        invite_code=CODE_STALE, unit_id=PACK_ID, created_by_account_id=AVERY, created_at=CREATED_AT - timedelta(days=30)
    )
    other_unit = build_invite_item(
        invite_code=CODE_OTHER_UNIT, unit_id=CREW_ID, created_by_account_id=AVERY, created_at=CREATED_AT
    )
    for item in (fresh, stale, other_unit):
        _put(units_table, item)

    active = list_active_invites(PACK_ID, now=CREATED_AT + timedelta(days=1))
    assert [invite["inviteCode"] for invite in active] == [CODE_FRESH]
    newer = build_invite_item(
        invite_code=CODE_NEWEST,
        unit_id=PACK_ID,
        created_by_account_id=AVERY,
        created_at=CREATED_AT + timedelta(hours=2),
    )
    _put(units_table, newer)
    ordered = list_active_invites(PACK_ID, now=CREATED_AT + timedelta(days=1))
    assert [invite["inviteCode"] for invite in ordered] == [CODE_NEWEST, CODE_FRESH]


def test_invite_key_is_unique_per_code(units_table: Any) -> None:
    item = build_invite_item(
        invite_code=CODE_ACTIVE, unit_id=PACK_ID, created_by_account_id=AVERY, created_at=CREATED_AT
    )
    _put(units_table, item)
    with pytest.raises(ClientError) as excinfo:
        units_table.put_item(
            Item=item,
            ConditionExpression="attribute_not_exists(#pk)",
            ExpressionAttributeNames={"#pk": "pk"},
        )
    assert excinfo.value.response["Error"]["Code"] == "ConditionalCheckFailedException"


def test_invalid_input_builder_sets_code_and_message() -> None:
    error = invalid_input("productId", "is required")
    assert error.error_code == ErrorCode.INVALID_INPUT
    assert error.message == "productId is required"


@pytest.mark.parametrize("bad", ["#lead", "trail#", "mid##seg", "", "   ", None])
def test_normalize_key_id_rejects_empty_hash_segments(bad: Any) -> None:
    with pytest.raises(AppError) as excinfo:
        normalize_key_id(bad, "productId")
    assert excinfo.value.error_code == ErrorCode.INVALID_INPUT


def test_normalize_key_id_allows_non_empty_hash_segments() -> None:
    assert normalize_key_id("org#item-1", "productId") == "org#item-1"
    assert normalize_key_id("  plain-id  ", "productId") == "plain-id"


def test_normalize_enum_without_default_rejects_none() -> None:
    with pytest.raises(AppError) as excinfo:
        normalize_enum(None, "status", SPLIT_METHODS)
    assert excinfo.value.error_code == ErrorCode.INVALID_INPUT
    assert excinfo.value.message == "status must be one of EQUAL, TIME_WORKED"


@pytest.mark.parametrize("slot_index", [-1, 20, True, 1.5, "1"])
def test_invite_slot_index_rejects_out_of_range_values(slot_index: Any) -> None:
    with pytest.raises(AppError) as excinfo:
        build_invite_item(
            invite_code=CODE_ACTIVE,
            unit_id=PACK_ID,
            created_by_account_id=AVERY,
            created_at=CREATED_AT,
            slot_index=slot_index,
        )
    assert excinfo.value.error_code == ErrorCode.INVALID_INPUT


def test_build_grant_item_normalizes_account_prefix_into_account_attribute() -> None:
    item = build_grant_item(
        unit_id=PACK_ID, account_id=f"ACCOUNT#{AVERY}", created_by_account_id=AVERY, now_iso=CREATED_AT.isoformat()
    )
    assert item["accountId"] == AVERY
    assert item["sk"] == f"GRANT#{AVERY}"
    with pytest.raises(AppError) as excinfo:
        build_grant_item(
            unit_id=PACK_ID, account_id="ACCOUNT#", created_by_account_id=AVERY, now_iso=CREATED_AT.isoformat()
        )
    assert excinfo.value.error_code == ErrorCode.INVALID_INPUT
