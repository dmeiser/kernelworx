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


def _seed_active_uc_and_member(
    ddb: Any,
    uc_id: str,
    profile_id: str,
    campaign_id: str,
    *,
    unit_id: str | None = None,
    is_active: bool = True,
    status: str = "ACTIVE",
) -> None:
    meta: dict[str, Any] = {"pk": uc_id, "sk": "METADATA", "isActive": is_active}
    if unit_id is not None:
        meta["unitId"] = unit_id
    ddb.Table(UNITS_TABLE).put_item(Item=meta)
    ddb.Table(UNITS_TABLE).put_item(
        Item={
            "pk": uc_id,
            "sk": f"MEMBER#{profile_id}",
            "profileId": profile_id,
            "campaignId": campaign_id,
            "status": status,
        }
    )


def test_resolve_active_unit_origin(ddb: Any) -> None:
    assert unit_auth.resolve_active_unit_origin("CAMPAIGN#none", {}) == {}
    assert unit_auth.resolve_active_unit_origin_status("CAMPAIGN#none", {}) == ({}, "NOT_JOINED_TO_UNIT_CAMPAIGN")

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
            "profileId": "PROFILE#p1",
        }
    )
    _seed_active_uc_and_member(ddb, "UC#uc-1", "PROFILE#p1", "CAMPAIGN#g1")
    assert unit_auth.resolve_active_unit_origin("CAMPAIGN#g1", {}) == {
        "unitId": "UNIT#guard",
        "unitCampaignId": "UC#uc-1",
    }

    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#g2", "sk": "GUARD", "activeUnitCampaignId": "uc-2"}
    )
    _seed_active_uc_and_member(ddb, "UC#uc-2", "PROFILE#p2", "CAMPAIGN#g2", unit_id="UNIT#meta")
    assert unit_auth.resolve_active_unit_origin("CAMPAIGN#g2", {"profileId": "p2"}) == {
        "unitId": "UNIT#meta",
        "unitCampaignId": "UC#uc-2",
    }

    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#g3", "sk": "GUARD", "activeUnitCampaignId": "UC#uc-3"}
    )
    _seed_active_uc_and_member(ddb, "UC#uc-3", "PROFILE#p3", "CAMPAIGN#g3")
    assert unit_auth.resolve_active_unit_origin("CAMPAIGN#g3", {"profileId": "PROFILE#p3", "unitId": "camp-unit"}) == {
        "unitId": "UNIT#camp-unit",
        "unitCampaignId": "UC#uc-3",
    }

    ddb.Table(UNITS_TABLE).put_item(
        Item={
            "pk": "CAMPAIGN_JOIN#CAMPAIGN#g4",
            "sk": "GUARD",
            "activeUnitCampaignId": "uc-4",
            "profileId": "p4",
        }
    )
    _seed_active_uc_and_member(ddb, "UC#uc-4", "PROFILE#p4", "CAMPAIGN#g4")
    assert unit_auth.resolve_active_unit_origin("CAMPAIGN#g4", {}) == {
        "unitId": None,
        "unitCampaignId": "UC#uc-4",
    }


