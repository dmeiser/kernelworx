import os
from typing import Any, Dict, List, Optional, Set, Tuple
from unittest.mock import AsyncMock, MagicMock

import boto3
import botocore.client
import pytest

PROFILES_TABLE = "kernelworx-profiles-v2-ue1-dev"
SHARES_TABLE = "kernelworx-shares-ue1-dev"
CAMPAIGNS_TABLE = "kernelworx-campaigns-v2-ue1-dev"
ORDERS_TABLE = "kernelworx-orders-v2-ue1-dev"
CATALOGS_TABLE = "kernelworx-catalogs-ue1-dev"
UNITS_TABLE = "kernelworx-units-ue1-dev"
UNIT_CAMPAIGNS_TABLE = "kernelworx-unit-campaigns-ue1-dev"
EXPORTS_BUCKET = "kernelworx-exports-ue1-dev"

DOMAIN_TABLES = {
    PROFILES_TABLE,
    SHARES_TABLE,
    CAMPAIGNS_TABLE,
    ORDERS_TABLE,
    CATALOGS_TABLE,
    UNITS_TABLE,
    UNIT_CAMPAIGNS_TABLE,
}

ALLOWED_DYNAMODB_ACTIONS = {"GetItem", "Query", "BatchGetItem"}

ALLOWED_S3_OPERATIONS = {"PutObject"}
ALLOWED_S3_PREFIX = "reports/"

OWNER_SUB = "owner-sub-001"
FRIEND_SUB = "friend-sub-002"
OTHER_SUB = "other-sub-003"
PROFILE_ID = "PROFILE#profile-123"
OTHER_PROFILE_ID = "PROFILE#profile-456"
CAMPAIGN_ID = "CAMPAIGN#campaign-123"
CATALOG_ID = "CATALOG#catalog-123"


class ApiCallRecorder:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.dynamodb_calls: List[Tuple[str, str]] = []
        self.s3_calls: List[Tuple[str, str]] = []
        self._monkeypatch = monkeypatch

    def attach(self) -> None:
        original = botocore.client.BaseClient._make_api_call
        dynamodb_calls = self.dynamodb_calls
        s3_calls = self.s3_calls

        def recording_call(self: Any, operation_name: str, params: Any) -> Any:
            service = self.meta.service_model.service_name
            if service == "dynamodb" and isinstance(params, dict):
                tables: List[str] = []
                if isinstance(params.get("TableName"), str):
                    tables.append(params["TableName"])
                if isinstance(params.get("RequestItems"), dict):
                    tables.extend(params["RequestItems"].keys())
                for table in tables:
                    dynamodb_calls.append((operation_name, table))
            elif service == "s3" and isinstance(params, dict):
                key = params.get("Key")
                if isinstance(key, str):
                    s3_calls.append((operation_name, key))
            return original(self, operation_name, params)

        self._monkeypatch.setattr(botocore.client.BaseClient, "_make_api_call", recording_call)


@pytest.fixture
def api_calls(monkeypatch: pytest.MonkeyPatch) -> ApiCallRecorder:
    return ApiCallRecorder(monkeypatch)


@pytest.fixture
def exports_bucket(dynamodb_table: Any) -> Any:
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=os.environ["EXPORTS_BUCKET"])
    return s3


def assert_within_account_reporting_role_scope(recorder: ApiCallRecorder, expect_dynamodb: bool = True) -> None:
    if expect_dynamodb:
        assert recorder.dynamodb_calls, "expected the handler to issue DynamoDB calls"
    operations = {op for op, _ in recorder.dynamodb_calls}
    tables = {table for _, table in recorder.dynamodb_calls}
    assert operations <= ALLOWED_DYNAMODB_ACTIONS, (
        f"unexpected DynamoDB actions: {operations - ALLOWED_DYNAMODB_ACTIONS}"
    )
    assert tables <= DOMAIN_TABLES, (
        f"handler touched tables outside the account/reporting role scope: {tables - DOMAIN_TABLES}"
    )
    for op, key in recorder.s3_calls:
        assert op in ALLOWED_S3_OPERATIONS, f"unexpected S3 operation: {op}"
        assert key.startswith(ALLOWED_S3_PREFIX), f"S3 access outside reports/ prefix: {key!r}"


def seed_profile(profiles_table: Any, owner_sub: str, profile_id: str, **extra: Any) -> None:
    profiles_table.put_item(
        Item={
            "ownerAccountId": f"ACCOUNT#{owner_sub}",
            "profileId": profile_id,
            "sellerName": "Test Seller",
            **extra,
        }
    )


