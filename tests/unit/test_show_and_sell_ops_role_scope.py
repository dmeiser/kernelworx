"""Behavioral scope check for the show & sell operations execution role.

The show-and-sell-operations Lambda runs under the scoped per-domain role in
``tofu/application/modules/iam/main.tf``
(``lambda_show_sell_ops_execution``): full CRUD plus ConditionCheckItem on
``unit_campaign_ledger`` (the event rows, slot rows, signup rows, allocation
rows, commitment rows, and the idempotency markers), reads plus a
ConditionCheckItem on ``units`` (the admin-grant and membership proofs and the
transactional active-membership guard -- no writes), and strictly read-only
joins on ``campaigns``, ``catalogs``, ``profiles``, ``shares``, and ``orders``.
No S3 or Cognito grants at all: the handler never touches the exports bucket
and reads identity from the AppSync event. Scan is outside every statement of
the policy.

The behavioral tests invoke the real ``lambda_handler`` router against moto
DynamoDB while recording every API call at the botocore layer, then assert the
recorded (operation, table) pairs stay within what the scoped role permits.
TransactWriteItems is expanded into the per-item actions IAM actually
authorizes (PutItem/UpdateItem/DeleteItem/ConditionCheckItem with the item's
TableName), so a transaction that escapes the scope fails loudly. S3 and
Cognito calls are recorded separately and asserted absent -- the exact signal
needed to re-scope the domain role if a handler ever escapes it.

The static tie-in tests parse the OpenTofu policy document itself, so a grant
that drifts from what the handlers actually need (or a new Scan statement, or
an S3/Cognito policy attached to the role) fails the suite.
"""

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import botocore.client
import pytest

from src.domain.inventory import canonical_utc_iso
from src.handlers import show_and_sell_operations as ss_router
from src.utils.dynamodb import tables

REPO_ROOT = Path(__file__).resolve().parents[2]
IAM_MAIN_TF = REPO_ROOT / "tofu" / "application" / "modules" / "iam" / "main.tf"
LAMBDA_MAIN_TF = REPO_ROOT / "tofu" / "application" / "modules" / "lambda" / "main.tf"

LEDGER_TABLE = "kernelworx-unit-campaign-ledger-ue1-dev"
ORDERS_TABLE = "kernelworx-orders-v2-ue1-dev"
CAMPAIGNS_TABLE = "kernelworx-campaigns-v2-ue1-dev"
UNITS_TABLE = "kernelworx-units-ue1-dev"
CATALOGS_TABLE = "kernelworx-catalogs-ue1-dev"
PROFILES_TABLE = "kernelworx-profiles-v2-ue1-dev"
SHARES_TABLE = "kernelworx-shares-ue1-dev"

# The role's action sets, mirroring the three statements of
# data.aws_iam_policy_document.lambda_show_sell_ops_dynamodb.
WRITE_ACTIONS = {"GetItem", "PutItem", "UpdateItem", "DeleteItem", "ConditionCheckItem", "Query", "BatchGetItem"}
# The units table: reads plus the condition-check action; NO write actions.
MEMBERSHIP_ACTIONS = {"GetItem", "ConditionCheckItem", "Query", "BatchGetItem"}
READ_ONLY_ACTIONS = {"GetItem", "Query", "BatchGetItem"}
WRITE_TABLES = {LEDGER_TABLE}
READ_ONLY_TABLES = {CAMPAIGNS_TABLE, CATALOGS_TABLE, PROFILES_TABLE, SHARES_TABLE, ORDERS_TABLE}

SUB = "ss-scope-sub-1"
DB_CALLER = f"ACCOUNT#{SUB}"
UNIT = "ss-scope-unit"
UC_UUID = "row-1"
UC_ID = f"UC#{UNIT}#{UC_UUID}"
UC_SK = f"UC#{UC_UUID}"
LEDGER_PK = UC_ID  # ledger_pk keeps the UC# prefix as-is
CATALOG_ID = "CATALOG#cat-1"
PRODUCT = "PROD#widget-1"
PROFILE_ID = "PROFILE#p1"
CAMPAIGN_ID = "CAMPAIGN#camp-1"
EVENT_ID = "event-1"
SLOT_ID = "slot-1"
PRICE_CENTS = 1500
IDEM = "ss-scope-idem-1"

# The exact 13-key ShowAndSellOpportunity projection and the 8-key
# participant-safe signup projection: the contract the query surfaces must
# never widen (stock quantities, buyer identity, actor fields stay server-side).
_OPPORTUNITY_KEYS = frozenset(
    {
        "showAndSellId",
        "unitId",
        "unitCampaignId",
        "locationName",
        "address",
        "startAt",
        "endAt",
        "slots",
        "unitDisplayName",
        "unitTimezone",
        "campaignName",
        "effectiveStatus",
        "mySignups",
    }
)
_SIGNUP_KEYS = frozenset(
    {"showAndSellId", "slotId", "unitCampaignId", "profileId", "campaignId", "status", "actualMinutes", "version"}
)


