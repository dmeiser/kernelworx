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
Every field the router dispatches rides a behavioral test -- the nine query
fields and the eighteen mutation fields, all 27 -- and a completeness guard
pins the router's handler map against that vocabulary.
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
SALE_ID = "sale-1"
WE_OWE_ID = "we-owe-1"
FINALIZATION_ID = "final-1"
SECOND_PROFILE_ID = "PROFILE#p2"
SALE_TS = "2026-01-10T00:00:00.000000Z"  # a fixed saleAt: the sale view's sort key only
ORDER_ID = "ORDER#camp-1#ss-1"
ORDER_TS = "2026-01-05T00:00:00.000000Z"  # the order's GSI sort-key stamp
ORDER_DATE = "2026-01-05T00:00:00+00:00"  # the order's stored orderDate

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
        "weOweEnabled",
        "catalogProducts",
        "unitPaymentMethods",
    }
)
_SIGNUP_KEYS = frozenset(
    {"showAndSellId", "slotId", "unitCampaignId", "profileId", "campaignId", "status", "actualMinutes", "version"}
)

# The Slice-6 contract shapes: the 27-key admin dataset bundle, the 18-key
# participant-safe scout dataset, and the 12-key PII-redacted order line.
# None of these projections may ever widen.
_DATASET_KEYS = frozenset(
    {
        "unitId",
        "unitDisplayName",
        "unitType",
        "city",
        "state",
        "splitDefault",
        "councilNeedBasis",
        "unitNumber",
        "unitTimezone",
        "unitCampaignId",
        "campaignName",
        "campaignYear",
        "isActive",
        "catalogId",
        "catalogName",
        "catalogProducts",
        "roster",
        "inventoryPositions",
        "custodyBalances",
        "events",
        "allocations",
        "signups",
        "sales",
        "finalizations",
        "weOweObligations",
        "creditSummaries",
        "snapshotAt",
    }
)
_SCOUT_DATASET_KEYS = frozenset(
    {
        "profileId",
        "sellerName",
        "campaignId",
        "campaignName",
        "campaignYear",
        "isJoinedToUnitCampaign",
        "unitId",
        "unitDisplayName",
        "unitTimezone",
        "unitCampaignId",
        "unitCampaignName",
        "custodyScopes",
        "opportunities",
        "commitments",
        "approvedCredits",
        "approvedCreditTotalCents",
        "pendingAllocations",
        "snapshotAt",
    }
)
_ORDER_LINE_KEYS = frozenset(
    {
        "orderId",
        "lineItemId",
        "profileId",
        "campaignId",
        "sellerName",
        "orderDate",
        "productId",
        "productName",
        "quantity",
        "fulfilledQuantity",
        "pricePerUnitCents",
        "subtotalCents",
    }
)
# The buyer/payer footprint the order-line view must never leak.
_ORDER_PII_FIELDS = ("customerName", "customerPhone", "customerEmail", "paymentMethod", "buyerName", "notes")
# Key fragments that must never ride the participant-safe scout dataset:
# unit-admin, actor/audit, buyer, cash, and finalization identifiers.
_FORBIDDEN_KEY_FRAGMENTS = ("admin", "actor", "buyer", "cash", "finalizationId")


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


def _assert_no_forbidden_keys(payload: Any) -> None:
    """Recursively assert no key of one payload carries a forbidden fragment.

    The participant-safe scout dataset must never expose unit-admin,
    actor/audit, buyer, cash, or finalization identifiers: every key at
    every depth of the bundle is checked against the fragment set.
    """
    if isinstance(payload, dict):
        for key, value in payload.items():
            for fragment in _FORBIDDEN_KEY_FRAGMENTS:
                assert fragment not in str(key).lower(), f"forbidden key fragment {fragment!r} leaked via {key!r}"
            _assert_no_forbidden_keys(value)
    elif isinstance(payload, (list, tuple)):
        for item in payload:
            _assert_no_forbidden_keys(item)


def _assert_no_other_scout_data(payload: Any, other_profile_id: str) -> None:
    """Recursively assert another scout's profile id never rides any string value.

    The scout dataset is caller-scoped: the other scout's signup rows and
    their derived views stay server-side, so that profile id must not appear
    anywhere in the response.
    """
    if isinstance(payload, dict):
        for value in payload.values():
            _assert_no_other_scout_data(value, other_profile_id)
    elif isinstance(payload, (list, tuple)):
        for item in payload:
            _assert_no_other_scout_data(item, other_profile_id)
    elif isinstance(payload, str):
        assert other_profile_id not in payload, f"another scout's profile id leaked: {payload!r}"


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


def _seed_profile(profile_id: str = PROFILE_ID, seller_name: str = "Sam Seller") -> None:
    """Seed the caller-owned profile row (the authz owner proof)."""
    tables.profiles.put_item(Item={"ownerAccountId": DB_CALLER, "profileId": profile_id, "sellerName": seller_name})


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


def _seed_event(
    start_at: str,
    end_at: str,
    slots: Optional[List[Dict[str, Any]]] = None,
    *,
    status: str = "SCHEDULED",
    we_owe_enabled: bool = False,
    approved_finalization_id: Optional[str] = None,
    latest_finalization_id: Optional[str] = None,
    version: int = 1,
) -> None:
    """Seed the event row and its lookup pointer under the ledger partition.

    A far-past window (days=-3..-1) derives ENDED; an explicit FINALIZED or
    REOPENED status passes through the effective-status derivation verbatim.
    """
    created = _ts(timedelta(days=-7))
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"EVENT#{EVENT_ID}",
        "showAndSellId": EVENT_ID,
        "unitId": UNIT,
        "unitCampaignId": UC_ID,
        "locationName": "Community Center",
        "address": "123 Main Street",
        "startAt": start_at,
        "endAt": end_at,
        "status": status,
        "splitMethod": "EQUAL",
        "weOweEnabled": we_owe_enabled,
        "slots": slots or [],
        "productIds": [],
        "version": version,
        "createdAt": created,
        "updatedAt": created,
    }
    if approved_finalization_id is not None:
        item["approvedFinalizationId"] = approved_finalization_id
    if latest_finalization_id is not None:
        item["latestFinalizationId"] = latest_finalization_id
    tables.unit_campaign_ledger.put_item(Item=item)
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