def test_resolve_active_unit_origin_status_guards_and_consistent_reads(
    ddb: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#no-meta", "sk": "GUARD", "activeUnitCampaignId": "UC#missing"}
    )
    assert unit_auth.resolve_active_unit_origin_status("CAMPAIGN#no-meta", {"profileId": "PROFILE#p1"}) == (
        {},
        "NOT_JOINED_TO_UNIT_CAMPAIGN",
    )

    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#inactive", "sk": "GUARD", "activeUnitCampaignId": "UC#off"}
    )
    _seed_active_uc_and_member(ddb, "UC#off", "PROFILE#p1", "CAMPAIGN#inactive", unit_id="UNIT#u1", is_active=False)
    assert unit_auth.resolve_active_unit_origin_status("CAMPAIGN#inactive", {"profileId": "PROFILE#p1"}) == (
        {},
        "UNIT_CAMPAIGN_INACTIVE",
    )
    assert unit_auth.resolve_active_unit_origin("CAMPAIGN#inactive", {"profileId": "PROFILE#p1"}) == {}

    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#no-pid", "sk": "GUARD", "activeUnitCampaignId": "UC#ok"}
    )
    ddb.Table(UNITS_TABLE).put_item(Item={"pk": "UC#ok", "sk": "METADATA", "isActive": True, "unitId": "UNIT#u1"})
    assert unit_auth.resolve_active_unit_origin_status("CAMPAIGN#no-pid", {}) == ({}, "NOT_JOINED_TO_UNIT_CAMPAIGN")

    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#no-mem", "sk": "GUARD", "activeUnitCampaignId": "UC#ok"}
    )
    assert unit_auth.resolve_active_unit_origin_status("CAMPAIGN#no-mem", {"profileId": "PROFILE#ghost"}) == (
        {},
        "NOT_JOINED_TO_UNIT_CAMPAIGN",
    )
    assert unit_auth.resolve_active_unit_origin("CAMPAIGN#no-mem", {"profileId": "PROFILE#ghost"}) == {}

    ddb.Table(UNITS_TABLE).put_item(
        Item={
            "pk": "CAMPAIGN_JOIN#CAMPAIGN#removed",
            "sk": "GUARD",
            "activeUnitCampaignId": "UC#rem",
            "profileId": "PROFILE#p1",
        }
    )
    _seed_active_uc_and_member(ddb, "UC#rem", "PROFILE#p1", "CAMPAIGN#removed", status="REMOVED")
    assert unit_auth.resolve_active_unit_origin_status("CAMPAIGN#removed", {}) == ({}, "NOT_JOINED_TO_UNIT_CAMPAIGN")
    assert unit_auth.resolve_active_unit_origin("CAMPAIGN#removed", {}) == {}

    ddb.Table(UNITS_TABLE).put_item(
        Item={
            "pk": "CAMPAIGN_JOIN#CAMPAIGN#mismatch",
            "sk": "GUARD",
            "activeUnitCampaignId": "UC#mis",
            "profileId": "PROFILE#p1",
        }
    )
    _seed_active_uc_and_member(ddb, "UC#mis", "PROFILE#p1", "CAMPAIGN#other", status="ACTIVE")
    assert unit_auth.resolve_active_unit_origin_status("CAMPAIGN#mismatch", {}) == ({}, "NOT_JOINED_TO_UNIT_CAMPAIGN")

    ddb.Table(UNITS_TABLE).put_item(
        Item={
            "pk": "CAMPAIGN_JOIN#CAMPAIGN#reads",
            "sk": "GUARD",
            "activeUnitCampaignId": "UC#reads",
            "profileId": "PROFILE#p1",
        }
    )
    _seed_active_uc_and_member(ddb, "UC#reads", "PROFILE#p1", "CAMPAIGN#reads", unit_id="UNIT#u-reads")
    seen_calls: list[dict[str, Any]] = []
    batch_calls: list[dict[str, Any]] = []
    orig_get_item = tables.units.get_item
    orig_batch_get = unit_auth.batch_get_chunked

    def _recording_get_item(**kwargs: Any) -> Any:
        seen_calls.append(kwargs)
        return orig_get_item(**kwargs)

    def _recording_batch_get(table_name: str, keys: list[dict[str, Any]], on_item: Any, **kwargs: Any) -> None:
        batch_calls.append({"table_name": table_name, "keys": keys, "kwargs": kwargs})
        orig_batch_get(table_name, keys, on_item, **kwargs)

    monkeypatch.setattr(tables.units, "get_item", _recording_get_item)
    monkeypatch.setattr(unit_auth, "batch_get_chunked", _recording_batch_get)
    assert unit_auth.resolve_active_unit_origin_status("CAMPAIGN#reads", {}) == (
        {"unitId": "UNIT#u-reads", "unitCampaignId": "UC#reads"},
        None,
    )
    assert seen_calls == [
        {"Key": {"pk": "CAMPAIGN_JOIN#CAMPAIGN#reads", "sk": "GUARD"}, "ConsistentRead": True},
    ]
    assert batch_calls == [
        {
            "table_name": UNITS_TABLE,
            "keys": [
                {"pk": "UC#reads", "sk": "METADATA"},
                {"pk": "UC#reads", "sk": "MEMBER#PROFILE#p1"},
            ],
            "kwargs": {"consistent_read": True},
        }
    ]

    # Removed member in an inactive Unit Campaign reports NOT_JOINED_TO_UNIT_CAMPAIGN (membership checked first).
    ddb.Table(UNITS_TABLE).put_item(
        Item={
            "pk": "CAMPAIGN_JOIN#CAMPAIGN#rem-off",
            "sk": "GUARD",
            "activeUnitCampaignId": "UC#rem-off",
            "profileId": "PROFILE#p1",
        }
    )
    _seed_active_uc_and_member(ddb, "UC#rem-off", "PROFILE#p1", "CAMPAIGN#rem-off", is_active=False, status="REMOVED")
    assert unit_auth.resolve_active_unit_origin_status("CAMPAIGN#rem-off", {}) == (
        {},
        "NOT_JOINED_TO_UNIT_CAMPAIGN",
    )

    # resolve_active_unit_origin uses get_item only so callers without BatchGetItem stay least-privilege.
    seen_calls.clear()
    batch_calls.clear()
    assert unit_auth.resolve_active_unit_origin("CAMPAIGN#reads", {}) == {
        "unitId": "UNIT#u-reads",
        "unitCampaignId": "UC#reads",
    }
    assert batch_calls == []
    assert seen_calls == [
        {"Key": {"pk": "CAMPAIGN_JOIN#CAMPAIGN#reads", "sk": "GUARD"}, "ConsistentRead": True},
        {"Key": {"pk": "UC#reads", "sk": "MEMBER#PROFILE#p1"}, "ConsistentRead": True},
        {"Key": {"pk": "UC#reads", "sk": "METADATA"}, "ConsistentRead": True},
    ]


