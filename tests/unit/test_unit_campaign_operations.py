from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List

import pytest

from src.handlers.unit_campaign_operations import (
    CREATE_UNIT_CAMPAIGN_FIELD,
    JOIN_CONTEXT_FIELD,
    JOIN_PREVIEW_FIELD,
    JOIN_UNIT_CAMPAIGN_FIELD,
    REMOVE_MEMBERSHIP_FIELD,
    UNIT_CAMPAIGN_CATALOG_FIELD,
    UNIT_CAMPAIGN_FIELD,
    UNIT_CAMPAIGN_ROSTER_FIELD,
    UNIT_CAMPAIGNS_FIELD,
    UPDATE_UNIT_CAMPAIGN_FIELD,
    handle_unit_campaign_operation,
)
from src.utils import unit_campaign_models as ucm
from src.utils import unit_models
from src.utils.errors import ErrorCode
from tests.unit.show_sell_fixtures import (
    CREW_529,
    CREW_529_SPRING,
    PACK_3149,
    PACK_3149_FALL,
    PACK_3149_OLD,
    PROFILES,
    TROOP_7150,
    account_id,
    assert_is_error,
    catalog_item,
    grant_item,
    seed_show_sell_fixtures,
    unit_campaign_membership_item,
    unit_operation_event,
)

AVERY = account_id("Avery")
BLAKE = account_id("Blake")
TAYLOR = account_id("Taylor")

DEFAULT_CATALOG = "CATALOG#fixture-default"
DELETED_CATALOG = "CATALOG#fixture-deleted"
BLAKE_PRIVATE_CATALOG = "CATALOG#fixture-blake-private"
FALL_CODE = "JOINPK3149FALL01"
SPRING_CODE = "JOINCRW529SPRNG1"
OLD_CODE = "JOINPK3149OLD001"
TAKEN_CODE = FALL_CODE
FREE_CODE = "JOINPK3149FREE01"

_PROFILE_OF = {persona: PROFILES[persona]["profileId"] for persona in PROFILES}
_CAMPAIGN_OF = {persona: PROFILES[persona]["campaignId"] for persona in PROFILES}


@pytest.fixture
def seeded(
    units_table: Any,
    unit_campaigns_table: Any,
    profiles_table: Any,
    campaigns_table: Any,
    shares_table: Any,
    catalogs_table: Any,
) -> Dict[str, Any]:
    return seed_show_sell_fixtures(
        units_table,
        profiles_table=profiles_table,
        campaigns_table=campaigns_table,
        shares_table=shares_table,
        unit_campaigns_table=unit_campaigns_table,
        catalogs_table=catalogs_table,
    )


def _call(
    field: str,
    caller: Any,
    *,
    input: Dict[str, Any] | None = None,
    arguments: Dict[str, Any] | None = None,
) -> Any:
    return handle_unit_campaign_operation(unit_operation_event(field, caller, input=input, arguments=arguments), None)


def _idem(key: str = "op-1") -> Dict[str, Any]:
    return {"idempotencyKey": key}


def _create_input(unit_id: str = PACK_3149, catalog_id: str = DEFAULT_CATALOG, key: str = "op-1") -> Dict[str, Any]:
    return {
        "unitId": unit_id,
        "campaignName": "Pack 3149 Winter Show & Sell",
        "campaignYear": 2027,
        "catalogId": catalog_id,
        "idempotency": _idem(key),
    }


def _read_campaign(unit_campaign_id: str) -> Dict[str, Any]:
    campaign = ucm.read_unit_campaign(unit_campaign_id)
    assert campaign is not None
    return campaign


def _read_membership(unit_campaign_id: str, persona: str) -> Dict[str, Any]:
    membership = ucm.read_membership(unit_campaign_id, _PROFILE_OF[persona])
    assert membership is not None
    return membership


def _scout_campaign(persona: str) -> Dict[str, Any]:
    campaign = ucm.read_scout_campaign(_CAMPAIGN_OF[persona])
    assert campaign is not None
    return campaign


def _scan(table: Any, pk: str) -> List[Dict[str, Any]]:
    return list(table.query(KeyConditionExpression="pk = :pk", ExpressionAttributeValues={":pk": pk})["Items"])


def _membership_rows(table: Any, unit_campaign_id: str) -> List[Dict[str, Any]]:
    return [row for row in _scan(table, f"UNIT_CAMPAIGN#{unit_campaign_id}") if str(row["sk"]).startswith("MEMBERSHIP")]


def _activate_campaign(unit_campaigns_table: Any, unit_campaign_id: str) -> None:
    unit_campaigns_table.update_item(
        Key=ucm.unit_campaign_metadata_key(unit_campaign_id),
        UpdateExpression="SET #active = :true",
        ExpressionAttributeNames={"#active": "isActive"},
        ExpressionAttributeValues={":true": True},
    )


def _set_campaign_catalog(unit_campaigns_table: Any, unit_campaign_id: str, catalog_id: str) -> None:
    unit_campaigns_table.update_item(
        Key=ucm.unit_campaign_metadata_key(unit_campaign_id),
        UpdateExpression="SET #catalog = :catalog",
        ExpressionAttributeNames={"#catalog": "catalogId"},
        ExpressionAttributeValues={":catalog": catalog_id},
    )


def test_create_writes_the_campaign_and_its_pointer_together(seeded: Dict[str, Any], unit_campaigns_table: Any) -> None:
    result = _call(CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input=_create_input())
    assert isinstance(result, dict)
    unit_campaign_id = str(result["unitCampaignId"])
    assert result["campaignName"] == "Pack 3149 Winter Show & Sell"
    assert result["campaignYear"] == 2027
    assert result["catalogId"] == DEFAULT_CATALOG
    assert result["unitId"] == PACK_3149
    assert result["isActive"] is True
    assert result["version"] == 1
    assert result["createdByAccountId"] == AVERY
    assert set(result) == {
        "unitCampaignId",
        "unitId",
        "campaignName",
        "campaignYear",
        "catalogId",
        "catalogName",
        "joinCode",
        "isActive",
        "version",
        "createdAt",
        "updatedAt",
        "createdByAccountId",
        "updatedByAccountId",
    }

    stored = _read_campaign(unit_campaign_id)
    assert stored["joinCode"] == result["joinCode"]
    assert ucm.is_valid_join_code(str(stored["joinCode"]))
    pointers = _scan(unit_campaigns_table, f"JOIN_CODE#{stored['joinCode']}")
    assert [pointer["unitCampaignId"] for pointer in pointers] == [unit_campaign_id]
    assert ucm.resolve_join_code(str(stored["joinCode"])) is not None


def test_generated_identity_and_code_survive_a_rename(seeded: Dict[str, Any]) -> None:
    created = _call(CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input=_create_input())
    renamed = _call(
        UPDATE_UNIT_CAMPAIGN_FIELD,
        "Avery",
        input={
            "unitCampaignId": created["unitCampaignId"],
            "campaignName": "Pack 3149 Midwinter Show & Sell",
            "version": {"expectedVersion": created["version"]},
            "idempotency": _idem("op-2"),
        },
    )
    assert renamed["unitCampaignId"] == created["unitCampaignId"]
    assert renamed["joinCode"] == created["joinCode"]
    resolved = ucm.resolve_join_code(str(created["joinCode"]))
    assert resolved is not None and resolved["unitCampaignId"] == created["unitCampaignId"]


def test_create_is_refused_without_a_grant_on_the_unit(seeded: Dict[str, Any], unit_campaigns_table: Any) -> None:
    payload = assert_is_error(_call(CREATE_UNIT_CAMPAIGN_FIELD, "Blake", input=_create_input()), ErrorCode.NOT_FOUND)
    assert payload["message"] == "Unit not found"
    assert _scan(unit_campaigns_table, f"JOIN_CODE#{FREE_CODE}") == []


def test_create_requires_a_catalog_that_exists_and_is_selectable(seeded: Dict[str, Any]) -> None:
    for catalog_id, expected in (
        ("CATALOG#never-seeded", ErrorCode.NOT_FOUND),
        (DELETED_CATALOG, ErrorCode.INVALID_INPUT),
    ):
        assert_is_error(
            _call(CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input=_create_input(catalog_id=catalog_id)),
            expected,
        )


