from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import boto3
import pytest
from moto import mock_aws

from src.utils import auth, unit_auth
from src.utils.dynamodb import reset_dynamodb_resource, tables
from src.utils.errors import AppError, ErrorCode
from tests.unit.table_schemas import get_all_table_schemas

UNITS_TABLE = "kernelworx-units-ue1-dev"


@pytest.fixture
def ddb(aws_credentials: None) -> Iterator[Any]:
    with mock_aws():
        resource = boto3.resource("dynamodb", region_name="us-east-1")
        for schema in get_all_table_schemas():
            resource.create_table(**schema).wait_until_exists()
        reset_dynamodb_resource()
        yield resource
        reset_dynamodb_resource()


def _seed_unit(ddb: Any, unit_id: str, display_name: str) -> None:
    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": unit_id, "sk": "METADATA", "unitId": unit_id, "displayName": display_name}
    )


def _seed_grant(ddb: Any, unit_id: str, account_id: str, role: str = "UNIT_ADMIN") -> None:
    ddb.Table(UNITS_TABLE).put_item(
        Item={
            "pk": unit_id,
            "sk": f"GRANT#{account_id}",
            "unitId": unit_id,
            "accountId": account_id,
            "role": role,
        }
    )


def test_verify_unit_admin_consistent_reads_and_failures(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_unit(ddb, "UNIT#u1", "Pack 149")
    _seed_grant(ddb, "UNIT#u1", "ACCOUNT#alice")
    _seed_unit(ddb, "UNIT#no-grant", "Pack 2")
    _seed_grant(ddb, "UNIT#no-meta", "ACCOUNT#alice")
    _seed_unit(ddb, "UNIT#wrong-role", "Pack 3")
    _seed_grant(ddb, "UNIT#wrong-role", "ACCOUNT#alice", role="MEMBER")

    seen_calls: list[dict[str, Any]] = []
    orig_get_item = tables.units.get_item

    def _recording_get_item(**kwargs: Any) -> Any:
        seen_calls.append(kwargs)
        return orig_get_item(**kwargs)

    monkeypatch.setattr(tables.units, "get_item", _recording_get_item)
    meta, grant = unit_auth.verify_unit_admin("alice", "u1")
    assert meta["unitId"] == "UNIT#u1"
    assert grant["role"] == "UNIT_ADMIN"
    assert seen_calls == [
        {"Key": {"pk": "UNIT#u1", "sk": "GRANT#ACCOUNT#alice"}, "ConsistentRead": True},
        {"Key": {"pk": "UNIT#u1", "sk": "METADATA"}, "ConsistentRead": True},
    ]

    meta2, _ = unit_auth.verify_unit_admin("ACCOUNT#alice", "UNIT#u1")
    assert meta2["displayName"] == "Pack 149"

    for caller, uid in (
        ("ACCOUNT#global-admin", "UNIT#u1"),
        ("ACCOUNT#alice", "UNIT#no-grant"),
        ("ACCOUNT#alice", "UNIT#no-meta"),
        ("ACCOUNT#alice", "UNIT#wrong-role"),
        ("", "UNIT#u1"),
        ("ACCOUNT#", "UNIT#u1"),
        ("ACCOUNT#alice", ""),
        ("ACCOUNT#alice", "UNIT#"),
        (None, "UNIT#u1"),
        ("ACCOUNT#alice", None),
    ):
        with pytest.raises(AppError) as exc:
            unit_auth.verify_unit_admin(caller, uid)  # type: ignore[arg-type]
        assert exc.value.error_code == ErrorCode.NOT_FOUND


def test_list_caller_unit_grants_dedup_filters_pagination_and_sort(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    assert auth.normalize_permissions is auth._normalize_permissions
    _seed_unit(ddb, "UNIT#b", "Zeta Pack")
    _seed_grant(ddb, "UNIT#b", "ACCOUNT#alice")
    _seed_unit(ddb, "UNIT#a", "alpha pack")
    _seed_grant(ddb, "UNIT#a", "ACCOUNT#alice")
    _seed_unit(ddb, "UNIT#c", "alpha pack")
    _seed_grant(ddb, "UNIT#c", "ACCOUNT#alice")
    _seed_unit(ddb, "UNIT#revoked", "Revoked Pack")
    _seed_grant(ddb, "UNIT#revoked", "ACCOUNT#alice", role="MEMBER")
    _seed_grant(ddb, "UNIT#ghost", "ACCOUNT#alice")

    assert unit_auth.list_caller_unit_grants("") == []
    assert unit_auth.list_caller_unit_grants("ACCOUNT#") == []
    assert unit_auth.list_caller_unit_grants(None) == []  # type: ignore[arg-type]

    monkeypatch.setattr(unit_auth, "query_all_items", lambda _table, _kwargs: [{"unitId": ""}])
    assert unit_auth.list_caller_unit_grants("alice") == []

    monkeypatch.setattr(
        unit_auth,
        "query_all_items",
        lambda _table, _kwargs: [
            {"unitId": "UNIT#b"},
            {"unitId": "UNIT#a"},
            {"unitId": "a"},
            {"unitId": "UNIT#c"},
            {"unitId": "UNIT#revoked"},
            {"unitId": "UNIT#ghost"},
            {"unitId": ""},
            {},
        ],
    )
    monkeypatch.setattr(
        tables.units,
        "get_item",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("list_caller_unit_grants must batch-get")),
    )
    batch_calls: list[dict[str, Any]] = []
    orig_batch_get = unit_auth.batch_get_chunked

    def _recording_batch_get(table_name: str, keys: list[dict[str, Any]], on_item: Any, **kwargs: Any) -> None:
        batch_calls.append({"table_name": table_name, "keys": keys, "kwargs": kwargs})
        orig_batch_get(table_name, keys, on_item, **kwargs)

    monkeypatch.setattr(unit_auth, "batch_get_chunked", _recording_batch_get)
    results = unit_auth.list_caller_unit_grants("alice")
    assert [(meta["unitId"], grant["role"]) for meta, grant in results] == [
        ("UNIT#a", "UNIT_ADMIN"),
        ("UNIT#c", "UNIT_ADMIN"),
        ("UNIT#b", "UNIT_ADMIN"),
    ]
    assert len(batch_calls) == 1
    assert batch_calls[0]["kwargs"] == {"consistent_read": True}


def test_resolve_active_unit_origin(ddb: Any) -> None:
    assert unit_auth.resolve_active_unit_origin("CAMPAIGN#none", {}) == {}

    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#empty", "sk": "GUARD", "activeUnitCampaignId": ""}
    )
    assert unit_auth.resolve_active_unit_origin("CAMPAIGN#empty", {}) == {}

    ddb.Table(UNITS_TABLE).put_item(
        Item={
            "pk": "CAMPAIGN_JOIN#CAMPAIGN#g1",
            "sk": "GUARD",
            "activeUnitCampaignId": "uc-1",
            "unitId": "UNIT#guard",
        }
    )
    assert unit_auth.resolve_active_unit_origin("CAMPAIGN#g1", {}) == {
        "unitId": "UNIT#guard",
        "unitCampaignId": "UC#uc-1",
    }

    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#g2", "sk": "GUARD", "activeUnitCampaignId": "uc-2"}
    )
    ddb.Table(UNITS_TABLE).put_item(Item={"pk": "UC#uc-2", "sk": "METADATA", "unitId": "UNIT#meta"})
    assert unit_auth.resolve_active_unit_origin("CAMPAIGN#g2", {}) == {
        "unitId": "UNIT#meta",
        "unitCampaignId": "UC#uc-2",
    }

    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#g3", "sk": "GUARD", "activeUnitCampaignId": "UC#uc-3"}
    )
    ddb.Table(UNITS_TABLE).put_item(Item={"pk": "UC#uc-3", "sk": "METADATA"})
    assert unit_auth.resolve_active_unit_origin("CAMPAIGN#g3", {"unitId": "camp-unit"}) == {
        "unitId": "UNIT#camp-unit",
        "unitCampaignId": "UC#uc-3",
    }

    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#g4", "sk": "GUARD", "activeUnitCampaignId": "uc-4"}
    )
    assert unit_auth.resolve_active_unit_origin("CAMPAIGN#g4", {}) == {
        "unitId": None,
        "unitCampaignId": "UC#uc-4",
    }