class ApiCallRecorder:
    """Records DynamoDB, S3, and Cognito API calls once ``attach()`` is invoked.

    Hooks botocore's ``BaseClient._make_api_call`` so resource-style and
    client-style calls are captured with their real operation names.
    TransactWriteItems expands into the per-item actions IAM actually
    authorizes (PutItem/UpdateItem/DeleteItem/ConditionCheckItem with the
    item's TableName -- which rides INSIDE the operation dict, not at the
    item's top level). Seeding performed before ``attach()`` is not recorded.
    """

    _TWI_ACTIONS = {
        "Put": "PutItem",
        "Update": "UpdateItem",
        "Delete": "DeleteItem",
        "ConditionCheck": "ConditionCheckItem",
    }
    _COGNITO_SERVICES = {"cognito-idp", "cognito-identity"}

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.dynamodb_calls: List[Tuple[str, str]] = []
        self.s3_calls: List[Tuple[str, str]] = []
        self.cognito_calls: List[str] = []
        self._monkeypatch = monkeypatch

    def attach(self) -> None:
        original = botocore.client.BaseClient._make_api_call
        dynamodb_calls = self.dynamodb_calls
        s3_calls = self.s3_calls
        cognito_calls = self.cognito_calls

        def recording_call(self: Any, operation_name: str, params: Any) -> Any:
            service = self.meta.service_model.service_name
            if service == "dynamodb" and isinstance(params, dict):
                if operation_name == "TransactWriteItems":
                    for item in params.get("TransactItems", []):
                        for op_key, action in ApiCallRecorder._TWI_ACTIONS.items():
                            if op_key in item:
                                operation = item[op_key]
                                table = operation.get("TableName") if isinstance(operation, dict) else None
                                if isinstance(table, str):
                                    dynamodb_calls.append((action, table))
                else:
                    call_tables: List[str] = []
                    if isinstance(params.get("TableName"), str):
                        call_tables.append(params["TableName"])
                    if isinstance(params.get("RequestItems"), dict):
                        call_tables.extend(params["RequestItems"].keys())
                    for table in call_tables:
                        dynamodb_calls.append((operation_name, table))
            elif service == "s3" and isinstance(params, dict):
                key = params.get("Key")
                if isinstance(key, str):
                    s3_calls.append((operation_name, key))
            elif service in ApiCallRecorder._COGNITO_SERVICES:
                cognito_calls.append(operation_name)
            return original(self, operation_name, params)

        self._monkeypatch.setattr(botocore.client.BaseClient, "_make_api_call", recording_call)


@pytest.fixture
def api_calls(monkeypatch: pytest.MonkeyPatch) -> ApiCallRecorder:
    """Provide an API call recorder; call ``attach()`` after seeding data."""
    return ApiCallRecorder(monkeypatch)


def assert_within_show_sell_ops_role_scope(recorder: ApiCallRecorder) -> None:
    """Assert recorded calls stay within the show-sell-ops scoped role policy."""
    assert recorder.dynamodb_calls, "expected the handler to issue DynamoDB calls"
    assert not recorder.s3_calls, f"the role grants no S3, but S3 calls were recorded: {recorder.s3_calls}"
    assert not recorder.cognito_calls, (
        f"the role grants no Cognito, but Cognito calls were recorded: {recorder.cognito_calls}"
    )
    for op, table in recorder.dynamodb_calls:
        assert op != "Scan", f"Scan is outside every statement of the show-sell-ops role: {table}"
        if table in WRITE_TABLES:
            assert op in WRITE_ACTIONS, f"ledger action beyond the role's CRUD set: {op} on {table}"
        elif table == UNITS_TABLE:
            assert op in MEMBERSHIP_ACTIONS, f"units table action beyond reads/condition-check: {op}"
        elif table in READ_ONLY_TABLES:
            assert op in READ_ONLY_ACTIONS, f"write action on a read-only joined table: {op} on {table}"
        else:
            pytest.fail(f"handler touched a table outside the show-sell-ops role scope: {table}")


def assert_read_only_path(recorder: ApiCallRecorder) -> None:
    """A query path must not mutate anything: only GetItem/Query/BatchGetItem ride along."""
    writes = {op for op, _ in recorder.dynamodb_calls if op not in READ_ONLY_ACTIONS}
    assert not writes, f"query path issued writes: {writes}"