def test_verify_unit_campaign_admin_unified_not_found(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_unit(ddb, "UNIT#u1", "Pack 1")
    _seed_grant(ddb, "UNIT#u1", "ACCOUNT#alice")
    ddb.Table(UNITS_TABLE).put_item(Item={"pk": "UC#uc1", "sk": "METADATA", "unitId": "UNIT#u1", "isActive": True})
    ddb.Table(UNITS_TABLE).put_item(Item={"pk": "UC#no-unit", "sk": "METADATA", "isActive": True})

    meta, uc = unit_auth.verify_unit_campaign_admin("alice", "uc1")
    assert meta["unitId"] == "UNIT#u1"
    assert uc["pk"] == "UC#uc1"

    for caller, uc_id in (
        ("bob", "UC#uc1"),
        ("alice", "UC#missing"),
        ("alice", "UC#no-unit"),
        ("alice", ""),
        ("alice", "UC#"),
        ("alice", None),
    ):
        with pytest.raises(AppError) as exc:
            unit_auth.verify_unit_campaign_admin(caller, uc_id)  # type: ignore[arg-type]
        assert exc.value.error_code == ErrorCode.NOT_FOUND
        assert exc.value.message == "Unit Campaign not found"

    def _raise_busy(_caller: str, _uid: str) -> tuple[dict[str, Any], dict[str, Any]]:
        raise AppError(ErrorCode.RESOURCE_BUSY, "busy")

    monkeypatch.setattr(unit_auth, "verify_unit_admin", _raise_busy)
    with pytest.raises(AppError) as busy_exc:
        unit_auth.verify_unit_campaign_admin("alice", "UC#uc1")
    assert busy_exc.value.error_code == ErrorCode.RESOURCE_BUSY


def test_hydrate_live_seller_names_scoping_and_no_fallback_for_deleted(
    ddb: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    profiles_table = ddb.Table("kernelworx-profiles-v2-ue1-dev")
    profiles_table.put_item(
        Item={"ownerAccountId": "ACCOUNT#o1", "profileId": "PROFILE#live", "sellerName": "Avery Live"}
    )
    profiles_table.put_item(
        Item={"ownerAccountId": "ACCOUNT#o2", "profileId": "PROFILE#extra", "sellerName": "Blake Extra"}
    )
    profiles_table.put_item(Item={"ownerAccountId": "ACCOUNT#o3", "profileId": "PROFILE#nameless"})

    query_calls: list[dict[str, Any]] = []
    batch_calls: list[list[dict[str, Any]]] = []
    orig_query = tables.profiles.query
    orig_batch_get = unit_auth.batch_get_chunked

    def _recording_query(**kwargs: Any) -> Any:
        query_calls.append(kwargs)
        return orig_query(**kwargs)

    def _recording_batch(table_name: str, keys: list[dict[str, Any]], on_item: Any, **kwargs: Any) -> None:
        batch_calls.append(keys)
        orig_batch_get(table_name, keys, on_item, **kwargs)

    monkeypatch.setattr(tables.profiles, "query", _recording_query)
    monkeypatch.setattr(unit_auth, "batch_get_chunked", _recording_batch)

    assert unit_auth.hydrate_live_seller_names([]) == {}
    assert unit_auth.hydrate_live_seller_names([{"profileId": "PROFILE#live"}], profile_ids=[]) == {}
    assert batch_calls == []
    assert query_calls == []

    members = [
        {"profileId": "PROFILE#live", "profileOwnerAccountId": "ACCOUNT#o1"},
        {"profileId": "PROFILE#live", "profileOwnerAccountId": "ACCOUNT#o1"},
        {"profileId": "PROFILE#deleted", "profileOwnerAccountId": "ACCOUNT#o9"},
        {"profileId": "PROFILE#nameless", "profileOwnerAccountId": "ACCOUNT#o3"},
        {"profileId": "PROFILE#extra"},
        {"profileId": ""},
    ]
    # Explicit profile_ids skips PROFILE#extra completely; deleted/nameless with ownerAccountId skip GSI fallback.
    scoped = unit_auth.hydrate_live_seller_names(
        members,
        profile_ids=("PROFILE#live", "PROFILE#deleted", "PROFILE#nameless", ""),
    )
    assert scoped == {"PROFILE#live": "Avery Live"}
    assert len(batch_calls) == 1
    assert len(batch_calls[0]) == 3
    assert query_calls == []

    # Without profile_ids filter, PROFILE#extra lacks profileOwnerAccountId so it falls back to profileId-index.
    all_names = unit_auth.hydrate_live_seller_names(members)
    assert all_names == {"PROFILE#live": "Avery Live", "PROFILE#extra": "Blake Extra"}
    assert len(query_calls) == 1

    # Missing profile queried via GSI returns empty string and is omitted from result.
    query_calls.clear()
    batch_calls.clear()
    assert unit_auth.hydrate_live_seller_names([], profile_ids=("PROFILE#ghost",)) == {}
    assert batch_calls == []
    assert len(query_calls) == 1


def test_cursor_encode_decode_helpers() -> None:
    import base64
    import json

    assert unit_auth.encode_cursor(None) is None
    assert unit_auth.encode_cursor({}) is None
    assert unit_auth.decode_cursor_dict(None, {"pk", "sk"}) is None
    assert unit_auth.decode_cursor_dict("", {"pk", "sk"}) is None

    token = unit_auth.encode_cursor({"pk": "UC#1", "sk": "MOV#2026-10-01#m1"})
    assert token is not None
    assert unit_auth.decode_cursor_dict(token, {"pk", "sk"}) == {"pk": "UC#1", "sk": "MOV#2026-10-01#m1"}

    def _b64(raw: Any) -> str:
        return base64.urlsafe_b64encode(json.dumps(raw).encode("utf-8")).decode("ascii")

    bad_tokens = (
        "x" * (unit_auth._MAX_CURSOR_TOKEN_LENGTH + 1),
        "!!!not-base64!!!",
        _b64(["not", "dict"]),
        _b64({"pk": "UC#1"}),
        _b64({"pk": "UC#1", "sk": "MOV#1", "extra": "x"}),
        _b64({"pk": "UC#1", "sk": ""}),
        _b64({"pk": 123, "sk": "MOV#1"}),
        _b64({"pk": "UC#1", "sk": "MOV#\x00bad"}),
        _b64({"pk": "UC#1", "sk": "a" * (unit_auth.MAX_SAFE_ID_LENGTH + 1)}),
    )
    for bad in bad_tokens:
        with pytest.raises(AppError) as exc:
            unit_auth.decode_cursor_dict(bad, {"pk", "sk"})
        assert exc.value.error_code == ErrorCode.INVALID_INPUT
        assert exc.value.message == "Invalid nextToken"

    with pytest.raises(AppError) as short_exc:
        unit_auth.decode_cursor_dict(_b64({"pk": "1234", "sk": "5"}), {"pk", "sk"}, max_value_length=3)
    assert short_exc.value.error_code == ErrorCode.INVALID_INPUT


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


def test_campaign_uc_resolution_and_calendar_authz(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    units = ddb.Table(UNITS_TABLE)
    units.put_item(Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#guarded", "sk": "GUARD", "activeUnitCampaignId": "UC#guarded"})
    units.put_item(Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#noguarduc", "sk": "GUARD", "unitId": "UNIT#u1"})
    units.put_item(Item={"pk": "UC#guarded", "sk": "MEMBER#PROFILE#p1", "unitId": "UNIT#u1"})
    units.put_item(
        Item={
            "pk": "UC#from-gsi",
            "sk": "MEMBER#PROFILE#p1",
            "profileId": "PROFILE#p1",
            "unitCampaignId": "UC#from-gsi",
            "campaignId": "CAMPAIGN#gsi",
            "status": "REMOVED",
            "unitId": "UNIT#u2",
        }
    )
    units.put_item(
        Item={
            "pk": "UC#removed",
            "sk": "MEMBER#PROFILE#p1",
            "profileId": "PROFILE#p1",
            "campaignId": "CAMPAIGN#gsi",
            "status": "ACTIVE",
        }
    )

    assert unit_auth._opt_uc_pk(None) is None
    assert unit_auth._opt_uc_pk("   ") is None
    assert unit_auth._opt_uc_pk("UC#") is None
    assert unit_auth._opt_uc_pk("UC#a#b") is None

    assert (
        unit_auth.resolve_campaign_uc_pk("CAMPAIGN#direct", {"unitCampaignId": "UC#direct"}, "PROFILE#p1")
        == "UC#direct"
    )
    assert unit_auth.resolve_campaign_uc_pk("CAMPAIGN#guarded", {}, "PROFILE#p1") == "UC#guarded"
    assert unit_auth.resolve_campaign_uc_pk("CAMPAIGN#noguarduc", {}, "PROFILE#p1") is None

    gsi_rows = [
        {"sk": "OTHER#1", "campaignId": "CAMPAIGN#gsi", "unitCampaignId": "UC#wrong-sk"},
        {"sk": "MEMBER#PROFILE#p1", "campaignId": "CAMPAIGN#other", "unitCampaignId": "UC#wrong-cid"},
        {"sk": "MEMBER#PROFILE#p1", "campaignId": "CAMPAIGN#gsi"},
        {
            "sk": "MEMBER#PROFILE#p1",
            "campaignId": "CAMPAIGN#gsi",
            "unitCampaignId": "UC#removed",
            "status": "REMOVED",
        },
        {
            "sk": "MEMBER#PROFILE#p1",
            "campaignId": "CAMPAIGN#gsi",
            "unitCampaignId": "UC#active",
            "status": "ACTIVE",
        },
    ]
    assert unit_auth._member_uc_from_rows(gsi_rows, "CAMPAIGN#gsi") == "UC#active"
    assert unit_auth._member_uc_from_rows(gsi_rows[:1], "CAMPAIGN#gsi") is None
    assert unit_auth._first_member_uc([{"status": "REMOVED", "unitCampaignId": "UC#removed-only"}]) == "UC#removed-only"

    assert unit_auth.resolve_campaign_uc_pk("CAMPAIGN#gsi", {}, "PROFILE#p1") == "UC#from-gsi"

    assert unit_auth._member_campaign_matches(None, "CAMPAIGN#gsi") is False
    assert (
        unit_auth._member_campaign_matches({"status": "REMOVED", "campaignId": "CAMPAIGN#gsi"}, "CAMPAIGN#gsi") is False
    )
    assert (
        unit_auth._member_campaign_matches({"status": "ACTIVE", "campaignId": "CAMPAIGN#other"}, "CAMPAIGN#gsi")
        is False
    )
    active_member = {"status": "ACTIVE", "campaignId": "CAMPAIGN#gsi", "unitId": "UNIT#u1"}
    assert unit_auth._member_campaign_matches(active_member, "CAMPAIGN#gsi") is True

    assert unit_auth._member_for_uc(None, "PROFILE#p1") is None
    assert unit_auth._member_for_uc("UC#guarded", "PROFILE#p1") is not None

    levels: dict[str, str] = {}

    monkeypatch.setattr(unit_auth, "check_profile_access_level", lambda *_a: levels["level"])
    levels["level"] = "OWNER"
    assert unit_auth.can_view_campaign_calendar("caller", {"campaignId": "c", "profileId": "p"}) is True
    levels["level"] = "WRITE"
    assert unit_auth.can_view_campaign_calendar("caller", {"campaignId": "c", "profileId": "p"}) is True
    for bad_camp in (
        {"campaignId": 123, "profileId": "p"},
        {"campaignId": "", "profileId": "p"},
        {"campaignId": "c", "profileId": 123},
        {"campaignId": "c", "profileId": ""},
    ):
        assert unit_auth.can_view_campaign_calendar("caller", bad_camp) is False

    levels["level"] = "NONE"
    assert (
        unit_auth.can_view_campaign_calendar(
            "caller", {"campaignId": "CAMPAIGN#noguarduc", "profileId": "PROFILE#p1", "unitId": 123}
        )
        is False
    )

    _seed_unit(ddb, "UNIT#u1", "Troop 1")
    _seed_grant(ddb, "UNIT#u1", "ACCOUNT#admin1", "UNIT_ADMIN")
    levels["level"] = "READ"
    units.put_item(
        Item={
            "pk": "UC#admin-member",
            "sk": "METADATA",
            "unitCampaignId": "UC#admin-member",
            "campaignId": "CAMPAIGN#cam1",
            "unitId": "UNIT#u1",
        }
    )
    units.put_item(
        Item={
            "pk": "UC#admin-member",
            "sk": "MEMBER#PROFILE#p1",
            "unitId": "UNIT#u1",
            "campaignId": "CAMPAIGN#cam1",
            "status": "ACTIVE",
        }
    )
    camp = {"campaignId": "CAMPAIGN#cam1", "profileId": "PROFILE#p1", "unitCampaignId": "UC#admin-member"}
    assert unit_auth.can_view_campaign_calendar("admin1", camp) is True

    def _fail(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("Should reuse pre-resolved access level and unitCampaignId")

    monkeypatch.setattr(unit_auth, "check_profile_access_level", _fail)
    monkeypatch.setattr(unit_auth, "resolve_campaign_uc_pk", _fail)
    assert (
        unit_auth.can_view_campaign_calendar("admin1", camp, access_level="READ", unit_campaign_id="UC#admin-member")
        is True
    )

    assert unit_auth._is_unit_admin_for_member("admin1", "", active_member, "CAMPAIGN#gsi") is False
    assert unit_auth._is_unit_admin_for_member("admin1", "UNIT#u1", None, "CAMPAIGN#gsi") is False
    assert unit_auth._is_unit_admin_for_member("stranger", "UNIT#u1", active_member, "CAMPAIGN#gsi") is False
    assert unit_auth._is_unit_admin_for_member("admin1", "UNIT#u1", active_member, "CAMPAIGN#other") is False
    active_member_u1 = {**active_member, "unitId": "UNIT#u1"}
    assert unit_auth._is_unit_admin_for_member("admin1", "UNIT#u1", active_member_u1, "CAMPAIGN#gsi") is True

    with monkeypatch.context() as mp:

        def _busy(_c: str, _u: str) -> Any:
            raise AppError(ErrorCode.RESOURCE_BUSY, "busy")

        mp.setattr(unit_auth, "verify_unit_admin", _busy)
        with pytest.raises(AppError) as exc:
            unit_auth._is_unit_admin_for_member("admin1", "UNIT#u1", active_member, "CAMPAIGN#gsi")
        assert exc.value.error_code == ErrorCode.RESOURCE_BUSY

    unit_auth.require_campaign_calendar_access("caller", "OWNER", "", None, "CAMPAIGN#gsi")
    unit_auth.require_campaign_calendar_access("admin1", "READ", "UNIT#u1", active_member, "CAMPAIGN#gsi")
    with pytest.raises(AppError) as read_exc:
        unit_auth.require_campaign_calendar_access("caller", "READ", "", None, "CAMPAIGN#gsi")
    assert read_exc.value.error_code == ErrorCode.FORBIDDEN
    with pytest.raises(AppError) as none_exc:
        unit_auth.require_campaign_calendar_access("caller", "NONE", "", None, "CAMPAIGN#gsi")
    assert none_exc.value.error_code == ErrorCode.NOT_FOUND
