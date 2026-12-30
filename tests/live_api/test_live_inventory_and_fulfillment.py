"""Live-API security contracts for the Show & Sell inventory & fulfillment
surface (rebuild slice 3).

Covers the one inventory contract the manifest introduces for the rebuild
slice 3 (provenance: the Show & Sell design package, commit 111bb574 — there
is no legacy Vitest suite to inherit):

* SEC-INVENTORY-CUSTODY-OCC — the unit campaign ledger is the only stock
  authority, so every inventory operation re-reads the caller's
  ``UnitAccessGrant``: a campaign id outside the caller's authorized Unit
  answers ``NOT_FOUND`` without disclosing existence, and a global application
  ADMIN with no Unit grant gets no implicit access. Stock moves only through
  the ledger's bounded rules — a receipt or adjustment that would drive
  physical stock below zero (or below the sold-in-possession balance) is a
  ``CONFLICT``, a missing required reason is ``INVALID_INPUT``, a council
  on-order balance may never go negative, a Scout issue may not exceed the
  unassigned kernel balance, a multi-product Scout return batch is
  all-or-nothing, and the multi-product receipt/issue batches are atomic and
  replay-guarded (one bad line rejects the entire batch; a retry replays the
  stored result). A custody-consuming order draws ``min(quantity, custody)`` —
  never negative, never deducting kernel stock twice. The unit order view is
  strictly PII-redacted, fulfilled lines keep their identity under updates,
  unit-linked or fulfilled orders refuse deletion, a fulfillment admits at
  most one reversal (kernel stock restored only for ``KERNEL_STOCK`` sources),
  and a concurrent fulfillment race yields exactly one winner and one
  ``CONFLICT`` with no over-fulfillment.

The inventory surface has NO delete mutations, so cleanup is a direct DynamoDB
operation: for every tracked partition key, a base-table Query (zero Scan) on
BOTH the units table and the unit-campaign-ledger table plus a DeleteItem per
item found. The pk spellings are the ones the handlers actually write: a unit
campaign's metadata and memberships ride its unit's ``UNIT#`` partition, the
ledger rows ride ``UC#<unitId>#<ucUuid>`` (the unit campaign id already carries
that prefix, so it is swept as-is — never double-prefixed), a join code's
pointer rides ``JOIN#``, and a scout campaign's single-membership guard rides
``CAMPAIGN_JOIN#``. Cleanup failures warn, or hard-fail under
``LIVE_API_FAIL_ON_CLEANUP_ERROR=1`` — the same contract as ``resource_tracker``.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
import warnings
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import boto3
import pytest

from tests.live_api.client import (
    GraphQLResult,
    LiveGraphQLClient,
    expect_data,
    expect_denied,
    security_contract,
)
from tests.live_api.conftest import resolve_table_name

# The partition-key prefixes the inventory handlers actually write. A unit
# campaign's metadata/memberships ride the unit's UNIT# partition; the ledger
# rows ride UC#<unitId>#<ucUuid>; a join code's pointer rides JOIN#; a scout
# campaign's membership guard rides CAMPAIGN_JOIN#.
_UNIT_PK = "UNIT#"
_LEDGER_PK = "UC#"
_JOIN_CODE_PK = "JOIN#"
_CAMPAIGN_JOIN_PK = "CAMPAIGN_JOIN#"

# AWSDateTime-compatible timestamp for order inputs.
_ORDER_DATE_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

# The buyer-facing keys the unit order view must NEVER carry: a unit admin sees
# WHAT was ordered and its fulfillment state, never WHO bought it or HOW it was
# paid for (orders.project_unit_order drops all of these).
_FORBIDDEN_PII_KEYS = frozenset(
    {
        "customerName",
        "customerPhone",
        "customerAddress",
        "customerEmail",
        "paymentMethod",
        "notes",
        "totalAmountCents",
    }
)


def _unique_suffix() -> str:
    """A short unique token so concurrent runs never collide on names or codes."""
    return uuid.uuid4().hex[:12]


def _unique_unit_number() -> int:
    """A positive unit number unlikely to collide with another run's Unit."""
    return uuid.uuid4().int % 900000 + 1000


def _idem() -> str:
    """A fresh idempotency key for one inventory/order write."""
    return f"live-inventory-{uuid.uuid4().hex}"


def _order_date() -> str:
    """An AWSDateTime-compatible timestamp for order inputs."""
    return datetime.now(timezone.utc).strftime(_ORDER_DATE_FORMAT)


class _InventoryResourceCleaner:
    """Zero-Scan cleanup for the inventory surface (no delete mutations exist).

    For every tracked partition key, a base-table Query (``pk = :pk``) on BOTH
    the units table and the unit-campaign-ledger table plus a DeleteItem per
    item found. Each identifier is swept under its prefix and on both tables.
    A unit campaign id already carries its ``UC#`` prefix, so it is swept
    as-is — never double-prefixed.
    """

    def __init__(self) -> None:
        self._units: set[str] = set()
        self._unit_campaigns: set[str] = set()  # UC#-prefixed ids, swept as-is
        self._join_codes: set[str] = set()
        self._scout_campaigns: set[str] = set()  # CAMPAIGN_JOIN# tracked
        self._ddb: Any = None

    def track_unit(self, unit_id: str) -> None:
        self._units.add(unit_id)

    def track_unit_campaign(self, unit_campaign_id: str) -> None:
        # The id is UC#<unitId>#<uuid>; tracking it tracks its unit's UNIT#
        # partition too (the unit id is the id's second segment).
        self.track_unit(unit_campaign_id.split("#")[1])
        self._unit_campaigns.add(unit_campaign_id)

    def track_join_code(self, join_code: str) -> None:
        self._join_codes.add(join_code)

    def track_scout_campaign(self, campaign_id: str) -> None:
        self._scout_campaigns.add(campaign_id)

    def _table(self, table_name: str) -> Any:
        if self._ddb is None:
            self._ddb = boto3.resource("dynamodb", region_name=os.environ.get("TEST_REGION", "us-east-1"))
        return self._ddb.Table(table_name) if table_name else None

    def _purge_partition(self, pk: str) -> list[str]:
        """Query *pk* on both unit tables (paginated) and DeleteItem every item found."""
        failures: list[str] = []
        for table_name in (
            resolve_table_name("UNITS_TABLE_NAME", "units"),
            resolve_table_name("UNIT_CAMPAIGN_LEDGER_TABLE_NAME", "unit-campaign-ledger"),
        ):
            table = self._table(table_name)
            if table is None:
                continue
            try:
                key: dict[str, Any] | None = None
                while True:
                    kwargs: dict[str, Any] = {
                        "KeyConditionExpression": "pk = :pk",
                        "ExpressionAttributeValues": {":pk": pk},
                    }
                    if key is not None:
                        kwargs["ExclusiveStartKey"] = key
                    response = table.query(**kwargs)
                    for item in response.get("Items", []):
                        table.delete_item(Key={"pk": item["pk"], "sk": item["sk"]})
                    key = response.get("LastEvaluatedKey")
                    if key is None:
                        break
            except Exception as error:  # noqa: BLE001
                failures.append(f"purge {pk}: {error}")
        return failures

    def _purge_scout_orders(self, campaign_id: str) -> list[str]:
        """Query ORDERS_TABLE_NAME by campaignId (paginated, zero Scan) and DeleteItem every row."""
        failures: list[str] = []
        table = self._table(resolve_table_name("ORDERS_TABLE_NAME", "orders"))
        if table is None:
            return failures
        bare = campaign_id.rsplit("#", 1)[-1]
        for candidate in frozenset({campaign_id, f"CAMPAIGN#{bare}"}):
            try:
                key: dict[str, Any] | None = None
                while True:
                    kwargs: dict[str, Any] = {
                        "KeyConditionExpression": "campaignId = :cid",
                        "ExpressionAttributeValues": {":cid": candidate},
                    }
                    if key is not None:
                        kwargs["ExclusiveStartKey"] = key
                    response = table.query(**kwargs)
                    for item in response.get("Items", []):
                        table.delete_item(Key={"campaignId": item["campaignId"], "orderId": item["orderId"]})
                    key = response.get("LastEvaluatedKey")
                    if key is None:
                        break
            except Exception as error:  # noqa: BLE001
                failures.append(f"purge orders {candidate}: {error}")
        return failures

    def _pk_candidates(self, prefix: str, identifier: str) -> frozenset[str]:
        """Every plausible partition-key spelling for one identifier.

        The data model pins the prefix but whether the identifier is stored
        bare or already carries one is not pinned here; both spellings are
        swept and whatever exists is deleted. A bare identifier collapses the
        two candidates to one.
        """
        bare = identifier.rsplit("#", 1)[-1]
        return frozenset({f"{prefix}{identifier}", f"{prefix}{bare}"})

    def cleanup(self) -> list[str]:
        """Sweep every tracked partition key; return failure strings."""
        failures: list[str] = []
        # UNIT# prefixes: unit rows (and the unit campaigns riding them).
        for unit_id in self._units:
            for pk in self._pk_candidates(_UNIT_PK, unit_id):
                failures.extend(self._purge_partition(pk))
        # UC# ledger rows: the unit campaign id already carries UC#, so sweep
        # it as-is — never double-prefix.
        for unit_campaign_id in self._unit_campaigns:
            failures.extend(self._purge_partition(unit_campaign_id))
        # JOIN# join-code pointers.
        for join_code in self._join_codes:
            for pk in self._pk_candidates(_JOIN_CODE_PK, join_code):
                failures.extend(self._purge_partition(pk))
        # CAMPAIGN_JOIN# scout-campaign membership guards and linked orders.
        for campaign_id in self._scout_campaigns:
            failures.extend(self._purge_scout_orders(campaign_id))
            for pk in self._pk_candidates(_CAMPAIGN_JOIN_PK, campaign_id):
                failures.extend(self._purge_partition(pk))
        return failures