def _ts(offset: timedelta = timedelta(0)) -> str:
    """The canonical UTC instant offset from now; event windows are relative."""
    return canonical_utc_iso(datetime.now(timezone.utc) + offset)


def _pair(start_offset: timedelta, end_offset: timedelta) -> Tuple[str, str]:
    """Both instants measured from ONE now, so a window's span is exact.

    Slot windows are validated as whole-minute spans; two separate ``now``
    reads would carry different microsecond parts and break that invariant.
    """
    now = datetime.now(timezone.utc)
    return canonical_utc_iso(now + start_offset), canonical_utc_iso(now + end_offset)


def _seed_unit(with_grant: bool = True) -> None:
    """Seed the unit: METADATA plus the caller's ADMIN grant row (the admin proof)."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": "METADATA",
            "unitType": "Pack",
            "unitNumber": 158,
            "city": "Springfield",
            "state": "IL",
            "displayName": "Pack 158",
            "adminCount": 1,
            "timezone": "UTC",
            "splitDefault": "EQUAL",
            "createdAt": _ts(timedelta(days=-7)),
        }
    )
    if with_grant:
        tables.units.put_item(
            Item={
                "pk": f"UNIT#{UNIT}",
                "sk": f"GRANT#{DB_CALLER}",
                "accountId": DB_CALLER,
                "unitId": UNIT,
                "role": "ADMIN",
                "createdAt": _ts(timedelta(days=-7)),
            }
        )


def _seed_uc_row() -> None:
    """Seed the active unit-campaign row under the unit's partition."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": UC_SK,
            "unitCampaignId": UC_ID,
            "unitId": UNIT,
            "campaignName": "Spring",
            "campaignYear": 2026,
            "catalogId": CATALOG_ID,
            "isActive": True,
            "version": 1,
            "createdAt": _ts(timedelta(days=-7)),
        }
    )


def _seed_catalog() -> None:
    """Seed the priced catalog the unit campaign sells from."""
    tables.catalogs.put_item(
        Item={
            "catalogId": CATALOG_ID,
            "products": [{"productId": PRODUCT, "productName": "Widget", "priceCents": PRICE_CENTS}],
        }
    )


def _seed_profile() -> None:
    """Seed the caller-owned profile row (the authz owner proof)."""
    tables.profiles.put_item(Item={"ownerAccountId": DB_CALLER, "profileId": PROFILE_ID, "sellerName": "Sam Seller"})


def _seed_campaign() -> None:
    """Seed the seller campaign row the opportunity lookups resolve through."""
    tables.campaigns.put_item(
        Item={
            "profileId": PROFILE_ID,
            "campaignId": CAMPAIGN_ID,
            "catalogId": CATALOG_ID,
            "campaignName": "Fall",
            "totalOrders": 0,
            "totalRevenueCents": 0,
        }
    )


def _seed_guard() -> None:
    """Seed the seller campaign's single-membership guard row."""
    tables.units.put_item(Item={"pk": f"CAMPAIGN_JOIN#{CAMPAIGN_ID}", "sk": "GUARD", "activeUnitCampaignId": UC_ID})


def _seed_membership() -> None:
    """Seed the scout's ACTIVE membership row inside the unit campaign."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": f"{UC_SK}#MEMBER#{PROFILE_ID}",
            "profileId": PROFILE_ID,
            "unitCampaignId": UC_ID,
            "unitId": UNIT,
            "campaignId": CAMPAIGN_ID,
            "status": "ACTIVE",
            "version": 1,
        }
    )


def _seed_event(start_at: str, end_at: str, slots: Optional[List[Dict[str, Any]]] = None) -> None:
    """Seed the event row and its lookup pointer under the ledger partition."""
    created = _ts(timedelta(days=-7))
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"EVENT#{EVENT_ID}",
            "showAndSellId": EVENT_ID,
            "unitId": UNIT,
            "unitCampaignId": UC_ID,
            "locationName": "Community Center",
            "address": "123 Main Street",
            "startAt": start_at,
            "endAt": end_at,
            "status": "SCHEDULED",
            "splitMethod": "EQUAL",
            "weOweEnabled": False,
            "slots": slots or [],
            "productIds": [],
            "version": 1,
            "createdAt": created,
            "updatedAt": created,
        }
    )
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": f"EVENT_LOOKUP#{EVENT_ID}",
            "sk": "POINTER",
            "unitId": UNIT,
            "unitCampaignId": UC_ID,
            "createdAt": created,
            "updatedAt": created,
        }
    )


def _slot_list(start_at: str, end_at: str, active_count: int = 0) -> List[Dict[str, Any]]:
    """One stored slot with the seeded shape: capacity 5, version 1."""
    return [
        {
            "slotId": SLOT_ID,
            "label": "Morning",
            "startAt": start_at,
            "endAt": end_at,
            "capacity": 5,
            "activeCount": active_count,
            "version": 1,
        }
    ]


def _seed_signup() -> None:
    """Seed the scout's ACTIVE signup row for the event's slot."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"SIGNUP#{EVENT_ID}#{SLOT_ID}#{PROFILE_ID}",
            "status": "ACTIVE",
            "actualMinutes": 0,
            "version": 1,
            "campaignId": CAMPAIGN_ID,
            "profileId": PROFILE_ID,
            "showAndSellId": EVENT_ID,
            "slotId": SLOT_ID,
            "unitCampaignId": UC_ID,
            "createdAt": _ts(timedelta(days=-1)),
            "updatedAt": _ts(timedelta(days=-1)),
        }
    )