def seed_campaign(campaigns_table: Any, profile_id: str, campaign_id: str, **extra: Any) -> None:
    campaigns_table.put_item(
        Item={
            "profileId": profile_id,
            "campaignId": campaign_id,
            "campaignName": "Fall",
            "campaignYear": 2024,
            **extra,
        }
    )


def seed_share(shares_table: Any, target_sub: str, permissions: List[str]) -> None:
    shares_table.put_item(
        Item={
            "profileId": PROFILE_ID,
            "targetAccountId": f"ACCOUNT#{target_sub}",
            "ownerAccountId": f"ACCOUNT#{OWNER_SUB}",
            "permissions": permissions,
        }
    )


def report_event(caller_sub: str) -> Dict[str, Any]:
    return {
        "arguments": {"input": {"campaignId": CAMPAIGN_ID, "format": "csv"}},
        "identity": {"sub": caller_sub},
        "requestId": "test-request",
    }


class RecordingAsyncTable:
    def __init__(self, table_name: str, items: List[Dict[str, Any]], calls: List[Tuple[str, str]]) -> None:
        self._table_name = table_name
        self._items = items
        self._calls = calls
        self.last_get_item: Optional[Dict[str, Any]] = None

    async def query(self, **kwargs: Any) -> Dict[str, Any]:
        self._calls.append(("Query", self._table_name))
        return {"Items": list(self._items)}

    async def get_item(self, **kwargs: Any) -> Dict[str, Any]:
        self._calls.append(("GetItem", self._table_name))
        self.last_get_item = kwargs
        key = kwargs.get("Key") or {}
        for item in self._items:
            if all(item.get(attr) == value for attr, value in key.items()):
                return {"Item": dict(item)}
        return {}


def assert_async_reads_within_role_scope(calls: List[Tuple[str, str]]) -> None:
    assert calls, "expected the handler to issue DynamoDB reads"
    operations = {op for op, _ in calls}
    table_names = {table for _, table in calls}
    assert operations <= ALLOWED_DYNAMODB_ACTIONS, (
        f"actions the account-reporting role refuses: {operations - ALLOWED_DYNAMODB_ACTIONS}"
    )
    assert table_names <= DOMAIN_TABLES, f"reads outside the domain role scope: {table_names - DOMAIN_TABLES}"