# ---------------------------------------------------------------------------
# Stack-setup documents (unit, catalog, unit campaign, scout profile/campaign)
# ---------------------------------------------------------------------------

_CREATE_UNIT = """mutation CreateUnit($input: CreateUnitInput!) {
  createUnit(input: $input) {
    unitId
    adminCount
    version
  }
}"""

_CREATE_CATALOG = """mutation CreateCatalog($input: CreateCatalogInput!) {
  createCatalog(input: $input) {
    catalogId
    products {
      productId
      productName
      priceCents
    }
  }
}"""

_CREATE_UNIT_CAMPAIGN = """mutation CreateUnitCampaign($input: CreateUnitCampaignInput!) {
  createUnitCampaign(input: $input) {
    unitCampaignId
    joinCode
    campaignName
    campaignYear
    catalogId
    isActive
    version
  }
}"""

_CREATE_PROFILE = """mutation CreateSellerProfile($input: CreateSellerProfileInput!) {
  createSellerProfile(input: $input) {
    profileId
    sellerName
  }
}"""

_CREATE_CAMPAIGN = """mutation CreateCampaign($input: CreateCampaignInput!) {
  createCampaign(input: $input) {
    campaignId
    profileId
    isActive
  }
}"""

_JOIN_UNIT_CAMPAIGN = """mutation JoinUnitCampaign($input: JoinUnitCampaignInput!) {
  joinUnitCampaign(input: $input) {
    unitCampaignId
    profileId
    campaignId
    status
    version
  }
}"""

_DELETE_PROFILE = """mutation DeleteSellerProfile($profileId: ID!) {
  deleteSellerProfile(profileId: $profileId)
}"""

_DELETE_CATALOG = """mutation DeleteCatalog($catalogId: ID!) {
  deleteCatalog(catalogId: $catalogId)
}"""

# ---------------------------------------------------------------------------
# Inventory query documents
# ---------------------------------------------------------------------------

_UNIT_CAMPAIGN_INVENTORY = """query UnitCampaignInventory($unitCampaignId: ID!) {
  unitCampaignInventory(unitCampaignId: $unitCampaignId) {
    unitCampaignId
    unitId
    councilNeedBasis
    positions {
      productId
      productName
      kernelPhysicalQty
      soldInPossessionQty
      sellableKernelQty
      assignedOpenQty
      unassignedKernelQty
      assignmentOverageQty
      withScoutQty
      totalUnitOwnedUndeliveredQty
      councilOnOrderQty
      unfulfilledIndividualQty
      uncoveredWeOweQty
      actualCouncilDemandQty
      physicalStockCouncilNeed
      afterAssignmentsCouncilNeed
      version
    }
    scoutCustody {
      unitCampaignId
      profileId
      sellerName
      campaignId
      productId
      productName
      withScoutQty
      version
    }
  }
}"""

_INVENTORY_MOVEMENTS = """query InventoryMovements($unitCampaignId: ID!, $productId: ID, $movementType: InventoryMovementType, $limit: Int) {
  inventoryMovements(unitCampaignId: $unitCampaignId, productId: $productId, movementType: $movementType, limit: $limit) {
    items {
      movementId
      unitCampaignId
      productId
      movementType
      physicalDelta
      soldInPossessionDelta
      councilOnOrderDelta
      custodyDelta
      profileId
      orderId
      fulfillmentId
      showAndSellId
      reason
      occurredAt
      actorAccountId
      idempotencyKey
    }
    nextToken
  }
}"""

_UNIT_SCOUT_CAMPAIGN_ORDERS = """query UnitScoutCampaignOrders($unitCampaignId: ID!, $campaignId: ID) {
  unitScoutCampaignOrders(unitCampaignId: $unitCampaignId, campaignId: $campaignId) {
    items {
      orderId
      profileId
      campaignId
      sellerName
      unitId
      unitCampaignId
      orderDate
      fulfillmentVersion
      lineItems {
        lineItemId
        productId
        productName
        quantity
        fulfilledQuantity
      }
      fulfillments {
        fulfillmentId
        lineItemId
        productId
        quantity
        source
        recordType
        reversalOfFulfillmentId
        occurredAt
        actorAccountId
      }
    }
    nextToken
  }
}"""

# ---------------------------------------------------------------------------
# Inventory mutation documents
# ---------------------------------------------------------------------------

_RECEIPT = """mutation RecordInventoryReceipt($input: RecordInventoryReceiptInput!) {
  recordInventoryReceipt(input: $input) {
    productId
    productName
    kernelPhysicalQty
    soldInPossessionQty
    sellableKernelQty
    unassignedKernelQty
    withScoutQty
    version
  }
}"""

_ADJUST = """mutation AdjustInventory($input: AdjustInventoryInput!) {
  adjustInventory(input: $input) {
    productId
    kernelPhysicalQty
    soldInPossessionQty
    sellableKernelQty
    unassignedKernelQty
    version
  }
}"""

_ADJUST_COUNCIL = """mutation AdjustCouncilOnOrder($input: AdjustCouncilOnOrderInput!) {
  adjustCouncilOnOrder(input: $input) {
    productId
    councilOnOrderQty
    version
  }
}"""

_ISSUE = """mutation IssueStockToScout($input: IssueStockToScoutInput!) {
  issueStockToScout(input: $input) {
    unitCampaignId
    profileId
    sellerName
    campaignId
    productId
    productName
    withScoutQty
    version
  }
}"""

_RETURN = """mutation ReturnStockFromScout($input: ReturnStockFromScoutInput!) {
  returnStockFromScout(input: $input) {
    positions {
      productId
      kernelPhysicalQty
      withScoutQty
      version
    }
    custodyBalances {
      productId
      withScoutQty
      version
    }
  }
}"""

_RECEIPTS_BATCH = """mutation RecordInventoryReceipts($input: RecordInventoryReceiptsInput!) {
  recordInventoryReceipts(input: $input) {
    productId
    productName
    kernelPhysicalQty
    soldInPossessionQty
    sellableKernelQty
    unassignedKernelQty
    withScoutQty
    version
  }
}"""

_ISSUE_BATCH = """mutation IssueStockBatchToScout($input: IssueStockBatchToScoutInput!) {
  issueStockBatchToScout(input: $input) {
    positions {
      productId
      productName
      kernelPhysicalQty
      withScoutQty
      version
    }
    custodyBalances {
      productId
      withScoutQty
      version
    }
  }
}"""

# ---------------------------------------------------------------------------
# Order documents (create/update/delete on the scout campaign)
# ---------------------------------------------------------------------------

_CREATE_ORDER = """mutation CreateOrder($input: CreateOrderInput!) {
  createOrder(input: $input) {
    orderId
    profileId
    campaignId
    unitCampaignId
    fulfillmentVersion
    lineItems {
      lineItemId
      productId
      quantity
      fulfilledQuantity
    }
  }
}"""

_UPDATE_ORDER = """mutation UpdateOrder($input: UpdateOrderInput!) {
  updateOrder(input: $input) {
    orderId
    lineItems {
      lineItemId
      productId
      quantity
      fulfilledQuantity
    }
  }
}"""

_DELETE_ORDER = """mutation DeleteOrder($orderId: ID!) {
  deleteOrder(orderId: $orderId)
}"""

# ---------------------------------------------------------------------------
# Fulfillment documents
# ---------------------------------------------------------------------------

_FULFILL = """mutation FulfillIndividualOrderLine($input: FulfillIndividualOrderLineInput!) {
  fulfillIndividualOrderLine(input: $input) {
    orderId
    fulfillmentVersion
    lineItems {
      lineItemId
      quantity
      fulfilledQuantity
    }
    fulfillments {
      fulfillmentId
      lineItemId
      productId
      quantity
      source
      recordType
      reversalOfFulfillmentId
    }
  }
}"""

_REVERSE = """mutation ReverseIndividualOrderFulfillment($input: ReverseIndividualOrderFulfillmentInput!) {
  reverseIndividualOrderFulfillment(input: $input) {
    orderId
    fulfillmentVersion
    lineItems {
      lineItemId
      quantity
      fulfilledQuantity
    }
    fulfillments {
      fulfillmentId
      lineItemId
      productId
      quantity
      source
      recordType
      reversalOfFulfillmentId
    }
  }
}"""


# ---------------------------------------------------------------------------
# Inventory read/write helpers
# ---------------------------------------------------------------------------


def _snapshot(client: LiveGraphQLClient, unit_campaign_id: str) -> dict[str, Any]:
    """The full inventory snapshot for *unit_campaign_id*."""
    return expect_data(
        client.execute(_UNIT_CAMPAIGN_INVENTORY, {"unitCampaignId": unit_campaign_id}), "unitCampaignInventory"
    )


def _position(client: LiveGraphQLClient, unit_campaign_id: str, product_id: str) -> dict[str, Any] | None:
    """One product's ledger position, or None when no position exists yet."""
    snapshot = _snapshot(client, unit_campaign_id)
    for position in snapshot["positions"]:
        if position["productId"] == product_id:
            return position
    return None