def _seed_commitment(start_at: str, end_at: str) -> None:
    """Seed the scout's ACTIVE commitment row for the slot's window."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": f"SCOUT_COMMIT#{PROFILE_ID}",
            "sk": f"COMMIT#{start_at}#{EVENT_ID}#{SLOT_ID}",
            "status": "ACTIVE",
            "startAt": start_at,
            "endAt": end_at,
            "showAndSellId": EVENT_ID,
            "slotId": SLOT_ID,
        }
    )


def _seed_commit_guard(version: int = 1) -> None:
    """Seed the scout's GUARD version row (the commitment-race ordering guard)."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": f"SCOUT_COMMIT#{PROFILE_ID}",
            "sk": "GUARD",
            "version": version,
            "updatedAt": _ts(timedelta(days=-1)),
        }
    )


def _seed_balance(qty: int = 10, version: int = 1) -> None:
    """Seed the product's kernel balance row."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"BAL#{PRODUCT}",
            "productId": PRODUCT,
            "kernelPhysicalQty": qty,
            "soldInPossessionQty": 0,
            "councilOnOrderQty": 0,
            "version": version,
            "updatedAt": _ts(timedelta(days=-1)),
        }
    )


def _seed_allocation(start_at: str, end_at: str) -> None:
    """Seed one OPEN allocation row for the event's product."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"ALLOC#{PRODUCT}#{EVENT_ID}",
            "productId": PRODUCT,
            "showAndSellId": EVENT_ID,
            "unitCampaignId": UC_ID,
            "status": "OPEN",
            "allocatedQty": 5,
            "soldQty": 0,
            "releasedQty": 2,
            "remainingQty": 3,
            "startAt": start_at,
            "endAt": end_at,
            "version": 1,
            "updatedAt": _ts(timedelta(days=-1)),
        }
    )


def _seed_admin_stack() -> None:
    """The unit admin grant, the unit-campaign row, the catalog, and the profile."""
    _seed_unit()
    _seed_uc_row()
    _seed_catalog()
    _seed_profile()


def _seed_scout_stack() -> None:
    """The scout-facing stack: no admin grant, plus campaign, guard, membership."""
    _seed_unit(with_grant=False)
    _seed_uc_row()
    _seed_profile()
    _seed_campaign()
    _seed_guard()
    _seed_membership()


# The show-and-sell router's query fields take their arguments at the top
# level; every other field is a mutation whose payload rides under "input".
_SS_QUERY_FIELDS = frozenset({"unitCampaignShowAndSells", "showAndSellSchedule", "scoutCampaignOpportunities"})


def _ss_event(field: str, arguments: Dict[str, Any], sub: str = SUB) -> Dict[str, Any]:
    """A minimal AppSync event for one show-and-sell field, wrapped the way the router expects."""
    payload: Dict[str, Any] = arguments if field in _SS_QUERY_FIELDS else {"input": arguments}
    return {"arguments": payload, "identity": {"sub": sub}, "info": {"fieldName": field}}


def _ss_dispatch(field: str, arguments: Dict[str, Any], sub: str = SUB) -> Any:
    """Dispatch one show-and-sell field through the router, failing loudly on an error payload."""
    result = ss_router.lambda_handler(_ss_event(field, arguments, sub), None)
    if isinstance(result, dict) and result.get("__isError") is True:
        pytest.fail(f"{field} errored: {result}")
    return result