def _seed_signup(profile_id: str = PROFILE_ID, actual_minutes: int = 0, slot_id: str = SLOT_ID) -> None:
    """Seed the scout's ACTIVE signup row for the event's slot."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"SIGNUP#{EVENT_ID}#{slot_id}#{profile_id}",
            "status": "ACTIVE",
            "actualMinutes": actual_minutes,
            "version": 1,
            "campaignId": CAMPAIGN_ID,
            "profileId": profile_id,
            "showAndSellId": EVENT_ID,
            "slotId": slot_id,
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


def _seed_balance(qty: int = 10, version: int = 1, sold: int = 0) -> None:
    """Seed the product's kernel balance row."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"BAL#{PRODUCT}",
            "productId": PRODUCT,
            "kernelPhysicalQty": qty,
            "soldInPossessionQty": sold,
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


def _seed_sale_row(
    sale_id: str = SALE_ID,
    *,
    event_id: str = EVENT_ID,
    status: str = "ACTIVE",
    sale_at: str = SALE_TS,
    buyer_name: Optional[str] = "Sam Buyer",
    payment_method_snapshot: Optional[Dict[str, Any]] = None,
    line_items: Optional[List[Dict[str, Any]]] = None,
    total_cents: Optional[int] = None,
    revision: int = 1,
    version: int = 1,
) -> None:
    """Seed one stored SALE# row in the shape the sale writes store.

    A None argument omits that attribute entirely; the defaults carry one
    two-widget immediate line paid in cash, so the row is sale-allowed and
    ready to finalize as seeded.
    """
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"SALE#{event_id}#{sale_id}",
        "saleId": sale_id,
        "showAndSellId": event_id,
        "unitCampaignId": UC_ID,
        "saleAt": sale_at,
        "status": status,
        "revision": revision,
        "version": version,
        "createdAt": _ts(timedelta(days=-7)),
        "updatedAt": _ts(timedelta(days=-7)),
    }
    if buyer_name is not None:
        item["buyerName"] = buyer_name
    item["paymentMethodSnapshot"] = payment_method_snapshot or {
        "methodCode": "CASH",
        "displayName": "Cash",
        "otherDetails": None,
    }
    item["lineItems"] = line_items or [
        {
            "lineItemId": "li-1",
            "productId": PRODUCT,
            "productNameSnapshot": "Widget",
            "unitPriceCentsSnapshot": PRICE_CENTS,
            "immediateQty": 2,
            "weOweQty": 0,
            "subtotalCents": 2 * PRICE_CENTS,
        }
    ]
    item["totalCents"] = total_cents if total_cents is not None else 2 * PRICE_CENTS
    tables.unit_campaign_ledger.put_item(Item=item)


def _seed_obligation(
    we_owe_id: str = WE_OWE_ID,
    *,
    sale_id: Optional[str] = None,
    status: str = "OPEN",
    original: int = 5,
    fulfilled: int = 0,
    remaining: int = 5,
    reserved: int = 0,
    version: int = 1,
) -> None:
    """Seed one WE_OWE# obligation row under the ledger partition."""
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"WE_OWE#{we_owe_id}",
        "weOweId": we_owe_id,
        "productId": PRODUCT,
        "productNameSnapshot": "Widget",
        "unitPriceCentsSnapshot": PRICE_CENTS,
        "showAndSellId": EVENT_ID,
        "locationName": "Community Center",
        "unitId": UNIT,
        "unitCampaignId": UC_ID,
        "status": status,
        "originalQty": original,
        "fulfilledQty": fulfilled,
        "cancelledQty": 0,
        "remainingQty": remaining,
        "reservedQty": reserved,
        "version": version,
        "buyerName": "Sam Buyer",
        "createdAt": _ts(timedelta(days=-7)),
        "updatedAt": _ts(timedelta(days=-7)),
    }
    if sale_id is not None:
        item["saleId"] = sale_id
    tables.unit_campaign_ledger.put_item(Item=item)


def _seed_we_owe_pointer(we_owe_id: str = WE_OWE_ID) -> None:
    """Seed the WE_OWE_LOOKUP# pointer row locating one obligation."""
    tables.unit_campaign_ledger.put_item(
        Item={"pk": f"WE_OWE_LOOKUP#{we_owe_id}", "sk": "POINTER", "unitCampaignId": UC_ID}
    )


def _seed_finalization(
    finalization_id: str = FINALIZATION_ID,
    *,
    event_id: str = EVENT_ID,
    version_number: int = 1,
    status: str = "APPROVED",
    credits: Optional[List[Dict[str, Any]]] = None,
    return_lines: Optional[List[Dict[str, Any]]] = None,
) -> None:
    """Seed one FINAL# row carrying the given scout credits and reconciliation lines.

    ``return_lines`` mirrors the stored ``returnLines`` shape: each line's
    ``varianceQty`` is the incremental physical adjustment that finalization
    applied to its product's BAL# row (the cancel guard sums them per product).
    """
    if credits is None:
        credits = [
            {
                "profileId": PROFILE_ID,
                "campaignId": CAMPAIGN_ID,
                "sellerName": "Sam Seller",
                "actualMinutes": 30,
                "baseShareCents": 2 * PRICE_CENTS,
                "roundingCents": 0,
                "totalCreditCents": 2 * PRICE_CENTS,
            }
        ]
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"FINAL#{event_id}#{version_number:04d}",
        "finalizationId": finalization_id,
        "showAndSellId": event_id,
        "unitCampaignId": UC_ID,
        "versionNumber": version_number,
        "sourceEventVersion": version_number,
        "status": status,
        "wholePoolCents": 2 * PRICE_CENTS,
        "saleCount": 1,
        "totalConfirmedMinutes": 30,
        "credits": credits,
        "createdAt": _ts(timedelta(days=-7)),
        "updatedAt": _ts(timedelta(days=-7)),
    }
    if return_lines is not None:
        item["returnLines"] = return_lines
    tables.unit_campaign_ledger.put_item(Item=item)


