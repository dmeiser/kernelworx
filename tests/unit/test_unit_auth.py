from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict

import pytest
from botocore.exceptions import ClientError

from src.utils.auth import is_admin
from src.utils.errors import AppError, ErrorCode
from src.utils.unit_auth import (
    is_unit_admin,
    list_unit_grants,
    list_unit_ids_for_account,
    read_grant,
    require_unit_admin,
)
from src.utils.unit_models import UNIT_ROLE_ADMIN, build_grant_item, build_unit_item, grant_key

PACK_ID = "unit-pack-3149-aurora"
CREW_ID = "unit-crew-529-denver"
TROOP_ID = "unit-troop-7150-boulder"

AVERY = "11111111-1111-4111-8111-111111111111"
CASEY = "77777777-7777-4777-8777-777777777777"
RILEY = "44444444-4444-4444-8444-444444444444"

NOW_ISO = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc).isoformat()


def _seed_unit(units_table: Any, unit_id: str, *, admin_count: int = 1) -> None:
    units_table.put_item(
        Item=build_unit_item(
            unit_id=unit_id,
            unit_type="Pack",
            unit_number=3149,
            city="Aurora",
            state="CO",
            timezone_name="America/Denver",
            created_by_account_id=AVERY,
            now_iso=NOW_ISO,
            admin_count=admin_count,
        )
    )


def _grant(units_table: Any, unit_id: str, account_id: str, created_by: str = AVERY) -> Dict[str, Any]:
    item = build_grant_item(unit_id=unit_id, account_id=account_id, created_by_account_id=created_by, now_iso=NOW_ISO)
    units_table.put_item(Item=item)
    return item


def test_multiple_admins_hold_equal_grants(units_table: Any) -> None:
    _seed_unit(units_table, PACK_ID, admin_count=2)
    _grant(units_table, PACK_ID, AVERY)
    _grant(units_table, PACK_ID, CASEY, created_by=AVERY)

    grants = list_unit_grants(PACK_ID)
    assert [grant["accountId"] for grant in grants] == sorted([AVERY, CASEY])
    assert {grant["role"] for grant in grants} == {UNIT_ROLE_ADMIN}
    assert is_unit_admin(AVERY, PACK_ID) and is_unit_admin(CASEY, PACK_ID)
    by_account = {grant["accountId"]: grant for grant in grants}
    assert by_account[AVERY]["createdByAccountId"] == AVERY
    assert by_account[CASEY]["createdByAccountId"] == AVERY


def test_grant_is_unique_per_unit_and_account(units_table: Any) -> None:
    _seed_unit(units_table, PACK_ID)
    item = _grant(units_table, PACK_ID, CASEY)
    with pytest.raises(ClientError) as excinfo:
        units_table.put_item(
            Item=item,
            ConditionExpression="attribute_not_exists(#pk)",
            ExpressionAttributeNames={"#pk": "pk"},
        )
    assert excinfo.value.response["Error"]["Code"] == "ConditionalCheckFailedException"
    assert list_unit_grants(PACK_ID).__len__() == 1


def test_revoked_grant_disappears_immediately(units_table: Any) -> None:
    _seed_unit(units_table, PACK_ID, admin_count=2)
    item = _grant(units_table, PACK_ID, CASEY)
    _grant(units_table, PACK_ID, AVERY)
    assert is_unit_admin(CASEY, PACK_ID)

    units_table.delete_item(Key={"pk": item["pk"], "sk": item["sk"]})
    assert is_unit_admin(CASEY, PACK_ID) is False
    assert read_grant(PACK_ID, CASEY) is None
    assert [grant["accountId"] for grant in list_unit_grants(PACK_ID)] == [AVERY]


def test_one_account_may_hold_grants_in_several_units(units_table: Any) -> None:
    _seed_unit(units_table, PACK_ID)
    _seed_unit(units_table, CREW_ID)
    _grant(units_table, PACK_ID, AVERY)
    _grant(units_table, CREW_ID, AVERY, created_by=CASEY)

    assert list_unit_ids_for_account(AVERY) == sorted([CREW_ID, PACK_ID])
    require_unit_admin(AVERY, PACK_ID)
    require_unit_admin(AVERY, CREW_ID)

    units_table.delete_item(Key={"pk": f"UNIT#{CREW_ID}", "sk": f"GRANT#{AVERY}"})
    assert list_unit_ids_for_account(AVERY) == [PACK_ID]
    assert is_unit_admin(AVERY, PACK_ID)