class TestShowSellQueries:
    """The three read fields never write; they stay inside the read-only grants."""

    def test_unit_campaign_show_and_sells(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_admin_stack()
        start_at, end_at = _pair(timedelta(days=1), timedelta(days=3))
        slot_start, slot_end = _pair(timedelta(days=1, hours=1), timedelta(days=1, hours=2))
        _seed_event(start_at, end_at, _slot_list(slot_start, slot_end))
        api_calls.attach()
        views = _ss_dispatch("unitCampaignShowAndSells", {"unitCampaignId": UC_ID})
        assert views[0]["showAndSellId"] == EVENT_ID
        assert views[0]["effectiveStatus"] == "SCHEDULED"
        assert views[0]["slots"][0]["slotId"] == SLOT_ID
        assert_within_show_sell_ops_role_scope(api_calls)
        assert_read_only_path(api_calls)
        assert ("Query", LEDGER_TABLE) in api_calls.dynamodb_calls

    def test_show_and_sell_schedule(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_admin_stack()
        start_at, end_at = _pair(timedelta(days=1), timedelta(days=3))
        slot_start, slot_end = _pair(timedelta(days=1, hours=1), timedelta(days=1, hours=2))
        _seed_event(start_at, end_at, _slot_list(slot_start, slot_end, active_count=1))
        _seed_signup()
        _seed_allocation(slot_start, slot_end)
        api_calls.attach()
        view = _ss_dispatch("showAndSellSchedule", {"showAndSellId": EVENT_ID})
        assert view["event"]["showAndSellId"] == EVENT_ID
        assert view["unitTimezone"] == "UTC"
        assert view["signups"][0]["profileId"] == PROFILE_ID
        assert view["signups"][0]["sellerName"] == "Sam Seller"
        assert view["allocations"][0]["remainingQty"] == 3
        assert_within_show_sell_ops_role_scope(api_calls)
        assert_read_only_path(api_calls)
        assert ("GetItem", CATALOGS_TABLE) in api_calls.dynamodb_calls

    def test_scout_campaign_opportunities(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_scout_stack()
        start_at, end_at = _pair(timedelta(days=1), timedelta(days=3))
        slot_start, slot_end = _pair(timedelta(days=1, hours=1), timedelta(days=1, hours=2))
        _seed_event(start_at, end_at, _slot_list(slot_start, slot_end, active_count=1))
        _seed_signup()
        api_calls.attach()
        opportunities = _ss_dispatch("scoutCampaignOpportunities", {"campaignId": "camp-1"})
        assert opportunities[0]["showAndSellId"] == EVENT_ID
        assert opportunities[0]["campaignName"] == "Fall"
        assert opportunities[0]["unitDisplayName"] == "Pack 158"
        assert opportunities[0]["mySignups"][0]["status"] == "ACTIVE"
        assert set(opportunities[0]) == _OPPORTUNITY_KEYS, "the opportunity projection widened"
        assert set(opportunities[0]["mySignups"][0]) == _SIGNUP_KEYS, "the signup projection widened"
        assert_within_show_sell_ops_role_scope(api_calls)
        assert_read_only_path(api_calls)
        assert ("Query", CAMPAIGNS_TABLE) in api_calls.dynamodb_calls


class TestShowSellMutations:
    """The nine mutation fields: ledger writes, read-only joins, no S3 or Cognito."""

    def test_create_show_and_sell(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_admin_stack()
        start_at, end_at = _pair(timedelta(days=1), timedelta(days=3))
        api_calls.attach()
        view = _ss_dispatch(
            "createShowAndSell",
            {
                "unitCampaignId": UC_ID,
                "startAt": start_at,
                "endAt": end_at,
                "locationName": "Community Center",
                "idempotencyKey": IDEM,
            },
        )
        assert view["status"] == "SCHEDULED"
        assert view["splitMethod"] == "EQUAL", "the metadata's splitDefault must carry"
        assert view["version"] == 1
        assert view["startAt"] == start_at
        assert_within_show_sell_ops_role_scope(api_calls)
        assert ("PutItem", LEDGER_TABLE) in api_calls.dynamodb_calls
        assert ("GetItem", UNITS_TABLE) in api_calls.dynamodb_calls, "the admin-grant proof read must be recorded"

    def test_update_show_and_sell(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_admin_stack()
        _seed_event(*_pair(timedelta(days=1), timedelta(days=3)))
        api_calls.attach()
        view = _ss_dispatch(
            "updateShowAndSell",
            {
                "showAndSellId": EVENT_ID,
                "locationName": "Main Street Hall",
                "expectedVersion": 1,
                "idempotencyKey": IDEM,
            },
        )
        assert view["locationName"] == "Main Street Hall"
        assert view["version"] == 2
        assert_within_show_sell_ops_role_scope(api_calls)
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls

    def test_assign_show_and_sell_inventory(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_admin_stack()
        _seed_event(*_pair(timedelta(days=1), timedelta(days=3)))
        _seed_balance(qty=10, version=1)
        api_calls.attach()
        result = _ss_dispatch(
            "assignShowAndSellInventory",
            {
                "showAndSellId": EVENT_ID,
                "items": [{"productId": PRODUCT, "quantity": 3}],
                "expectedVersion": 1,
                "idempotencyKey": IDEM,
            },
        )
        assert result["allocations"][0]["remainingQty"] == 3
        assert result["warnings"] == []
        assert result["positions"][0]["sellableKernelQty"] == 10
        assert result["positions"][0]["assignedOpenQty"] == 3
        assert_within_show_sell_ops_role_scope(api_calls)
        assert ("PutItem", LEDGER_TABLE) in api_calls.dynamodb_calls
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls
        assert ("Query", ORDERS_TABLE) in api_calls.dynamodb_calls, "the demand fold reads the orders GSI"
        assert ("GetItem", CATALOGS_TABLE) in api_calls.dynamodb_calls

    def test_upsert_show_and_sell_slot_create(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_admin_stack()
        slot_start, slot_end = _pair(timedelta(days=1, hours=1), timedelta(days=1, hours=2))
        _seed_event(*_pair(timedelta(days=1), timedelta(days=3)))
        api_calls.attach()
        view = _ss_dispatch(
            "upsertShowAndSellSlot",
            {
                "showAndSellId": EVENT_ID,
                "label": "Morning",
                "startAt": slot_start,
                "endAt": slot_end,
                "capacity": 5,
                "expectedEventVersion": 1,
                "idempotencyKey": IDEM,
            },
        )
        assert len(view["slots"]) == 1
        assert view["slots"][0]["capacity"] == 5
        assert view["slots"][0]["activeCount"] == 0
        assert view["version"] == 2
        assert_within_show_sell_ops_role_scope(api_calls)
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls

    def test_upsert_show_and_sell_slot_edit(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_admin_stack()
        start_at, end_at = _pair(timedelta(days=1), timedelta(days=3))
        old_start, old_end = _pair(timedelta(days=1, hours=1), timedelta(days=1, hours=2))
        new_start, new_end = _pair(timedelta(days=1, hours=3), timedelta(days=1, hours=4))
        _seed_event(start_at, end_at, _slot_list(old_start, old_end, active_count=1))
        _seed_signup()
        _seed_commitment(old_start, old_end)
        api_calls.attach()
        view = _ss_dispatch(
            "upsertShowAndSellSlot",
            {
                "showAndSellId": EVENT_ID,
                "slotId": SLOT_ID,
                "label": "Midday",
                "startAt": new_start,
                "endAt": new_end,
                "capacity": 5,
                "expectedSlotVersion": 1,
                "expectedEventVersion": 1,
                "idempotencyKey": IDEM,
            },
        )
        assert view["slots"][0]["startAt"] == new_start
        assert view["slots"][0]["version"] == 2
        assert view["slots"][0]["activeCount"] == 1
        assert_within_show_sell_ops_role_scope(api_calls)
        assert ("DeleteItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the old commitment moves with the slot"
        assert ("PutItem", LEDGER_TABLE) in api_calls.dynamodb_calls
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls

    def test_signup_scout_for_show_and_sell_slot(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_scout_stack()
        start_at, end_at = _pair(timedelta(days=1), timedelta(days=3))
        slot_start, slot_end = _pair(timedelta(days=1, hours=1), timedelta(days=1, hours=2))
        _seed_event(start_at, end_at, _slot_list(slot_start, slot_end))
        api_calls.attach()
        view = _ss_dispatch(
            "signupScoutForShowAndSellSlot",
            {
                "showAndSellId": EVENT_ID,
                "profileId": "p1",
                "campaignId": "camp-1",
                "slotId": SLOT_ID,
                "idempotencyKey": IDEM,
            },
        )
        assert view["status"] == "ACTIVE"
        assert view["version"] == 1
        assert view["profileId"] == PROFILE_ID
        assert view["campaignId"] == CAMPAIGN_ID
        assert_within_show_sell_ops_role_scope(api_calls)
        assert ("ConditionCheckItem", UNITS_TABLE) in api_calls.dynamodb_calls, (
            "the membership guard rides the transaction"
        )
        assert ("PutItem", LEDGER_TABLE) in api_calls.dynamodb_calls
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls

    def test_cancel_show_and_sell_signup(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_scout_stack()
        start_at, end_at = _pair(timedelta(days=1), timedelta(days=3))
        slot_start, slot_end = _pair(timedelta(days=1, hours=1), timedelta(days=1, hours=2))
        _seed_event(start_at, end_at, _slot_list(slot_start, slot_end, active_count=1))
        _seed_signup()
        _seed_commitment(slot_start, slot_end)
        api_calls.attach()
        view = _ss_dispatch(
            "cancelShowAndSellSignup",
            {
                "showAndSellId": EVENT_ID,
                "profileId": "p1",
                "slotId": SLOT_ID,
                "expectedVersion": 1,
                "idempotencyKey": IDEM,
            },
        )
        assert view["status"] == "CANCELLED"
        assert view["actualMinutes"] == 0
        assert view["version"] == 2
        assert_within_show_sell_ops_role_scope(api_calls)
        assert ("DeleteItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the commitment releases with the signup"
        assert ("PutItem", LEDGER_TABLE) in api_calls.dynamodb_calls
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls

    def test_confirm_show_and_sell_work(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_admin_stack()
        start_at, end_at = _pair(timedelta(days=-3), timedelta(days=-1))
        slot_start, slot_end = _pair(timedelta(days=-3, hours=1), timedelta(days=-3, hours=2))
        _seed_event(start_at, end_at, _slot_list(slot_start, slot_end, active_count=1))
        _seed_signup()
        api_calls.attach()
        signups = _ss_dispatch(
            "confirmShowAndSellWork",
            {
                "showAndSellId": EVENT_ID,
                "work": [{"slotId": SLOT_ID, "profileId": "p1", "actualMinutes": 30}],
                "expectedVersion": 1,
                "idempotencyKey": IDEM,
            },
        )
        assert signups[0]["actualMinutes"] == 30
        assert signups[0]["status"] == "ACTIVE"
        assert signups[0]["sellerName"] == "Sam Seller"
        assert_within_show_sell_ops_role_scope(api_calls)
        assert ("PutItem", LEDGER_TABLE) in api_calls.dynamodb_calls
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls
        assert ("Query", PROFILES_TABLE) in api_calls.dynamodb_calls, "the seller-name join reads the profiles GSI"

    def test_delete_show_and_sell_slot(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_admin_stack()
        start_at, end_at = _pair(timedelta(days=1), timedelta(days=3))
        slot_start, slot_end = _pair(timedelta(days=1, hours=1), timedelta(days=1, hours=2))
        _seed_event(start_at, end_at, _slot_list(slot_start, slot_end))
        api_calls.attach()
        view = _ss_dispatch(
            "deleteShowAndSellSlot",
            {
                "showAndSellId": EVENT_ID,
                "slotId": SLOT_ID,
                "expectedVersion": 1,
                "idempotencyKey": IDEM,
            },
        )
        assert view["slots"] == []
        assert view["version"] == 2
        assert_within_show_sell_ops_role_scope(api_calls)
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls

    def test_cancel_show_and_sell(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_admin_stack()
        start_at, end_at = _pair(timedelta(days=1), timedelta(days=3))
        slot_start, slot_end = _pair(timedelta(days=1, hours=1), timedelta(days=1, hours=2))
        _seed_event(start_at, end_at, _slot_list(slot_start, slot_end, active_count=1))
        _seed_signup()
        _seed_commitment(slot_start, slot_end)
        _seed_commit_guard(version=1)
        _seed_allocation(slot_start, slot_end)
        api_calls.attach()
        view = _ss_dispatch(
            "cancelShowAndSell",
            {
                "showAndSellId": EVENT_ID,
                "reason": "storm forecast",
                "expectedVersion": 1,
                "idempotencyKey": IDEM,
            },
        )
        assert view["status"] == "CANCELLED"
        assert view["effectiveStatus"] == "CANCELLED"
        assert view["slots"][0]["activeCount"] == 0
        assert_within_show_sell_ops_role_scope(api_calls)
        assert ("DeleteItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the commitment releases with the cancel"
        assert ("PutItem", LEDGER_TABLE) in api_calls.dynamodb_calls
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls
        assert ("GetItem", CATALOGS_TABLE) in api_calls.dynamodb_calls, "the release movement names the products"


# The policy document's statement resources, mapped to the action set each
# statement must carry; parsing the real tofu file catches any drift in either
# direction (a handler escaping its scope, or a grant widening silently).
STATEMENT_ACTION_EXPECTATIONS = {
    "show_sell_ops_write_arns": WRITE_ACTIONS,
    "show_sell_ops_membership_arns": MEMBERSHIP_ACTIONS,
    "show_sell_ops_read_arns": READ_ONLY_ACTIONS,
}


def _show_sell_ops_policy_block() -> str:
    """The lambda_show_sell_ops_dynamodb policy document, from opening brace to role policy."""
    text = IAM_MAIN_TF.read_text()
    marker = 'data "aws_iam_policy_document" "lambda_show_sell_ops_dynamodb"'
    assert marker in text, "the show-sell-ops DynamoDB policy document is gone"
    start = text.index(marker)
    end = text.index('resource "aws_iam_role_policy" "lambda_show_sell_ops_dynamodb"', start)
    return text[start:end]


class TestTofuRoleScopeTieIn:
    """The static half: the tofu grants match the behavioral scope asserted above."""

    def test_table_key_scopes(self) -> None:
        normalized = " ".join(IAM_MAIN_TF.read_text().split())
        assert 'show_sell_ops_write_table_keys = ["unit_campaign_ledger"]' in normalized
        assert 'show_sell_ops_membership_keys = ["units"]' in normalized
        assert 'show_sell_ops_read_table_keys = ["campaigns", "catalogs", "profiles", "shares", "orders"]' in normalized

    def test_statement_action_sets(self) -> None:
        block = _show_sell_ops_policy_block()
        found: Dict[str, Set[str]] = {}
        for match in re.finditer(r"statement \{(.*?)\n  \}", block, re.S):
            body = match.group(1)
            actions = set(re.findall(r'"dynamodb:(\w+)"', body))
            for token in STATEMENT_ACTION_EXPECTATIONS:
                if token in body:
                    found[token] = actions
        assert set(found) == set(STATEMENT_ACTION_EXPECTATIONS), (
            "the policy statements drifted from the expected table scopes"
        )
        for token, expected in STATEMENT_ACTION_EXPECTATIONS.items():
            assert found[token] == expected, f"the {token} statement's actions drifted: {found[token] ^ expected}"

    def test_units_and_read_tables_carry_no_writes(self) -> None:
        block = _show_sell_ops_policy_block()
        # The membership statement (units) and the read statement (joins) must
        # carry no write actions; the write statement's grants are checked by
        # test_statement_action_sets, so inspect each statement's own list here.
        statements = re.findall(r"statement \{(.*?)\n  \}", block, re.S)
        for body in statements:
            actions = set(re.findall(r'"dynamodb:(\w+)"', body))
            if "show_sell_ops_membership_arns" in body or "show_sell_ops_read_arns" in body:
                assert not actions & {"PutItem", "UpdateItem", "DeleteItem"}, (
                    f"a write action slipped into a read-only statement: {actions}"
                )

    def test_no_scan_no_s3_no_cognito(self) -> None:
        block = _show_sell_ops_policy_block()
        assert "dynamodb:Scan" not in block, "Scan slipped into the show-sell-ops policy"
        assert '"s3:' not in block, "an S3 grant slipped into the show-sell-ops policy"
        assert "cognito" not in block.lower(), "a Cognito grant slipped into the show-sell-ops policy"


class TestTofuRoleWiring:
    """The role's lifecycle and attachments: nothing beyond DynamoDB + basic logs."""

    def test_role_protected_against_destroy(self) -> None:
        text = IAM_MAIN_TF.read_text()
        start = text.index('resource "aws_iam_role" "lambda_show_sell_ops_execution"')
        end = text.index("\n}", start)
        role_block = " ".join(text[start:end].split())
        assert "prevent_destroy = var.prevent_destroy" in role_block, "the role's lifecycle guard is gone"
        var_start = text.index('variable "prevent_destroy"')
        var_end = text.index("\n}", var_start)
        variable_block = " ".join(text[var_start:var_end].split())
        assert "default = true" in variable_block, "the prevent_destroy default drifted from true"

    def test_only_dynamodb_and_basic_logs_attached(self) -> None:
        text = IAM_MAIN_TF.read_text()
        policies: Dict[str, str] = {}
        for match in re.finditer(r'resource "aws_iam_role_policy" "(\w+)" \{(.*?)\n\}', text, re.S):
            policies[match.group(1)] = match.group(2)
        attached = {name for name, body in policies.items() if "lambda_show_sell_ops_execution" in body}
        assert attached == {"lambda_show_sell_ops_dynamodb"}, f"unexpected policies attached to the role: {attached}"
        documents = set(re.findall(r'data "aws_iam_policy_document" "(lambda_show_sell_ops\w*)"', text))
        assert documents == {"lambda_show_sell_ops_dynamodb"}, f"unexpected policy documents for the role: {documents}"
        normalized = " ".join(text.split())
        assert 'resource "aws_iam_role_policy_attachment" "lambda_show_sell_ops_basic"' in normalized
        assert "AWSLambdaBasicExecutionRole" in normalized, "the basic execution attachment is gone"

    def test_lambda_wiring(self) -> None:
        text = LAMBDA_MAIN_TF.read_text()
        assert '"show-and-sell-operations"' in text
        assert "handlers.show_and_sell_operations.lambda_handler" in text