def test_has_active_campaign_join_guard_consistent_read(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#empty", "sk": "GUARD", "activeUnitCampaignId": ""}
    )
    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#active", "sk": "GUARD", "activeUnitCampaignId": "UC#1"}
    )
    seen_calls: list[dict[str, Any]] = []
    orig_get_item = tables.units.get_item

    def _recording_get_item(**kwargs: Any) -> Any:
        seen_calls.append(kwargs)
        return orig_get_item(**kwargs)

    monkeypatch.setattr(tables.units, "get_item", _recording_get_item)
    assert unit_auth.has_active_campaign_join_guard("CAMPAIGN#missing") is False
    assert unit_auth.has_active_campaign_join_guard("CAMPAIGN#empty") is False
    assert unit_auth.has_active_campaign_join_guard("CAMPAIGN#active") is True
    assert seen_calls == [
        {"Key": {"pk": "CAMPAIGN_JOIN#CAMPAIGN#missing", "sk": "GUARD"}, "ConsistentRead": True},
        {"Key": {"pk": "CAMPAIGN_JOIN#CAMPAIGN#empty", "sk": "GUARD"}, "ConsistentRead": True},
        {"Key": {"pk": "CAMPAIGN_JOIN#CAMPAIGN#active", "sk": "GUARD"}, "ConsistentRead": True},
    ]