def _seed_credit_summary(
    *,
    campaign_id: str = CAMPAIGN_ID,
    profile_id: str = PROFILE_ID,
    seller_name: str = "Sam Seller",
    approved: int = 2 * PRICE_CENTS,
    version: int = 1,
    entries: Optional[List[Dict[str, Any]]] = None,
) -> None:
    """Seed one CREDIT_SUMMARY# row keyed by the seller campaign id."""
    if entries is None:
        entries = [
            {
                "showAndSellId": EVENT_ID,
                "finalizationId": FINALIZATION_ID,
                "amountCents": approved,
                "actualMinutes": 30,
            }
        ]
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"CREDIT_SUMMARY#{campaign_id}",
            "profileId": profile_id,
            "sellerName": seller_name,
            "approvedAmountCents": approved,
            "version": version,
            "entries": entries,
        }
    )


def _seed_custody(qty: int = 2) -> None:
    """Seed the caller's custody row for the unit campaign's product."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"CUSTODY#{PROFILE_ID}#{PRODUCT}",
            "productId": PRODUCT,
            "profileId": PROFILE_ID,
            "campaignId": CAMPAIGN_ID,
            "withScoutQty": qty,
            "version": 1,
            "updatedAt": _ts(timedelta(days=-1)),
        }
    )


def _seed_unit_order() -> None:
    """Seed one order linked to the unit campaign, carrying the full PII footprint.

    The ``unitCampaignId-orderSortKey-index`` GSI needs both key attributes
    on the row; the buyer/payer fields are the redaction contract's poison.
    """
    tables.orders.put_item(
        Item={
            "orderId": ORDER_ID,
            "campaignId": CAMPAIGN_ID,
            "profileId": PROFILE_ID,
            "unitCampaignId": UC_ID,
            "orderSortKey": f"{ORDER_TS}#{ORDER_ID}",
            "orderDate": ORDER_DATE,
            "customerName": "Jane Buyer",
            "customerPhone": "+15551234567",
            "customerEmail": "jane@example.com",
            "paymentMethod": "Visa",
            "notes": "Gift wrap",
            "totalAmountCents": 3 * PRICE_CENTS,
            "lineItems": [
                {
                    "lineItemId": "li-1",
                    "productId": PRODUCT,
                    "productName": "Widget",
                    "quantity": 2,
                    "fulfilledQuantity": 1,
                    "pricePerUnitCents": PRICE_CENTS,
                    "subtotalCents": 2 * PRICE_CENTS,
                },
                {
                    "lineItemId": "li-2",
                    "productId": PRODUCT,
                    "productName": "Widget",
                    "quantity": 1,
                    "fulfilledQuantity": 0,
                    "pricePerUnitCents": PRICE_CENTS,
                    "subtotalCents": PRICE_CENTS,
                },
            ],
        }
    )


def _seed_admin_stack() -> None:
    """The unit admin grant, the unit-campaign row, the catalog, and the profile."""
    _seed_unit()
    _seed_uc_row()
    _seed_catalog()
    _seed_profile()


def _seed_scout_stack() -> None:
    """The scout-facing stack: no admin grant, plus campaign, guard, membership, and the catalog."""
    _seed_unit(with_grant=False)
    _seed_uc_row()
    _seed_catalog()
    _seed_profile()
    _seed_campaign()
    _seed_guard()
    _seed_membership()


# The show-and-sell router's query fields take their arguments at the top
# level; every other field is a mutation whose payload rides under "input".
# The set must mirror the router's own _QUERY_FIELDS exactly (the
# completeness guard at the bottom of this file pins that).
_SS_QUERY_FIELDS = frozenset(
    {
        "unitCampaignShowAndSells",
        "showAndSellSchedule",
        "scoutCampaignOpportunities",
        "showAndSellDataset",
        "unitCampaignWeOweObligations",
        "unitCampaignCreditSummaries",
        "unitCampaignDataset",
        "unitCampaignOrderLines",
        "scoutCampaignDataset",
    }
)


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
        # A second, later event that carries the we-owe flag: the booth-sheet
        # extras derive per event, while the catalog/products load rides ONE
        # call for the whole list (the N+1 guard below).
        tables.unit_campaign_ledger.put_item(
            Item={
                "pk": LEDGER_PK,
                "sk": "EVENT#event-2",
                "showAndSellId": "event-2",
                "unitId": UNIT,
                "unitCampaignId": UC_ID,
                "locationName": "North Field",
                "startAt": _ts(timedelta(days=10)),
                "endAt": _ts(timedelta(days=12)),
                "status": "SCHEDULED",
                "splitMethod": "EQUAL",
                "weOweEnabled": True,
                "slots": [],
                "version": 1,
            }
        )
        api_calls.attach()
        opportunities = _ss_dispatch("scoutCampaignOpportunities", {"campaignId": "camp-1"})
        assert [opp["showAndSellId"] for opp in opportunities] == [EVENT_ID, "event-2"]
        assert opportunities[0]["campaignName"] == "Spring"
        assert opportunities[0]["unitDisplayName"] == "Pack 158"
        assert opportunities[0]["mySignups"][0]["status"] == "ACTIVE"
        assert set(opportunities[0]) == _OPPORTUNITY_KEYS, "the opportunity projection widened"
        assert set(opportunities[0]["mySignups"][0]) == _SIGNUP_KEYS, "the signup projection widened"
        # The booth-sheet extras are populated and participant-safe: we-owe
        # derives per event, the catalog products come from the unit campaign's
        # catalog, and every exposed payment method is active.
        assert opportunities[0]["weOweEnabled"] is False
        assert opportunities[1]["weOweEnabled"] is True
        assert [product["productName"] for product in opportunities[0]["catalogProducts"]] == ["Widget"]
        assert opportunities[0]["catalogProducts"][0]["priceCents"] == PRICE_CENTS
        assert opportunities[1]["catalogProducts"] == opportunities[0]["catalogProducts"]
        assert opportunities[0]["unitPaymentMethods"], "the built-in methods must populate the sheet"
        assert all(method["isActive"] for method in opportunities[0]["unitPaymentMethods"])
        assert "BUILTIN#CASH" in [method["paymentMethodId"] for method in opportunities[0]["unitPaymentMethods"]]
        assert_within_show_sell_ops_role_scope(api_calls)
        assert_read_only_path(api_calls)
        assert ("Query", CAMPAIGNS_TABLE) in api_calls.dynamodb_calls
        # The N+1 guard: two events still cost exactly ONE catalog GetItem.
        assert api_calls.dynamodb_calls.count(("GetItem", CATALOGS_TABLE)) == 1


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

    def test_update_show_and_sell_reschedule(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        """A cross-day reschedule moves the slot, replaces the scout's commitment, and rewrites the allocation.

        The unit's timezone is UTC: shifting the window a whole day onto the
        next local date shifts the slot's wall time onto the new date, and the
        old-window commitment is deleted while the new-window one lands --
        every write rides the ledger's CRUD grants, and the reads are the
        signup/commitment/allocation prefix scans plus the guard and balance
        point reads.
        """
        _seed_admin_stack()
        start_at, end_at = _pair(timedelta(days=1), timedelta(days=3))
        slot_start, slot_end = _pair(timedelta(days=1, hours=1), timedelta(days=1, hours=2))
        new_start, new_end = _pair(timedelta(days=2), timedelta(days=4))
        # The unit's timezone is UTC, so the wall-clock-preserving shift onto
        # the next local date is exactly +24h on the slot's own instants (one
        # shared base -- separate now reads would drift in microseconds).
        shifted_start = canonical_utc_iso(datetime.fromisoformat(slot_start) + timedelta(days=1))
        shifted_end = canonical_utc_iso(datetime.fromisoformat(slot_end) + timedelta(days=1))
        _seed_event(start_at, end_at, _slot_list(slot_start, slot_end, active_count=1))
        _seed_signup()
        _seed_commitment(slot_start, slot_end)
        _seed_commit_guard(version=1)
        _seed_allocation(slot_start, slot_end)
        _seed_balance(qty=10, version=1)  # sellable 10 covers the 3-unit allocation
        api_calls.attach()
        view = _ss_dispatch(
            "updateShowAndSell",
            {
                "showAndSellId": EVENT_ID,
                "startAt": new_start,
                "endAt": new_end,
                "expectedVersion": 1,
                "idempotencyKey": IDEM,
            },
        )
        assert view["startAt"] == new_start
        assert view["endAt"] == new_end
        assert view["version"] == 2
        assert view["slots"][0]["startAt"] == shifted_start
        assert view["slots"][0]["endAt"] == shifted_end
        assert view["slots"][0]["version"] == 2
        assert_within_show_sell_ops_role_scope(api_calls)
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the event, guard, and allocation CAS writes"
        assert ("DeleteItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the old-window commitment is released"
        assert ("PutItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the new-window commitment and the marker"
        assert ("Query", LEDGER_TABLE) in api_calls.dynamodb_calls, "the signup/commitment/allocation scans"
        bal = tables.unit_campaign_ledger.get_item(Key={"pk": LEDGER_PK, "sk": f"BAL#{PRODUCT}"}).get("Item")
        assert bal is not None and bal["version"] == 2  # the delta-0 BAL# CAS write landed in scope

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

    def test_create_show_and_sell_slots(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_admin_stack()
        _seed_event(*_pair(timedelta(days=1), timedelta(days=3)))
        api_calls.attach()
        slot_start, slot_end = _pair(timedelta(days=1, hours=1), timedelta(days=1, hours=2))
        view = _ss_dispatch(
            "createShowAndSellSlots",
            {
                "showAndSellId": EVENT_ID,
                "slots": [
                    {
                        "label": "Morning",
                        "startAt": slot_start,
                        "endAt": slot_end,
                        "capacity": 5,
                    }
                ],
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
        # The ARCH-1 guard's three ledger reads, each in a non-blocking shape: a
        # voided sale, a CLOSED obligation, and a zero-variance finalization.
        _seed_sale_row(status="VOIDED")
        _seed_obligation(status="CLOSED", fulfilled=5, remaining=0)
        _seed_finalization(return_lines=[{"productId": PRODUCT, "varianceQty": 0}])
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
        # The ARCH-1 guard reads the SALE#/WE_OWE#/FINAL# prefixes and the cascade the
        # ALLOC#/SIGNUP# prefixes -- every read is a ledger Query, inside the role's scope.
        assert ("Query", LEDGER_TABLE) in api_calls.dynamodb_calls, "the cancel guard reads the ledger prefixes"
        # PERF-1: the cascade reads neither the catalog (product names) nor the profiles
        # seller-name GSI -- both were dead weight inside the OCC window and are gone.
        assert ("GetItem", CATALOGS_TABLE) not in api_calls.dynamodb_calls, "the cancel no longer reads the catalog"
        assert ("Query", PROFILES_TABLE) not in api_calls.dynamodb_calls, (
            "the cancelled signups need no seller-name GSI"
        )

    def test_cancel_show_and_sell_without_reason(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        """The reason is optional: a cancel with no reason field cancels cleanly inside the role's scope."""
        _seed_admin_stack()
        start_at, end_at = _pair(timedelta(days=1), timedelta(days=3))
        _seed_event(start_at, end_at)
        api_calls.attach()
        view = _ss_dispatch(
            "cancelShowAndSell",
            {
                "showAndSellId": EVENT_ID,
                "expectedVersion": 1,
                "idempotencyKey": IDEM,
            },
        )
        assert view["status"] == "CANCELLED"
        assert view["effectiveStatus"] == "CANCELLED"
        assert view["cancellationReason"] is None
        assert_within_show_sell_ops_role_scope(api_calls)
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the event row and the marker"