class TestListCatalogsInUseScope:
    async def _orchestrate(
        self, tables_by_name: Dict[str, RecordingAsyncTable]
    ) -> Tuple[Set[str], List[str], Set[str]]:
        import src.handlers.list_catalogs_in_use as module

        async def table_factory(table_name: str) -> RecordingAsyncTable:
            return tables_by_name[table_name]

        mock_dynamodb = MagicMock()
        mock_dynamodb.Table = table_factory
        mock_session = MagicMock()
        mock_context = AsyncMock()
        mock_context.__aenter__.return_value = mock_dynamodb
        mock_context.__aexit__.return_value = None
        mock_session.resource.return_value = mock_context

        original_session = module.aioboto3.Session
        module.aioboto3.Session = MagicMock(return_value=mock_session)
        try:
            return await module._async_get_all_catalog_ids(f"ACCOUNT#{OWNER_SUB}")
        finally:
            module.aioboto3.Session = original_session

    @staticmethod
    def _tables_by_name(
        calls: List[Tuple[str, str]],
        share: Dict[str, Any],
        profiles_items: List[Dict[str, Any]],
        *,
        catalogs_items: Optional[List[Dict[str, Any]]] = None,
        units_items: Optional[List[Dict[str, Any]]] = None,
        unit_campaigns_items: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, RecordingAsyncTable]:
        return {
            "kernelworx-profiles-v2-ue1-dev": RecordingAsyncTable(PROFILES_TABLE, profiles_items, calls),
            "kernelworx-shares-ue1-dev": RecordingAsyncTable(SHARES_TABLE, [share], calls),
            "kernelworx-campaigns-v2-ue1-dev": RecordingAsyncTable(CAMPAIGNS_TABLE, [{"catalogId": CATALOG_ID}], calls),
            "kernelworx-catalogs-ue1-dev": RecordingAsyncTable(CATALOGS_TABLE, catalogs_items or [], calls),
            "kernelworx-units-ue1-dev": RecordingAsyncTable(UNITS_TABLE, units_items or [], calls),
            "kernelworx-unit-campaigns-ue1-dev": RecordingAsyncTable(
                UNIT_CAMPAIGNS_TABLE, unit_campaigns_items or [], calls
            ),
        }

    @pytest.mark.asyncio
    async def test_owner_bearing_share_revalidates_with_consistent_getitem(self) -> None:
        calls: List[Tuple[str, str]] = []
        share = {"profileId": "PROFILE#shared-1", "permissions": ["READ"], "ownerAccountId": f"ACCOUNT#{OWNER_SUB}"}
        tables_by_name = self._tables_by_name(
            calls,
            share,
            [
                {"ownerAccountId": f"ACCOUNT#{OWNER_SUB}", "profileId": PROFILE_ID},
                {"ownerAccountId": f"ACCOUNT#{OWNER_SUB}", "profileId": "PROFILE#shared-1"},
            ],
        )

        owned, shared_profiles, shared_catalogs = await self._orchestrate(tables_by_name)

        assert owned == {CATALOG_ID}
        assert shared_profiles == ["PROFILE#shared-1"]
        assert shared_catalogs == {CATALOG_ID}
        operations = {op for op, _ in calls}
        assert operations == {"Query", "GetItem"}, (
            "list-catalogs-in-use must read via Query plus the owner re-validation GetItem on profiles, "
            f"got {operations}"
        )
        assert ("GetItem", PROFILES_TABLE) in calls, "owner-bearing share must trigger the profiles GetItem"
        profiles_table = tables_by_name["kernelworx-profiles-v2-ue1-dev"]
        assert profiles_table.last_get_item is not None, "the re-validation read must have been issued"
        assert profiles_table.last_get_item.get("ConsistentRead") is True, (
            "the #432 owner re-validation read must be strongly consistent"
        )
        assert_async_reads_within_role_scope(calls)

    @pytest.mark.asyncio
    async def test_legacy_share_without_owner_never_issues_getitem(self) -> None:
        calls: List[Tuple[str, str]] = []
        share = {"profileId": "PROFILE#shared-1", "permissions": ["READ"]}
        tables_by_name = self._tables_by_name(
            calls, share, [{"ownerAccountId": f"ACCOUNT#{OWNER_SUB}", "profileId": PROFILE_ID}]
        )

        owned, shared_profiles, shared_catalogs = await self._orchestrate(tables_by_name)

        assert owned == {CATALOG_ID}
        assert shared_profiles == ["PROFILE#shared-1"]
        assert shared_catalogs == {CATALOG_ID}
        profiles_table = tables_by_name["kernelworx-profiles-v2-ue1-dev"]
        assert profiles_table.last_get_item is None, "a share without ownerAccountId must not issue a GetItem"
        assert ("GetItem", PROFILES_TABLE) not in calls, (
            "a share without ownerAccountId must not trigger the profiles GetItem"
        )
        assert ("Query", PROFILES_TABLE) in calls
        assert_async_reads_within_role_scope(calls)

    @pytest.mark.asyncio
    async def test_unit_campaign_reads_revalidate_grants_and_stay_within_role_scope(self) -> None:
        calls: List[Tuple[str, str]] = []
        share = {"profileId": "PROFILE#shared-1", "permissions": ["READ"]}
        tables_by_name = self._tables_by_name(
            calls,
            share,
            [{"ownerAccountId": f"ACCOUNT#{OWNER_SUB}", "profileId": PROFILE_ID}],
            catalogs_items=[{"catalogId": "CATALOG#owned-uc", "unitCampaignCount": 1}],
            units_items=[
                {"pk": "UNIT#unit-1", "sk": f"GRANT#{OWNER_SUB}", "unitId": "unit-1"},
            ],
            unit_campaigns_items=[{"catalogId": "CATALOG#unit-pub"}],
        )

        owned, shared_profiles, shared_catalogs = await self._orchestrate(tables_by_name)

        assert owned == {CATALOG_ID, "CATALOG#owned-uc", "CATALOG#unit-pub"}
        assert shared_profiles == ["PROFILE#shared-1"]
        assert shared_catalogs == {CATALOG_ID}
        assert ("Query", CATALOGS_TABLE) in calls
        assert ("Query", UNITS_TABLE) in calls
        assert ("GetItem", UNITS_TABLE) in calls
        assert ("Query", UNIT_CAMPAIGNS_TABLE) in calls
        units_table = tables_by_name[UNITS_TABLE]
        assert units_table.last_get_item is not None
        assert units_table.last_get_item.get("ConsistentRead") is True
        assert_async_reads_within_role_scope(calls)