def test_discovery_returns_ids_only_and_never_another_units_data(units_table: Any) -> None:
    _seed_unit(units_table, PACK_ID)
    _grant(units_table, PACK_ID, AVERY)
    rows = [
        row
        for row in units_table.query(
            IndexName="accountId-unitId-index",
            KeyConditionExpression="accountId = :a",
            ExpressionAttributeValues={":a": AVERY},
        )["Items"]
    ]
    assert [row["sk"] for row in rows] == [f"GRANT#{AVERY}"]
    assert list_unit_ids_for_account(RILEY) == []


def test_discovery_revalidates_grants_against_the_base_table(units_table: Any) -> None:
    _seed_unit(units_table, PACK_ID)
    _seed_unit(units_table, CREW_ID)
    stale_grant = _grant(units_table, PACK_ID, AVERY)
    live_grant = _grant(units_table, CREW_ID, AVERY, created_by=CASEY)
    units_table.delete_item(Key=grant_key(PACK_ID, AVERY))

    get_item_calls: list[Dict[str, Any]] = []
    batch_calls: list[Dict[str, Any]] = []

    class _StaleDiscoveryTable:
        def __init__(self, inner: Any) -> None:
            self._inner = inner

        @property
        def table_name(self) -> str:
            return str(self._inner.table_name)

        def query(self, **kwargs: Any) -> Dict[str, Any]:
            if kwargs.get("IndexName") == "accountId-unitId-index":
                return {"Items": [stale_grant, live_grant]}
            return self._inner.query(**kwargs)

        def get_item(self, **kwargs: Any) -> Dict[str, Any]:
            get_item_calls.append(kwargs)
            return self._inner.get_item(**kwargs)

    from src.utils import dynamodb

    real_resource = dynamodb.get_dynamodb_resource()
    real_batch_get = real_resource.batch_get_item

    def _recording_batch_get(**kwargs: Any) -> Dict[str, Any]:
        batch_calls.append(kwargs)
        return real_batch_get(**kwargs)

    dynamodb.override_table("units", _StaleDiscoveryTable(units_table))
    from unittest.mock import patch

    with patch.object(real_resource, "batch_get_item", side_effect=_recording_batch_get):
        assert list_unit_ids_for_account(AVERY) == [CREW_ID]

    assert get_item_calls == []
    assert len(batch_calls) == 1
    spec = batch_calls[0]["RequestItems"][units_table.table_name]
    assert spec["ConsistentRead"] is True
    assert {(key["pk"], key["sk"]) for key in spec["Keys"]} == {
        (grant_key(CREW_ID, AVERY)["pk"], grant_key(CREW_ID, AVERY)["sk"]),
        (grant_key(PACK_ID, AVERY)["pk"], grant_key(PACK_ID, AVERY)["sk"]),
    }


def test_cross_unit_ids_are_denied_without_disclosure(units_table: Any) -> None:
    _seed_unit(units_table, TROOP_ID)
    _seed_unit(units_table, PACK_ID)
    _grant(units_table, TROOP_ID, RILEY)

    with pytest.raises(AppError) as on_other_unit:
        require_unit_admin(RILEY, PACK_ID)
    with pytest.raises(AppError) as on_missing_unit:
        require_unit_admin(RILEY, "unit-does-not-exist")
    assert on_other_unit.value.error_code == ErrorCode.NOT_FOUND
    assert on_missing_unit.value.error_code == ErrorCode.NOT_FOUND
    assert on_other_unit.value.message == on_missing_unit.value.message
    assert is_unit_admin(RILEY, PACK_ID) is False


def test_global_admin_is_not_a_unit_grant(units_table: Any) -> None:
    _seed_unit(units_table, PACK_ID)
    admin_event = {"identity": {"sub": RILEY, "claims": {"cognito:groups": ["ADMIN"]}}, "arguments": {}}
    assert is_admin(admin_event) is True

    with pytest.raises(AppError) as excinfo:
        require_unit_admin(RILEY, PACK_ID)
    assert excinfo.value.error_code == ErrorCode.NOT_FOUND
    assert list_unit_ids_for_account(RILEY) == []


def test_absent_caller_is_unauthorized(units_table: Any) -> None:
    _seed_unit(units_table, PACK_ID)
    for caller in (None, ""):
        with pytest.raises(AppError) as excinfo:
            require_unit_admin(caller, PACK_ID)
        assert excinfo.value.error_code == ErrorCode.UNAUTHORIZED