def _custody(
    client: LiveGraphQLClient, unit_campaign_id: str, profile_id: str, product_id: str
) -> dict[str, Any] | None:
    """One scout's custody balance for a product, or None when none exists."""
    snapshot = _snapshot(client, unit_campaign_id)
    for balance in snapshot["scoutCustody"]:
        if balance["productId"] == product_id and balance["profileId"] == profile_id:
            return balance
    return None


def _receipt(
    client: LiveGraphQLClient, unit_campaign_id: str, product_id: str, quantity: int, reason: str | None = None
) -> dict[str, Any]:
    """Record a stock receipt; returns the updated position."""
    payload: dict[str, Any] = {
        "unitCampaignId": unit_campaign_id,
        "productId": product_id,
        "quantity": quantity,
        "idempotencyKey": _idem(),
    }
    if reason is not None:
        payload["reason"] = reason
    return expect_data(client.execute(_RECEIPT, {"input": payload}), "recordInventoryReceipt")


def _issue(
    client: LiveGraphQLClient,
    unit_campaign_id: str,
    profile_id: str,
    campaign_id: str,
    product_id: str,
    quantity: int,
    reason: str | None = None,
) -> dict[str, Any]:
    """Issue stock into a scout's custody; returns the updated custody balance."""
    payload: dict[str, Any] = {
        "unitCampaignId": unit_campaign_id,
        "profileId": profile_id,
        "campaignId": campaign_id,
        "productId": product_id,
        "quantity": quantity,
        "idempotencyKey": _idem(),
    }
    if reason is not None:
        payload["reason"] = reason
    return expect_data(client.execute(_ISSUE, {"input": payload}), "issueStockToScout")


def _create_order(
    client: LiveGraphQLClient,
    profile_id: str,
    campaign_id: str,
    product_id: str,
    quantity: int,
    fulfillment_mode: str | None = None,
) -> tuple[str, str, int]:
    """Create an order on *campaign_id*; returns ``(orderId, lineItemId, fulfillmentVersion)``."""
    payload: dict[str, Any] = {
        "profileId": profile_id,
        "campaignId": campaign_id,
        "customerName": "Live Buyer",
        "orderDate": _order_date(),
        "paymentMethod": "Cash",
        "lineItems": [{"productId": product_id, "quantity": quantity}],
        "idempotencyKey": _idem(),
    }
    if fulfillment_mode is not None:
        payload["fulfillmentMode"] = fulfillment_mode
    order = expect_data(client.execute(_CREATE_ORDER, {"input": payload}), "createOrder")
    line_item_id = str(order["lineItems"][0]["lineItemId"])
    return str(order["orderId"]), line_item_id, int(order.get("fulfillmentVersion") or 0)


# ---------------------------------------------------------------------------
# Shared stack
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _InventoryStack:
    """The module-scoped resources every inventory test reads.

    The owner administers the main unit (and its catalog, which is public so
    the scout can order against the very product ids the ledger tracks); the
    contributor holds a joined scout profile/campaign and a foreign unit whose
    unit campaign is the isolation target a global ADMIN holds no grant to.
    """

    owner: LiveGraphQLClient
    contributor: LiveGraphQLClient
    readonly: LiveGraphQLClient
    cleaner: _InventoryResourceCleaner
    unit_id: str
    catalog_id: str
    butter_id: str
    caramel_id: str
    unit_campaign_id: str
    join_code: str
    scout_profile_id: str
    scout_campaign_id: str
    scout_name: str
    foreign_unit_id: str
    foreign_unit_campaign_id: str


@pytest.fixture(scope="module")
def inventory_stack(live_clients: dict[str, LiveGraphQLClient]) -> Iterator[_InventoryStack]:
    """Build the inventory stack once and tear it down with the zero-Scan cleaner.

    The owner creates the unit plus a PUBLIC catalog (Butter + Caramel) and the
    main unit campaign; the contributor creates a scout profile/campaign that
    joins it, and a foreign unit whose campaign is the isolation target. The
    catalog is public so the scout campaign and orders reference the same
    product ids the ledger tracks — receipts, orders, and fulfillments all key
    off one consistent productId namespace.
    """
    owner = live_clients["owner"]
    contributor = live_clients["contributor"]
    readonly = live_clients["readonly"]
    cleaner = _InventoryResourceCleaner()
    suffix = _unique_suffix()

    unit = expect_data(
        owner.execute(
            _CREATE_UNIT,
            {
                "input": {
                    "unitType": "Pack",
                    "unitNumber": _unique_unit_number(),
                    "city": f"Springfield {_unique_suffix()}",
                    "state": "IL",
                    "timezone": "America/Chicago",
                    "idempotencyKey": _idem(),
                }
            },
        ),
        "createUnit",
    )
    unit_id = str(unit["unitId"])
    cleaner.track_unit(unit_id)

    catalog = expect_data(
        owner.execute(
            _CREATE_CATALOG,
            {
                "input": {
                    "catalogName": f"Live Inventory Catalog {suffix}",
                    "isPublic": True,
                    "products": [
                        {"productName": f"Butter Popcorn {suffix}", "priceCents": 2000, "sortOrder": 1},
                        {"productName": f"Caramel Corn {suffix}", "priceCents": 1500, "sortOrder": 2},
                    ],
                }
            },
        ),
        "createCatalog",
    )
    catalog_id = str(catalog["catalogId"])
    butter_id = str(catalog["products"][0]["productId"])
    caramel_id = str(catalog["products"][1]["productId"])

    uc = expect_data(
        owner.execute(
            _CREATE_UNIT_CAMPAIGN,
            {
                "input": {
                    "unitId": unit_id,
                    "campaignName": f"Live Fall {suffix}",
                    "campaignYear": 2026,
                    "catalogId": catalog_id,
                    "idempotencyKey": _idem(),
                }
            },
        ),
        "createUnitCampaign",
    )
    unit_campaign_id = str(uc["unitCampaignId"])
    join_code = str(uc["joinCode"])
    cleaner.track_unit_campaign(unit_campaign_id)
    cleaner.track_join_code(join_code)

    profile = expect_data(
        contributor.execute(_CREATE_PROFILE, {"input": {"sellerName": f"Live Scout {suffix}"}}),
        "createSellerProfile",
    )
    scout_profile_id = str(profile["profileId"])
    scout_name = str(profile["sellerName"])
    campaign = expect_data(
        contributor.execute(
            _CREATE_CAMPAIGN,
            {
                "input": {
                    "profileId": scout_profile_id,
                    "campaignName": f"Live Scout Campaign {suffix}",
                    "campaignYear": 2026,
                    "catalogId": catalog_id,
                }
            },
        ),
        "createCampaign",
    )
    scout_campaign_id = str(campaign["campaignId"])
    cleaner.track_scout_campaign(scout_campaign_id)
    join = expect_data(
        contributor.execute(
            _JOIN_UNIT_CAMPAIGN,
            {
                "input": {
                    "joinCode": join_code,
                    "profileId": scout_profile_id,
                    "campaignId": scout_campaign_id,
                    "idempotencyKey": _idem(),
                }
            },
        ),
        "joinUnitCampaign",
    )
    assert join["status"] == "ACTIVE", f"scout campaign did not join the unit campaign: {join!r}"

    # A foreign unit the contributor administers: the owner (a global
    # application ADMIN) holds no grant to it, which is the isolation target.
    foreign_unit = expect_data(
        contributor.execute(
            _CREATE_UNIT,
            {
                "input": {
                    "unitType": "Pack",
                    "unitNumber": _unique_unit_number(),
                    "city": f"Shelbyville {_unique_suffix()}",
                    "state": "IL",
                    "timezone": "America/Chicago",
                    "idempotencyKey": _idem(),
                }
            },
        ),
        "createUnit",
    )
    foreign_unit_id = str(foreign_unit["unitId"])
    cleaner.track_unit(foreign_unit_id)
    foreign_uc = expect_data(
        contributor.execute(
            _CREATE_UNIT_CAMPAIGN,
            {
                "input": {
                    "unitId": foreign_unit_id,
                    "campaignName": f"Live Foreign {suffix}",
                    "campaignYear": 2026,
                    "catalogId": catalog_id,
                    "idempotencyKey": _idem(),
                }
            },
        ),
        "createUnitCampaign",
    )
    foreign_unit_campaign_id = str(foreign_uc["unitCampaignId"])
    cleaner.track_unit_campaign(foreign_unit_campaign_id)

    yield _InventoryStack(
        owner=owner,
        contributor=contributor,
        readonly=readonly,
        cleaner=cleaner,
        unit_id=unit_id,
        catalog_id=catalog_id,
        butter_id=butter_id,
        caramel_id=caramel_id,
        unit_campaign_id=unit_campaign_id,
        join_code=join_code,
        scout_profile_id=scout_profile_id,
        scout_campaign_id=scout_campaign_id,
        scout_name=scout_name,
        foreign_unit_id=foreign_unit_id,
        foreign_unit_campaign_id=foreign_unit_campaign_id,
    )

    # Teardown: purge unit/ledger/join/membership rows and unit-linked orders
    # FIRST (deleteSellerProfile refuses active memberships, scout custody, and
    # unit-linked/fulfilled orders), then delete the scout profile and
    # soft-delete the catalog. Failures warn, or hard-fail under
    # LIVE_API_FAIL_ON_CLEANUP_ERROR=1.
    failures: list[str] = []
    failures.extend(cleaner.cleanup())
    profile_result = contributor.execute(_DELETE_PROFILE, {"profileId": scout_profile_id})
    if not profile_result.is_ok:
        failures.append(f"deleteSellerProfile {scout_profile_id}: {profile_result.errors!r}")
    # Soft-delete the catalog, retrying transient CatalogInUse errors from
    # catalogId-index GSI lag (mirrors conftest's ResourceTracker._delete_catalog).
    for attempt in range(15):
        catalog_result = owner.execute(_DELETE_CATALOG, {"catalogId": catalog_id})
        if catalog_result.is_ok:
            break
        in_use = "CatalogInUse" in catalog_result.error_codes or any(
            "using it" in msg.lower() for msg in catalog_result.error_messages
        )
        if not in_use or attempt == 14:
            failures.append(f"deleteCatalog {catalog_id}: {catalog_result.errors!r}")
            break
        time.sleep(0.5)
    if failures:
        detail = "; ".join(failures)
        if os.getenv("LIVE_API_FAIL_ON_CLEANUP_ERROR") == "1":
            pytest.fail(f"inventory resource cleanup failed: {detail}")
        warnings.warn(f"inventory resource cleanup failed: {detail}", stacklevel=1)