def test_create_commits_the_catalog_usage_guard_and_refuses_a_catalog_deleted_mid_create(
    seeded: Dict[str, Any], catalogs_table: Any, unit_campaigns_table: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = _call(CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input=_create_input(key="guard-1"))
    catalog = catalogs_table.get_item(Key={"catalogId": DEFAULT_CATALOG})["Item"]
    assert catalog["unitCampaignCount"] == 1
    campaigns_before = unit_campaigns_table.scan()["Items"]

    real_read_catalog = ucm.read_catalog

    def read_then_soft_delete(catalog_id: str) -> Any:
        seen = real_read_catalog(catalog_id)
        catalogs_table.update_item(
            Key={"catalogId": catalog_id},
            UpdateExpression="SET isDeleted = :yes",
            ExpressionAttributeValues={":yes": True},
        )
        return seen

    monkeypatch.setattr(ucm, "read_catalog", read_then_soft_delete)
    error = assert_is_error(
        _call(CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input=_create_input(key="guard-race")),
        ErrorCode.CONFLICT,
    )
    assert error
    monkeypatch.undo()
    assert unit_campaigns_table.scan()["Items"] == campaigns_before
    assert len(_scan(unit_campaigns_table, f"JOIN_CODE#{created['joinCode']}")) == 1


def test_create_refuses_a_catalog_another_account_keeps_private(
    seeded: Dict[str, Any], unit_campaigns_table: Any, catalogs_table: Any
) -> None:
    catalogs_table.put_item(Item=catalog_item(BLAKE_PRIVATE_CATALOG, "Blake Private Catalog", owner="Blake"))
    campaigns_before = len(_scan(unit_campaigns_table, "UNIT_CAMPAIGN#"))
    pointers_before = len(_scan(unit_campaigns_table, "JOIN_CODE#"))

    assert_is_error(
        _call(CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input=_create_input(catalog_id=BLAKE_PRIVATE_CATALOG)),
        ErrorCode.NOT_FOUND,
    )

    assert len(_scan(unit_campaigns_table, "UNIT_CAMPAIGN#")) == campaigns_before
    assert len(_scan(unit_campaigns_table, "JOIN_CODE#")) == pointers_before


def test_campaign_catalog_refuses_a_catalog_its_creator_could_not_see(
    seeded: Dict[str, Any], unit_campaigns_table: Any, catalogs_table: Any
) -> None:
    catalogs_table.put_item(Item=catalog_item(BLAKE_PRIVATE_CATALOG, "Blake Private Catalog", owner="Blake"))
    created = _call(CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input=_create_input())
    unit_campaigns_table.update_item(
        Key=ucm.unit_campaign_metadata_key(created["unitCampaignId"]),
        UpdateExpression="SET catalogId = :catalog_id",
        ExpressionAttributeValues={":catalog_id": BLAKE_PRIVATE_CATALOG},
    )

    assert_is_error(
        _call(UNIT_CAMPAIGN_CATALOG_FIELD, "Avery", arguments={"unitCampaignId": created["unitCampaignId"]}),
        ErrorCode.NOT_FOUND,
    )


def test_campaign_catalog_reads_the_catalog_a_fellow_admin_built_the_campaign_on(
    seeded: Dict[str, Any], units_table: Any
) -> None:
    units_table.put_item(Item=grant_item(PACK_3149, "Taylor", created_by="Avery"))
    created = _call(CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input=_create_input())

    result = _call(UNIT_CAMPAIGN_CATALOG_FIELD, "Taylor", arguments={"unitCampaignId": created["unitCampaignId"]})

    assert result["catalogId"] == DEFAULT_CATALOG


def test_two_creates_drawing_one_join_code_leave_one_reservation(
    seeded: Dict[str, Any], unit_campaigns_table: Any, monkeypatch: Any
) -> None:
    contested = "JOINTESTCODE1234"
    monkeypatch.setattr(ucm, "new_join_code", lambda: contested)
    monkeypatch.setattr(ucm, "join_code_taken", lambda *_args, **_kwargs: False)

    first = _call(CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input=_create_input(key="race-1"))
    second = _call(CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input=_create_input(key="race-2"))

    assert_is_error(second, ErrorCode.CONFLICT)
    assert first["joinCode"] == contested
    assert len(_scan(unit_campaigns_table, f"JOIN_CODE#{contested}")) == 1
    resolved = ucm.resolve_join_code(contested)
    assert resolved is not None
    assert resolved["unitCampaignId"] == first["unitCampaignId"]


def test_create_validates_name_and_year(seeded: Dict[str, Any]) -> None:
    for index, (name, year) in enumerate(
        (("  ", 2027), ("Valid name", 1899), ("Valid name", 2101), ("Valid name", "soon"))
    ):
        body = _create_input(key=f"op-validate-{index}")
        body["campaignName"] = name
        body["campaignYear"] = year
        assert_is_error(_call(CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input=body), ErrorCode.INVALID_INPUT)


def test_create_replays_without_a_second_campaign(seeded: Dict[str, Any], unit_campaigns_table: Any) -> None:
    turn = _create_input()
    first = _call(CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input=turn)
    second = _call(CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input=turn)
    assert second == first
    assert _scan(unit_campaigns_table, f"UNIT_CAMPAIGN#{first['unitCampaignId']}")
    assert len(_scan(unit_campaigns_table, f"JOIN_CODE#{first['joinCode']}")) == 1


def test_same_key_with_a_different_body_is_refused(seeded: Dict[str, Any]) -> None:
    base = _create_input()
    _call(CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input=base)
    assert_is_error(
        _call(CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input={**base, "campaignYear": 2028}), ErrorCode.INVALID_INPUT
    )


def test_a_colliding_join_code_is_regenerated_then_exhausted(
    seeded: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    codes = iter([TAKEN_CODE, TAKEN_CODE, FREE_CODE])
    monkeypatch.setattr(ucm, "new_join_code", lambda: next(codes))
    result = _call(CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input=_create_input())
    assert result["joinCode"] == FREE_CODE
    assert ucm.resolve_join_code(FREE_CODE) is not None

    monkeypatch.setattr(ucm, "new_join_code", lambda: TAKEN_CODE)
    assert_is_error(
        _call(CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input=_create_input(key="op-exhausted")), ErrorCode.CONFLICT
    )
    assert len(_scan(_table("unit_campaigns"), f"JOIN_CODE#{FREE_CODE}")) == 1


def _table(name: str) -> Any:
    from src.utils.dynamodb import tables

    return getattr(tables, name)


def test_anonymous_create_writes_nothing(seeded: Dict[str, Any], unit_campaigns_table: Any) -> None:
    assert_is_error(_call(CREATE_UNIT_CAMPAIGN_FIELD, None, input=_create_input()), ErrorCode.UNAUTHORIZED)
    assert _scan(unit_campaigns_table, f"JOIN_CODE#{FREE_CODE}") == []


def _update(
    unit_campaign_id: str, caller: str, changes: Dict[str, Any], expected_version: int, key: str = "op-1"
) -> Any:
    return _call(
        UPDATE_UNIT_CAMPAIGN_FIELD,
        caller,
        input={
            "unitCampaignId": unit_campaign_id,
            **changes,
            "version": {"expectedVersion": expected_version},
            "idempotency": _idem(key),
        },
    )


def test_rename_and_deactivate_touch_nothing_else(seeded: Dict[str, Any]) -> None:
    before = _read_campaign(PACK_3149_FALL)
    membership_before = _read_membership(PACK_3149_FALL, "Devon")
    guard_before = ucm.read_membership_guard(_CAMPAIGN_OF["Devon"])
    scout_before = _scout_campaign("Devon")

    result = _update(
        PACK_3149_FALL,
        "Avery",
        {"campaignName": "Pack 3149 Fall Show & Sell (closed)", "isActive": False},
        int(before["version"]),
    )
    assert result["campaignName"] == "Pack 3149 Fall Show & Sell (closed)"
    assert result["isActive"] is False
    assert result["version"] == int(before["version"]) + 1
    assert result["updatedByAccountId"] == AVERY

    after = _read_campaign(PACK_3149_FALL)
    assert after["catalogId"] == before["catalogId"]
    assert after["joinCode"] == before["joinCode"]
    assert after["unitId"] == before["unitId"]

    assert _read_membership(PACK_3149_FALL, "Devon") == membership_before
    assert ucm.read_membership_guard(_CAMPAIGN_OF["Devon"]) == guard_before
    assert _scout_campaign("Devon") == scout_before
    assert ucm.find_join_code_pointers(str(before["joinCode"]))[0]["unitCampaignId"] == PACK_3149_FALL


def test_immutable_fields_are_refused_not_ignored(seeded: Dict[str, Any]) -> None:
    for field, value in (
        ("catalogId", "CATALOG#fixture-public"),
        ("unitId", CREW_529),
        ("joinCode", FREE_CODE),
        ("createdAt", "2020-01-01T00:00:00+00:00"),
        ("createdByAccountId", BLAKE),
    ):
        payload = assert_is_error(
            _update(PACK_3149_FALL, "Avery", {field: value}, 1, key=f"op-immutable-{field}"),
            ErrorCode.INVALID_INPUT,
        )
        assert field in str(payload["message"])
    assert _read_campaign(PACK_3149_FALL)["catalogId"] == DEFAULT_CATALOG

    assert_is_error(
        _call(
            UPDATE_UNIT_CAMPAIGN_FIELD,
            "Avery",
            input={
                "unitCampaignId": PACK_3149_FALL,
                "campaignName": "Renamed",
                "version": 1,
                "idempotency": _idem("op-version-scalar"),
            },
        ),
        ErrorCode.INVALID_INPUT,
    )


def test_a_stale_version_loses_the_write(seeded: Dict[str, Any]) -> None:
    assert_is_error(_update(PACK_3149_FALL, "Avery", {"isActive": False}, 7), ErrorCode.CONFLICT)
    assert _read_campaign(PACK_3149_FALL)["isActive"] is True


def test_an_update_must_change_something_and_is_active_is_a_boolean(seeded: Dict[str, Any]) -> None:
    assert_is_error(_update(PACK_3149_FALL, "Avery", {}, 1, key="op-empty"), ErrorCode.INVALID_INPUT)
    assert_is_error(_update(PACK_3149_FALL, "Avery", {"isActive": "false"}, 1, key="op-str"), ErrorCode.INVALID_INPUT)
    assert_is_error(
        _update(PACK_3149_FALL, "Avery", {"campaignName": "  "}, 1, key="op-blank"), ErrorCode.INVALID_INPUT
    )


def test_the_campaign_year_moves_with_the_season_it_names(seeded: Dict[str, Any]) -> None:
    renamed = _update(PACK_3149_FALL, "Avery", {"campaignYear": 2027, "campaignName": "Pack 3149 Fall Show & Sell"}, 1)
    assert renamed["campaignYear"] == 2027
    assert renamed["campaignName"] == "Pack 3149 Fall Show & Sell"
    assert_is_error(_update(PACK_3149_FALL, "Avery", {"campaignYear": 1899}, 2, key="op-year"), ErrorCode.INVALID_INPUT)
    assert _read_campaign(PACK_3149_FALL)["campaignYear"] == 2027


def test_a_replayed_create_answers_the_original_result_even_after_the_rows_moved(
    seeded: Dict[str, Any], unit_campaigns_table: Any
) -> None:
    created = _call(CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input=_create_input())
    _update(str(created["unitCampaignId"]), "Avery", {"campaignName": "Renamed After"}, 1)
    replayed = _call(CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input=_create_input())
    assert replayed == created
    assert _read_campaign(str(created["unitCampaignId"]))["campaignName"] == "Renamed After"


def test_update_is_refused_for_a_campaign_of_another_unit(seeded: Dict[str, Any]) -> None:
    assert_is_error(_update(PACK_3149_FALL, "Riley", {"isActive": False}, 1, key="op-auth-1"), ErrorCode.NOT_FOUND)
    assert_is_error(_update(CREW_529_SPRING, "Riley", {"isActive": False}, 1, key="op-auth-2"), ErrorCode.NOT_FOUND)
    assert _read_campaign(PACK_3149_FALL)["isActive"] is True
    assert _read_campaign(CREW_529_SPRING)["isActive"] is True


def test_update_replays_without_a_second_version_bump(seeded: Dict[str, Any]) -> None:
    turn = {"campaignName": "Renamed Once"}
    first = _update(PACK_3149_FALL, "Avery", turn, 1)
    second = _update(PACK_3149_FALL, "Avery", turn, 1)
    assert second == first
    assert _read_campaign(PACK_3149_FALL)["version"] == 2


def test_a_deactivated_campaign_cannot_be_joined(seeded: Dict[str, Any]) -> None:
    _update(PACK_3149_FALL, "Avery", {"isActive": False}, 1)
    assert_is_error(
        _call(
            JOIN_UNIT_CAMPAIGN_FIELD,
            "Blake",
            input={"joinCode": FALL_CODE, "campaignId": _CAMPAIGN_OF["Blake"], "idempotency": _idem()},
        ),
        ErrorCode.NOT_FOUND,
    )
    assert ucm.read_membership(PACK_3149_FALL, _PROFILE_OF["Blake"]) is None
    assert ucm.resolve_join_code(FALL_CODE, require_active=False) is not None


def test_any_signed_in_account_sees_only_the_preview_fields(seeded: Dict[str, Any]) -> None:
    unit = unit_models.read_unit(PACK_3149)
    result = _call(JOIN_PREVIEW_FIELD, "Blake", arguments={"joinCode": FALL_CODE})
    assert result == {
        "unitDisplayName": str(unit["displayName"]),
        "campaignName": "Pack 3149 Fall Show & Sell",
        "campaignYear": 2026,
        "catalogName": "Fixture Default Catalog",
        "isActive": True,
    }
    assert not {"unitId", "unitCampaignId", "catalogId", "joinCode", "version"} & set(result)


@pytest.mark.parametrize(
    ("update_expression", "expression_values"),
    [
        ("REMOVE #displayName", None),
        ("SET #displayName = :empty", {":empty": ""}),
    ],
)
def test_preview_names_a_unit_with_no_chosen_display_name(
    seeded: Dict[str, Any],
    units_table: Any,
    update_expression: str,
    expression_values: Dict[str, Any] | None,
) -> None:
    update_kwargs: Dict[str, Any] = {
        "Key": {"pk": f"UNIT#{PACK_3149}", "sk": "METADATA"},
        "UpdateExpression": update_expression,
        "ExpressionAttributeNames": {"#displayName": "displayName"},
    }
    if expression_values is not None:
        update_kwargs["ExpressionAttributeValues"] = expression_values
    units_table.update_item(**update_kwargs)
    unit = unit_models.read_unit(PACK_3149)
    assert unit is not None
    result = _call(JOIN_PREVIEW_FIELD, "Blake", arguments={"joinCode": FALL_CODE})
    expected = unit_models.generated_display_name(
        str(unit["unitType"]),
        int(unit["unitNumber"]),
        str(unit["city"]),
        str(unit["state"]),
    )
    assert result["unitDisplayName"] == expected
    assert result["unitDisplayName"] == "Pack 3149 - Aurora, CO"


def test_unknown_inactive_and_dangling_codes_answer_alike(seeded: Dict[str, Any], unit_campaigns_table: Any) -> None:
    messages = set()
    for code in ("AAAAAAAAAAAAAAAA", OLD_CODE):
        error = assert_is_error(_call(JOIN_PREVIEW_FIELD, "Blake", arguments={"joinCode": code}), ErrorCode.NOT_FOUND)
        messages.add(str(error["message"]))
    assert len(messages) == 1
    assert_is_error(_call(JOIN_PREVIEW_FIELD, "Blake", arguments={"joinCode": "short"}), ErrorCode.INVALID_INPUT)

    unit_campaigns_table.delete_item(Key=ucm.unit_campaign_metadata_key(PACK_3149_FALL))
    assert_is_error(_call(JOIN_PREVIEW_FIELD, "Blake", arguments={"joinCode": FALL_CODE}), ErrorCode.NOT_FOUND)


def test_preview_cannot_answer_with_a_missing_catalog(seeded: Dict[str, Any], catalogs_table: Any) -> None:
    catalogs_table.delete_item(Key={"catalogId": DEFAULT_CATALOG})
    assert_is_error(_call(JOIN_PREVIEW_FIELD, "Blake", arguments={"joinCode": FALL_CODE}), ErrorCode.NOT_FOUND)


def test_anonymous_join_preview_is_refused(seeded: Dict[str, Any]) -> None:
    assert_is_error(_call(JOIN_PREVIEW_FIELD, None, arguments={"joinCode": FALL_CODE}), ErrorCode.UNAUTHORIZED)


def test_join_context_resolves_exact_catalog_and_unit_defaults_with_custom_name(
    seeded: Dict[str, Any], units_table: Any
) -> None:
    units_table.update_item(
        Key={"pk": f"UNIT#{PACK_3149}", "sk": "METADATA"},
        UpdateExpression="SET #displayName = :name",
        ExpressionAttributeNames={"#displayName": "displayName"},
        ExpressionAttributeValues={":name": "Pack 3149 Fall Popcorn Season"},
    )
    result = _call(
        JOIN_CONTEXT_FIELD,
        "Blake",
        arguments={"joinCode": FALL_CODE, "profileId": _PROFILE_OF["Blake"]},
    )
    assert result == {
        "unitCampaignId": str(ucm.resolve_join_code(FALL_CODE)["unitCampaignId"]),
        "catalogId": DEFAULT_CATALOG,
        "unitType": "Pack",
        "unitNumber": 3149,
        "city": "Aurora",
        "state": "CO",
    }


def test_join_context_allows_write_share_and_refuses_read_only_share(seeded: Dict[str, Any]) -> None:
    shared = _call(
        JOIN_CONTEXT_FIELD,
        "Taylor",
        arguments={"joinCode": FALL_CODE, "profileId": _PROFILE_OF["Devon"]},
    )
    assert shared["catalogId"] == DEFAULT_CATALOG
    assert_is_error(
        _call(JOIN_CONTEXT_FIELD, "Riley", arguments={"joinCode": FALL_CODE, "profileId": _PROFILE_OF["Avery"]}),
        ErrorCode.FORBIDDEN,
    )
    assert_is_error(
        _call(JOIN_CONTEXT_FIELD, None, arguments={"joinCode": FALL_CODE, "profileId": _PROFILE_OF["Blake"]}),
        ErrorCode.UNAUTHORIZED,
    )


def test_join_context_answers_unknown_when_the_unit_is_gone(seeded: Dict[str, Any], units_table: Any) -> None:
    units_table.delete_item(Key={"pk": f"UNIT#{PACK_3149}", "sk": "METADATA"})
    assert_is_error(
        _call(JOIN_CONTEXT_FIELD, "Blake", arguments={"joinCode": FALL_CODE, "profileId": _PROFILE_OF["Blake"]}),
        ErrorCode.NOT_FOUND,
    )


def test_join_context_answers_unknown_when_the_catalog_is_gone(seeded: Dict[str, Any], catalogs_table: Any) -> None:
    catalogs_table.delete_item(Key={"catalogId": DEFAULT_CATALOG})
    assert_is_error(
        _call(JOIN_CONTEXT_FIELD, "Blake", arguments={"joinCode": FALL_CODE, "profileId": _PROFILE_OF["Blake"]}),
        ErrorCode.NOT_FOUND,
    )


def _join(caller: str, join_code: str, campaign_id: str, key: str = "op-1") -> Any:
    return _call(
        JOIN_UNIT_CAMPAIGN_FIELD,
        caller,
        input={"joinCode": join_code, "campaignId": campaign_id, "idempotency": _idem(key)},
    )


def test_join_moves_membership_guard_and_link_together(seeded: Dict[str, Any]) -> None:
    result = _join("Blake", FALL_CODE, _CAMPAIGN_OF["Blake"])
    assert result["unitCampaignId"] == PACK_3149_FALL
    assert result["unitId"] == PACK_3149
    assert result["campaignId"] == _CAMPAIGN_OF["Blake"]
    assert result["profileId"] == _PROFILE_OF["Blake"]
    assert result["status"] == "ACTIVE"
    assert result["joinedByAccountId"] == BLAKE
    assert result["version"] == 1
    assert result["removedAt"] is None and result["removedByAccountId"] is None

    assert _read_membership(PACK_3149_FALL, "Blake")["status"] == "ACTIVE"
    guard = ucm.read_membership_guard(_CAMPAIGN_OF["Blake"])
    assert guard is not None and ucm.guard_active_unit_campaign_id(guard) == PACK_3149_FALL
    scout = _scout_campaign("Blake")
    assert scout["unitId"] == PACK_3149 and scout["unitCampaignId"] == PACK_3149_FALL


def test_a_write_share_may_join_on_the_owner_s_behalf(seeded: Dict[str, Any], unit_campaigns_table: Any) -> None:
    _remove("Avery", PACK_3149_FALL, _CAMPAIGN_OF["Devon"], 1, 1)
    _set_campaign_catalog(unit_campaigns_table, CREW_529_SPRING, DEFAULT_CATALOG)
    result = _join("Taylor", SPRING_CODE, _CAMPAIGN_OF["Devon"], key="op-taylor")
    assert result["profileId"] == _PROFILE_OF["Devon"]
    assert result["campaignId"] == _CAMPAIGN_OF["Devon"]
    assert result["joinedByAccountId"] == TAYLOR
    assert _read_membership(CREW_529_SPRING, "Devon")["status"] == "ACTIVE"


def test_read_only_and_substituted_campaigns_are_refused(seeded: Dict[str, Any]) -> None:
    assert_is_error(_join("Riley", FALL_CODE, _CAMPAIGN_OF["Avery"]), ErrorCode.FORBIDDEN)
    assert_is_error(_join("Emery", FALL_CODE, _CAMPAIGN_OF["Avery"]), ErrorCode.FORBIDDEN)
    assert ucm.read_membership(PACK_3149_FALL, _PROFILE_OF["Avery"]) is None
    assert ucm.read_membership_guard(_CAMPAIGN_OF["Avery"]) is None


def test_join_needs_a_known_campaign_and_a_usable_code(seeded: Dict[str, Any]) -> None:
    assert_is_error(_join("Blake", FALL_CODE, "CAMPAIGN#never-seeded"), ErrorCode.NOT_FOUND)
    assert_is_error(_join("Blake", "AAAAAAAAAAAAAAAA", _CAMPAIGN_OF["Blake"]), ErrorCode.NOT_FOUND)
    assert_is_error(_join("Blake", OLD_CODE, _CAMPAIGN_OF["Blake"]), ErrorCode.NOT_FOUND)
    assert_is_error(_join("Blake", "short", _CAMPAIGN_OF["Blake"]), ErrorCode.INVALID_INPUT)


def test_join_refuses_a_scout_campaign_on_a_different_catalog(seeded: Dict[str, Any], campaigns_table: Any) -> None:
    assert _read_campaign(CREW_529_SPRING)["catalogId"] != _scout_campaign("Blake")["catalogId"]
    payload = assert_is_error(_join("Blake", SPRING_CODE, _CAMPAIGN_OF["Blake"]), ErrorCode.INVALID_INPUT)
    assert payload["message"] == "The Scout Campaign's catalog must match the Unit Campaign's catalog before joining."
    assert ucm.read_membership(CREW_529_SPRING, _PROFILE_OF["Blake"]) is None
    assert ucm.read_membership_guard(_CAMPAIGN_OF["Blake"]) is None
    assert _scout_campaign("Blake").get("unitCampaignId") is None

    campaigns_table.update_item(
        Key={"profileId": _PROFILE_OF["Blake"], "campaignId": _CAMPAIGN_OF["Blake"]},
        UpdateExpression="SET #catalog = :catalog",
        ExpressionAttributeNames={"#catalog": "catalogId"},
        ExpressionAttributeValues={":catalog": "fixture-public"},
    )
    joined = _join("Blake", SPRING_CODE, _CAMPAIGN_OF["Blake"])
    assert joined["status"] == "ACTIVE"
    assert ucm.guard_active_unit_campaign_id(ucm.read_membership_guard(_CAMPAIGN_OF["Blake"])) == CREW_529_SPRING


def test_a_catalog_edit_racing_join_cancels_the_join_at_commit(
    seeded: Dict[str, Any], campaigns_table: Any, unit_campaigns_table: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.handlers import unit_operations

    _set_campaign_catalog(unit_campaigns_table, CREW_529_SPRING, DEFAULT_CATALOG)
    real_execute = unit_operations.IdempotentMutationRunner.execute

    def _edit_catalog_then_execute(self: Any, *args: Any, **kwargs: Any) -> Any:
        campaigns_table.update_item(
            Key={"profileId": _PROFILE_OF["Blake"], "campaignId": _CAMPAIGN_OF["Blake"]},
            UpdateExpression="SET #catalog = :catalog",
            ExpressionAttributeNames={"#catalog": "catalogId"},
            ExpressionAttributeValues={":catalog": "CATALOG#fixture-public"},
        )
        return real_execute(self, *args, **kwargs)

    monkeypatch.setattr(unit_operations.IdempotentMutationRunner, "execute", _edit_catalog_then_execute)

    assert_is_error(_join("Blake", SPRING_CODE, _CAMPAIGN_OF["Blake"]), ErrorCode.CONFLICT)
    assert ucm.read_membership(CREW_529_SPRING, _PROFILE_OF["Blake"]) is None
    assert ucm.read_membership_guard(_CAMPAIGN_OF["Blake"]) is None
    assert "unitCampaignId" not in _scout_campaign("Blake")


def test_one_scout_campaign_holds_one_active_join(seeded: Dict[str, Any]) -> None:
    assert_is_error(_join("Devon", SPRING_CODE, _CAMPAIGN_OF["Devon"]), ErrorCode.CONFLICT)
    assert ucm.read_membership(CREW_529_SPRING, _PROFILE_OF["Devon"]) is None
    assert ucm.guard_active_unit_campaign_id(ucm.read_membership_guard(_CAMPAIGN_OF["Devon"])) == PACK_3149_FALL


def test_rejoining_the_same_roster_is_a_conflict(seeded: Dict[str, Any]) -> None:
    assert_is_error(_join("Devon", FALL_CODE, _CAMPAIGN_OF["Devon"]), ErrorCode.CONFLICT)
    assert _read_membership(PACK_3149_FALL, "Devon")["version"] == 1


def test_a_removed_scout_may_join_a_different_unit_campaign(seeded: Dict[str, Any], unit_campaigns_table: Any) -> None:
    _set_campaign_catalog(unit_campaigns_table, CREW_529_SPRING, DEFAULT_CATALOG)
    result = _join("Emery", SPRING_CODE, _CAMPAIGN_OF["Emery"])
    assert result["unitCampaignId"] == CREW_529_SPRING
    assert result["status"] == "ACTIVE"
    assert _read_membership(PACK_3149_OLD, "Emery")["status"] == "REMOVED"
    guard = ucm.read_membership_guard(_CAMPAIGN_OF["Emery"])
    assert guard is not None and ucm.guard_active_unit_campaign_id(guard) == CREW_529_SPRING
    assert _read_campaign(PACK_3149_OLD)["isActive"] is False


def test_reactivating_a_removed_membership_keeps_one_record(seeded: Dict[str, Any], unit_campaigns_table: Any) -> None:
    _activate_campaign(unit_campaigns_table, PACK_3149_OLD)
    before = _read_membership(PACK_3149_OLD, "Emery")
    assert before["status"] == "REMOVED"

    result = _join("Emery", OLD_CODE, _CAMPAIGN_OF["Emery"])
    assert result["unitCampaignId"] == PACK_3149_OLD
    assert result["status"] == "ACTIVE"
    assert result["version"] == int(before["version"]) + 1
    assert result["removedAt"] is None and result["removedByAccountId"] is None

    rows = _membership_rows(unit_campaigns_table, PACK_3149_OLD)
    assert len(rows) == 1
    assert "removedAt" not in rows[0] and "removedByAccountId" not in rows[0]
    guard = ucm.read_membership_guard(_CAMPAIGN_OF["Emery"])
    assert guard is not None and ucm.guard_active_unit_campaign_id(guard) == PACK_3149_OLD


def test_join_replays_without_a_second_membership(seeded: Dict[str, Any]) -> None:
    first = _join("Blake", FALL_CODE, _CAMPAIGN_OF["Blake"])
    second = _join("Blake", FALL_CODE, _CAMPAIGN_OF["Blake"])
    assert second == first
    assert _read_membership(PACK_3149_FALL, "Blake")["version"] == 1
    guard = ucm.read_membership_guard(_CAMPAIGN_OF["Blake"])
    assert guard is not None and int(guard["membershipVersion"]) == 1


def test_two_first_joins_cannot_both_claim_the_slot(
    seeded: Dict[str, Any], unit_campaigns_table: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _join("Taylor", FALL_CODE, _CAMPAIGN_OF["Taylor"])
    _set_campaign_catalog(unit_campaigns_table, CREW_529_SPRING, DEFAULT_CATALOG)
    monkeypatch.setattr(ucm, "read_membership_guard", lambda campaign_id: None)
    assert_is_error(_join("Taylor", SPRING_CODE, _CAMPAIGN_OF["Taylor"], key="op-race"), ErrorCode.CONFLICT)
    assert ucm.read_membership(CREW_529_SPRING, _PROFILE_OF["Taylor"]) is None
    assert _scout_campaign("Taylor")["unitCampaignId"] == PACK_3149_FALL


def test_a_join_replay_answers_the_join_not_the_removal_that_followed(
    seeded: Dict[str, Any], unit_campaigns_table: Any
) -> None:
    joined = _join("Blake", FALL_CODE, _CAMPAIGN_OF["Blake"], key="join-blake-1")
    assert joined["status"] == "ACTIVE"
    guard = ucm.read_membership_guard(_CAMPAIGN_OF["Blake"])
    assert guard is not None and int(guard["membershipVersion"]) == 1
    removed = _remove("Avery", PACK_3149_FALL, _CAMPAIGN_OF["Blake"], 1, 1)
    assert removed["status"] == "REMOVED" and removed["removedByAccountId"] == AVERY, removed
    replayed = _join("Blake", FALL_CODE, _CAMPAIGN_OF["Blake"], key="join-blake-1")
    assert replayed == joined
    assert _read_membership(PACK_3149_FALL, "Blake")["status"] == "REMOVED"
    assert ucm.guard_active_unit_campaign_id(ucm.read_membership_guard(_CAMPAIGN_OF["Blake"])) is None


def test_a_revoked_collaborator_cannot_replay_a_completed_join(
    seeded: Dict[str, Any], shares_table: Any, unit_campaigns_table: Any
) -> None:
    """Current Profile WRITE authorization runs before the replay short-circuit.

    Taylor joins Devon's Campaign through a WRITE share. Once that share is
    revoked, retrying the same completed join key must answer FORBIDDEN rather
    than replay the stored ACTIVE membership payload.
    """
    _remove("Avery", PACK_3149_FALL, _CAMPAIGN_OF["Devon"], 1, 1)
    _set_campaign_catalog(unit_campaigns_table, CREW_529_SPRING, DEFAULT_CATALOG)
    joined = _join("Taylor", SPRING_CODE, _CAMPAIGN_OF["Devon"], key="join-devon-taylor")
    assert joined["status"] == "ACTIVE"
    assert joined["joinedByAccountId"] == TAYLOR

    shares_table.delete_item(Key={"profileId": _PROFILE_OF["Devon"], "targetAccountId": f"ACCOUNT#{TAYLOR}"})

    refused = assert_is_error(
        _join("Taylor", SPRING_CODE, _CAMPAIGN_OF["Devon"], key="join-devon-taylor"), ErrorCode.FORBIDDEN
    )
    assert "WRITE" in refused["message"]
    # The refused retry neither re-joins the Scout nor returns the stored membership.
    assert _read_membership(CREW_529_SPRING, "Devon")["version"] == 1
    assert _scout_campaign("Devon")["unitCampaignId"] == CREW_529_SPRING


def test_a_roster_entry_for_another_scout_campaign_conflicts(seeded: Dict[str, Any], unit_campaigns_table: Any) -> None:
    unit_campaigns_table.put_item(
        Item=unit_campaign_membership_item(
            PACK_3149_FALL, PACK_3149, _CAMPAIGN_OF["Avery"], _PROFILE_OF["Blake"], joined_by="Blake"
        )
    )
    assert_is_error(_join("Blake", FALL_CODE, _CAMPAIGN_OF["Blake"]), ErrorCode.CONFLICT)
    assert _read_membership(PACK_3149_FALL, "Blake")["campaignId"] == _CAMPAIGN_OF["Avery"]


def test_anonymous_join_writes_nothing(seeded: Dict[str, Any]) -> None:
    assert_is_error(_join(None, FALL_CODE, _CAMPAIGN_OF["Blake"]), ErrorCode.UNAUTHORIZED)
    assert ucm.read_membership(PACK_3149_FALL, _PROFILE_OF["Blake"]) is None
    assert ucm.read_membership_guard(_CAMPAIGN_OF["Blake"]) is None
    assert _scout_campaign("Blake").get("unitCampaignId") is None


def _remove(
    caller: str,
    unit_campaign_id: str,
    campaign_id: str,
    membership_version: int,
    guard_version: int,
    key: str = "op-1",
) -> Any:
    return _call(
        REMOVE_MEMBERSHIP_FIELD,
        caller,
        input={
            "unitCampaignId": unit_campaign_id,
            "campaignId": campaign_id,
            "membershipVersion": {"expectedVersion": membership_version},
            "guardVersion": {"expectedVersion": guard_version},
            "idempotency": _idem(key),
        },
    )


def test_removal_sets_history_and_frees_the_slot(seeded: Dict[str, Any]) -> None:
    result = _remove("Avery", PACK_3149_FALL, _CAMPAIGN_OF["Devon"], 1, 1)
    assert result["status"] == "REMOVED"
    assert result["removedByAccountId"] == AVERY
    assert result["removedAt"] is not None
    assert result["version"] == 2

    guard = ucm.read_membership_guard(_CAMPAIGN_OF["Devon"])
    assert guard is not None
    assert ucm.guard_active_unit_campaign_id(guard) is None
    assert int(guard["membershipVersion"]) == 2


def test_removal_keeps_the_campaign_link_and_the_roster_row(seeded: Dict[str, Any], unit_campaigns_table: Any) -> None:
    link_before = _scout_campaign("Devon")
    _remove("Avery", PACK_3149_FALL, _CAMPAIGN_OF["Devon"], 1, 1)
    assert _scout_campaign("Devon") == link_before
    rows = _membership_rows(unit_campaigns_table, PACK_3149_FALL)
    assert len(rows) == 1
    assert rows[0]["status"] == "REMOVED"


def test_a_signup_racing_removal_loses_its_condition(seeded: Dict[str, Any]) -> None:
    from botocore.exceptions import ClientError

    _remove("Avery", PACK_3149_FALL, _CAMPAIGN_OF["Devon"], 1, 1)
    with pytest.raises(ClientError) as caught:
        _table("unit_campaigns").update_item(
            Key=ucm.membership_key(PACK_3149_FALL, _PROFILE_OF["Devon"]),
            UpdateExpression="SET #signupCount = if_not_exists(#signupCount, :zero) + :one",
            ExpressionAttributeNames={"#signupCount": "signupCount", "#version": "version"},
            ExpressionAttributeValues={":zero": 0, ":one": 1, ":version": 1},
            ConditionExpression="#version = :version",
        )
    assert caught.value.response["Error"]["Code"] == "ConditionalCheckFailedException"
    assert "signupCount" not in _read_membership(PACK_3149_FALL, "Devon")


def test_either_version_being_stale_loses_the_whole_write(seeded: Dict[str, Any]) -> None:
    assert_is_error(_remove("Avery", PACK_3149_FALL, _CAMPAIGN_OF["Devon"], 9, 1), ErrorCode.CONFLICT)
    assert_is_error(_remove("Avery", PACK_3149_FALL, _CAMPAIGN_OF["Devon"], 1, 9), ErrorCode.CONFLICT)
    assert_is_error(_remove("Avery", PACK_3149_FALL, _CAMPAIGN_OF["Devon"], 9, 9), ErrorCode.CONFLICT)
    assert _read_membership(PACK_3149_FALL, "Devon")["status"] == "ACTIVE"
    assert _scout_campaign("Devon")["unitCampaignId"] == PACK_3149_FALL


def test_removal_requires_the_versions_the_caller_read(seeded: Dict[str, Any]) -> None:
    for omitted in ("membershipVersion", "guardVersion"):
        body = {
            "unitCampaignId": PACK_3149_FALL,
            "campaignId": _CAMPAIGN_OF["Devon"],
            "membershipVersion": {"expectedVersion": 1},
            "guardVersion": {"expectedVersion": 1},
            "idempotency": _idem(),
        }
        body.pop(omitted)
        assert_is_error(_call(REMOVE_MEMBERSHIP_FIELD, "Avery", input=body), ErrorCode.INVALID_INPUT)
    for field, value in (
        ("membershipVersion", 0),
        ("membershipVersion", {"expectedVersion": 0}),
        ("membershipVersion", {"expectedVersion": True}),
        ("guardVersion", {"expectedVersion": "one"}),
    ):
        body = {
            "unitCampaignId": PACK_3149_FALL,
            "campaignId": _CAMPAIGN_OF["Devon"],
            "membershipVersion": {"expectedVersion": 1},
            "guardVersion": {"expectedVersion": 1},
            "idempotency": _idem(),
        }
        body[field] = value
        assert_is_error(_call(REMOVE_MEMBERSHIP_FIELD, "Avery", input=body), ErrorCode.INVALID_INPUT)


def test_removal_needs_an_admin_and_a_real_roster_entry(seeded: Dict[str, Any], unit_campaigns_table: Any) -> None:
    assert_is_error(_remove("Blake", PACK_3149_FALL, _CAMPAIGN_OF["Devon"], 1, 1), ErrorCode.NOT_FOUND)
    assert_is_error(_remove("Avery", PACK_3149_FALL, _CAMPAIGN_OF["Blake"], 1, 1), ErrorCode.NOT_FOUND)
    assert_is_error(_remove("Avery", PACK_3149_FALL, "CAMPAIGN#never-seeded", 1, 1), ErrorCode.NOT_FOUND)
    assert_is_error(_remove("Avery", "uc-nope", _CAMPAIGN_OF["Devon"], 1, 1), ErrorCode.NOT_FOUND)

    unit_campaigns_table.put_item(
        Item=unit_campaign_membership_item(
            PACK_3149_FALL, PACK_3149, _CAMPAIGN_OF["Avery"], _PROFILE_OF["Blake"], joined_by="Blake"
        )
    )
    assert_is_error(_remove("Avery", PACK_3149_FALL, _CAMPAIGN_OF["Blake"], 1, 1), ErrorCode.NOT_FOUND)


def test_removal_without_a_guard_row_cannot_half_apply(seeded: Dict[str, Any], unit_campaigns_table: Any) -> None:
    unit_campaigns_table.delete_item(Key=ucm.guard_key(_CAMPAIGN_OF["Devon"]))
    assert_is_error(_remove("Avery", PACK_3149_FALL, _CAMPAIGN_OF["Devon"], 1, 1), ErrorCode.CONFLICT)
    assert _read_membership(PACK_3149_FALL, "Devon")["status"] == "ACTIVE"


def test_removing_a_removed_scout_conflicts(seeded: Dict[str, Any]) -> None:
    membership = _read_membership(PACK_3149_OLD, "Emery")
    guard = ucm.read_membership_guard(_CAMPAIGN_OF["Emery"])
    assert membership["status"] == "REMOVED"
    assert_is_error(
        _remove(
            "Avery",
            PACK_3149_OLD,
            _CAMPAIGN_OF["Emery"],
            int(membership["version"]),
            int(guard["membershipVersion"]) if guard else 1,
        ),
        ErrorCode.CONFLICT,
    )
    assert _read_membership(PACK_3149_OLD, "Emery")["version"] == membership["version"]


def test_removal_replays_without_a_second_transition(seeded: Dict[str, Any]) -> None:
    first = _remove("Avery", PACK_3149_FALL, _CAMPAIGN_OF["Devon"], 1, 1)
    second = _remove("Avery", PACK_3149_FALL, _CAMPAIGN_OF["Devon"], 1, 1)
    assert second == first
    assert _read_membership(PACK_3149_FALL, "Devon")["version"] == 2


def test_admin_gets_the_campaign_with_its_code_and_version(seeded: Dict[str, Any]) -> None:
    result = _call(UNIT_CAMPAIGN_FIELD, "Avery", arguments={"unitCampaignId": PACK_3149_FALL})
    assert result["joinCode"] == FALL_CODE
    assert result["catalogId"] == DEFAULT_CATALOG
    assert result["version"] == 1
    assert result["isActive"] is True


def test_the_admin_query_is_closed_to_a_scout(seeded: Dict[str, Any]) -> None:
    for caller in ("Blake", "Devon", "Riley"):
        assert_is_error(
            _call(UNIT_CAMPAIGN_FIELD, caller, arguments={"unitCampaignId": PACK_3149_FALL}), ErrorCode.NOT_FOUND
        )
    assert_is_error(_call(UNIT_CAMPAIGN_FIELD, "Avery", arguments={"unitCampaignId": "uc-nope"}), ErrorCode.NOT_FOUND)
    assert_is_error(_call(UNIT_CAMPAIGN_FIELD, "Avery", arguments={}), ErrorCode.INVALID_INPUT)


def test_campaigns_are_newest_first_and_filterable(seeded: Dict[str, Any]) -> None:
    everything = _call(UNIT_CAMPAIGNS_FIELD, "Avery", arguments={"unitId": PACK_3149})
    assert [item["unitCampaignId"] for item in everything["items"]] == [PACK_3149_FALL, PACK_3149_OLD]
    assert everything["pageInfo"] == {"endCursor": None, "hasNextPage": False}
    assert all("joinCode" in item for item in everything["items"])
    assert all(item["catalogName"] for item in everything["items"])
    assert all(not str(item["catalogName"]).startswith("CATALOG#") for item in everything["items"])


def test_catalog_name_helpers_handle_missing_or_blank_catalog_names(seeded: Dict[str, Any]) -> None:
    from src.handlers.unit_campaign_operations import _catalog_names_by_id, _read_catalog_name
    from src.utils.dynamodb import tables

    assert _read_catalog_name("CATALOG#does-not-exist") is None
    tables.catalogs.put_item(Item={"catalogId": "CATALOG#blank-name", "catalogName": "   "})
    assert _read_catalog_name("CATALOG#blank-name") is None
    assert _catalog_names_by_id([{"catalogId": "CATALOG#blank-name"}]) == {}

    active = _call(UNIT_CAMPAIGNS_FIELD, "Avery", arguments={"unitId": PACK_3149, "isActive": True})
    assert [item["unitCampaignId"] for item in active["items"]] == [PACK_3149_FALL]
    inactive = _call(UNIT_CAMPAIGNS_FIELD, "Avery", arguments={"unitId": PACK_3149, "isActive": False})
    assert [item["unitCampaignId"] for item in inactive["items"]] == [PACK_3149_OLD]


def test_campaign_listing_is_denied_and_never_crosses_units(seeded: Dict[str, Any]) -> None:
    assert_is_error(_call(UNIT_CAMPAIGNS_FIELD, "Riley", arguments={"unitId": PACK_3149}), ErrorCode.NOT_FOUND)
    assert_is_error(_call(UNIT_CAMPAIGNS_FIELD, "Blake", arguments={"unitId": PACK_3149}), ErrorCode.NOT_FOUND)
    assert _call(UNIT_CAMPAIGNS_FIELD, "Riley", arguments={"unitId": TROOP_7150})["items"] == []
    assert_is_error(
        _call(UNIT_CAMPAIGNS_FIELD, "Avery", arguments={"unitId": PACK_3149, "isActive": "yes"}),
        ErrorCode.INVALID_INPUT,
    )


def test_campaign_pages_walk_the_list_and_a_cursor_stays_in_its_scope(seeded: Dict[str, Any]) -> None:
    first = _call(UNIT_CAMPAIGNS_FIELD, "Avery", arguments={"unitId": PACK_3149, "page": {"limit": 1}})
    assert len(first["items"]) == 1 and first["pageInfo"]["hasNextPage"] is True
    second = _call(
        UNIT_CAMPAIGNS_FIELD,
        "Avery",
        arguments={"unitId": PACK_3149, "page": {"limit": 1, "cursor": first["pageInfo"]["endCursor"]}},
    )
    assert [item["unitCampaignId"] for item in second["items"]] == [PACK_3149_OLD]
    assert second["pageInfo"]["hasNextPage"] is False

    assert_is_error(
        _call(
            UNIT_CAMPAIGNS_FIELD,
            "Avery",
            arguments={
                "unitId": PACK_3149,
                "isActive": True,
                "page": {"limit": 1, "cursor": first["pageInfo"]["endCursor"]},
            },
        ),
        ErrorCode.INVALID_INPUT,
    )


def test_catalog_products_come_back_in_display_order(seeded: Dict[str, Any], catalogs_table: Any) -> None:
    catalogs_table.put_item(
        Item=catalog_item(
            "CATALOG#three-products",
            "Three Product Catalog",
            owner="Avery",
            products=[
                {
                    "productId": "p-3",
                    "productName": "Third",
                    "description": "c3",
                    "price": Decimal("3.00"),
                    "sortOrder": 3,
                },
                {"productId": "p-1", "productName": "First", "price": Decimal("1.00"), "sortOrder": 1},
                {
                    "productId": "p-2",
                    "productName": "Second",
                    "description": "c2",
                    "price": Decimal("2.50"),
                    "sortOrder": 2,
                },
            ],
        )
    )
    created = _call(
        CREATE_UNIT_CAMPAIGN_FIELD,
        "Avery",
        input=_create_input(catalog_id="CATALOG#three-products"),
    )
    result = _call(UNIT_CAMPAIGN_CATALOG_FIELD, "Avery", arguments={"unitCampaignId": created["unitCampaignId"]})
    assert result["catalogId"] == "CATALOG#three-products"
    assert result["catalogName"] == "Three Product Catalog"
    assert [product["productId"] for product in result["products"]] == ["p-1", "p-2", "p-3"]
    assert result["products"][0] == {
        "productId": "p-1",
        "productName": "First",
        "description": None,
        "price": 1.0,
        "sortOrder": 1,
    }
    assert isinstance(result["products"][1]["price"], float)


def test_catalog_reads_are_admin_only_and_a_deleted_catalog_still_reads(
    seeded: Dict[str, Any], catalogs_table: Any
) -> None:
    assert_is_error(
        _call(UNIT_CAMPAIGN_CATALOG_FIELD, "Devon", arguments={"unitCampaignId": PACK_3149_FALL}), ErrorCode.NOT_FOUND
    )
    catalogs_table.update_item(
        Key={"catalogId": DEFAULT_CATALOG},
        UpdateExpression="SET #deleted = :yes",
        ExpressionAttributeNames={"#deleted": "isDeleted"},
        ExpressionAttributeValues={":yes": True},
    )
    result = _call(UNIT_CAMPAIGN_CATALOG_FIELD, "Avery", arguments={"unitCampaignId": PACK_3149_FALL})
    assert result["catalogName"] == "Fixture Default Catalog"

    catalogs_table.delete_item(Key={"catalogId": DEFAULT_CATALOG})
    assert_is_error(
        _call(UNIT_CAMPAIGN_CATALOG_FIELD, "Avery", arguments={"unitCampaignId": PACK_3149_FALL}),
        ErrorCode.NOT_FOUND,
    )


def test_a_catalog_with_no_products_answers_an_empty_sheet(seeded: Dict[str, Any], catalogs_table: Any) -> None:
    catalogs_table.put_item(Item=catalog_item("CATALOG#empty-products", "Empty Catalog", owner="Avery", products=[]))
    created = _call(CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input=_create_input(catalog_id="CATALOG#empty-products"))
    result = _call(UNIT_CAMPAIGN_CATALOG_FIELD, "Avery", arguments={"unitCampaignId": created["unitCampaignId"]})
    assert result["products"] == []


def test_roster_keeps_removed_history_and_filters_by_status(seeded: Dict[str, Any]) -> None:
    _remove("Avery", PACK_3149_FALL, _CAMPAIGN_OF["Devon"], 1, 1)
    roster = _call(UNIT_CAMPAIGN_ROSTER_FIELD, "Avery", arguments={"unitCampaignId": PACK_3149_FALL})
    assert [item["campaignId"] for item in roster["items"]] == [_CAMPAIGN_OF["Devon"]]
    assert roster["items"][0]["status"] == "REMOVED"
    assert roster["items"][0]["removedByAccountId"] == AVERY

    removed_only = _call(
        UNIT_CAMPAIGN_ROSTER_FIELD, "Avery", arguments={"unitCampaignId": PACK_3149_FALL, "status": "REMOVED"}
    )
    assert [item["campaignId"] for item in removed_only["items"]] == [_CAMPAIGN_OF["Devon"]]
    active_only = _call(
        UNIT_CAMPAIGN_ROSTER_FIELD, "Avery", arguments={"unitCampaignId": PACK_3149_FALL, "status": "ACTIVE"}
    )
    assert active_only["items"] == []
    scouts = _call(
        UNIT_CAMPAIGN_ROSTER_FIELD, "Avery", arguments={"unitCampaignId": CREW_529_SPRING, "status": "ACTIVE"}
    )
    assert [item["campaignId"] for item in scouts["items"]] == [_CAMPAIGN_OF["Riley"]]


def test_the_roster_answers_the_version_pair_removal_requires(seeded: Dict[str, Any]) -> None:
    _join("Blake", FALL_CODE, _CAMPAIGN_OF["Blake"])
    roster = _call(
        UNIT_CAMPAIGN_ROSTER_FIELD, "Avery", arguments={"unitCampaignId": PACK_3149_FALL, "status": "ACTIVE"}
    )
    row = next(item for item in roster["items"] if item["campaignId"] == _CAMPAIGN_OF["Blake"])
    guard = ucm.read_membership_guard(_CAMPAIGN_OF["Blake"])
    assert row["guardVersion"] == guard["membershipVersion"]

    removed = _remove("Avery", PACK_3149_FALL, _CAMPAIGN_OF["Blake"], row["version"], row["guardVersion"])
    assert removed["status"] == "REMOVED"
    after = _call(
        UNIT_CAMPAIGN_ROSTER_FIELD, "Avery", arguments={"unitCampaignId": PACK_3149_FALL, "status": "REMOVED"}
    )
    assert next(item for item in after["items"] if item["campaignId"] == _CAMPAIGN_OF["Blake"])["guardVersion"] is None


def test_a_roster_row_names_the_scout_and_their_campaign(seeded: Dict[str, Any]) -> None:
    _join("Blake", FALL_CODE, _CAMPAIGN_OF["Blake"])
    roster = _call(
        UNIT_CAMPAIGN_ROSTER_FIELD, "Avery", arguments={"unitCampaignId": PACK_3149_FALL, "status": "ACTIVE"}
    )
    row = next(item for item in roster["items"] if item["campaignId"] == _CAMPAIGN_OF["Blake"])
    assert row["scoutName"] == PROFILES["Blake"]["sellerName"]
    assert row["campaignName"] == "Blake's Fixture Campaign"
    assert row["scoutCampaignCatalogId"] == DEFAULT_CATALOG


def test_a_join_and_a_removal_answer_the_display_the_roster_uses(seeded: Dict[str, Any]) -> None:
    joined = _join("Blake", FALL_CODE, _CAMPAIGN_OF["Blake"])
    assert joined["scoutName"] == PROFILES["Blake"]["sellerName"]
    assert joined["campaignName"] == "Blake's Fixture Campaign"
    assert joined["scoutCampaignCatalogId"] == DEFAULT_CATALOG

    roster = _call(
        UNIT_CAMPAIGN_ROSTER_FIELD, "Avery", arguments={"unitCampaignId": PACK_3149_FALL, "status": "ACTIVE"}
    )
    row = next(item for item in roster["items"] if item["campaignId"] == _CAMPAIGN_OF["Blake"])
    removed = _remove("Avery", PACK_3149_FALL, _CAMPAIGN_OF["Blake"], row["version"], row["guardVersion"])
    assert removed["status"] == "REMOVED"
    assert removed["scoutName"] == PROFILES["Blake"]["sellerName"]
    assert removed["scoutCampaignCatalogId"] == DEFAULT_CATALOG


def test_a_roster_row_outlives_the_rows_its_display_came_from(
    seeded: Dict[str, Any], profiles_table: Any, campaigns_table: Any
) -> None:
    _join("Blake", FALL_CODE, _CAMPAIGN_OF["Blake"])
    profiles_table.delete_item(Key={"ownerAccountId": f"ACCOUNT#{BLAKE}", "profileId": _PROFILE_OF["Blake"]})
    campaigns_table.delete_item(Key={"profileId": _PROFILE_OF["Blake"], "campaignId": _CAMPAIGN_OF["Blake"]})
    roster = _call(UNIT_CAMPAIGN_ROSTER_FIELD, "Avery", arguments={"unitCampaignId": PACK_3149_FALL})
    row = next(item for item in roster["items"] if item["profileId"] == _PROFILE_OF["Blake"])
    assert row["scoutName"] == ""
    assert row["campaignName"] == ""
    assert row["scoutCampaignCatalogId"] is None


def test_roster_is_admin_only_and_refuses_an_unknown_status(seeded: Dict[str, Any]) -> None:
    assert_is_error(
        _call(UNIT_CAMPAIGN_ROSTER_FIELD, "Devon", arguments={"unitCampaignId": PACK_3149_FALL}), ErrorCode.NOT_FOUND
    )
    assert_is_error(
        _call(UNIT_CAMPAIGN_ROSTER_FIELD, "Riley", arguments={"unitCampaignId": PACK_3149_FALL}), ErrorCode.NOT_FOUND
    )
    assert_is_error(
        _call(UNIT_CAMPAIGN_ROSTER_FIELD, "Avery", arguments={"unitCampaignId": PACK_3149_FALL, "status": "GONE"}),
        ErrorCode.INVALID_INPUT,
    )
    assert_is_error(_call(UNIT_CAMPAIGN_ROSTER_FIELD, "Avery", arguments={}), ErrorCode.INVALID_INPUT)


def test_roster_pages_and_the_cursor_belongs_to_its_status_filter(
    seeded: Dict[str, Any], unit_campaigns_table: Any
) -> None:
    for persona in ("Blake", "Emery", "Taylor"):
        unit_campaigns_table.put_item(
            Item=unit_campaign_membership_item(
                PACK_3149_FALL, PACK_3149, _CAMPAIGN_OF[persona], _PROFILE_OF[persona], joined_by=persona
            )
        )
    unit_campaigns_table.put_item(
        Item=unit_campaign_membership_item(
            PACK_3149_FALL,
            PACK_3149,
            _CAMPAIGN_OF["Avery"],
            _PROFILE_OF["Avery"],
            status="REMOVED",
            joined_by="Avery",
            removed_by="Avery",
        )
    )
    first = _call(
        UNIT_CAMPAIGN_ROSTER_FIELD, "Avery", arguments={"unitCampaignId": PACK_3149_FALL, "page": {"limit": 2}}
    )
    assert len(first["items"]) == 2 and first["pageInfo"]["hasNextPage"] is True
    second = _call(
        UNIT_CAMPAIGN_ROSTER_FIELD,
        "Avery",
        arguments={"unitCampaignId": PACK_3149_FALL, "page": {"limit": 2, "cursor": first["pageInfo"]["endCursor"]}},
    )
    assert len(second["items"]) == 2 and second["pageInfo"]["hasNextPage"] is True
    third = _call(
        UNIT_CAMPAIGN_ROSTER_FIELD,
        "Avery",
        arguments={"unitCampaignId": PACK_3149_FALL, "page": {"limit": 2, "cursor": second["pageInfo"]["endCursor"]}},
    )
    assert len(third["items"]) == 1 and third["pageInfo"]["hasNextPage"] is False
    seen = {item["profileId"] for item in first["items"] + second["items"] + third["items"]}
    assert seen == {_PROFILE_OF[persona] for persona in ("Avery", "Blake", "Devon", "Emery", "Taylor")}

    assert_is_error(
        _call(
            UNIT_CAMPAIGN_ROSTER_FIELD,
            "Avery",
            arguments={
                "unitCampaignId": PACK_3149_FALL,
                "status": "ACTIVE",
                "page": {"limit": 2, "cursor": first["pageInfo"]["endCursor"]},
            },
        ),
        ErrorCode.INVALID_INPUT,
    )


def test_concurrent_unit_campaign_closure_blocks_join(
    seeded: Dict[str, Any], unit_campaigns_table: Any, campaigns_table: Any, monkeypatch: Any
) -> None:
    from src.utils import mutations
    from src.utils.dynamodb import get_dynamodb_client

    real_client = get_dynamodb_client()
    captured_items: List[Dict[str, Any]] = []
    closed = False

    class RacingWriter:
        def get_item(self, **kwargs: Any) -> Dict[str, Any]:
            return real_client.get_item(**kwargs)

        def update_item(self, **kwargs: Any) -> Dict[str, Any]:
            return real_client.update_item(**kwargs)

        def transact_write_items(self, **kwargs: Any) -> Dict[str, Any]:
            nonlocal closed
            captured_items.extend(kwargs["TransactItems"])
            if not closed:
                closed = True
                unit_campaigns_table.update_item(
                    Key=ucm.unit_campaign_metadata_key(PACK_3149_FALL),
                    UpdateExpression="SET #isActive = :inactive, #version = #version + :one",
                    ExpressionAttributeNames={"#isActive": "isActive", "#version": "version"},
                    ExpressionAttributeValues={":inactive": False, ":one": 1},
                )
            return real_client.transact_write_items(**kwargs)

    monkeypatch.setattr(mutations, "_get_client", lambda: RacingWriter())
    assert_is_error(_join("Blake", FALL_CODE, _CAMPAIGN_OF["Blake"], key="join-race"), ErrorCode.CONFLICT)
    assert closed is True
    checks = [item["ConditionCheck"] for item in captured_items if "ConditionCheck" in item]
    metadata_key = ucm.unit_campaign_metadata_key(PACK_3149_FALL)
    assert any(
        check["TableName"] == unit_campaigns_table.name
        and check["Key"]["pk"]["S"] == metadata_key["pk"]
        and check["Key"]["sk"]["S"] == metadata_key["sk"]
        and check["ConditionExpression"] == "#version = :version AND #isActive = :active"
        and check["ExpressionAttributeValues"][":active"]["BOOL"] is True
        and check["ExpressionAttributeValues"][":version"]["N"] == "1"
        for check in checks
    ), f"expected active Unit Campaign ConditionCheck, got {checks!r}"
    assert ucm.read_membership(PACK_3149_FALL, _PROFILE_OF["Blake"]) is None
    assert ucm.read_membership_guard(_CAMPAIGN_OF["Blake"]) is None
    campaign_row = campaigns_table.get_item(
        Key={"profileId": _PROFILE_OF["Blake"], "campaignId": _CAMPAIGN_OF["Blake"]}
    ).get("Item")
    assert campaign_row is not None
    assert "unitCampaignId" not in campaign_row


def test_roster_enriches_and_batch_reads_guards_only_for_visible_page(
    seeded: Dict[str, Any], unit_campaigns_table: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PERF-2: paginate before display enrichment and guard batch reads."""
    import botocore.client

    for persona in ("Blake", "Emery", "Taylor", "Riley"):
        unit_campaigns_table.put_item(
            Item=unit_campaign_membership_item(
                PACK_3149_FALL, PACK_3149, _CAMPAIGN_OF[persona], _PROFILE_OF[persona], joined_by=persona
            )
        )
        unit_campaigns_table.put_item(
            Item=ucm.build_membership_guard_item(
                campaign_id=_CAMPAIGN_OF[persona],
                profile_id=_PROFILE_OF[persona],
                active_unit_campaign_id=PACK_3149_FALL,
                unit_id=PACK_3149,
                membership_version=3,
                now_iso="2026-10-01T00:00:00Z",
            )
        )

    calls: List[tuple[str, Dict[str, Any]]] = []
    original = botocore.client.BaseClient._make_api_call

    def recording_call(self: Any, operation_name: str, params: Any) -> Any:
        if self.meta.service_model.service_name == "dynamodb" and isinstance(params, dict):
            calls.append((operation_name, params))
        return original(self, operation_name, params)

    monkeypatch.setattr(botocore.client.BaseClient, "_make_api_call", recording_call)

    page = _call(
        UNIT_CAMPAIGN_ROSTER_FIELD, "Avery", arguments={"unitCampaignId": PACK_3149_FALL, "page": {"limit": 2}}
    )
    assert len(page["items"]) == 2
    assert page["pageInfo"]["hasNextPage"] is True
    visible_profile_ids = [item["profileId"] for item in page["items"]]
    visible_campaign_ids = [item["campaignId"] for item in page["items"]]

    profile_index_queries = [
        params for op, params in calls if op == "Query" and params.get("IndexName") == "profileId-index"
    ]
    assert len(profile_index_queries) == 2

    campaign_batch_gets = [
        params["RequestItems"][ucm.tables.campaigns.table_name]
        for op, params in calls
        if op == "BatchGetItem" and ucm.tables.campaigns.table_name in params.get("RequestItems", {})
    ]
    assert len(campaign_batch_gets) == 1
    assert len(campaign_batch_gets[0]["Keys"]) == 2

    guard_batch_gets = [
        params["RequestItems"][ucm.tables.unit_campaigns.table_name]
        for op, params in calls
        if op == "BatchGetItem" and ucm.tables.unit_campaigns.table_name in params.get("RequestItems", {})
    ]
    assert len(guard_batch_gets) == 1
    assert guard_batch_gets[0]["ConsistentRead"] is True
    assert len(guard_batch_gets[0]["Keys"]) == 2

    guard_get_items = [
        params
        for op, params in calls
        if op == "GetItem"
        and params.get("TableName") == ucm.tables.unit_campaigns.table_name
        and params.get("Key", {}).get("sk") == ucm.MEMBERSHIP_GUARD_SK
    ]
    assert guard_get_items == []

    expected_batch_campaign_ids = {key["campaignId"] for key in campaign_batch_gets[0]["Keys"]}
    assert expected_batch_campaign_ids == set(visible_campaign_ids)
    expected_batch_profile_ids = {key["profileId"] for key in campaign_batch_gets[0]["Keys"]}
    assert expected_batch_profile_ids == set(visible_profile_ids)
    assert {item["guardVersion"] for item in page["items"]} <= {1, 3}
    assert all(item["scoutName"] for item in page["items"])
    assert all(item["campaignName"] for item in page["items"])


def test_replayed_campaign_execute_returns_committed_result(
    seeded: Dict[str, Any], unit_campaigns_table: Any, monkeypatch: Any
) -> None:
    from src.utils.mutations import IdempotentMutationRunner, MutationOutcome

    unit_campaigns_table.put_item(
        Item=unit_campaign_membership_item(
            PACK_3149_FALL, "Blake", _CAMPAIGN_OF["Blake"], _PROFILE_OF["Blake"], joined_by="Blake"
        )
    )
    sentinel = {"unitCampaignId": "UC#committed"}
    monkeypatch.setattr(
        IdempotentMutationRunner,
        "execute",
        lambda *args, **kwargs: MutationOutcome(replayed=True, result=sentinel),
    )
    assert _call(CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input=_create_input(key="uc-c-replay")) == sentinel
    assert _update(PACK_3149_FALL, "Avery", {"campaignName": "Renamed"}, 1, key="uc-u-replay") == sentinel
    _set_campaign_catalog(unit_campaigns_table, CREW_529_SPRING, DEFAULT_CATALOG)
    assert _join("Blake", SPRING_CODE, _CAMPAIGN_OF["Blake"], key="uc-j-replay") == sentinel
    assert _remove("Avery", PACK_3149_FALL, _CAMPAIGN_OF["Devon"], 1, 1, key="uc-r-replay") == sentinel


def test_join_unit_campaign_accepts_js_minted_179_char_campaign_id(
    seeded: Dict[str, Any], campaigns_table: Any
) -> None:
    profile_uuid = "u" * 36
    safe_key = "k" * 128
    long_campaign_id = f"CAMPAIGN#IDEM-{profile_uuid}-{safe_key}"  # 179 chars
    campaigns_table.put_item(
        Item={
            "profileId": _PROFILE_OF["Blake"],
            "campaignId": long_campaign_id,
            "campaignName": "Long Key Campaign",
            "campaignYear": 2026,
            "catalogId": DEFAULT_CATALOG,
            "isActive": True,
        }
    )
    result = _join("Blake", FALL_CODE, long_campaign_id, key="join-long-key")
    assert result["campaignId"] == long_campaign_id
    assert result["status"] == "ACTIVE"
    guard = ucm.read_membership_guard(long_campaign_id)
    assert guard is not None and ucm.guard_active_unit_campaign_id(guard) == PACK_3149_FALL


def test_create_join_and_remove_accept_bare_catalog_and_campaign_ids(
    seeded: Dict[str, Any], unit_campaigns_table: Any
) -> None:
    bare_catalog = DEFAULT_CATALOG.removeprefix("CATALOG#")
    created = _call(
        CREATE_UNIT_CAMPAIGN_FIELD, "Avery", input=_create_input(catalog_id=bare_catalog, key="uc-bare-cat")
    )
    assert created["catalogId"] == DEFAULT_CATALOG

    bare_campaign = _CAMPAIGN_OF["Blake"].removeprefix("CAMPAIGN#")
    joined = _join("Blake", FALL_CODE, bare_campaign, key="uc-bare-join")
    assert joined["campaignId"] == _CAMPAIGN_OF["Blake"]
    assert joined["status"] == "ACTIVE"

    removed = _remove("Avery", PACK_3149_FALL, bare_campaign, 1, 1, key="uc-bare-remove")
    assert removed["campaignId"] == _CAMPAIGN_OF["Blake"]
    assert removed["status"] == "REMOVED"


def test_scout_campaign_owner_profile_ids_uses_read_scout_campaign(monkeypatch: Any) -> None:
    from src.handlers import unit_common

    calls: List[str] = []

    def _fake_read(campaign_id: str) -> Dict[str, Any] | None:
        calls.append(campaign_id)
        return {"campaignId": campaign_id, "profileId": "PROFILE#owner-1"} if campaign_id == "CAMPAIGN#hit" else None

    monkeypatch.setattr(unit_common.unit_campaign_models, "read_scout_campaign", _fake_read)
    assert unit_common._scout_campaign_owner_profile_ids("hit") == ["PROFILE#owner-1"]
    assert unit_common._scout_campaign_owner_profile_ids("CAMPAIGN#miss") == []
    assert calls == ["CAMPAIGN#hit", "CAMPAIGN#miss"]