def test_require_unit_admin_returns_the_grant_row(units_table: Any) -> None:
    _seed_unit(units_table, PACK_ID)
    _grant(units_table, PACK_ID, CASEY, created_by=AVERY)
    grant = require_unit_admin(CASEY, PACK_ID)
    assert grant["accountId"] == CASEY
    assert grant["role"] == UNIT_ROLE_ADMIN


def test_grant_listing_is_empty_for_a_unit_without_grants(units_table: Any) -> None:
    _seed_unit(units_table, PACK_ID)
    assert list_unit_grants(PACK_ID) == []
    assert list_unit_grants("unit-no-such-unit") == []


def test_authorization_reads_are_consistent_with_just_written_grants(units_table: Any) -> None:
    calls: list[Dict[str, Any]] = []

    class _RecordingTable:
        def __init__(self, inner: Any) -> None:
            self._inner = inner

        def get_item(self, **kwargs: Any) -> Dict[str, Any]:
            calls.append(kwargs)
            return self._inner.get_item(**kwargs)

        def query(self, **kwargs: Any) -> Dict[str, Any]:
            calls.append(kwargs)
            return self._inner.query(**kwargs)

    from src.utils import dynamodb

    dynamodb.override_table("units", _RecordingTable(units_table))
    _seed_unit(units_table, PACK_ID)
    _grant(units_table, PACK_ID, AVERY)

    require_unit_admin(AVERY, PACK_ID)
    list_unit_grants(PACK_ID)
    assert calls, "expected unit_auth reads to go through the units table"
    for call in calls:
        table_name = call.get("TableName", "kernelworx-units-ue1-dev")
        assert table_name == "kernelworx-units-ue1-dev"
    assert any(call.get("ConsistentRead") is True for call in calls)


def test_require_unit_admin_logs_warning_on_every_denial(units_table: Any, capsys: Any) -> None:
    import json

    _seed_unit(units_table, PACK_ID)

    with pytest.raises(AppError) as missing_account:
        require_unit_admin(None, PACK_ID)
    with pytest.raises(AppError) as missing_unit:
        require_unit_admin(RILEY, "unit-does-not-exist")
    with pytest.raises(AppError) as missing_grant:
        require_unit_admin(RILEY, PACK_ID)

    assert missing_account.value.error_code == ErrorCode.UNAUTHORIZED
    assert missing_unit.value.error_code == ErrorCode.NOT_FOUND
    assert missing_grant.value.error_code == ErrorCode.NOT_FOUND
    assert missing_unit.value.message == missing_grant.value.message

    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip().startswith("{")]
    assert len(records) == 3
    for record in records:
        assert record["level"] == "WARNING"
        assert record["message"] == "Unit authorization denied"
        assert record["correlationId"]

    assert records[0]["reason"] == "missing_account"
    assert "account_id" not in records[0]
    assert records[0]["unit_id"] == PACK_ID

    assert records[1]["reason"] == "unit_not_found"
    assert records[1]["account_id"] == RILEY
    assert records[1]["unit_id"] == "unit-does-not-exist"

    assert records[2]["reason"] == "missing_grant"
    assert records[2]["account_id"] == RILEY
    assert records[2]["unit_id"] == PACK_ID


def test_unit_auth_normalizes_prefixed_account_ids(units_table: Any) -> None:
    _seed_unit(units_table, PACK_ID)
    _grant(units_table, PACK_ID, CASEY, created_by=AVERY)
    prefixed = f"ACCOUNT#{CASEY}"
    assert read_grant(PACK_ID, prefixed) is not None
    assert is_unit_admin(prefixed, PACK_ID) is True
    assert require_unit_admin(prefixed, PACK_ID)["accountId"] == CASEY
    assert list_unit_ids_for_account(prefixed) == [PACK_ID]


def test_grant_item_written_with_prefixed_account_id_matches_bare_and_prefixed_lookups(units_table: Any) -> None:
    _seed_unit(units_table, PACK_ID)
    item = _grant(units_table, PACK_ID, f"ACCOUNT#{CASEY}")
    assert item["accountId"] == CASEY
    assert item["sk"] == f"GRANT#{CASEY}"
    assert read_grant(PACK_ID, CASEY) is not None
    assert list_unit_ids_for_account(CASEY) == [PACK_ID]
    assert list_unit_ids_for_account(f"ACCOUNT#{CASEY}") == [PACK_ID]