# ---------------------------------------------------------------------------
# Shared assertions for the contract tests below
# ---------------------------------------------------------------------------


def _expect_error(result: GraphQLResult, code: str) -> None:
    """Assert the call failed with *code* in its error vocabulary.

    Mirrors ``expect_denied``'s matching rule (case-insensitive substring over
    every code token AppSync surfaces) but pins the DOMAIN vocabulary —
    CONFLICT / INVALID_INPUT / NOT_FOUND — rather than the auth one.
    """
    assert not result.is_ok, f"expected a {code} error, got success: {result.raw_body[:500]}"
    tokens = result.error_codes
    assert any(code.lower() in token.lower() or token.lower() in code.lower() for token in tokens), (
        f"expected {code}, got error tokens {tokens!r} (body {result.raw_body[:300]})"
    )


def _all_json_keys(payload: Any) -> set[str]:
    """Every JSON object key at any depth of *payload* (the PII scan)."""
    keys: set[str] = set()
    if isinstance(payload, dict):
        for key, value in payload.items():
            keys.add(str(key))
            keys |= _all_json_keys(value)
    elif isinstance(payload, list):
        for item in payload:
            keys |= _all_json_keys(item)
    return keys


# ============================================================================
# SEC-INVENTORY-CUSTODY-OCC: tenant isolation on the ledger
# ============================================================================


@pytest.mark.live_api
@security_contract("SEC-INVENTORY-CUSTODY-OCC")
class TestInventoryTenantIsolation:
    """The ledger is grant-bound: every inventory operation re-reads the
    caller's current Unit access.

    A campaign id outside the caller's authorized Unit answers NOT_FOUND /
    FORBIDDEN without disclosing existence — for reads AND writes — and a
    global application ADMIN with no Unit grant gets no implicit access to
    anyone's ledger.
    """

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_reads_and_writes_are_grant_bound(self, inventory_stack: _InventoryStack) -> None:
        stack = inventory_stack
        # A caller holding no grant on any unit: every unit campaign — main
        # and foreign alike — refuses without a existence leak.
        for campaign_id in (stack.unit_campaign_id, stack.foreign_unit_campaign_id):
            read = stack.readonly.execute(_UNIT_CAMPAIGN_INVENTORY, {"unitCampaignId": campaign_id})
            expect_denied(read, ["NOT_FOUND", "FORBIDDEN"])
        # The owner is a global application ADMIN but holds no grant to the
        # foreign unit: global ADMIN confers no implicit unit access.
        foreign_read = stack.owner.execute(_UNIT_CAMPAIGN_INVENTORY, {"unitCampaignId": stack.foreign_unit_campaign_id})
        expect_denied(foreign_read, ["NOT_FOUND", "FORBIDDEN"])
        # Writes are grant-bound the same way: the owner cannot record a
        # receipt into a ledger it holds no grant to.
        foreign_write = stack.owner.execute(
            _RECEIPT,
            {
                "input": {
                    "unitCampaignId": stack.foreign_unit_campaign_id,
                    "productId": stack.butter_id,
                    "quantity": 1,
                    "idempotencyKey": _idem(),
                }
            },
        )
        expect_denied(foreign_write, ["NOT_FOUND", "FORBIDDEN"])
        # Sanity: the grants that DO stand still answer — the owner
        # administers the main unit, so its ledger reads back in full.
        view = expect_data(
            stack.owner.execute(_UNIT_CAMPAIGN_INVENTORY, {"unitCampaignId": stack.unit_campaign_id}),
            "unitCampaignInventory",
        )
        assert view["unitCampaignId"] == stack.unit_campaign_id


# ============================================================================
# SEC-INVENTORY-CUSTODY-OCC: bounded ledger rules
# ============================================================================


