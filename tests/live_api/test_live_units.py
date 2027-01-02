"""Live-API contract for the Show & Sells hub eligibility read.

``myShowAndSellAccess`` answers with the caller's OWN eligibility only — the
two booleans the top-level Show & Sells hub gates on (SEC-UNIT-TENANT-ISOLATION
provenance: the Show & Sell design package, commit 111bb574):

* ``isUnitAdmin`` — the caller holds an access grant on at least one existing
  scout unit (the my_units dangling-grant rule: a grant whose unit metadata is
  gone does not claim admin);
* ``hasJoinedScoutCampaign`` — at least one owned or shared scout profile holds
  an ACTIVE unit-campaign membership.

The test proves the wire shape for every authenticated caller and that creating
a unit immediately claims ``isUnitAdmin``. The unit surface has no delete
mutations, so the unit the test creates is purged by a direct DynamoDB
base-table Query (zero Scan) plus a DeleteItem per item found — the same
cleanup contract as ``test_live_units_and_campaigns.py``'s unit cleaner.
Cleanup failures warn, or hard-fail under ``LIVE_API_FAIL_ON_CLEANUP_ERROR=1``.
"""

from __future__ import annotations

import os
import time
import uuid
import warnings
from collections.abc import Iterator
from typing import Any

import boto3
import pytest

from tests.live_api.client import LiveGraphQLClient, expect_data, security_contract
from tests.live_api.conftest import resolve_table_name

_MY_SHOW_AND_SELL_ACCESS = """query MyShowAndSellAccess {
  myShowAndSellAccess {
    isUnitAdmin
    hasJoinedScoutCampaign
  }
}"""

_CREATE_UNIT = """mutation CreateUnit($input: CreateUnitInput!) {
  createUnit(input: $input) {
    unitId
  }
}"""

# GSI locator convergence bounds: isUnitAdmin authorizes off the eventually
# consistent accountId-unitId-index GSI, so a freshly created unit's grant can
# lag; the claim polls within this budget instead of asserting against a stale
# index (mirrors tests/live_api/test_live_auth_and_profiles.py).
_GSI_TIMEOUT_SECONDS = 10.0
_GSI_POLL_SECONDS = 0.5


class _UnitPurger:
    """Zero-Scan cleanup for the units the hub-eligibility test creates.

    For every tracked unit id, a base-table Query (``pk = UNIT#<unitId>``) on
    the units table plus a DeleteItem per item found: createUnit writes only
    the METADATA, GRANT, and idempotency-marker rows, all under the unit's own
    ``UNIT#`` partition, so one partition sweep per unit is the whole cleanup.
    """

    def __init__(self) -> None:
        self._unit_ids: list[str] = []

    def track(self, unit_id: str) -> None:
        """Record one unit id for the teardown sweep."""
        self._unit_ids.append(unit_id)

    def _table(self) -> Any:
        dynamodb = boto3.resource("dynamodb", region_name=os.environ.get("TEST_REGION", "us-east-1"))
        return dynamodb.Table(resolve_table_name("UNITS_TABLE_NAME", "units"))

    def cleanup(self) -> list[str]:
        """Purge every tracked unit's partition; return one failure string per failure."""
        failures: list[str] = []
        for unit_id in self._unit_ids:
            pk = f"UNIT#{unit_id}"
            try:
                self._purge_partition(pk)
            except Exception as error:  # noqa: BLE001
                failures.append(f"purge {pk}: {error}")
        return failures

    def _purge_partition(self, pk: str) -> None:
        """Query *pk* (paginated) on the units table and DeleteItem every item found."""
        table = self._table()
        key: dict[str, Any] | None = None
        while True:
            kwargs: dict[str, Any] = {"KeyConditionExpression": "pk = :pk", "ExpressionAttributeValues": {":pk": pk}}
            if key is not None:
                kwargs["ExclusiveStartKey"] = key
            response = table.query(**kwargs)
            for item in response.get("Items", []):
                table.delete_item(Key={"pk": item["pk"], "sk": item["sk"]})
            key = response.get("LastEvaluatedKey")
            if key is None:
                break


@pytest.fixture
def unit_purger() -> Iterator[_UnitPurger]:
    """Track units created by one test; purge their partitions in teardown."""
    purger = _UnitPurger()
    try:
        yield purger
    finally:
        failures = purger.cleanup()
        if failures:
            detail = "; ".join(failures)
            if os.getenv("LIVE_API_FAIL_ON_CLEANUP_ERROR") == "1":
                pytest.fail(f"resource cleanup failed: {detail}")
            warnings.warn(f"resource cleanup failed: {detail}", stacklevel=1)


def _create_unit(client: LiveGraphQLClient, purger: _UnitPurger) -> str:
    """createUnit with attempt-unique geography; returns the new unit id."""
    unit = expect_data(
        client.execute(
            _CREATE_UNIT,
            {
                "input": {
                    "unitType": "Pack",
                    "unitNumber": uuid.uuid4().int % 900000 + 1000,
                    "city": f"Springfield {uuid.uuid4().hex[:8]}",
                    "state": "CO",
                    "timezone": "America/Denver",
                    "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                }
            },
        ),
        "createUnit",
    )
    unit_id = str(unit["unitId"])
    purger.track(unit_id)
    return unit_id


def _access(client: LiveGraphQLClient) -> dict[str, Any]:
    """One myShowAndSellAccess call, asserted to answer with both booleans."""
    access = expect_data(client.execute(_MY_SHOW_AND_SELL_ACCESS), "myShowAndSellAccess")
    assert set(access) == {"isUnitAdmin", "hasJoinedScoutCampaign"}
    assert isinstance(access["isUnitAdmin"], bool)
    assert isinstance(access["hasJoinedScoutCampaign"], bool)
    return access


@pytest.mark.live_api
@security_contract("SEC-UNIT-TENANT-ISOLATION")
class TestShowAndSellAccess:
    """The hub-eligibility read answers with the caller's own booleans, and a
    freshly created unit claims unit-admin eligibility immediately."""

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-TENANT-ISOLATION")
    def test_authenticated_callers_get_their_own_eligibility_booleans(
        self, live_clients: dict[str, LiveGraphQLClient]
    ) -> None:
        # Every authenticated caller gets both booleans; the values are the
        # caller's own (the handler re-reads the caller's grants, owned
        # profiles, and shares — never another account's rows).
        for mode in ("owner", "contributor", "readonly"):
            _access(live_clients[mode])

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-TENANT-ISOLATION")
    def test_creating_a_unit_claims_unit_admin(
        self, live_clients: dict[str, LiveGraphQLClient], unit_purger: _UnitPurger
    ) -> None:
        owner = live_clients["owner"]
        _create_unit(owner, unit_purger)
        # isUnitAdmin reads the caller's grants through the eventually consistent
        # accountId-unitId-index GSI: right after createUnit that projection can
        # lag, so poll within a bounded budget instead of asserting against a
        # stale index and flaking on transient AWS replication lag.
        deadline = time.monotonic() + _GSI_TIMEOUT_SECONDS
        while True:
            if _access(owner)["isUnitAdmin"] is True:
                return
            if time.monotonic() >= deadline:
                pytest.fail("isUnitAdmin never became True within the GSI convergence budget")
            time.sleep(_GSI_POLL_SECONDS)