class TestShowSellDatasetQueries:
    """The three Slice-5 read fields: the dataset bundle, the obligations, the credits."""

    def test_show_and_sell_dataset(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_admin_stack()
        _seed_event(*_pair(timedelta(days=1), timedelta(days=3)))
        slot_start, slot_end = _pair(timedelta(days=1, hours=1), timedelta(days=1, hours=2))
        _seed_allocation(slot_start, slot_end)
        _seed_signup(actual_minutes=30)
        _seed_sale_row()
        _seed_obligation()
        api_calls.attach()
        bundle = _ss_dispatch("showAndSellDataset", {"showAndSellId": EVENT_ID})
        assert bundle["unitDisplayName"] == "Pack 158"
        assert bundle["event"]["showAndSellId"] == EVENT_ID
        assert bundle["event"]["effectiveStatus"] == "SCHEDULED"
        assert bundle["sales"][0]["totalCents"] == 2 * PRICE_CENTS
        assert bundle["weOweObligations"][0]["weOweId"] == WE_OWE_ID
        assert bundle["finalizationPreview"]["wholePoolCents"] == 2 * PRICE_CENTS
        assert bundle["finalizations"] == [], "no finalization seeded for this event"
        assert_within_show_sell_ops_role_scope(api_calls)
        assert_read_only_path(api_calls)
        assert ("GetItem", CATALOGS_TABLE) in api_calls.dynamodb_calls, "the product views read the catalog"
        assert ("Query", LEDGER_TABLE) in api_calls.dynamodb_calls, "the prefix scans ride the ledger"

    def test_unit_campaign_we_owe_obligations(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_admin_stack()
        _seed_obligation()
        _seed_obligation("we-owe-2", status="CLOSED", original=2, fulfilled=2, remaining=0, reserved=0)
        api_calls.attach()
        views = _ss_dispatch("unitCampaignWeOweObligations", {"unitCampaignId": UC_ID, "status": "OPEN"})
        assert len(views) == 1, "the CLOSED obligation must not ride the OPEN filter"
        assert views[0]["weOweId"] == WE_OWE_ID
        assert views[0]["uncoveredQty"] == 5
        assert views[0]["totalValueCents"] == 5 * PRICE_CENTS
        assert_within_show_sell_ops_role_scope(api_calls)
        assert_read_only_path(api_calls)
        assert ("Query", LEDGER_TABLE) in api_calls.dynamodb_calls

    def test_unit_campaign_credit_summaries(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_admin_stack()
        _seed_credit_summary()
        _seed_credit_summary(
            campaign_id="CAMPAIGN#camp-2",
            profile_id=SECOND_PROFILE_ID,
            seller_name="Zeta Seller",
            approved=500,
            entries=[
                {"showAndSellId": "event-2", "finalizationId": "final-2", "amountCents": 500, "actualMinutes": 10}
            ],
        )
        api_calls.attach()
        views = _ss_dispatch("unitCampaignCreditSummaries", {"unitCampaignId": UC_ID})
        assert [view["sellerName"] for view in views] == ["Sam Seller", "Zeta Seller"], "the seller-then-profile sort"
        assert views[0]["profileId"] == PROFILE_ID
        assert views[0]["approvedAmountCents"] == 2 * PRICE_CENTS
        assert views[1]["entries"][0]["amountCents"] == 500
        assert_within_show_sell_ops_role_scope(api_calls)
        assert_read_only_path(api_calls)
        assert ("Query", LEDGER_TABLE) in api_calls.dynamodb_calls


class TestSlice6ReportingQueries:
    """The three Slice-6 read fields: the admin dataset, the order lines, the scout dataset."""

    def test_unit_campaign_dataset(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_admin_stack()
        _seed_campaign()
        _seed_membership()
        _seed_event(*_pair(timedelta(days=1), timedelta(days=3)))
        slot_start, slot_end = _pair(timedelta(days=1, hours=1), timedelta(days=1, hours=2))
        _seed_allocation(slot_start, slot_end)
        _seed_signup(actual_minutes=30)
        _seed_sale_row()
        _seed_obligation()
        _seed_finalization()
        _seed_credit_summary()
        _seed_balance(qty=10, version=1)
        _seed_custody()
        _seed_unit_order()
        api_calls.attach()
        bundle = _ss_dispatch("unitCampaignDataset", {"unitCampaignId": UC_ID})
        assert set(bundle) == _DATASET_KEYS, "the dataset bundle widened or shrank"
        assert len(bundle) == 27, "the dataset bundle is a 27-field contract"
        assert bundle["unitNumber"] == 158, "the unit number must ride the bundle"
        assert bundle["unitDisplayName"] == "Pack 158"
        assert bundle["campaignName"] == "Spring"
        assert bundle["catalogId"] == CATALOG_ID
        assert bundle["events"][0]["showAndSellId"] == EVENT_ID
        assert bundle["allocations"][0]["remainingQty"] == 3
        assert bundle["signups"][0]["actualMinutes"] == 30
        assert bundle["sales"][0]["totalCents"] == 2 * PRICE_CENTS
        assert bundle["finalizations"][0]["status"] == "APPROVED"
        assert bundle["weOweObligations"][0]["weOweId"] == WE_OWE_ID
        assert bundle["creditSummaries"][0]["sellerName"] == "Sam Seller"
        assert bundle["roster"][0]["profileId"] == PROFILE_ID
        assert bundle["roster"][0]["sellerName"] == "Sam Seller"
        assert bundle["roster"][0]["campaignName"] == "Fall"
        assert bundle["inventoryPositions"][0]["productId"] == PRODUCT
        assert bundle["inventoryPositions"][0]["kernelPhysicalQty"] == 10
        assert bundle["inventoryPositions"][0]["assignedOpenQty"] == 3
        assert bundle["inventoryPositions"][0]["withScoutQty"] == 2
        assert bundle["inventoryPositions"][0]["unfulfilledIndividualQty"] == 2
        assert bundle["custodyBalances"][0]["productId"] == PRODUCT
        assert bundle["custodyBalances"][0]["withScoutQty"] == 2
        assert_within_show_sell_ops_role_scope(api_calls)
        assert_read_only_path(api_calls)
        assert ("Query", LEDGER_TABLE) in api_calls.dynamodb_calls
        assert ("Query", ORDERS_TABLE) in api_calls.dynamodb_calls, "the demand fold reads the orders GSI"
        assert ("Query", CAMPAIGNS_TABLE) in api_calls.dynamodb_calls, "the roster joins the campaigns GSI"
        assert ("Query", PROFILES_TABLE) in api_calls.dynamodb_calls, "the roster joins the profiles GSI"
        assert ("GetItem", CATALOGS_TABLE) in api_calls.dynamodb_calls

    def test_unit_campaign_order_lines(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_admin_stack()
        _seed_unit_order()
        api_calls.attach()
        page = _ss_dispatch("unitCampaignOrderLines", {"unitCampaignId": UC_ID, "limit": 5})
        assert len(page["items"]) == 2, "both stored lines ride the page"
        assert page["nextToken"] is None, "a single page carries no cursor"
        for line in page["items"]:
            assert set(line) == _ORDER_LINE_KEYS, "the order-line projection widened"
            for field in _ORDER_PII_FIELDS:
                assert field not in line, f"PII field {field} leaked into the order line"
        assert page["items"][0]["orderId"] == ORDER_ID
        assert page["items"][0]["sellerName"] == "Sam Seller"
        assert page["items"][0]["productName"] == "Widget"
        assert page["items"][0]["quantity"] == 2
        assert page["items"][0]["pricePerUnitCents"] == PRICE_CENTS
        assert page["items"][1]["lineItemId"] == "li-2"
        assert page["items"][1]["fulfilledQuantity"] == 0
        assert page["items"][1]["subtotalCents"] == PRICE_CENTS
        assert_within_show_sell_ops_role_scope(api_calls)
        assert_read_only_path(api_calls)
        assert ("Query", ORDERS_TABLE) in api_calls.dynamodb_calls, "the order page rides the orders GSI"
        assert ("GetItem", UNITS_TABLE) in api_calls.dynamodb_calls, "the admin-grant proof read must be recorded"
        assert ("Query", PROFILES_TABLE) in api_calls.dynamodb_calls, "the seller-name join reads the profiles GSI"

    def test_scout_campaign_dataset(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_scout_stack()
        _seed_catalog()  # the dataset resolves product names through the UC row's catalog
        start_at, end_at = _pair(timedelta(days=1), timedelta(days=3))
        slot_start, slot_end = _pair(timedelta(days=1, hours=1), timedelta(days=1, hours=2))
        _seed_event(start_at, end_at, _slot_list(slot_start, slot_end, active_count=1))
        _seed_signup(actual_minutes=30)
        _seed_signup(profile_id=SECOND_PROFILE_ID, actual_minutes=15)
        _seed_credit_summary()
        _seed_custody()
        # Poison rows: the admin-only sale, obligation, and finalization history
        # the participant-safe dataset must never read.
        _seed_sale_row()
        _seed_obligation()
        _seed_finalization()
        api_calls.attach()
        view = _ss_dispatch("scoutCampaignDataset", {"campaignId": "camp-1"})
        assert set(view) == _SCOUT_DATASET_KEYS, "the scout dataset widened or shrank"
        assert view["isJoinedToUnitCampaign"] is True
        assert view["profileId"] == PROFILE_ID
        assert view["sellerName"] == "Sam Seller"
        assert view["campaignId"] == CAMPAIGN_ID
        assert view["campaignName"] == "Fall"
        assert view["unitId"] == UNIT
        assert view["unitDisplayName"] == "Pack 158"
        assert view["unitTimezone"] == "UTC"
        assert view["unitCampaignId"] == UC_ID
        assert view["unitCampaignName"] == "Spring"
        assert view["custodyScopes"][0]["productId"] == PRODUCT
        assert view["custodyScopes"][0]["withScoutQty"] == 2
        assert len(view["opportunities"]) == 1
        assert view["opportunities"][0]["showAndSellId"] == EVENT_ID
        assert set(view["opportunities"][0]) == _OPPORTUNITY_KEYS, "the opportunity projection widened"
        assert [signup["profileId"] for signup in view["opportunities"][0]["mySignups"]] == [PROFILE_ID]
        assert set(view["opportunities"][0]["mySignups"][0]) == _SIGNUP_KEYS, "the signup projection widened"
        assert len(view["commitments"]) == 1, "the other scout's signup must not ride a commitment"
        assert view["commitments"][0]["slotId"] == SLOT_ID
        assert view["commitments"][0]["actualMinutes"] == 30
        assert view["approvedCredits"][0]["amountCents"] == 2 * PRICE_CENTS
        assert view["approvedCredits"][0]["actualMinutes"] == 30
        assert view["approvedCreditTotalCents"] == 2 * PRICE_CENTS
        assert view["pendingAllocations"][0]["actualMinutes"] == 30
        assert view["pendingAllocations"][0]["effectiveStatus"] == "SCHEDULED"
        _assert_no_forbidden_keys(view)
        _assert_no_other_scout_data(view, SECOND_PROFILE_ID)
        assert_within_show_sell_ops_role_scope(api_calls)
        assert_read_only_path(api_calls)
        assert ("Query", CAMPAIGNS_TABLE) in api_calls.dynamodb_calls, "the seller campaign row joins the GSI"
        assert ("GetItem", PROFILES_TABLE) in api_calls.dynamodb_calls, "the owner proof read must be recorded"
        assert ("Query", LEDGER_TABLE) in api_calls.dynamodb_calls
        assert ("GetItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the credit-summary row is a point read"


class TestSalesMutationScope:
    """The three sale-write fields: ledger-only writes, read-only joins, no S3 or Cognito."""

    def _seed_sale_stack(self) -> None:
        """The admin stack plus an ENDED event, its OPEN allocation, and the balance."""
        _seed_admin_stack()
        _seed_event(*_pair(timedelta(days=-3), timedelta(days=-1)))  # the far-past window derives ENDED
        slot_start, slot_end = _pair(timedelta(days=-3, hours=1), timedelta(days=-3, hours=2))
        _seed_allocation(slot_start, slot_end)
        _seed_balance(qty=10, version=1)

    def test_create_show_and_sell_sale(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        self._seed_sale_stack()
        api_calls.attach()
        sale = _ss_dispatch(
            "createShowAndSellSale",
            {
                "showAndSellId": EVENT_ID,
                "lineItems": [{"productId": PRODUCT, "immediateQty": 2, "weOweQty": 0}],
                "paymentMethodCode": "CASH",
                "expectedEventVersion": 1,
                "idempotencyKey": IDEM,
            },
        )
        assert sale["status"] == "ACTIVE"
        assert sale["revision"] == 1
        assert sale["version"] == 1
        assert sale["totalCents"] == 2 * PRICE_CENTS
        assert sale["paymentMethodSnapshot"]["methodCode"] == "CASH"
        assert_within_show_sell_ops_role_scope(api_calls)
        assert ("PutItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the SALE# row and its movements"
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the balance and allocation moves"
        assert ("GetItem", CATALOGS_TABLE) in api_calls.dynamodb_calls, "the line snapshots read the catalog"
        assert ("GetItem", UNITS_TABLE) in api_calls.dynamodb_calls, "the admin-grant proof read must be recorded"

    def test_correct_show_and_sell_sale(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        self._seed_sale_stack()
        _seed_sale_row()  # the stored ACTIVE sale: two widgets, cash, version 1
        api_calls.attach()
        sale = _ss_dispatch(
            "correctShowAndSellSale",
            {
                "showAndSellId": EVENT_ID,
                "saleId": SALE_ID,
                "lineItems": [{"productId": PRODUCT, "immediateQty": 3, "weOweQty": 0}],
                "paymentMethodCode": "CASH",
                "buyerName": "Sam Buyer",
                "reason": "Buyer bought one more widget",
                "expectedSaleVersion": 1,
                "expectedEventVersion": 1,
                "idempotencyKey": IDEM,
            },
        )
        assert sale["revision"] == 2
        assert sale["version"] == 2
        assert sale["totalCents"] == 3 * PRICE_CENTS
        assert len(sale["priorRevisions"]) == 1, "the prior state freezes as one revision"
        assert_within_show_sell_ops_role_scope(api_calls)
        assert ("PutItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the corrected SALE# row and movement"
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the balance and allocation moves"

    def test_void_show_and_sell_sale(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        self._seed_sale_stack()
        _seed_balance(qty=10, version=1, sold=1)  # the reserved widget sits sold-in-possession
        _seed_sale_row()
        _seed_obligation(sale_id=SALE_ID, original=2, remaining=2, reserved=1)
        api_calls.attach()
        sale = _ss_dispatch(
            "voidShowAndSellSale",
            {
                "showAndSellId": EVENT_ID,
                "saleId": SALE_ID,
                "reason": "Buyer cancelled the order",
                "expectedSaleVersion": 1,
                "expectedEventVersion": 1,
                "idempotencyKey": IDEM,
            },
        )
        assert sale["status"] == "VOIDED"
        assert sale["version"] == 2
        assert sale["voidReason"] == "Buyer cancelled the order"
        assert_within_show_sell_ops_role_scope(api_calls)
        assert ("PutItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the voided row, obligations, and movements"
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the dual-balance restore"


class TestWeOweMutationScope:
    """The two We Owe write fields: obligation rewrite, dual balance, movement row."""

    def test_set_we_owe_reservation(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_admin_stack()
        _seed_we_owe_pointer()
        _seed_obligation()  # OPEN, remaining 5, reserved 0, version 1
        _seed_balance(qty=10, version=1)
        api_calls.attach()
        result = _ss_dispatch(
            "setWeOweReservation",
            {
                "weOweId": WE_OWE_ID,
                "reservedQty": 2,
                "expectedVersion": 1,
                "idempotencyKey": IDEM,
            },
        )
        assert result["obligation"]["reservedQty"] == 2
        assert result["obligation"]["uncoveredQty"] == 3
        assert result["position"]["soldInPossessionQty"] == 2, "the reserve sits sold-in-possession"
        assert_within_show_sell_ops_role_scope(api_calls)
        assert ("PutItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the obligation rewrite and the movement"
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the dual-balance move"
        assert ("Query", ORDERS_TABLE) in api_calls.dynamodb_calls, "the demand fold reads the orders GSI"

    def test_fulfill_we_owe(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_admin_stack()
        _seed_we_owe_pointer()
        _seed_obligation(original=2, remaining=2, reserved=2)  # fully reserved, version 1
        _seed_balance(qty=10, version=1, sold=2)  # the reserve sits sold-in-possession
        api_calls.attach()
        result = _ss_dispatch(
            "fulfillWeOwe",
            {
                "weOweId": WE_OWE_ID,
                "quantity": 2,
                "source": "RESERVED_KERNEL",
                "expectedVersion": 1,
                "idempotencyKey": IDEM,
            },
        )
        assert result["obligation"]["status"] == "CLOSED"
        assert result["obligation"]["fulfilledQty"] == 2
        assert result["obligation"]["closeReason"] == "FULFILLED"
        assert result["position"]["kernelPhysicalQty"] == 8
        assert result["position"]["soldInPossessionQty"] == 0, "the draw leaves the shelf and spends the reserve"
        assert_within_show_sell_ops_role_scope(api_calls)
        assert ("PutItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the obligation rewrite and the movement"
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the dual-balance draw"
        assert ("Query", ORDERS_TABLE) in api_calls.dynamodb_calls, "the demand fold reads the orders GSI"


class TestFinalizeAndReopenScope:
    """The rounding draft, the finalize write, and the reopen suspension."""

    def test_update_show_and_sell_rounding_draft(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_admin_stack()
        _seed_event(*_pair(timedelta(days=1), timedelta(days=3)))  # SCHEDULED: not locked
        _seed_signup(actual_minutes=30)
        _seed_signup(profile_id=SECOND_PROFILE_ID, actual_minutes=10)
        _seed_profile(SECOND_PROFILE_ID, "Zeta Seller")
        _seed_sale_row(
            line_items=[
                {
                    "lineItemId": "li-1",
                    "productId": PRODUCT,
                    "productNameSnapshot": "Widget",
                    "unitPriceCentsSnapshot": 1001,
                    "immediateQty": 1,
                    "weOweQty": 0,
                    "subtotalCents": 1001,
                }
            ],
            total_cents=1001,
        )
        api_calls.attach()
        view = _ss_dispatch(
            "updateShowAndSellRoundingDraft",
            {
                "showAndSellId": EVENT_ID,
                "expectedVersion": 1,
                "roundingAssignments": [{"profileId": PROFILE_ID, "cents": 1}],
                "idempotencyKey": IDEM,
            },
        )
        assert view["version"] == 2
        assert view["roundingDraft"] == [{"profileId": PROFILE_ID, "cents": 1}], (
            "1001 cents split two ways leaves one unassigned cent"
        )
        assert_within_show_sell_ops_role_scope(api_calls)
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the draft rides the event update"
        assert ("Query", PROFILES_TABLE) in api_calls.dynamodb_calls, "the seller-name join reads the profiles GSI"

    def test_finalize_show_and_sell(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_admin_stack()
        _seed_event(*_pair(timedelta(days=-3), timedelta(days=-1)))  # the far-past window derives ENDED
        slot_start, slot_end = _pair(timedelta(days=-3, hours=1), timedelta(days=-3, hours=2))
        _seed_allocation(slot_start, slot_end)
        _seed_signup(actual_minutes=30)
        _seed_sale_row()  # one CASH sale of 3000 cents
        _seed_balance(qty=10, version=1)
        api_calls.attach()
        result = _ss_dispatch(
            "finalizeShowAndSell",
            {
                "showAndSellId": EVENT_ID,
                "expectedVersion": 1,
                "manualCashAdjustmentCents": 0,
                "actualCashCents": 2 * PRICE_CENTS,
                "roundingAssignments": [],  # the EQUAL split of 3000 leaves nothing unassigned
                "returns": [{"productId": PRODUCT, "actualReturnQty": 3}],
                "idempotencyKey": IDEM,
            },
        )
        assert result["event"]["status"] == "FINALIZED"
        assert result["finalization"]["status"] == "APPROVED"
        assert result["finalization"]["wholePoolCents"] == 2 * PRICE_CENTS
        assert result["finalization"]["saleCount"] == 1
        assert result["finalization"]["cash"]["discrepancyCents"] == 0
        assert result["positions"][0]["productId"] == PRODUCT
        assert_within_show_sell_ops_role_scope(api_calls)
        assert ("PutItem", LEDGER_TABLE) in api_calls.dynamodb_calls, (
            "the finalization, credit-summary, allocation-release, and movement rows"
        )
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the event status rollback guard"
        assert ("Query", ORDERS_TABLE) in api_calls.dynamodb_calls, "the demand fold reads the orders GSI"
        assert ("GetItem", CATALOGS_TABLE) in api_calls.dynamodb_calls, "the product names and cash view"

    def test_reopen_show_and_sell(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_admin_stack()
        _seed_event(
            *_pair(timedelta(days=-3), timedelta(days=-1)),
            status="FINALIZED",
            approved_finalization_id=FINALIZATION_ID,
        )
        _seed_finalization()
        _seed_credit_summary(
            entries=[
                {
                    "showAndSellId": EVENT_ID,
                    "finalizationId": FINALIZATION_ID,
                    "amountCents": 2 * PRICE_CENTS,
                    "actualMinutes": 30,
                },
                {"showAndSellId": "event-2", "finalizationId": "final-2", "amountCents": 500, "actualMinutes": 10},
            ]
        )
        api_calls.attach()
        result = _ss_dispatch(
            "reopenShowAndSell",
            {
                "showAndSellId": EVENT_ID,
                "reason": "The cash count was off after the storm",
                "expectedVersion": 1,
                "idempotencyKey": IDEM,
            },
        )
        assert result["event"]["status"] == "REOPENED"
        assert result["event"]["approvedFinalizationId"] is None
        assert result["finalization"]["status"] == "SUSPENDED"
        assert_within_show_sell_ops_role_scope(api_calls)
        assert ("PutItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the suspended row and the credit-summary rewrite"
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the event status rollback"


class TestRouterCompleteness:
    """The completeness guard: every field the router dispatches rides a behavioral test here."""

    def test_all_router_fields_are_covered(self) -> None:
        source = Path(__file__).read_text()
        dispatched = set(re.findall(r'_ss_dispatch\(\s*"([A-Za-z]+)"', source))
        handlers = set(ss_router._FIELD_HANDLERS)
        assert dispatched == handlers, (
            f"router fields without a behavioral test: {sorted(handlers - dispatched)}; "
            f"tests dispatching unknown fields: {sorted(dispatched - handlers)}"
        )
        assert len(handlers) == 27, "the router's handler map grew or shrank"
        assert len(ss_router._QUERY_FIELDS) == 9, "the router's query vocabulary grew or shrank"
        assert _SS_QUERY_FIELDS == ss_router._QUERY_FIELDS, "the query-wrapping mirror drifted from the router"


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