@pytest.mark.live_api
@security_contract("SEC-INVENTORY-CUSTODY-OCC")
class TestLedgerBounds:
    """Stock moves only through the ledger's bounded rules.

    A receipt carries at least 1; an adjustment that would drive physical
    stock below zero (or below the sold-in-possession balance) is a CONFLICT
    rather than silent corruption; a correction without a reason is
    INVALID_INPUT; a council on-order balance never goes negative; and a
    Scout issue may not exceed the unassigned kernel balance.
    """

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_receipt_and_adjustment_bounds(self, inventory_stack: _InventoryStack) -> None:
        stack = inventory_stack
        # Baseline: caramel may carry no position until its first receipt.
        baseline_position = _position(stack.owner, stack.unit_campaign_id, stack.caramel_id)
        baseline = int(baseline_position["kernelPhysicalQty"]) if baseline_position else 0
        # A receipt of at least 1 lands on the ledger.
        receipt = _receipt(stack.owner, stack.unit_campaign_id, stack.caramel_id, 5, "Opening receipt")
        assert receipt["kernelPhysicalQty"] == baseline + 5
        # A receipt below 1 is invalid input, not a ledger move.
        bad_receipt = stack.owner.execute(
            _RECEIPT,
            {
                "input": {
                    "unitCampaignId": stack.unit_campaign_id,
                    "productId": stack.caramel_id,
                    "quantity": 0,
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(bad_receipt, "INVALID_INPUT")
        # An adjustment that would drive physical stock negative is a
        # CONFLICT — and the position does not move.
        overshoot = stack.owner.execute(
            _ADJUST,
            {
                "input": {
                    "unitCampaignId": stack.unit_campaign_id,
                    "productId": stack.caramel_id,
                    "quantityDelta": -(baseline + 6),
                    "reason": "Overshoot correction",
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(overshoot, "CONFLICT")
        unchanged = _position(stack.owner, stack.unit_campaign_id, stack.caramel_id)
        assert unchanged is not None
        assert unchanged["kernelPhysicalQty"] == baseline + 5
        # A correction without a reason is INVALID_INPUT — the write never
        # reaches the bounds check. (``reason`` is String! in the schema, so
        # "missing" arrives on the wire as an empty/blank string.)
        unreasoned = stack.owner.execute(
            _ADJUST,
            {
                "input": {
                    "unitCampaignId": stack.unit_campaign_id,
                    "productId": stack.caramel_id,
                    "quantityDelta": 1,
                    "reason": "",
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(unreasoned, "INVALID_INPUT")
        # A well-formed correction lands. NOTE: the sold-in-possession floor
        # is SUBSUMED by the below-zero rule on this surface — slice-3
        # mutations never raise soldInPossessionQty above 0, so "below the
        # sold-in-possession balance" cannot fire here; the domain unit tests
        # pin that branch instead.
        adjusted = expect_data(
            stack.owner.execute(
                _ADJUST,
                {
                    "input": {
                        "unitCampaignId": stack.unit_campaign_id,
                        "productId": stack.caramel_id,
                        "quantityDelta": 2,
                        "reason": "Trade surplus in",
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "adjustInventory",
        )
        assert adjusted["kernelPhysicalQty"] == baseline + 7

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_council_on_order_never_goes_negative(self, inventory_stack: _InventoryStack) -> None:
        stack = inventory_stack
        # Caramel's position exists from the receipt test above; receipt a
        # baseline only if this test somehow runs first.
        position = _position(stack.owner, stack.unit_campaign_id, stack.caramel_id)
        if position is None:
            _receipt(stack.owner, stack.unit_campaign_id, stack.caramel_id, 1, "Council baseline")
            position = _position(stack.owner, stack.unit_campaign_id, stack.caramel_id)
        assert position is not None
        on_order = int(position["councilOnOrderQty"])
        # A negative on-order result is a CONFLICT — and the position does
        # not move.
        negative = stack.owner.execute(
            _ADJUST_COUNCIL,
            {
                "input": {
                    "unitCampaignId": stack.unit_campaign_id,
                    "productId": stack.caramel_id,
                    "quantityDelta": -(on_order + 1),
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(negative, "CONFLICT")
        unchanged = _position(stack.owner, stack.unit_campaign_id, stack.caramel_id)
        assert unchanged is not None
        assert unchanged["councilOnOrderQty"] == on_order
        # A positive correction lands...
        raised = expect_data(
            stack.owner.execute(
                _ADJUST_COUNCIL,
                {
                    "input": {
                        "unitCampaignId": stack.unit_campaign_id,
                        "productId": stack.caramel_id,
                        "quantityDelta": 1,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "adjustCouncilOnOrder",
        )
        assert raised["councilOnOrderQty"] == on_order + 1
        # ...and driving it below zero again is still refused...
        dropped = stack.owner.execute(
            _ADJUST_COUNCIL,
            {
                "input": {
                    "unitCampaignId": stack.unit_campaign_id,
                    "productId": stack.caramel_id,
                    "quantityDelta": -(on_order + 2),
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(dropped, "CONFLICT")
        # ...while the positive correction can be walked back down.
        settled = expect_data(
            stack.owner.execute(
                _ADJUST_COUNCIL,
                {
                    "input": {
                        "unitCampaignId": stack.unit_campaign_id,
                        "productId": stack.caramel_id,
                        "quantityDelta": -1,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "adjustCouncilOnOrder",
        )
        assert settled["councilOnOrderQty"] == on_order

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_issue_cannot_exceed_unassigned_stock(self, inventory_stack: _InventoryStack) -> None:
        stack = inventory_stack
        # Butter's unassigned kernel balance is the ceiling for any issue.
        position = _position(stack.owner, stack.unit_campaign_id, stack.butter_id)
        if position is None:
            _receipt(stack.owner, stack.unit_campaign_id, stack.butter_id, 1, "Issue-test baseline")
            position = _position(stack.owner, stack.unit_campaign_id, stack.butter_id)
        assert position is not None
        unassigned = int(position["unassignedKernelQty"])
        custody_before = _custody(stack.owner, stack.unit_campaign_id, stack.scout_profile_id, stack.butter_id)
        # Issuing more than the unassigned balance is a CONFLICT.
        over = stack.owner.execute(
            _ISSUE,
            {
                "input": {
                    "unitCampaignId": stack.unit_campaign_id,
                    "profileId": stack.scout_profile_id,
                    "campaignId": stack.scout_campaign_id,
                    "productId": stack.butter_id,
                    "quantity": unassigned + 1,
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(over, "CONFLICT")
        # Zero partial custody: the scout holds exactly what it held before.
        custody_after = _custody(stack.owner, stack.unit_campaign_id, stack.scout_profile_id, stack.butter_id)
        assert custody_after == custody_before


# ============================================================================
# SEC-INVENTORY-CUSTODY-OCC: atomic batch receipts and issues
# ============================================================================


@pytest.mark.live_api
@security_contract("SEC-INVENTORY-CUSTODY-OCC")
class TestBatchReceiptAndIssue:
    """The multi-product receipt/issue batches are atomic, replay-guarded, and
    reject the ENTIRE batch on one bad line — no product is left touched.
    """

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_multi_product_receipt_batch_is_atomic_and_replays(self, inventory_stack: _InventoryStack) -> None:
        stack = inventory_stack
        butter_before = _position(stack.owner, stack.unit_campaign_id, stack.butter_id)
        caramel_before = _position(stack.owner, stack.unit_campaign_id, stack.caramel_id)
        butter_base = int(butter_before["kernelPhysicalQty"]) if butter_before else 0
        caramel_base = int(caramel_before["kernelPhysicalQty"]) if caramel_before else 0
        payload = {
            "input": {
                "unitCampaignId": stack.unit_campaign_id,
                "items": [
                    {"productId": stack.butter_id, "quantity": 3},
                    {"productId": stack.caramel_id, "quantity": 2},
                ],
                "reason": "Bulk drop",
                "idempotencyKey": _idem(),
            }
        }
        batch = expect_data(stack.owner.execute(_RECEIPTS_BATCH, payload), "recordInventoryReceipts")
        assert [position["productId"] for position in batch] == [stack.butter_id, stack.caramel_id]
        assert int(batch[0]["kernelPhysicalQty"]) == butter_base + 3
        assert int(batch[1]["kernelPhysicalQty"]) == caramel_base + 2
        # A replay with the same key returns the stored positions and lands nothing again.
        replay = expect_data(stack.owner.execute(_RECEIPTS_BATCH, payload), "recordInventoryReceipts")
        assert replay == batch
        after = _position(stack.owner, stack.unit_campaign_id, stack.butter_id)
        assert after is not None
        assert int(after["kernelPhysicalQty"]) == butter_base + 3
        # One bad line (quantity 0) rejects the ENTIRE batch: INVALID_INPUT, nothing moves.
        bad = stack.owner.execute(
            _RECEIPTS_BATCH,
            {
                "input": {
                    "unitCampaignId": stack.unit_campaign_id,
                    "items": [
                        {"productId": stack.butter_id, "quantity": 1},
                        {"productId": stack.caramel_id, "quantity": 0},
                    ],
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(bad, "INVALID_INPUT")
        unchanged = _position(stack.owner, stack.unit_campaign_id, stack.butter_id)
        assert unchanged is not None
        assert int(unchanged["kernelPhysicalQty"]) == butter_base + 3
        # A duplicate product line is refused too — and again nothing moves.
        dup = stack.owner.execute(
            _RECEIPTS_BATCH,
            {
                "input": {
                    "unitCampaignId": stack.unit_campaign_id,
                    "items": [
                        {"productId": stack.butter_id, "quantity": 1},
                        {"productId": stack.butter_id, "quantity": 1},
                    ],
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(dup, "INVALID_INPUT")
        final = _position(stack.owner, stack.unit_campaign_id, stack.butter_id)
        assert final is not None
        assert int(final["kernelPhysicalQty"]) == butter_base + 3

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_multi_product_issue_batch_is_atomic_and_replays(self, inventory_stack: _InventoryStack) -> None:
        stack = inventory_stack
        # Fresh stock on both products, receipted through the batch path itself.
        stock = expect_data(
            stack.owner.execute(
                _RECEIPTS_BATCH,
                {
                    "input": {
                        "unitCampaignId": stack.unit_campaign_id,
                        "items": [
                            {"productId": stack.butter_id, "quantity": 6},
                            {"productId": stack.caramel_id, "quantity": 6},
                        ],
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "recordInventoryReceipts",
        )
        butter_base = int(stock[0]["kernelPhysicalQty"])
        caramel_base = int(stock[1]["kernelPhysicalQty"])
        payload = {
            "input": {
                "unitCampaignId": stack.unit_campaign_id,
                "profileId": stack.scout_profile_id,
                "campaignId": stack.scout_campaign_id,
                "items": [
                    {"productId": stack.butter_id, "quantity": 2},
                    {"productId": stack.caramel_id, "quantity": 1},
                ],
                "reason": "Field kit",
                "idempotencyKey": _idem(),
            }
        }
        batch = expect_data(stack.owner.execute(_ISSUE_BATCH, payload), "issueStockBatchToScout")
        positions = {position["productId"]: position for position in batch["positions"]}
        custody = {balance["productId"]: balance for balance in batch["custodyBalances"]}
        assert int(positions[stack.butter_id]["kernelPhysicalQty"]) == butter_base - 2
        assert int(positions[stack.butter_id]["withScoutQty"]) == 2
        assert int(positions[stack.caramel_id]["kernelPhysicalQty"]) == caramel_base - 1
        assert int(custody[stack.butter_id]["withScoutQty"]) == 2
        assert int(custody[stack.caramel_id]["withScoutQty"]) == 1
        # Replay: same key, same result, applied exactly once.
        replay = expect_data(stack.owner.execute(_ISSUE_BATCH, payload), "issueStockBatchToScout")
        assert replay == batch
        again = _position(stack.owner, stack.unit_campaign_id, stack.butter_id)
        assert again is not None
        assert int(again["kernelPhysicalQty"]) == butter_base - 2
        # One over-balance line rejects the ENTIRE batch: CONFLICT, and the
        # well-formed butter line never lands either (no partial custody draw).
        over = stack.owner.execute(
            _ISSUE_BATCH,
            {
                "input": {
                    "unitCampaignId": stack.unit_campaign_id,
                    "profileId": stack.scout_profile_id,
                    "campaignId": stack.scout_campaign_id,
                    "items": [
                        {"productId": stack.butter_id, "quantity": 1},
                        {"productId": stack.caramel_id, "quantity": caramel_base + 1},
                    ],
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(over, "CONFLICT")
        butter_after = _position(stack.owner, stack.unit_campaign_id, stack.butter_id)
        caramel_after = _position(stack.owner, stack.unit_campaign_id, stack.caramel_id)
        assert butter_after is not None and caramel_after is not None
        assert int(butter_after["kernelPhysicalQty"]) == butter_base - 2
        assert int(caramel_after["kernelPhysicalQty"]) == caramel_base - 1


# ============================================================================
# SEC-INVENTORY-CUSTODY-OCC: scout custody
# ============================================================================


@pytest.mark.live_api
@security_contract("SEC-INVENTORY-CUSTODY-OCC")
class TestScoutCustody:
    """A multi-product Scout return is all-or-nothing, and a
    custody-consuming order draws ``min(quantity, custody)`` — never negative,
    never deducting kernel stock twice.
    """

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_multi_product_return_is_all_or_nothing(self, inventory_stack: _InventoryStack) -> None:
        stack = inventory_stack
        # Fresh stock on both products, then issue into the scout's custody.
        _receipt(stack.owner, stack.unit_campaign_id, stack.butter_id, 3, "Return-test butter")
        _receipt(stack.owner, stack.unit_campaign_id, stack.caramel_id, 2, "Return-test caramel")
        butter_kernel = int(_position(stack.owner, stack.unit_campaign_id, stack.butter_id)["kernelPhysicalQty"])
        caramel_kernel = int(_position(stack.owner, stack.unit_campaign_id, stack.caramel_id)["kernelPhysicalQty"])
        _issue(
            stack.owner,
            stack.unit_campaign_id,
            stack.scout_profile_id,
            stack.scout_campaign_id,
            stack.butter_id,
            2,
            "Issue for sale",
        )
        _issue(
            stack.owner,
            stack.unit_campaign_id,
            stack.scout_profile_id,
            stack.scout_campaign_id,
            stack.caramel_id,
            1,
            "Issue for sale",
        )
        assert (
            int(_position(stack.owner, stack.unit_campaign_id, stack.butter_id)["kernelPhysicalQty"])
            == butter_kernel - 2
        )
        assert (
            int(_position(stack.owner, stack.unit_campaign_id, stack.caramel_id)["kernelPhysicalQty"])
            == caramel_kernel - 1
        )
        butter_before = _custody(stack.owner, stack.unit_campaign_id, stack.scout_profile_id, stack.butter_id)
        caramel_before = _custody(stack.owner, stack.unit_campaign_id, stack.scout_profile_id, stack.caramel_id)
        assert butter_before is not None and caramel_before is not None
        # A batch whose caramel line exceeds its custody balance rejects the
        # ENTIRE batch: CONFLICT, and neither custody nor kernel stock moves.
        batch = stack.owner.execute(
            _RETURN,
            {
                "input": {
                    "unitCampaignId": stack.unit_campaign_id,
                    "profileId": stack.scout_profile_id,
                    "campaignId": stack.scout_campaign_id,
                    "items": [
                        {"productId": stack.butter_id, "quantity": 1},
                        {"productId": stack.caramel_id, "quantity": 5},
                    ],
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(batch, "CONFLICT")
        butter_after = _custody(stack.owner, stack.unit_campaign_id, stack.scout_profile_id, stack.butter_id)
        caramel_after = _custody(stack.owner, stack.unit_campaign_id, stack.scout_profile_id, stack.caramel_id)
        assert butter_after is not None and caramel_after is not None
        assert butter_after["withScoutQty"] == butter_before["withScoutQty"]
        assert caramel_after["withScoutQty"] == caramel_before["withScoutQty"]
        assert (
            int(_position(stack.owner, stack.unit_campaign_id, stack.butter_id)["kernelPhysicalQty"])
            == butter_kernel - 2
        )
        assert (
            int(_position(stack.owner, stack.unit_campaign_id, stack.caramel_id)["kernelPhysicalQty"])
            == caramel_kernel - 1
        )

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_custody_consuming_order_draws_min_quantity(self, inventory_stack: _InventoryStack) -> None:
        stack = inventory_stack
        # Start from a known slate: return any butter the scout still holds,
        # then receipt and issue a custody balance of exactly 4.
        custody = _custody(stack.owner, stack.unit_campaign_id, stack.scout_profile_id, stack.butter_id)
        if custody is not None and int(custody["withScoutQty"]) > 0:
            expect_data(
                stack.owner.execute(
                    _RETURN,
                    {
                        "input": {
                            "unitCampaignId": stack.unit_campaign_id,
                            "profileId": stack.scout_profile_id,
                            "campaignId": stack.scout_campaign_id,
                            "items": [{"productId": stack.butter_id, "quantity": int(custody["withScoutQty"])}],
                            "idempotencyKey": _idem(),
                        }
                    },
                ),
                "returnStockFromScout",
            )
        kernel_before = int(_position(stack.owner, stack.unit_campaign_id, stack.butter_id)["kernelPhysicalQty"])
        _receipt(stack.owner, stack.unit_campaign_id, stack.butter_id, 10, "Custody-test stock")
        issued = _issue(
            stack.owner,
            stack.unit_campaign_id,
            stack.scout_profile_id,
            stack.scout_campaign_id,
            stack.butter_id,
            4,
            "Custody-test issue",
        )
        assert int(issued["withScoutQty"]) == 4
        # A CONSUME_SCOUT_CUSTODY order of 3 draws min(3, 4) = 3 from the
        # scout's custody: fulfilled 3, custody 1, and kernel stock untouched.
        first_order = expect_data(
            stack.contributor.execute(
                _CREATE_ORDER,
                {
                    "input": {
                        "profileId": stack.scout_profile_id,
                        "campaignId": stack.scout_campaign_id,
                        "customerName": "Custody Buyer",
                        "orderDate": _order_date(),
                        "paymentMethod": "Cash",
                        "lineItems": [{"productId": stack.butter_id, "quantity": 3}],
                        "fulfillmentMode": "CONSUME_SCOUT_CUSTODY",
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "createOrder",
        )
        assert int(first_order["lineItems"][0]["fulfilledQuantity"]) == 3
        custody_after_first = _custody(stack.owner, stack.unit_campaign_id, stack.scout_profile_id, stack.butter_id)
        assert custody_after_first is not None
        assert int(custody_after_first["withScoutQty"]) == 1
        assert (
            int(_position(stack.owner, stack.unit_campaign_id, stack.butter_id)["kernelPhysicalQty"])
            == kernel_before + 6
        )
        # A second order of 6 exceeds the remaining custody: the draw is
        # min(6, 1) = 1 — custody never goes negative, kernel stock is never
        # deducted a second time.
        second_order = expect_data(
            stack.contributor.execute(
                _CREATE_ORDER,
                {
                    "input": {
                        "profileId": stack.scout_profile_id,
                        "campaignId": stack.scout_campaign_id,
                        "customerName": "Custody Buyer Two",
                        "orderDate": _order_date(),
                        "paymentMethod": "Cash",
                        "lineItems": [{"productId": stack.butter_id, "quantity": 6}],
                        "fulfillmentMode": "CONSUME_SCOUT_CUSTODY",
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "createOrder",
        )
        assert int(second_order["lineItems"][0]["fulfilledQuantity"]) == 1
        custody_after_second = _custody(stack.owner, stack.unit_campaign_id, stack.scout_profile_id, stack.butter_id)
        assert custody_after_second is not None
        assert int(custody_after_second["withScoutQty"]) == 0
        assert (
            int(_position(stack.owner, stack.unit_campaign_id, stack.butter_id)["kernelPhysicalQty"])
            == kernel_before + 6
        )


# ============================================================================
# SEC-INVENTORY-CUSTODY-OCC: order integrity under the unit view
# ============================================================================


@pytest.mark.live_api
@security_contract("SEC-INVENTORY-CUSTODY-OCC")
class TestOrderIntegrity:
    """Fulfilled lines keep their identity under updates, unit-linked or
    fulfilled orders refuse deletion (they are the inventory audit trail),
    and the unit order view is strictly PII-redacted.
    """

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_fulfilled_lines_keep_identity_and_orders_refuse_deletion(self, inventory_stack: _InventoryStack) -> None:
        stack = inventory_stack
        # Ensure at least 2 unassigned butter for the fulfillment below.
        position = _position(stack.owner, stack.unit_campaign_id, stack.butter_id)
        if position is None or int(position["unassignedKernelQty"]) < 2:
            _receipt(stack.owner, stack.unit_campaign_id, stack.butter_id, 5, "Update-test stock")
            position = _position(stack.owner, stack.unit_campaign_id, stack.butter_id)
        assert position is not None
        kernel_before = int(position["kernelPhysicalQty"])
        order_id, line_item_id, fulfillment_version = _create_order(
            stack.contributor, stack.scout_profile_id, stack.scout_campaign_id, stack.butter_id, 2
        )
        # Fulfill the whole line so its identity is pinned.
        fulfilled = expect_data(
            stack.owner.execute(
                _FULFILL,
                {
                    "input": {
                        "unitCampaignId": stack.unit_campaign_id,
                        "orderId": order_id,
                        "lineItemId": line_item_id,
                        "quantity": 2,
                        "source": "KERNEL_STOCK",
                        "expectedFulfillmentVersion": fulfillment_version,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "fulfillIndividualOrderLine",
        )
        assert int(fulfilled["lineItems"][0]["fulfilledQuantity"]) == 2
        assert (
            int(_position(stack.owner, stack.unit_campaign_id, stack.butter_id)["kernelPhysicalQty"])
            == kernel_before - 2
        )
        # An update that drops the quantity below the fulfilled amount is a
        # CONFLICT — the fulfilled line cannot be shrunk under its own history.
        below = stack.contributor.execute(
            _UPDATE_ORDER,
            {
                "input": {
                    "orderId": order_id,
                    "lineItems": [{"lineItemId": line_item_id, "productId": stack.butter_id, "quantity": 1}],
                }
            },
        )
        _expect_error(below, "CONFLICT")
        # A well-formed update preserves the line's identity AND its fulfilled
        # quantity — fulfillments keep addressing the same line.
        updated = expect_data(
            stack.contributor.execute(
                _UPDATE_ORDER,
                {
                    "input": {
                        "orderId": order_id,
                        "lineItems": [{"lineItemId": line_item_id, "productId": stack.butter_id, "quantity": 3}],
                    }
                },
            ),
            "updateOrder",
        )
        assert updated["lineItems"][0]["lineItemId"] == line_item_id
        assert int(updated["lineItems"][0]["fulfilledQuantity"]) == 2
        # A fulfilled, unit-linked order refuses deletion outright.
        deleted = stack.contributor.execute(_DELETE_ORDER, {"orderId": order_id})
        _expect_error(deleted, "CONFLICT")

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_unit_order_view_is_pii_redacted(self, inventory_stack: _InventoryStack) -> None:
        stack = inventory_stack
        # An order carrying every buyer-facing PII field the schema allows.
        order = expect_data(
            stack.contributor.execute(
                _CREATE_ORDER,
                {
                    "input": {
                        "profileId": stack.scout_profile_id,
                        "campaignId": stack.scout_campaign_id,
                        "customerName": "Private Buyer",
                        "customerPhone": "5551234567",
                        "customerAddress": {
                            "street": "123 Main St",
                            "city": "Springfield",
                            "state": "IL",
                            "zipCode": "62701",
                        },
                        "paymentMethod": "Cash",
                        "notes": "Gift for the troop; call before delivery",
                        "orderDate": _order_date(),
                        "lineItems": [{"productId": stack.butter_id, "quantity": 1}],
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "createOrder",
        )
        # The unit admin sees WHAT was ordered and its fulfillment state —
        # and the seller's name — but never WHO bought it or HOW it was paid.
        result = stack.owner.execute(_UNIT_SCOUT_CAMPAIGN_ORDERS, {"unitCampaignId": stack.unit_campaign_id})
        orders = expect_data(result, "unitScoutCampaignOrders")
        matching = [item for item in orders["items"] if item["orderId"] == order["orderId"]]
        assert matching, f"the unit order view did not surface the order: {orders!r}"
        assert matching[0]["sellerName"] == stack.scout_name
        # The recursive raw-JSON scan: no buyer-facing key at any depth.
        keys = _all_json_keys(json.loads(result.raw_body))
        leaked = keys & _FORBIDDEN_PII_KEYS
        assert not leaked, f"the unit order view leaked buyer PII keys: {sorted(leaked)}"
        # A caller with no grant is denied the view outright.
        denied = stack.readonly.execute(_UNIT_SCOUT_CAMPAIGN_ORDERS, {"unitCampaignId": stack.unit_campaign_id})
        expect_denied(denied, ["NOT_FOUND", "FORBIDDEN"])


# ============================================================================
# SEC-INVENTORY-CUSTODY-OCC: fulfillment lifecycle
# ============================================================================


@pytest.mark.live_api
@security_contract("SEC-INVENTORY-CUSTODY-OCC")
class TestFulfillmentLifecycle:
    """A fulfillment admits at most one reversal (kernel stock restored only
    for ``KERNEL_STOCK`` sources), a stale ``expectedFulfillmentVersion`` is
    refused with CONFLICT, a concurrent fulfillment race yields exactly one
    winner and one CONFLICT with no over-fulfillment, and every ledger move
    records its actor, reason, and deltas in the movement history.
    """

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_fulfillment_sources_and_optimistic_locking(self, inventory_stack: _InventoryStack) -> None:
        stack = inventory_stack
        # Ensure unassigned kernel stock on both products for the two lines.
        butter = _position(stack.owner, stack.unit_campaign_id, stack.butter_id)
        if butter is None or int(butter["unassignedKernelQty"]) < 1:
            _receipt(stack.owner, stack.unit_campaign_id, stack.butter_id, 3, "Source-test stock")
            butter = _position(stack.owner, stack.unit_campaign_id, stack.butter_id)
        caramel = _position(stack.owner, stack.unit_campaign_id, stack.caramel_id)
        if caramel is None or int(caramel["unassignedKernelQty"]) < 1:
            _receipt(stack.owner, stack.unit_campaign_id, stack.caramel_id, 1, "Source-test stock")
            caramel = _position(stack.owner, stack.unit_campaign_id, stack.caramel_id)
        assert butter is not None and caramel is not None
        kernel_butter_before = int(butter["kernelPhysicalQty"])
        kernel_caramel_before = int(caramel["kernelPhysicalQty"])
        # Council on-order stock for the COUNCIL_DIRECT line below.
        expect_data(
            stack.owner.execute(
                _ADJUST_COUNCIL,
                {
                    "input": {
                        "unitCampaignId": stack.unit_campaign_id,
                        "productId": stack.caramel_id,
                        "quantityDelta": 2,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "adjustCouncilOnOrder",
        )
        # One order, two lines — one product per fulfillment source.
        order = expect_data(
            stack.contributor.execute(
                _CREATE_ORDER,
                {
                    "input": {
                        "profileId": stack.scout_profile_id,
                        "campaignId": stack.scout_campaign_id,
                        "customerName": "Source Buyer",
                        "orderDate": _order_date(),
                        "paymentMethod": "Cash",
                        "lineItems": [
                            {"productId": stack.butter_id, "quantity": 2},
                            {"productId": stack.caramel_id, "quantity": 1},
                        ],
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "createOrder",
        )
        order_id = str(order["orderId"])
        line_ids = {item["productId"]: str(item["lineItemId"]) for item in order["lineItems"]}
        version = int(order.get("fulfillmentVersion") or 0)
        # KERNEL_STOCK draws from the unassigned kernel balance...
        kernel_hit = expect_data(
            stack.owner.execute(
                _FULFILL,
                {
                    "input": {
                        "unitCampaignId": stack.unit_campaign_id,
                        "orderId": order_id,
                        "lineItemId": line_ids[stack.butter_id],
                        "quantity": 1,
                        "source": "KERNEL_STOCK",
                        "expectedFulfillmentVersion": version,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "fulfillIndividualOrderLine",
        )
        butter_line = [item for item in kernel_hit["lineItems"] if item["lineItemId"] == line_ids[stack.butter_id]][0]
        assert int(butter_line["fulfilledQuantity"]) == 1
        assert (
            int(_position(stack.owner, stack.unit_campaign_id, stack.butter_id)["kernelPhysicalQty"])
            == kernel_butter_before - 1
        )
        # ...while a STALE expectedFulfillmentVersion is refused with CONFLICT.
        stale = stack.owner.execute(
            _FULFILL,
            {
                "input": {
                    "unitCampaignId": stack.unit_campaign_id,
                    "orderId": order_id,
                    "lineItemId": line_ids[stack.caramel_id],
                    "quantity": 1,
                    "source": "KERNEL_STOCK",
                    "expectedFulfillmentVersion": version,
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(stale, "CONFLICT")
        # COUNCIL_DIRECT draws from the council on-order balance — kernel
        # stock is untouched.
        council_hit = expect_data(
            stack.owner.execute(
                _FULFILL,
                {
                    "input": {
                        "unitCampaignId": stack.unit_campaign_id,
                        "orderId": order_id,
                        "lineItemId": line_ids[stack.caramel_id],
                        "quantity": 1,
                        "source": "COUNCIL_DIRECT",
                        "expectedFulfillmentVersion": int(kernel_hit["fulfillmentVersion"]),
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "fulfillIndividualOrderLine",
        )
        caramel_line = [item for item in council_hit["lineItems"] if item["lineItemId"] == line_ids[stack.caramel_id]][
            0
        ]
        assert int(caramel_line["fulfilledQuantity"]) == 1
        assert (
            int(_position(stack.owner, stack.unit_campaign_id, stack.caramel_id)["kernelPhysicalQty"])
            == kernel_caramel_before
        )
        # SCOUT_CUSTODY is not a manual fulfillment source: INVALID_INPUT.
        custody_source = stack.owner.execute(
            _FULFILL,
            {
                "input": {
                    "unitCampaignId": stack.unit_campaign_id,
                    "orderId": order_id,
                    "lineItemId": line_ids[stack.butter_id],
                    "quantity": 1,
                    "source": "SCOUT_CUSTODY",
                    "expectedFulfillmentVersion": int(council_hit["fulfillmentVersion"]),
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(custody_source, "INVALID_INPUT")

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_fulfillment_reversal_is_once_and_kernel_restored(self, inventory_stack: _InventoryStack) -> None:
        stack = inventory_stack
        # Ensure butter stock for the fulfillment/reversal cycle.
        butter = _position(stack.owner, stack.unit_campaign_id, stack.butter_id)
        if butter is None or int(butter["unassignedKernelQty"]) < 1:
            _receipt(stack.owner, stack.unit_campaign_id, stack.butter_id, 3, "Reversal-test stock")
            butter = _position(stack.owner, stack.unit_campaign_id, stack.butter_id)
        assert butter is not None
        kernel_before = int(butter["kernelPhysicalQty"])
        order_id, line_item_id, version = _create_order(
            stack.contributor, stack.scout_profile_id, stack.scout_campaign_id, stack.butter_id, 1
        )
        fulfilled = expect_data(
            stack.owner.execute(
                _FULFILL,
                {
                    "input": {
                        "unitCampaignId": stack.unit_campaign_id,
                        "orderId": order_id,
                        "lineItemId": line_item_id,
                        "quantity": 1,
                        "source": "KERNEL_STOCK",
                        "expectedFulfillmentVersion": version,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "fulfillIndividualOrderLine",
        )
        assert int(fulfilled["lineItems"][0]["fulfilledQuantity"]) == 1
        assert (
            int(_position(stack.owner, stack.unit_campaign_id, stack.butter_id)["kernelPhysicalQty"])
            == kernel_before - 1
        )
        fulfillment_id = str(fulfilled["fulfillments"][0]["fulfillmentId"])
        # One reversal with a reason: kernel stock is restored and the line
        # is un-fulfilled.
        reversed = expect_data(
            stack.owner.execute(
                _REVERSE,
                {
                    "input": {
                        "unitCampaignId": stack.unit_campaign_id,
                        "orderId": order_id,
                        "fulfillmentId": fulfillment_id,
                        "reason": "Wrong bag issued",
                        "expectedFulfillmentVersion": int(fulfilled["fulfillmentVersion"]),
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "reverseIndividualOrderFulfillment",
        )
        assert int(reversed["lineItems"][0]["fulfilledQuantity"]) == 0
        assert (
            int(_position(stack.owner, stack.unit_campaign_id, stack.butter_id)["kernelPhysicalQty"]) == kernel_before
        )
        # A second reversal of the same fulfillment is a CONFLICT: at most
        # one reversal per fulfillment.
        again = stack.owner.execute(
            _REVERSE,
            {
                "input": {
                    "unitCampaignId": stack.unit_campaign_id,
                    "orderId": order_id,
                    "fulfillmentId": fulfillment_id,
                    "reason": "Second attempt",
                    "expectedFulfillmentVersion": int(reversed["fulfillmentVersion"]),
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(again, "CONFLICT")
        # A reversal WITHOUT a reason is INVALID_INPUT — pinned on a
        # fulfillment that has not yet been reversed, so the reason check is
        # the last gate the request actually reaches.
        second_order_id, second_line_id, second_version = _create_order(
            stack.contributor, stack.scout_profile_id, stack.scout_campaign_id, stack.butter_id, 1
        )
        second_fulfilled = expect_data(
            stack.owner.execute(
                _FULFILL,
                {
                    "input": {
                        "unitCampaignId": stack.unit_campaign_id,
                        "orderId": second_order_id,
                        "lineItemId": second_line_id,
                        "quantity": 1,
                        "source": "KERNEL_STOCK",
                        "expectedFulfillmentVersion": second_version,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "fulfillIndividualOrderLine",
        )
        second_fulfillment_id = str(second_fulfilled["fulfillments"][0]["fulfillmentId"])
        unreasoned = stack.owner.execute(
            _REVERSE,
            {
                "input": {
                    "unitCampaignId": stack.unit_campaign_id,
                    "orderId": second_order_id,
                    "fulfillmentId": second_fulfillment_id,
                    "reason": "",
                    "expectedFulfillmentVersion": int(second_fulfilled["fulfillmentVersion"]),
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(unreasoned, "INVALID_INPUT")
        # Kernel stock is restored ONLY for KERNEL_STOCK: a COUNCIL_DIRECT
        # fulfillment reversal leaves kernel stock exactly where it is.
        expect_data(
            stack.owner.execute(
                _ADJUST_COUNCIL,
                {
                    "input": {
                        "unitCampaignId": stack.unit_campaign_id,
                        "productId": stack.caramel_id,
                        "quantityDelta": 2,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "adjustCouncilOnOrder",
        )
        kernel_caramel_before = int(
            _position(stack.owner, stack.unit_campaign_id, stack.caramel_id)["kernelPhysicalQty"]
        )
        council_order_id, council_line_id, council_version = _create_order(
            stack.contributor, stack.scout_profile_id, stack.scout_campaign_id, stack.caramel_id, 1
        )
        council_fulfilled = expect_data(
            stack.owner.execute(
                _FULFILL,
                {
                    "input": {
                        "unitCampaignId": stack.unit_campaign_id,
                        "orderId": council_order_id,
                        "lineItemId": council_line_id,
                        "quantity": 1,
                        "source": "COUNCIL_DIRECT",
                        "expectedFulfillmentVersion": council_version,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "fulfillIndividualOrderLine",
        )
        council_fulfillment_id = str(council_fulfilled["fulfillments"][0]["fulfillmentId"])
        council_reversed = expect_data(
            stack.owner.execute(
                _REVERSE,
                {
                    "input": {
                        "unitCampaignId": stack.unit_campaign_id,
                        "orderId": council_order_id,
                        "fulfillmentId": council_fulfillment_id,
                        "reason": "Council correction",
                        "expectedFulfillmentVersion": int(council_fulfilled["fulfillmentVersion"]),
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "reverseIndividualOrderFulfillment",
        )
        assert int(council_reversed["lineItems"][0]["fulfilledQuantity"]) == 0
        assert (
            int(_position(stack.owner, stack.unit_campaign_id, stack.caramel_id)["kernelPhysicalQty"])
            == kernel_caramel_before
        )

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_concurrent_fulfillment_race_has_one_winner(self, inventory_stack: _InventoryStack) -> None:
        stack = inventory_stack
        # Ensure butter stock for the contested fulfillment.
        butter = _position(stack.owner, stack.unit_campaign_id, stack.butter_id)
        if butter is None or int(butter["unassignedKernelQty"]) < 1:
            _receipt(stack.owner, stack.unit_campaign_id, stack.butter_id, 3, "Race-test stock")
            butter = _position(stack.owner, stack.unit_campaign_id, stack.butter_id)
        assert butter is not None
        kernel_before = int(butter["kernelPhysicalQty"])
        order_id, line_item_id, version = _create_order(
            stack.contributor, stack.scout_profile_id, stack.scout_campaign_id, stack.butter_id, 1
        )
        # Two threads race the SAME expectedFulfillmentVersion with DIFFERENT
        # idempotency keys (a shared key would be an idempotent replay, not a
        # lock race). The barrier widens the race window to its worst case.
        barrier = threading.Barrier(2)

        def _contend() -> GraphQLResult:
            barrier.wait()
            return stack.owner.execute(
                _FULFILL,
                {
                    "input": {
                        "unitCampaignId": stack.unit_campaign_id,
                        "orderId": order_id,
                        "lineItemId": line_item_id,
                        "quantity": 1,
                        "source": "KERNEL_STOCK",
                        "expectedFulfillmentVersion": version,
                        "idempotencyKey": _idem(),
                    }
                },
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [future.result() for future in [pool.submit(_contend) for _ in range(2)]]
        winners = [result for result in results if result.is_ok]
        losers = [result for result in results if not result.is_ok]
        assert len(winners) == 1, f"expected exactly one winner, got {len(winners)}: {results!r}"
        assert len(losers) == 1, f"expected exactly one loser, got {len(losers)}"
        # The loser is refused by the optimistic lock, not by stock exhaustion.
        tokens = losers[0].error_codes
        assert any(kind in token.lower() for token in tokens for kind in ("conflict", "resource_busy")), (
            f"loser tokens {tokens!r}"
        )
        # No over-fulfillment: the line is fulfilled exactly once and kernel
        # stock moves exactly once.
        final = expect_data(
            stack.owner.execute(_UNIT_SCOUT_CAMPAIGN_ORDERS, {"unitCampaignId": stack.unit_campaign_id}),
            "unitScoutCampaignOrders",
        )
        item = [entry for entry in final["items"] if entry["orderId"] == order_id][0]
        assert int(item["lineItems"][0]["fulfilledQuantity"]) == 1
        assert (
            int(_position(stack.owner, stack.unit_campaign_id, stack.butter_id)["kernelPhysicalQty"])
            == kernel_before - 1
        )

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_movement_history_records_actors_and_reasons(self, inventory_stack: _InventoryStack) -> None:
        stack = inventory_stack
        # Every RECEIPT movement carries the recording account, a timestamp,
        # and a positive physical delta.
        receipts = expect_data(
            stack.owner.execute(
                _INVENTORY_MOVEMENTS,
                {"unitCampaignId": stack.unit_campaign_id, "movementType": "RECEIPT", "limit": 100},
            ),
            "inventoryMovements",
        )
        assert receipts["items"], "no RECEIPT movements recorded on the ledger"
        for movement in receipts["items"]:
            assert movement["movementType"] == "RECEIPT"
            assert movement["actorAccountId"]
            assert movement["occurredAt"]
            assert int(movement["physicalDelta"]) >= 1
        # Our own receipt is findable by product, carrying the recorded reason.
        caramel_receipts = [
            movement
            for movement in receipts["items"]
            if movement["productId"] == stack.caramel_id and movement["reason"] == "Opening receipt"
        ]
        assert caramel_receipts, "the opening receipt is missing from the movement history"
        assert int(caramel_receipts[0]["physicalDelta"]) == 5
        # ADJUSTMENT movements are always explained and attributed: the
        # correction reason and the recording account ride along.
        adjustments = expect_data(
            stack.owner.execute(
                _INVENTORY_MOVEMENTS,
                {"unitCampaignId": stack.unit_campaign_id, "movementType": "ADJUSTMENT", "limit": 100},
            ),
            "inventoryMovements",
        )
        assert adjustments["items"], "no ADJUSTMENT movements recorded"
        for movement in adjustments["items"]:
            assert movement["reason"], "an unexplained adjustment reached the ledger"
            assert movement["actorAccountId"] in {stack.owner.account_id, stack.owner.sub}
        # SCOUT_ISSUE movements are scout-keyed: the profile rides along and
        # the custody delta is positive.
        issues = expect_data(
            stack.owner.execute(
                _INVENTORY_MOVEMENTS,
                {"unitCampaignId": stack.unit_campaign_id, "movementType": "SCOUT_ISSUE", "limit": 100},
            ),
            "inventoryMovements",
        )
        assert issues["items"], "no SCOUT_ISSUE movements recorded"
        for movement in issues["items"]:
            assert movement["profileId"] == stack.scout_profile_id
            assert int(movement["custodyDelta"]) >= 1
        # The connection shape carries the pagination token field (null on
        # the last page).
        assert "nextToken" in receipts
