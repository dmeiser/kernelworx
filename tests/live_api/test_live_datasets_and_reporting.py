"""Live-API security contracts for the Slice 6A reporting datasets.

Three focused tests pin the three new dataset queries — and, for the third,
the public-order write path that feeds them — against the deployed stack:

* ``unitCampaignDataset`` / ``unitCampaignOrderLines`` (SEC-UNIT-TENANT-ISOLATION,
  SEC-INVENTORY-CUSTODY-OCC): the unit-admin bundle is grant-bound — anonymous,
  API-key, and contributor/readonly callers without a grant are denied both
  queries — and every snapshot field of the bundle (roster, inventory, custody,
  events, allocations, signups, sales, finalizations, credit summaries) matches
  the numbers the write path produced. The order-line page is strictly
  PII-redacted (no buyer identity, payment, or note key anywhere), paginates
  one order row per page until the token runs out, and a cursor minted for one
  unit campaign is refused (INVALID_INPUT) when replayed against another.
* ``scoutCampaignDataset`` (SEC-PARTICIPANT-PROJECTION, SEC-PROFILE-AUTHZ): the
  participant-safe view is owner-or-READ-share bound — anonymous, API-key, and
  unshared callers are denied — and for a joined campaign it projects only the
  caller's own custody, commitments, credits, and pending allocations with exact
  payout numerics; a recursive key scan of the raw payload proves no actor id,
  buyer PII, cash or pool field, ledger quantity, or sibling scout's profile id
  ever appears. A campaign that never joined reports the empty view.
* ``publicCreateOrder`` on a Unit-Campaign-joined scout campaign
  (SEC-PUBLIC-ORDERS, SEC-UNIT-TENANT-ISOLATION, SEC-INVENTORY-CUSTODY-OCC):
  an anonymous API-key buyer's order lands as a unit-linked order — the
  receipt carries integer cents, the PII-redacted ``unitScoutCampaignOrders``
  view and the ``unitCampaignOrderLines`` page surface it with exact numerics,
  and the campaign's ``unitCampaignInventory`` position folds the order's
  unfulfilled gap into ``unfulfilledIndividualQty`` (0 before, 2 after).

Contract-first posture: the Slice 6A handlers are in flight, so the oracles are
encoded from the committed schema and the pure domain rules (the money.py
floor-split payout, the show_and_sell_sales cash reconciliation, and the
inventory position math) — the same numbers the domain unit tests assert.
Past-window and active-window events cannot take slots or signups through
GraphQL (those writes require SCHEDULED), so credit events seed their
slot/signup rows directly in DynamoDB and confirm work through the real
mutation (ENDED/ACTIVE allow it).

Teardown is zero-Scan: every tracked partition is swept with base-table Query +
DeleteItem, then the scout profiles and the catalog go through GraphQL.
Failures warn, or hard-fail under ``LIVE_API_FAIL_ON_CLEANUP_ERROR=1``.
"""

from __future__ import annotations

import json
import os
import time
import uuid
import warnings
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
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

# The contracts this module covers, one pair per test below.
_UNIT_CONTRACTS = ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC")
_SCOUT_CONTRACTS = ("SEC-PARTICIPANT-PROJECTION", "SEC-PROFILE-AUTHZ")

# The denial vocabulary: a caller without a grant is refused at the unit-admin
# gate with NOT_FOUND ("Unit not found"); FORBIDDEN/UNAUTHORIZED are the
# hardened stack's equally valid refusals, and the unauthenticated postures
# (anonymous, API key) answer UNAUTHORIZED before the handler runs.
_DENIED_CODES = frozenset({"NOT_FOUND", "FORBIDDEN", "UNAUTHORIZED"})

# GSI-lag polling: the roster's scoutCampaignCatalogId and the order-line GSI
# stamp project eventually, so reads that race them poll instead of asserting.
_GSI_ATTEMPTS = 30
_GSI_DELAY_SECONDS = 1.0

# Catalog prices in cents for the numerical oracles.
_CARAMEL_PRICE_CENTS = 3000
_BUTTER_PRICE_CENTS = 2000

# The canonical UTC instant formats the domain timestamps and order dates use.
_UTC_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"
_ORDER_DATE_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

# The order-line walk safety cap: two orders at limit=1 converge in two pages;
# a walk that never converges fails loudly instead of looping.
_MAX_WALK_PAGES = 10

# Buyer PII keys the PII-redacted order-line page must never carry, at any depth.
_FORBIDDEN_ORDER_KEYS = frozenset(
    {"customerName", "customerPhone", "customerEmail", "customerAddress", "paymentMethod", "notes"}
)

# Every key the participant-safe scout dataset must never carry, at any depth:
# actor ids, finalization ids, buyer PII, cash/pool numerics, ledger quantities,
# and the admin-only sales/signups/finalizations/we-owe lists.
_FORBIDDEN_SCOUT_KEYS = frozenset(
    {
        "actorAccountId",
        "approvedByAccountId",
        "confirmedByAccountId",
        "enteredByAccountId",
        "editedByAccountId",
        "joinedByAccountId",
        "removedByAccountId",
        "signedUpByAccountId",
        "suspendedByAccountId",
        "voidedByAccountId",
        "finalizationId",
        "approvedFinalizationId",
        "latestFinalizationId",
        "previousFinalizationId",
        "otherDetails",
        "buyerName",
        "buyerPhone",
        "buyerEmail",
        "customerName",
        "customerPhone",
        "customerEmail",
        "customerAddress",
        "wholePoolCents",
        "calculatedExpectedCashCents",
        "actualCashCents",
        "discrepancyCents",
        "kernelPhysicalQty",
        "soldInPossessionQty",
        "sellableKernelQty",
        "assignedOpenQty",
        "unassignedKernelQty",
        "councilOnOrderQty",
        "roundingDraft",
        "sales",
        "weOweObligations",
        "finalizations",
        "signups",
    }
)

# ---------------------------------------------------------------------------
# Stack-setup documents (unit, catalog, unit campaign, scout profile/campaign)
# ---------------------------------------------------------------------------

_CREATE_UNIT = """mutation CreateUnit($input: CreateUnitInput!) {
  createUnit(input: $input) {
    unitId
    unitNumber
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

_SHARE_PROFILE = """mutation ShareProfileDirect($input: ShareProfileDirectInput!) {
  shareProfileDirect(input: $input) {
    profileId
    targetAccountId
    permissions
  }
}"""

# ---------------------------------------------------------------------------
# Write-path documents (inventory, orders, events, sales, finalization)
# ---------------------------------------------------------------------------

_RECEIPT = """mutation RecordInventoryReceipt($input: RecordInventoryReceiptInput!) {
  recordInventoryReceipt(input: $input) {
    productId
    kernelPhysicalQty
    soldInPossessionQty
    sellableKernelQty
    unassignedKernelQty
  }
}"""

_ISSUE_STOCK = """mutation IssueStockToScout($input: IssueStockToScoutInput!) {
  issueStockToScout(input: $input) {
    productId
    withScoutQty
    version
  }
}"""

_CREATE_ORDER = """mutation CreateOrder($input: CreateOrderInput!) {
  createOrder(input: $input) {
    orderId
    totalAmountCents
    lineItems {
      productId
      quantity
      pricePerUnitCents
      subtotalCents
    }
  }
}"""

_CREATE_SHOW_AND_SELL = """mutation CreateShowAndSell($input: CreateShowAndSellInput!) {
  createShowAndSell(input: $input) {
    showAndSellId
    status
    effectiveStatus
    version
    startAt
    endAt
  }
}"""

_ASSIGN_INVENTORY = """mutation AssignShowAndSellInventory($input: AssignShowAndSellInventoryInput!) {
  assignShowAndSellInventory(input: $input) {
    allocations {
      productId
      allocatedQty
      remainingQty
      status
    }
  }
}"""

_CONFIRM_WORK = """mutation ConfirmShowAndSellWork($input: ConfirmShowAndSellWorkInput!) {
  confirmShowAndSellWork(input: $input) {
    profileId
    actualMinutes
  }
}"""

_CREATE_SALE = """mutation CreateShowAndSellSale($input: CreateShowAndSellSaleInput!) {
  createShowAndSellSale(input: $input) {
    saleId
    buyerName
    buyerPhone
    buyerEmail
    paymentMethodSnapshot {
      methodCode
      otherDetails
    }
    lineItems {
      productId
      immediateQty
      weOweQty
      subtotalCents
    }
    totalCents
    status
    revision
  }
}"""

_FINALIZE = """mutation FinalizeShowAndSell($input: FinalizeShowAndSellInput!) {
  finalizeShowAndSell(input: $input) {
    finalization {
      finalizationId
      status
      wholePoolCents
      cash {
        calculatedExpectedCashCents
        actualCashCents
        discrepancyCents
      }
      saleCount
      totalConfirmedMinutes
      credits {
        profileId
        actualMinutes
        totalCreditCents
      }
    }
  }
}"""

# The event row plus its finalization preview: every write re-reads the event
# version from here, and the preview's expected returns feed the finalize echo.
_EVENT_STATE = """query ShowAndSellState($showAndSellId: ID!) {
  showAndSellDataset(showAndSellId: $showAndSellId) {
    event {
      showAndSellId
      status
      effectiveStatus
      version
      startAt
      endAt
    }
    finalizationPreview {
      wholePoolCents
      calculatedExpectedCashCents
      unassignedCents
      expectedReturns {
        productId
        productName
        expectedReturnQty
      }
    }
  }
}"""

# ---------------------------------------------------------------------------
# Slice 6A dataset query documents
# ---------------------------------------------------------------------------

_UNIT_DATASET = """query UnitCampaignDataset($unitCampaignId: ID!) {
  unitCampaignDataset(unitCampaignId: $unitCampaignId) {
    unitId
    unitDisplayName
    unitType
    unitNumber
    city
    state
    unitTimezone
    splitDefault
    councilNeedBasis
    unitCampaignId
    campaignName
    campaignYear
    isActive
    catalogId
    catalogName
    catalogProducts {
      productId
      productName
      priceCents
    }
    roster {
      profileId
      campaignId
      sellerName
      scoutCampaignCatalogId
      status
      joinedAt
      removedAt
    }
    inventoryPositions {
      productId
      kernelPhysicalQty
      soldInPossessionQty
      sellableKernelQty
      assignedOpenQty
      unassignedKernelQty
      withScoutQty
    }
    custodyBalances {
      profileId
      campaignId
      productId
      withScoutQty
    }
    events {
      showAndSellId
      status
      effectiveStatus
      startAt
      endAt
    }
    allocations {
      productId
      allocatedQty
      soldQty
      releasedQty
      remainingQty
      status
    }
    signups {
      profileId
      slotId
      status
      actualMinutes
    }
    sales {
      saleId
      buyerName
      buyerPhone
      buyerEmail
      paymentMethodSnapshot {
        methodCode
      }
      lineItems {
        productId
        immediateQty
        subtotalCents
      }
      totalCents
    }
    finalizations {
      finalizationId
      status
      wholePoolCents
      cash {
        calculatedExpectedCashCents
        actualCashCents
        discrepancyCents
      }
      saleCount
      totalConfirmedMinutes
      credits {
        profileId
        actualMinutes
        totalCreditCents
      }
    }
    weOweObligations {
      weOweId
    }
    creditSummaries {
      profileId
      approvedAmountCents
      entries {
        showAndSellId
        finalizationId
        amountCents
        actualMinutes
      }
    }
    snapshotAt
  }
}"""

_ORDER_LINES = """query UnitCampaignOrderLines($unitCampaignId: ID!, $limit: Int, $nextToken: String) {
  unitCampaignOrderLines(unitCampaignId: $unitCampaignId, limit: $limit, nextToken: $nextToken) {
    items {
      orderId
      lineItemId
      profileId
      campaignId
      sellerName
      orderDate
      productId
      productName
      quantity
      fulfilledQuantity
      pricePerUnitCents
      subtotalCents
    }
    nextToken
  }
}"""

_SCOUT_DATASET = """query ScoutCampaignDataset($campaignId: ID!) {
  scoutCampaignDataset(campaignId: $campaignId) {
    profileId
    sellerName
    campaignId
    campaignName
    campaignYear
    isJoinedToUnitCampaign
    unitId
    unitDisplayName
    unitTimezone
    unitCampaignId
    unitCampaignName
    custodyScopes {
      productId
      productName
      withScoutQty
    }
    opportunities {
      showAndSellId
      unitDisplayName
      unitTimezone
      campaignName
      locationName
      effectiveStatus
      slots {
        slotId
        label
      }
      mySignups {
        status
        actualMinutes
      }
    }
    commitments {
      showAndSellId
      slotId
      slotLabel
      locationName
      unitDisplayName
      unitTimezone
      startAt
      endAt
      actualMinutes
      status
    }
    approvedCredits {
      showAndSellId
      locationName
      startAt
      endAt
      amountCents
      actualMinutes
    }
    approvedCreditTotalCents
    pendingAllocations {
      showAndSellId
      locationName
      startAt
      endAt
      effectiveStatus
      actualMinutes
    }
    snapshotAt
  }
}"""

# ---------------------------------------------------------------------------
# Public-order surface documents (the unit-linked public write path)
# ---------------------------------------------------------------------------

# The settings pipeline locates the campaign through the eventually-consistent
# campaignId-index GSI, so a freshly created campaign is polled into existence
# through this locator before the settings write.
_GET_CAMPAIGN = """query GetCampaign($campaignId: ID!) {
  getCampaign(campaignId: $campaignId) {
    campaignId
    profileId
    catalogId
    isActive
  }
}"""

_UPDATE_PUBLIC_SETTINGS = """mutation UpdateCampaignPublicOrderSettings($input: UpdateCampaignPublicOrderSettingsInput!) {
  updateCampaignPublicOrderSettings(input: $input) {
    enabled
    campaignId
    campaignState
    allowedPaymentMethods
    shareToken
    publicOrderCount
    ackVersion
  }
}"""

_PUBLIC_CREATE_ORDER = """mutation PublicCreateOrder($input: PublicCreateOrderInput!) {
  publicCreateOrder(input: $input) {
    orderId
    receiptUrl
    totalAmountCents
    buyerEmailProvided
    confirmationEmailSent
  }
}"""

# The unit admin's PII-redacted view of one unit campaign's orders, and the
# inventory snapshot whose positions fold the orders' unfulfilled gaps. Both
# read the orders table's unitCampaignId-orderSortKey-index GSI, so both race
# the projection and poll.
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

_UNIT_CAMPAIGN_INVENTORY = """query UnitCampaignInventory($unitCampaignId: ID!) {
  unitCampaignInventory(unitCampaignId: $unitCampaignId) {
    unitCampaignId
    unitId
    positions {
      productId
      productName
      kernelPhysicalQty
      sellableKernelQty
      unfulfilledIndividualQty
    }
  }
}"""

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _unique_suffix() -> str:
    """A short unique token so concurrent runs never collide on names or codes."""
    return uuid.uuid4().hex[:12]


def _unique_unit_number() -> int:
    """A positive unit number unlikely to collide with another run's Unit."""
    return uuid.uuid4().int % 900000 + 1000


def _idem() -> str:
    """A fresh idempotency key for one write."""
    return f"live-datasets-{uuid.uuid4().hex}"


def _bare_id(id_value: str) -> str:
    """Strip the CAMPAIGN#/PROFILE# prefix the public fields take as input."""
    return id_value.split("#", 2)[1]


def _utc_iso(moment: datetime) -> str:
    """The canonical UTC instant string for event/slot windows."""
    return moment.astimezone(timezone.utc).strftime(_UTC_TIMESTAMP_FORMAT)


def _hours_ago(hours: int) -> str:
    """A canonical UTC instant *hours* before now, anchored to a whole minute."""
    base = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    return _utc_iso(base - timedelta(hours=hours))


def _hours_ahead(hours: int) -> str:
    """A canonical UTC instant *hours* after now, anchored to a whole minute."""
    base = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    return _utc_iso(base + timedelta(hours=hours))


def _order_date() -> str:
    """An AWSDateTime-compatible timestamp for order inputs."""
    return datetime.now(timezone.utc).strftime(_ORDER_DATE_FORMAT)


def _expect_error(result: GraphQLResult, code: str) -> None:
    """Assert the call failed with *code*, matching case-insensitively in both
    directions over every code token AppSync surfaces (the ``expect_denied``
    rule, pinned here to the domain vocabulary rather than the auth one)."""
    assert not result.is_ok, f"expected a {code} error, got success: {result.raw_body[:500]}"
    tokens = result.error_codes
    assert any(code.lower() in token.lower() or token.lower() in code.lower() for token in tokens), (
        f"expected {code}, got error tokens {tokens!r} (body {result.raw_body[:300]})"
    )


def _collect_keys(value: Any) -> set[str]:
    """Every dictionary key that appears anywhere inside *value*, at any depth."""
    if isinstance(value, dict):
        keys: set[str] = set(value)
        for item in value.values():
            keys |= _collect_keys(item)
        return keys
    if isinstance(value, list):
        keys: set[str] = set()
        for item in value:
            keys |= _collect_keys(item)
        return keys
    return set()


def _poll_until(
    client: LiveGraphQLClient,
    query: str,
    variables: dict[str, Any],
    settled: Callable[[dict[str, Any]], bool],
    *,
    attempts: int = _GSI_ATTEMPTS,
    delay: float = _GSI_DELAY_SECONDS,
) -> dict[str, Any]:
    """Poll *query* until *settled* accepts its data, absorbing GSI lag: a read
    that races an eventual-consistency projection returns a valid but stale
    answer, and polling turns that race into a deterministic wait."""
    last: GraphQLResult | None = None
    for _ in range(attempts):
        last = client.execute(query, variables)
        if last.is_ok and settled(last.data or {}):
            return last.data or {}
        time.sleep(delay)
    detail = last.raw_body[:300] if last else "no result"
    raise AssertionError(f"polling {query.splitlines()[0].strip()} timed out; last result: {detail}")


def _walk_order_lines(
    client: LiveGraphQLClient, unit_campaign_id: str, limit: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Walk one unit campaign's order lines a page at a time; return (pages, items)."""
    pages: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []
    token: str | None = None
    for _ in range(_MAX_WALK_PAGES):
        result = client.execute(_ORDER_LINES, {"unitCampaignId": unit_campaign_id, "limit": limit, "nextToken": token})
        page = expect_data(result, "unitCampaignOrderLines")
        items.extend(page["items"])
        token = page["nextToken"]
        pages.append(page)
        if token is None:
            break
    return pages, items


def _walk_order_lines_settled(
    client: LiveGraphQLClient, unit_campaign_id: str, limit: int, expected_items: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Walk until the order GSI projects every line; the page count only means
    something once the walk has converged (a lagging projection answers short)."""
    for _ in range(_GSI_ATTEMPTS):
        pages, items = _walk_order_lines(client, unit_campaign_id, limit)
        if len(items) == expected_items:
            return pages, items
        time.sleep(_GSI_DELAY_SECONDS)
    raise AssertionError(f"order-line walk never converged to {expected_items} items")


def _read_event(client: LiveGraphQLClient, event_id: str) -> dict[str, Any]:
    """The event row plus its finalization preview, read fresh. Base-table reads
    are strongly consistent, so no polling is needed between writes."""
    data = expect_data(client.execute(_EVENT_STATE, {"showAndSellId": event_id}), "showAndSellDataset")
    return {"event": data["event"], "preview": data["finalizationPreview"]}


def _echo_returns(preview: dict[str, Any]) -> list[dict[str, Any]]:
    """Return-reconciliation rows echoing the preview's expected returns: the
    zero-variance reconciliation, well-formed under any check order."""
    return [
        {"productId": row["productId"], "actualReturnQty": row["expectedReturnQty"]}
        for row in preview["expectedReturns"]
    ]


def _seed_slots_and_signups(
    cleaner: _DatasetCleaner,
    unit_campaign_id: str,
    event_id: str,
    slot_id: str,
    label: str,
    start_at: str,
    end_at: str,
    signups: list[tuple[str, str]],
) -> None:
    """Seed one slot and its ACTIVE signups straight into the ledger.

    Slot upsert and scout signup both require a SCHEDULED effective status,
    which a past-window (ENDED) or open-window (ACTIVE) event can never hold —
    so the slot map (written onto the event row) and the signup rows (the exact
    shape the signup write builds) land via direct DynamoDB writes, and the
    real ``confirmShowAndSellWork`` mutation — allowed on ENDED and ACTIVE —
    supplies the confirmed minutes the payout rules read.
    """
    table = cleaner.ledger_table()
    if table is None:
        raise RuntimeError("UNIT_CAMPAIGN_LEDGER_TABLE_NAME is unset; cannot seed event signups")
    now = _utc_iso(datetime.now(timezone.utc))
    slot: dict[str, Any] = {
        "slotId": slot_id,
        "label": label,
        "startAt": start_at,
        "endAt": end_at,
        "capacity": len(signups),
        "activeCount": len(signups),
        "version": 1,
    }
    table.update_item(
        Key={"pk": unit_campaign_id, "sk": f"EVENT#{event_id}"},
        UpdateExpression="SET slots = :slots",
        ExpressionAttributeValues={":slots": [slot]},
    )
    for profile_id, campaign_id in signups:
        table.put_item(
            Item={
                "pk": unit_campaign_id,
                "sk": f"SIGNUP#{event_id}#{slot_id}#{profile_id}",
                "status": "ACTIVE",
                "actualMinutes": 0,
                "version": 1,
                "campaignId": campaign_id,
                "profileId": profile_id,
                "showAndSellId": event_id,
                "slotId": slot_id,
                "unitCampaignId": unit_campaign_id,
                "createdAt": now,
                "updatedAt": now,
            }
        )


def _create_scout(client: LiveGraphQLClient, suffix: str, catalog_id: str, index: int) -> tuple[str, str, str]:
    """One scout profile plus its seller campaign; returns (profile_id, campaign_id, seller_name)."""
    profile = expect_data(
        client.execute(_CREATE_PROFILE, {"input": {"sellerName": f"Dataset Scout {index} {suffix}"}}),
        "createSellerProfile",
    )
    campaign = expect_data(
        client.execute(
            _CREATE_CAMPAIGN,
            {
                "input": {
                    "profileId": str(profile["profileId"]),
                    "campaignName": f"Dataset Scout Campaign {index} {suffix}",
                    "campaignYear": 2026,
                    "catalogId": catalog_id,
                }
            },
        ),
        "createCampaign",
    )
    return str(profile["profileId"]), str(campaign["campaignId"]), str(profile["sellerName"])


def _join_unit_campaign(client: LiveGraphQLClient, join_code: str, profile_id: str, campaign_id: str) -> None:
    """Join one scout's campaign to the unit campaign; an order's unit link
    stamps only after the join guard exists, so orders always follow this."""
    join = expect_data(
        client.execute(
            _JOIN_UNIT_CAMPAIGN,
            {
                "input": {
                    "joinCode": join_code,
                    "profileId": profile_id,
                    "campaignId": campaign_id,
                    "idempotencyKey": _idem(),
                }
            },
        ),
        "joinUnitCampaign",
    )
    assert join["status"] == "ACTIVE", f"scout campaign did not join the unit campaign: {join!r}"


def _delete_catalog_with_retry(client: LiveGraphQLClient, catalog_id: str) -> list[str]:
    """Delete a catalog, retrying transient CatalogInUse errors from GSI lag:
    campaign deletion confirms on the base table while the catalog's usage
    check queries the eventually-consistent catalogId-index GSI."""
    label = f"catalog {catalog_id}"
    for attempt in range(15):
        result = client.execute(_DELETE_CATALOG, {"catalogId": catalog_id})
        if result.is_ok:
            return []
        in_use = "CatalogInUse" in result.error_codes or any("using it" in msg.lower() for msg in result.error_messages)
        if not in_use or attempt == 14:
            return [f"{label}: HTTP {result.status_code}, errors: {result.errors}"]
        time.sleep(0.5)
    return []


def _finish_cleanup(
    cleaner: _DatasetCleaner, owner: LiveGraphQLClient, profile_ids: list[str], catalog_id: str, label: str
) -> None:
    """Sweep the tracked partitions first (deleteSellerProfile refuses active
    memberships), then delete the scout profiles and soft-delete the catalog.
    Failures warn, or hard-fail under ``LIVE_API_FAIL_ON_CLEANUP_ERROR=1`` —
    the same contract as conftest's ``resource_tracker``."""
    failures: list[str] = cleaner.cleanup()
    for profile_id in profile_ids:
        result = owner.execute(_DELETE_PROFILE, {"profileId": profile_id})
        if not result.is_ok:
            failures.append(f"deleteSellerProfile {profile_id}: {result.errors!r}")
    if catalog_id:
        failures.extend(_delete_catalog_with_retry(owner, catalog_id))
    if failures:
        detail = "; ".join(failures)
        if os.getenv("LIVE_API_FAIL_ON_CLEANUP_ERROR") == "1":
            pytest.fail(f"{label} resource cleanup failed: {detail}")
        warnings.warn(f"{label} resource cleanup failed: {detail}", stacklevel=1)


class _DatasetCleaner:
    """Zero-Scan cleanup for the dataset stacks (no delete mutations exist).

    For every tracked partition key, a base-table Query (``pk = :pk``) on BOTH
    unit tables (paginated) plus DeleteItem for every row found. No Scan is
    ever issued: each resource is tracked at creation, so the sweep knows
    exactly which partitions to visit.
    """

    def __init__(self) -> None:
        self._units: set[str] = set()
        self._unit_campaigns: set[str] = set()  # UC#-prefixed ids, swept as-is
        self._join_codes: set[str] = set()
        self._scout_campaigns: set[str] = set()  # CAMPAIGN_JOIN# guards tracked
        self._scout_profiles: set[str] = set()  # SCOUT_COMMIT# rows tracked
        self._event_ids: set[str] = set()  # EVENT_LOOKUP# pointers tracked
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

    def track_scout_profile(self, profile_id: str) -> None:
        self._scout_profiles.add(profile_id)

    def track_event(self, event_id: str) -> None:
        self._event_ids.add(event_id)

    def _table(self, table_name: str) -> Any:
        if self._ddb is None:
            self._ddb = boto3.resource("dynamodb", region_name=os.environ.get("TEST_REGION", "us-east-1"))
        return self._ddb.Table(table_name) if table_name else None

    def ledger_table(self) -> Any:
        """The unit-campaign ledger table (exported override or naming convention)."""
        return self._table(resolve_table_name("UNIT_CAMPAIGN_LEDGER_TABLE_NAME", "unit-campaign-ledger"))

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
        """Every plausible partition-key spelling for one identifier: the data
        model pins the prefix but not whether the identifier is stored bare or
        already carries one, so both spellings are swept (a bare identifier
        collapses the two candidates to one)."""
        bare = identifier.rsplit("#", 1)[-1]
        return frozenset({f"{prefix}{identifier}", f"{prefix}{bare}"})

    def cleanup(self) -> list[str]:
        """Sweep every tracked partition key; return one failure string per failure."""
        failures: list[str] = []
        for unit_id in self._units:
            for pk in self._pk_candidates("UNIT#", unit_id):
                failures.extend(self._purge_partition(pk))
        for unit_campaign_id in self._unit_campaigns:
            failures.extend(self._purge_partition(unit_campaign_id))
        for join_code in self._join_codes:
            for pk in self._pk_candidates("JOIN#", join_code):
                failures.extend(self._purge_partition(pk))
        for campaign_id in self._scout_campaigns:
            # Unit-linked orders (the join guard stamps their unit link) must
            # go BEFORE deleteSellerProfile, which refuses a profile that
            # still holds them.
            failures.extend(self._purge_scout_orders(campaign_id))
            for pk in self._pk_candidates("CAMPAIGN_JOIN#", campaign_id):
                failures.extend(self._purge_partition(pk))
        for profile_id in self._scout_profiles:
            for pk in self._pk_candidates("SCOUT_COMMIT#", profile_id):
                failures.extend(self._purge_partition(pk))
        for event_id in self._event_ids:
            for pk in self._pk_candidates("EVENT_LOOKUP#", event_id):
                failures.extend(self._purge_partition(pk))
        return failures


# ---------------------------------------------------------------------------
# Write-path builders: the stack setup collapses into tracked one-liners, so
# each test body stays an oracle walkthrough instead of a payload dump.
# ---------------------------------------------------------------------------


def _create_unit(client: LiveGraphQLClient, cleaner: _DatasetCleaner, city: str) -> tuple[str, int]:
    """Build and track one Pack unit; returns (unit_id, unit_number)."""
    unit = expect_data(
        client.execute(
            _CREATE_UNIT,
            {
                "input": {
                    "unitType": "Pack",
                    "unitNumber": _unique_unit_number(),
                    "city": city,
                    "state": "IL",
                    "timezone": "America/Chicago",
                    "splitDefault": "EQUAL",
                    "councilNeedBasis": "PHYSICAL_STOCK",
                    "idempotencyKey": _idem(),
                }
            },
        ),
        "createUnit",
    )
    unit_id = str(unit["unitId"])
    cleaner.track_unit(unit_id)
    return unit_id, int(unit["unitNumber"])


def _create_catalog(
    client: LiveGraphQLClient, suffix: str, products: list[tuple[str, int]]
) -> tuple[str, dict[str, str]]:
    """Build the public catalog; returns (catalog_id, {product name: product id})."""
    catalog = expect_data(
        client.execute(
            _CREATE_CATALOG,
            {
                "input": {
                    "catalogName": f"Live Dataset Catalog {suffix}",
                    "isPublic": True,
                    "products": [
                        {"productName": f"{name} {suffix}", "priceCents": price, "sortOrder": order}
                        for order, (name, price) in enumerate(products, 1)
                    ],
                }
            },
        ),
        "createCatalog",
    )
    return str(catalog["catalogId"]), {row["productName"]: str(row["productId"]) for row in catalog["products"]}


def _create_unit_campaign(
    client: LiveGraphQLClient, cleaner: _DatasetCleaner, unit_id: str, catalog_id: str, campaign_name: str
) -> tuple[str, str]:
    """Build and track a unit campaign; returns (unitCampaignId, joinCode)."""
    uc = expect_data(
        client.execute(
            _CREATE_UNIT_CAMPAIGN,
            {
                "input": {
                    "unitId": unit_id,
                    "campaignName": campaign_name,
                    "campaignYear": 2026,
                    "catalogId": catalog_id,
                    "idempotencyKey": _idem(),
                }
            },
        ),
        "createUnitCampaign",
    )
    unit_campaign_id = str(uc["unitCampaignId"])
    cleaner.track_unit_campaign(unit_campaign_id)
    cleaner.track_join_code(str(uc["joinCode"]))
    return unit_campaign_id, str(uc["joinCode"])


def _create_event(
    client: LiveGraphQLClient,
    cleaner: _DatasetCleaner,
    unit_campaign_id: str,
    location_name: str,
    start_at: str,
    end_at: str,
    slot_id: str,
    slot_label: str,
    signups: list[tuple[str, str]],
) -> tuple[str, str, str]:
    """Build, track, and seed a Show & Sell event; returns (event_id, startAt, endAt).

    The echoed window feeds the slot/signup seeding — GraphQL refuses slot and
    signup writes for a non-SCHEDULED event, so the rows land via direct ledger
    writes (``_seed_slots_and_signups``) — and the later window assertions.
    """
    event = expect_data(
        client.execute(
            _CREATE_SHOW_AND_SELL,
            {
                "input": {
                    "unitCampaignId": unit_campaign_id,
                    "locationName": location_name,
                    "startAt": start_at,
                    "endAt": end_at,
                    "splitMethod": "EQUAL",
                    "weOweEnabled": False,
                    "idempotencyKey": _idem(),
                }
            },
        ),
        "createShowAndSell",
    )
    event_id = str(event["showAndSellId"])
    cleaner.track_event(event_id)
    _seed_slots_and_signups(
        cleaner, unit_campaign_id, event_id, slot_id, slot_label, str(event["startAt"]), str(event["endAt"]), signups
    )
    return event_id, str(event["startAt"]), str(event["endAt"])


def _event_version(client: LiveGraphQLClient, event_id: str) -> int:
    """The event row's current version, read fresh for an optimistic-lock guard."""
    return int(_read_event(client, event_id)["event"]["version"])


def _confirm_work(
    client: LiveGraphQLClient, event_id: str, entries: list[tuple[str, str, int]]
) -> list[dict[str, Any]]:
    """Confirm logged work — (slot_id, profile_id, minutes) rows — under a fresh guard."""
    return expect_data(
        client.execute(
            _CONFIRM_WORK,
            {
                "input": {
                    "showAndSellId": event_id,
                    "work": [
                        {"slotId": slot_id, "profileId": profile_id, "actualMinutes": minutes}
                        for slot_id, profile_id, minutes in entries
                    ],
                    "expectedVersion": _event_version(client, event_id),
                    "idempotencyKey": _idem(),
                }
            },
        ),
        "confirmShowAndSellWork",
    )


def _assign(client: LiveGraphQLClient, event_id: str, product_id: str, quantity: int) -> dict[str, Any]:
    """Assign stock to the event; returns the allocation payload."""
    return expect_data(
        client.execute(
            _ASSIGN_INVENTORY,
            {
                "input": {
                    "showAndSellId": event_id,
                    "items": [{"productId": product_id, "quantity": quantity}],
                    "expectedVersion": _event_version(client, event_id),
                    "idempotencyKey": _idem(),
                }
            },
        ),
        "assignShowAndSellInventory",
    )


def _sale(
    client: LiveGraphQLClient,
    event_id: str,
    *,
    payment_method_code: str,
    line_items: list[tuple[str, int, int]],
    buyer_name: str | None = None,
    buyer_phone: str | None = None,
    buyer_email: str | None = None,
    other_details: str | None = None,
) -> dict[str, Any]:
    """Create one sale; line_items are (productId, immediateQty, weOweQty) rows."""
    payload: dict[str, Any] = {
        "showAndSellId": event_id,
        "paymentMethodCode": payment_method_code,
        "lineItems": [
            {"productId": product_id, "immediateQty": immediate, "weOweQty": owed}
            for product_id, immediate, owed in line_items
        ],
        "expectedEventVersion": _event_version(client, event_id),
        "idempotencyKey": _idem(),
    }
    for key, value in (
        ("buyerName", buyer_name),
        ("buyerPhone", buyer_phone),
        ("buyerEmail", buyer_email),
        ("otherDetails", other_details),
    ):
        if value is not None:
            payload[key] = value
    return expect_data(client.execute(_CREATE_SALE, {"input": payload}), "createShowAndSellSale")


def _finalize(
    client: LiveGraphQLClient, event_id: str, *, actual_cash_cents: int, discrepancy_explanation: str | None = None
) -> dict[str, Any]:
    """Finalize with the zero-variance return echo and the counted cash."""
    preview = _read_event(client, event_id)["preview"]
    payload: dict[str, Any] = {
        "showAndSellId": event_id,
        "returns": _echo_returns(preview),
        "manualCashAdjustmentCents": 0,
        "actualCashCents": actual_cash_cents,
        "roundingAssignments": [],
        "expectedVersion": _event_version(client, event_id),
        "idempotencyKey": _idem(),
    }
    if discrepancy_explanation is not None:
        payload["cashDiscrepancyExplanation"] = discrepancy_explanation
    return expect_data(client.execute(_FINALIZE, {"input": payload}), "finalizeShowAndSell")


def _receipt(client: LiveGraphQLClient, unit_campaign_id: str, product_id: str, quantity: int) -> dict[str, Any]:
    """Record one inventory receipt; returns the position payload."""
    return expect_data(
        client.execute(
            _RECEIPT,
            {
                "input": {
                    "unitCampaignId": unit_campaign_id,
                    "productId": product_id,
                    "quantity": quantity,
                    "idempotencyKey": _idem(),
                }
            },
        ),
        "recordInventoryReceipt",
    )


def _issue(
    client: LiveGraphQLClient, unit_campaign_id: str, profile_id: str, campaign_id: str, product_id: str, quantity: int
) -> dict[str, Any]:
    """Issue stock into a scout's custody; returns the custody payload."""
    return expect_data(
        client.execute(
            _ISSUE_STOCK,
            {
                "input": {
                    "unitCampaignId": unit_campaign_id,
                    "profileId": profile_id,
                    "campaignId": campaign_id,
                    "productId": product_id,
                    "quantity": quantity,
                    "idempotencyKey": _idem(),
                }
            },
        ),
        "issueStockToScout",
    )


def _order(
    client: LiveGraphQLClient,
    profile_id: str,
    campaign_id: str,
    buyer_name: str,
    buyer_phone: str,
    notes: str,
    items: list[tuple[str, int]],
) -> dict[str, Any]:
    """Create one Cash order (Cash is reserved — no account payment method needed)."""
    return expect_data(
        client.execute(
            _CREATE_ORDER,
            {
                "input": {
                    "profileId": profile_id,
                    "campaignId": campaign_id,
                    "customerName": buyer_name,
                    "customerPhone": buyer_phone,
                    "notes": notes,
                    "orderDate": _order_date(),
                    "paymentMethod": "Cash",
                    "lineItems": [{"productId": product_id, "quantity": quantity} for product_id, quantity in items],
                    "idempotencyKey": _idem(),
                }
            },
        ),
        "createOrder",
    )


@pytest.mark.live_api
@security_contract(*_UNIT_CONTRACTS)
def test_unit_campaign_dataset_and_order_lines_isolation_and_redaction(
    live_clients: dict[str, LiveGraphQLClient],
) -> None:
    """The unit-admin dataset bundle and its PII-redacted order-line page.

    Every caller without a grant to the unit is denied both queries; the owner's
    bundle matches the write path's numbers field for field (receipt 10, issue 3
    to custody, assign 2, cash sale 2 x 3000, finalized with zero variance);
    the order-line page carries quantities and prices only — a recursive key
    scan proves no buyer PII key at any depth — paginates one order row per
    page to a None token, and refuses a cursor minted for a different unit
    campaign with INVALID_INPUT.
    """
    owner = live_clients["owner"]
    suffix = _unique_suffix()
    cleaner = _DatasetCleaner()
    catalog_id = ""
    profile_ids: list[str] = []

    try:
        # Negative probes first, against a well-formed but nonexistent unit
        # campaign: the grant gate answers before any data is read, so every
        # caller without a grant is denied both queries and never receives the
        # operation's payload, whatever the wire shape.
        phantom = f"UC#{uuid.uuid4().hex}#{uuid.uuid4().hex}"
        for mode in ("anonymous", "api_key", "contributor", "readonly"):
            client = live_clients[mode]
            result = client.execute(_UNIT_DATASET, {"unitCampaignId": phantom})
            expect_denied(result, _DENIED_CODES)
            assert result.data is None or result.data.get("unitCampaignDataset") is None, (
                f"{mode} caller received data for unitCampaignDataset: {result.raw_body[:300]}"
            )
            result = client.execute(_ORDER_LINES, {"unitCampaignId": phantom, "limit": 1})
            expect_denied(result, _DENIED_CODES)
            assert result.data is None or result.data.get("unitCampaignOrderLines") is None, (
                f"{mode} caller received data for unitCampaignOrderLines: {result.raw_body[:300]}"
            )

        # The owner-built stack: unit, public catalog, unit campaign, one scout.
        unit_id, unit_number = _create_unit(owner, cleaner, f"Springfield {suffix}")
        catalog_id, by_name = _create_catalog(
            owner, suffix, [("Caramel", _CARAMEL_PRICE_CENTS), ("Butter", _BUTTER_PRICE_CENTS)]
        )
        caramel_id = by_name[f"Caramel {suffix}"]
        butter_id = by_name[f"Butter {suffix}"]
        unit_campaign_id, join_code = _create_unit_campaign(
            owner, cleaner, unit_id, catalog_id, f"Live Dataset Season {suffix}"
        )

        profile_id, scout_campaign_id, scout_name = _create_scout(owner, suffix, catalog_id, 1)
        profile_ids.append(profile_id)
        cleaner.track_scout_profile(profile_id)
        cleaner.track_scout_campaign(scout_campaign_id)
        _join_unit_campaign(owner, join_code, profile_id, scout_campaign_id)

        # Stock: receipt 10 Caramel, then issue 3 into the scout's custody.
        assert int(_receipt(owner, unit_campaign_id, caramel_id, 10)["kernelPhysicalQty"]) == 10
        assert int(_issue(owner, unit_campaign_id, profile_id, scout_campaign_id, caramel_id, 3)["withScoutQty"]) == 3

        # Two individual orders on the joined campaign (the join guard stamps
        # their unit link, so they land on the order-line GSI): 1 Caramel +
        # 2 Butter, then 1 Butter + 2 Caramel. Both carry a buyer phone and a
        # note — buyer PII the redacted page must drop entirely.
        order1 = _order(
            owner,
            profile_id,
            scout_campaign_id,
            "First Buyer",
            "555-555-0100",
            "Ring the doorbell",
            [(caramel_id, 1), (butter_id, 2)],
        )
        assert int(order1["totalAmountCents"]) == _CARAMEL_PRICE_CENTS + 2 * _BUTTER_PRICE_CENTS
        order2 = _order(
            owner,
            profile_id,
            scout_campaign_id,
            "Second Buyer",
            "555-555-0102",
            "Leave at the door",
            [(butter_id, 1), (caramel_id, 2)],
        )
        assert int(order2["totalAmountCents"]) == 2 * _CARAMEL_PRICE_CENTS + _BUTTER_PRICE_CENTS

        # The Show & Sell event: a past-window event derives to ENDED, so its
        # slot and signup seed directly into the ledger and the real work
        # confirmation supplies the minutes. Assign 2 Caramel, sell 2 cash
        # (6000 cents) with buyer PII, and finalize with a zero-variance echo.
        event_id, _, _ = _create_event(
            owner,
            cleaner,
            unit_campaign_id,
            "Council Field North",
            _hours_ago(4),
            _hours_ago(1),
            "dataset-slot-1",
            "Morning shift",
            [(profile_id, scout_campaign_id)],
        )
        assert int(_confirm_work(owner, event_id, [("dataset-slot-1", profile_id, 60)])[0]["actualMinutes"]) == 60
        assert int(_assign(owner, event_id, caramel_id, 2)["allocations"][0]["remainingQty"]) == 2
        sale = _sale(
            owner,
            event_id,
            payment_method_code="CASH",
            line_items=[(caramel_id, 2, 0)],
            buyer_name="Isolation Buyer One",
            buyer_phone="555-0101",
            buyer_email="buyer.one@example.com",
        )
        assert int(sale["totalCents"]) == 2 * _CARAMEL_PRICE_CENTS
        finalize = _finalize(owner, event_id, actual_cash_cents=2 * _CARAMEL_PRICE_CENTS)
        assert finalize["finalization"]["status"] == "APPROVED"
        assert int(finalize["finalization"]["cash"]["discrepancyCents"]) == 0

        # The owner's dataset bundle, polled until the roster's campaign-GSI
        # projections (scout catalog id, seller name) land, then asserted field
        # for field against the write path's numbers.
        def roster_projected(data: dict[str, Any]) -> bool:
            bundle = data.get("unitCampaignDataset")
            if not isinstance(bundle, dict):
                return False
            return any(
                row.get("scoutCampaignCatalogId") == catalog_id and row.get("sellerName") == scout_name
                for row in bundle.get("roster") or []
            )

        dataset = _poll_until(owner, _UNIT_DATASET, {"unitCampaignId": unit_campaign_id}, roster_projected)[
            "unitCampaignDataset"
        ]
        assert dataset["unitId"] == unit_id
        assert dataset["unitDisplayName"] == f"Pack {unit_number}"
        assert dataset["unitType"] == "Pack"
        assert dataset["unitNumber"] == unit_number
        assert dataset["city"] == f"Springfield {suffix}"
        assert dataset["state"] == "IL"
        assert dataset["unitTimezone"] == "America/Chicago"
        assert dataset["splitDefault"] == "EQUAL"
        assert dataset["councilNeedBasis"] == "PHYSICAL_STOCK"
        assert dataset["unitCampaignId"] == unit_campaign_id
        assert dataset["campaignName"] == f"Live Dataset Season {suffix}"
        assert dataset["campaignYear"] == 2026
        assert dataset["isActive"] is True
        assert dataset["catalogId"] == catalog_id
        assert dataset["catalogName"] == f"Live Dataset Catalog {suffix}"
        assert {row["productId"]: row["priceCents"] for row in dataset["catalogProducts"]} == {
            caramel_id: _CARAMEL_PRICE_CENTS,
            butter_id: _BUTTER_PRICE_CENTS,
        }

        # The roster: one active membership carrying the scout campaign's catalog.
        roster = dataset["roster"]
        assert len(roster) == 1
        assert roster[0]["profileId"] == profile_id
        assert roster[0]["campaignId"] == scout_campaign_id
        assert roster[0]["scoutCampaignCatalogId"] == catalog_id
        assert roster[0]["sellerName"] == scout_name
        assert roster[0]["status"] == "ACTIVE"
        assert roster[0]["removedAt"] is None

        # Inventory: receipt 10, issue 3 to custody, sale 2 — the position math
        # (kernel 5, sellable 5, assigned 0, withScout 3); Butter never received.
        positions = {row["productId"]: row for row in dataset["inventoryPositions"]}
        caramel = positions[caramel_id]
        assert caramel["kernelPhysicalQty"] == 5
        assert caramel["soldInPossessionQty"] == 0
        assert caramel["sellableKernelQty"] == 5
        assert caramel["assignedOpenQty"] == 0
        assert caramel["unassignedKernelQty"] == 5
        assert caramel["withScoutQty"] == 3
        assert positions[butter_id]["kernelPhysicalQty"] == 0

        custody = dataset["custodyBalances"]
        assert len(custody) == 1
        assert custody[0]["profileId"] == profile_id
        assert custody[0]["campaignId"] == scout_campaign_id
        assert custody[0]["productId"] == caramel_id
        assert custody[0]["withScoutQty"] == 3

        # The event ledger: one finalized event, its RELEASED allocation, the
        # confirmed signup, the cash sale (buyer PII stays admin-visible), no
        # we-owe obligations, the approved finalization, and the credit summary.
        assert len(dataset["events"]) == 1
        assert dataset["events"][0]["showAndSellId"] == event_id
        assert dataset["events"][0]["status"] == "FINALIZED"
        assert dataset["events"][0]["effectiveStatus"] == "FINALIZED"
        assert len(dataset["allocations"]) == 1
        assert dataset["allocations"][0]["productId"] == caramel_id
        assert dataset["allocations"][0]["allocatedQty"] == 2
        assert dataset["allocations"][0]["soldQty"] == 2
        assert dataset["allocations"][0]["releasedQty"] == 0
        assert dataset["allocations"][0]["remainingQty"] == 0
        assert dataset["allocations"][0]["status"] == "RELEASED"
        assert len(dataset["signups"]) == 1
        assert dataset["signups"][0]["profileId"] == profile_id
        assert dataset["signups"][0]["slotId"] == "dataset-slot-1"
        assert dataset["signups"][0]["status"] == "ACTIVE"
        assert dataset["signups"][0]["actualMinutes"] == 60
        assert len(dataset["sales"]) == 1
        assert dataset["sales"][0]["buyerName"] == "Isolation Buyer One"
        assert dataset["sales"][0]["buyerPhone"] == "555-0101"
        assert dataset["sales"][0]["buyerEmail"] == "buyer.one@example.com"
        assert dataset["sales"][0]["paymentMethodSnapshot"]["methodCode"] == "CASH"
        assert dataset["sales"][0]["totalCents"] == 6000
        assert dataset["weOweObligations"] == []
        assert len(dataset["finalizations"]) == 1
        assert dataset["finalizations"][0]["status"] == "APPROVED"
        assert dataset["finalizations"][0]["wholePoolCents"] == 6000
        assert dataset["finalizations"][0]["saleCount"] == 1
        assert dataset["finalizations"][0]["totalConfirmedMinutes"] == 60
        assert dataset["finalizations"][0]["cash"]["calculatedExpectedCashCents"] == 6000
        assert dataset["finalizations"][0]["cash"]["actualCashCents"] == 6000
        assert dataset["finalizations"][0]["cash"]["discrepancyCents"] == 0
        assert dataset["finalizations"][0]["credits"][0]["profileId"] == profile_id
        assert dataset["finalizations"][0]["credits"][0]["actualMinutes"] == 60
        assert dataset["finalizations"][0]["credits"][0]["totalCreditCents"] == 6000
        assert len(dataset["creditSummaries"]) == 1
        assert dataset["creditSummaries"][0]["profileId"] == profile_id
        assert dataset["creditSummaries"][0]["approvedAmountCents"] == 6000
        assert len(dataset["creditSummaries"][0]["entries"]) == 1
        assert dataset["creditSummaries"][0]["entries"][0]["showAndSellId"] == event_id
        assert dataset["creditSummaries"][0]["entries"][0]["amountCents"] == 6000
        assert dataset["creditSummaries"][0]["entries"][0]["actualMinutes"] == 60
        assert isinstance(dataset["snapshotAt"], str) and dataset["snapshotAt"].endswith("Z")

        # The order-line page: limit=1 walks one order row per non-empty page,
        # ending at a None token (DynamoDB may emit one trailing empty page
        # when Count == Limit on the final item); every line is integers-only
        # and its subtotal is quantity x price.
        pages, items = _walk_order_lines_settled(owner, unit_campaign_id, 1, 4)
        non_empty_pages = [page for page in pages if page["items"]]
        assert len(non_empty_pages) == 2
        assert len(pages) in (2, 3)
        assert pages[0]["nextToken"] is not None
        assert pages[-1]["nextToken"] is None
        assert len(items) == 4
        prices = {caramel_id: _CARAMEL_PRICE_CENTS, butter_id: _BUTTER_PRICE_CENTS}
        for item in items:
            assert item["productId"] in prices
            assert isinstance(item["pricePerUnitCents"], int) and not isinstance(item["pricePerUnitCents"], bool)
            assert item["pricePerUnitCents"] == prices[item["productId"]]
            assert isinstance(item["quantity"], int) and not isinstance(item["quantity"], bool)
            assert item["subtotalCents"] == item["quantity"] * item["pricePerUnitCents"]
            assert item["fulfilledQuantity"] == 0
        assert sorted((item["productId"], item["quantity"]) for item in items) == sorted(
            [(caramel_id, 1), (butter_id, 2), (butter_id, 1), (caramel_id, 2)]
        )
        # Strict PII redaction: no buyer identity, payment, or note key at any
        # depth of the page, while the admin dataset above keeps buyer PII.
        assert not (_collect_keys(items) & _FORBIDDEN_ORDER_KEYS)
        assert not (_collect_keys(pages) & _FORBIDDEN_ORDER_KEYS)

        # A cursor minted for this unit campaign is refused against another one:
        # the owner administers both units, so authz passes and the tenant
        # binding inside the cursor is what rejects the replay.
        unit_b_id, _ = _create_unit(owner, cleaner, f"Shelbyville {suffix}")
        uc_b_id, _ = _create_unit_campaign(owner, cleaner, unit_b_id, catalog_id, f"Cross Tenant Season {suffix}")
        replay = owner.execute(
            _ORDER_LINES, {"unitCampaignId": uc_b_id, "limit": 1, "nextToken": pages[0]["nextToken"]}
        )
        _expect_error(replay, "INVALID_INPUT")
    finally:
        _finish_cleanup(cleaner, owner, profile_ids, catalog_id, "unit-campaign dataset resources")


@pytest.mark.live_api
@security_contract(*_SCOUT_CONTRACTS)
def test_scout_campaign_dataset_authz_and_strict_participant_projection(
    live_clients: dict[str, LiveGraphQLClient],
) -> None:
    """The participant-safe scout dataset: authz, projection, and numerics.

    Anonymous, API-key, and callers holding no share are denied; the owner —
    and, after a READ share, the collaborator — sees only their own custody
    scopes, commitments, approved credits, and pending allocations, with the
    exact payout numerics the write path produced (6000-cent pool split 3000/3000
    between two scouts, a -100 cash discrepancy on the finalized event). A
    recursive key scan of the raw payload proves no actor id, buyer PII, cash or
    pool field, ledger quantity, or admin list appears at any depth, and the
    sibling scout's profile id never appears at all. A campaign that never
    joined reports the empty view.
    """
    owner = live_clients["owner"]
    contributor = live_clients["contributor"]
    suffix = _unique_suffix()
    cleaner = _DatasetCleaner()
    catalog_id = ""
    profile_ids: list[str] = []

    try:
        # The owner-built stack: unit, one-product catalog, unit campaign, two
        # joined scouts, and a third profile whose campaign never joins.
        unit_id, unit_number = _create_unit(owner, cleaner, f"Springfield {suffix}")
        catalog_id, by_name = _create_catalog(owner, suffix, [("Butter", _BUTTER_PRICE_CENTS)])
        butter_id = by_name[f"Butter {suffix}"]
        unit_campaign_id, join_code = _create_unit_campaign(
            owner, cleaner, unit_id, catalog_id, f"Live Scout Season {suffix}"
        )

        profile_a, campaign_a, name_a = _create_scout(owner, suffix, catalog_id, 1)
        profile_ids.append(profile_a)
        cleaner.track_scout_profile(profile_a)
        cleaner.track_scout_campaign(campaign_a)
        _join_unit_campaign(owner, join_code, profile_a, campaign_a)

        profile_b, campaign_b, _ = _create_scout(owner, suffix, catalog_id, 2)
        profile_ids.append(profile_b)
        cleaner.track_scout_profile(profile_b)
        cleaner.track_scout_campaign(campaign_b)
        _join_unit_campaign(owner, join_code, profile_b, campaign_b)

        profile_u, campaign_u, _ = _create_scout(owner, suffix, catalog_id, 3)
        profile_ids.append(profile_u)
        cleaner.track_scout_profile(profile_u)
        cleaner.track_scout_campaign(campaign_u)

        # Negative probes: the participant view is owner-or-share bound, so the
        # unauthenticated postures are refused before the handler and a
        # contributor holding no share is refused at the profile gate.
        for mode in ("anonymous", "api_key"):
            result = live_clients[mode].execute(_SCOUT_DATASET, {"campaignId": campaign_a})
            expect_denied(result, _DENIED_CODES)
            assert result.data is None or result.data.get("scoutCampaignDataset") is None, (
                f"{mode} caller received data for scoutCampaignDataset: {result.raw_body[:300]}"
            )
        result = contributor.execute(_SCOUT_DATASET, {"campaignId": campaign_a})
        expect_denied(result, _DENIED_CODES)
        assert result.data is None or result.data.get("scoutCampaignDataset") is None, (
            f"unshared contributor received data: {result.raw_body[:300]}"
        )

        # A campaign that never joined reports the empty view: no unit linkage,
        # no lists, and a zero credit total.
        unjoined = expect_data(owner.execute(_SCOUT_DATASET, {"campaignId": campaign_u}), "scoutCampaignDataset")
        assert unjoined["isJoinedToUnitCampaign"] is False
        assert unjoined["unitId"] is None
        assert unjoined["unitDisplayName"] is None
        assert unjoined["unitTimezone"] is None
        assert unjoined["unitCampaignId"] is None
        assert unjoined["unitCampaignName"] is None
        assert unjoined["custodyScopes"] == []
        assert unjoined["opportunities"] == []
        assert unjoined["commitments"] == []
        assert unjoined["approvedCredits"] == []
        assert unjoined["pendingAllocations"] == []
        assert unjoined["approvedCreditTotalCents"] == 0
        assert unjoined["profileId"] == profile_u
        assert isinstance(unjoined["snapshotAt"], str)

        # Stock: receipt 8 Butter, then issue 3 into scout A's custody.
        assert int(_receipt(owner, unit_campaign_id, butter_id, 8)["kernelPhysicalQty"]) == 8
        assert int(_issue(owner, unit_campaign_id, profile_a, campaign_a, butter_id, 3)["withScoutQty"]) == 3

        # Event F: a past-window (ENDED) credit event — its slot and signups
        # seed directly, work confirms 45/30 minutes, 4 Butter are assigned, a
        # cash sale (2 x 2000, buyer PII) and an Other sale (1 x 2000, check
        # details) land, and finalization counts 3900 against the 4000 cash
        # sales: a -100 discrepancy with its explanation and a zero-variance
        # return echo.
        event_f_id, event_f_start, event_f_end = _create_event(
            owner,
            cleaner,
            unit_campaign_id,
            "Community Center North",
            _hours_ago(5),
            _hours_ago(1),
            "morning-slot",
            "Morning shift",
            [(profile_a, campaign_a), (profile_b, campaign_b)],
        )
        confirm = _confirm_work(owner, event_f_id, [("morning-slot", profile_a, 45), ("morning-slot", profile_b, 30)])
        assert {row["profileId"]: int(row["actualMinutes"]) for row in confirm} == {profile_a: 45, profile_b: 30}
        assert int(_assign(owner, event_f_id, butter_id, 4)["allocations"][0]["remainingQty"]) == 4
        sale1 = _sale(
            owner,
            event_f_id,
            payment_method_code="CASH",
            line_items=[(butter_id, 2, 0)],
            buyer_name="Cash Buyer",
            buyer_phone="555-0200",
            buyer_email="cash.buyer@example.com",
        )
        assert int(sale1["totalCents"]) == 4000
        sale2 = _sale(
            owner,
            event_f_id,
            payment_method_code="OTHER",
            line_items=[(butter_id, 1, 0)],
            buyer_name="Check Buyer",
            other_details="Check #5678",
        )
        assert int(sale2["totalCents"]) == 2000
        assert sale2["paymentMethodSnapshot"]["otherDetails"] == "Check #5678"
        preview = _read_event(owner, event_f_id)["preview"]
        assert int(preview["wholePoolCents"]) == 6000
        assert int(preview["calculatedExpectedCashCents"]) == 4000  # cash sales only
        finalize = _finalize(
            owner,
            event_f_id,
            actual_cash_cents=3900,
            discrepancy_explanation="The drawer counted 39 dollars against 40 in cash sales.",
        )
        assert finalize["finalization"]["status"] == "APPROVED"
        assert int(finalize["finalization"]["cash"]["discrepancyCents"]) == -100

        # Event G: an open-window (ACTIVE) event — its slot and signup also
        # seed directly, work confirms 90 minutes, and nothing is assigned,
        # sold, or finalized: the pending-allocation target.
        event_g_id, event_g_start, event_g_end = _create_event(
            owner,
            cleaner,
            unit_campaign_id,
            "Community Center South",
            _hours_ago(1),
            _hours_ahead(5),
            "afternoon-slot",
            "Afternoon shift",
            [(profile_a, campaign_a)],
        )
        assert int(_confirm_work(owner, event_g_id, [("afternoon-slot", profile_a, 90)])[0]["actualMinutes"]) == 90

        # The owner's view of scout A's campaign, polled until the profiles-GSI
        # seller-name projection lands; every other read is strongly consistent.
        def seller_projected(data: dict[str, Any]) -> bool:
            view = data.get("scoutCampaignDataset")
            return isinstance(view, dict) and view.get("sellerName") == name_a

        payload = _poll_until(owner, _SCOUT_DATASET, {"campaignId": campaign_a}, seller_projected)[
            "scoutCampaignDataset"
        ]
        assert payload["profileId"] == profile_a
        assert payload["sellerName"] == name_a
        assert payload["campaignId"] == campaign_a
        assert payload["campaignName"] == f"Dataset Scout Campaign 1 {suffix}"
        assert payload["campaignYear"] == 2026
        assert payload["isJoinedToUnitCampaign"] is True
        assert payload["unitId"] == unit_id
        assert payload["unitDisplayName"] == f"Pack {unit_number}"
        assert payload["unitTimezone"] == "America/Chicago"
        assert payload["unitCampaignId"] == unit_campaign_id
        assert payload["unitCampaignName"] == f"Live Scout Season {suffix}"

        # Custody: the single issued balance, scoped to this seller campaign.
        assert len(payload["custodyScopes"]) == 1
        assert payload["custodyScopes"][0]["productId"] == butter_id
        assert payload["custodyScopes"][0]["productName"] == f"Butter {suffix}"
        assert payload["custodyScopes"][0]["withScoutQty"] == 3

        # Opportunities: both events in start-time order, the finalized one
        # first, each carrying only the caller's own signups.
        assert len(payload["opportunities"]) == 2
        opp_f, opp_g = payload["opportunities"]
        assert opp_f["showAndSellId"] == event_f_id
        assert opp_f["effectiveStatus"] == "FINALIZED"
        assert opp_f["locationName"] == "Community Center North"
        assert opp_f["unitDisplayName"] == f"Pack {unit_number}"
        assert opp_f["unitTimezone"] == "America/Chicago"
        assert opp_f["campaignName"] == f"Live Scout Season {suffix}"
        assert opp_f["slots"][0]["slotId"] == "morning-slot"
        assert opp_f["slots"][0]["label"] == "Morning shift"
        assert opp_f["mySignups"][0]["status"] == "ACTIVE"
        assert opp_f["mySignups"][0]["actualMinutes"] == 45
        assert opp_g["showAndSellId"] == event_g_id
        assert opp_g["effectiveStatus"] == "ACTIVE"
        assert opp_g["locationName"] == "Community Center South"
        assert opp_g["slots"][0]["slotId"] == "afternoon-slot"
        assert opp_g["mySignups"][0]["actualMinutes"] == 90

        # Commitments: one per own ACTIVE signup, start-time order, carrying
        # the slot window, location, unit identity, and confirmed minutes.
        assert len(payload["commitments"]) == 2
        com_f, com_g = payload["commitments"]
        assert com_f["showAndSellId"] == event_f_id
        assert com_f["slotId"] == "morning-slot"
        assert com_f["slotLabel"] == "Morning shift"
        assert com_f["locationName"] == "Community Center North"
        assert com_f["unitDisplayName"] == f"Pack {unit_number}"
        assert com_f["unitTimezone"] == "America/Chicago"
        assert com_f["startAt"] == event_f_start
        assert com_f["endAt"] == event_f_end
        assert com_f["actualMinutes"] == 45
        assert com_f["status"] == "ACTIVE"
        assert com_g["showAndSellId"] == event_g_id
        assert com_g["slotId"] == "afternoon-slot"
        assert com_g["slotLabel"] == "Afternoon shift"
        assert com_g["startAt"] == event_g_start
        assert com_g["endAt"] == event_g_end
        assert com_g["actualMinutes"] == 90
        assert com_g["status"] == "ACTIVE"

        # Approved credits: the single finalized-event credit at the EQUAL floor
        # share (6000 // 2 scouts = 3000), and the total that follows from it.
        assert len(payload["approvedCredits"]) == 1
        credit = payload["approvedCredits"][0]
        assert credit["showAndSellId"] == event_f_id
        assert credit["locationName"] == "Community Center North"
        assert credit["startAt"] == event_f_start
        assert credit["endAt"] == event_f_end
        assert credit["amountCents"] == 3000
        assert credit["actualMinutes"] == 45
        assert payload["approvedCreditTotalCents"] == 3000

        # Pending allocations: the open event's worked minutes — the finalized
        # event is settled and excluded, the active one is pending at 90.
        assert len(payload["pendingAllocations"]) == 1
        pending = payload["pendingAllocations"][0]
        assert pending["showAndSellId"] == event_g_id
        assert pending["locationName"] == "Community Center South"
        assert pending["startAt"] == event_g_start
        assert pending["endAt"] == event_g_end
        assert pending["effectiveStatus"] == "ACTIVE"
        assert pending["actualMinutes"] == 90
        assert isinstance(payload["snapshotAt"], str) and payload["snapshotAt"].endswith("Z")

        # Strict participant projection: a recursive key scan of the raw payload
        # proves no actor id, buyer PII, cash/pool field, ledger quantity, or
        # admin list appears at any depth — and the sibling scout's profile id
        # never appears at all.
        assert not (_collect_keys(payload) & _FORBIDDEN_SCOUT_KEYS)
        assert profile_b not in json.dumps(payload)

        # A READ share of scout A's profile: the collaborator sees the same
        # participant-safe view — owner-or-share bound, nothing more.
        expect_data(
            owner.execute(
                _SHARE_PROFILE,
                {
                    "input": {
                        "profileId": profile_a,
                        "targetAccountEmail": str(contributor.email),
                        "permissions": ["READ"],
                    }
                },
            ),
            "shareProfileDirect",
        )
        shared = expect_data(contributor.execute(_SCOUT_DATASET, {"campaignId": campaign_a}), "scoutCampaignDataset")
        assert shared["isJoinedToUnitCampaign"] is True
        assert shared["approvedCreditTotalCents"] == 3000
        assert not (_collect_keys(shared) & _FORBIDDEN_SCOUT_KEYS)
    finally:
        _finish_cleanup(cleaner, owner, profile_ids, catalog_id, "scout dataset resources")


@pytest.mark.live_api
@security_contract("SEC-PUBLIC-ORDERS", "SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC")
def test_public_order_on_joined_campaign_feeds_the_unit_datasets(
    live_clients: dict[str, LiveGraphQLClient],
) -> None:
    """The public write path lands as a unit-linked order the unit datasets read.

    An anonymous API-key buyer orders two Caramel against a scout campaign
    joined to a unit campaign whose public ordering is enabled: the receipt
    carries integer cents (2 x 3000), the order projects onto the unit
    campaign's orders GSI and surfaces in the PII-redacted
    ``unitScoutCampaignOrders`` view and the ``unitCampaignOrderLines`` page
    with exact numerics, and the campaign's ``unitCampaignInventory`` position
    folds the order's unfulfilled gap (quantity - fulfilledQuantity) into
    ``unfulfilledIndividualQty`` — 0 before the order, 2 after.
    """
    owner = live_clients["owner"]
    api_key = live_clients["api_key"]
    suffix = _unique_suffix()
    cleaner = _DatasetCleaner()
    catalog_id = ""
    profile_ids: list[str] = []

    try:
        # The owner-built stack: unit, one-product public catalog, unit
        # campaign, and one scout whose campaign joins it.
        unit_id, _ = _create_unit(owner, cleaner, f"Public Orders {suffix}")
        catalog_id, by_name = _create_catalog(owner, suffix, [("Caramel", _CARAMEL_PRICE_CENTS)])
        caramel_id = by_name[f"Caramel {suffix}"]
        unit_campaign_id, join_code = _create_unit_campaign(
            owner, cleaner, unit_id, catalog_id, f"Public Season {suffix}"
        )

        profile_id, scout_campaign_id, scout_name = _create_scout(owner, suffix, catalog_id, 1)
        profile_ids.append(profile_id)
        cleaner.track_scout_profile(profile_id)
        cleaner.track_scout_campaign(scout_campaign_id)
        _join_unit_campaign(owner, join_code, profile_id, scout_campaign_id)

        # Stock on the unit campaign, so the inventory snapshot has a position
        # to fold the order gap into; with no orders yet, the position carries
        # no unfulfilled individual demand.
        assert int(_receipt(owner, unit_campaign_id, caramel_id, 5)["kernelPhysicalQty"]) == 5
        before = expect_data(
            owner.execute(_UNIT_CAMPAIGN_INVENTORY, {"unitCampaignId": unit_campaign_id}),
            "unitCampaignInventory",
        )
        before_positions = {row["productId"]: row for row in before["positions"]}
        assert int(before_positions[caramel_id]["unfulfilledIndividualQty"]) == 0

        # Poll the campaign into the locator GSI the settings pipeline reads,
        # then enable public ordering. Cash is the global pseudo-method, so the
        # allowlist needs no account payment method.
        _poll_until(
            owner,
            _GET_CAMPAIGN,
            {"campaignId": scout_campaign_id},
            lambda data: data.get("getCampaign") is not None,
        )
        enabled = expect_data(
            owner.execute(
                _UPDATE_PUBLIC_SETTINGS,
                {
                    "input": {
                        "campaignId": scout_campaign_id,
                        "enabled": True,
                        "allowedPaymentMethods": ["Cash"],
                        "acknowledgementsAccepted": True,
                    }
                },
            ),
            "updateCampaignPublicOrderSettings",
        )
        share_token = str(enabled["shareToken"])

        # The anonymous API-key buyer places the public order.
        receipt = expect_data(
            api_key.execute(
                _PUBLIC_CREATE_ORDER,
                {
                    "input": {
                        "campaignId": _bare_id(scout_campaign_id),
                        "token": share_token,
                        "acknowledgementsAccepted": True,
                        "firstName": "Public",
                        "lastName": "Buyer",
                        "phone": "5551234567",
                        "paymentMethod": "Cash",
                        "lineItems": [{"productId": caramel_id, "quantity": 2}],
                    }
                },
            ),
            "publicCreateOrder",
        )
        order_id = str(receipt["orderId"])
        assert order_id
        assert str(receipt["receiptUrl"]).startswith("/r/")
        assert int(receipt["totalAmountCents"]) == 2 * _CARAMEL_PRICE_CENTS

        # The write stamps the order's unit link, which projects onto the
        # orders GSI the unit views read; poll until the order surfaces.
        def order_projected(data: dict[str, Any]) -> bool:
            view = data.get("unitScoutCampaignOrders")
            if not isinstance(view, dict):
                return False
            return any(item["orderId"] == order_id for item in view.get("items") or [])

        orders_view = _poll_until(
            owner, _UNIT_SCOUT_CAMPAIGN_ORDERS, {"unitCampaignId": unit_campaign_id}, order_projected
        )["unitScoutCampaignOrders"]
        matching = [item for item in orders_view["items"] if item["orderId"] == order_id]
        assert len(matching) == 1, f"the unit order view must surface exactly one row: {matching!r}"
        row = matching[0]
        assert row["sellerName"] == scout_name
        assert row["unitCampaignId"] == unit_campaign_id
        order_line = row["lineItems"][0]
        assert int(order_line["quantity"]) == 2
        assert int(order_line["fulfilledQuantity"]) == 0
        # Strict PII redaction: the buyer's identity, payment, and note keys
        # never appear at any depth of the unit order view.
        assert not (_collect_keys(orders_view) & _FORBIDDEN_ORDER_KEYS)

        # The order-line page carries integer cents only: the line's price is
        # the catalog price and its subtotal is quantity x price.
        def lines_projected(data: dict[str, Any]) -> bool:
            page = data.get("unitCampaignOrderLines")
            if not isinstance(page, dict):
                return False
            return any(item["orderId"] == order_id for item in page.get("items") or [])

        lines_page = _poll_until(
            owner, _ORDER_LINES, {"unitCampaignId": unit_campaign_id, "limit": 50}, lines_projected
        )["unitCampaignOrderLines"]
        line_rows = [item for item in lines_page["items"] if item["orderId"] == order_id]
        assert len(line_rows) == 1
        line = line_rows[0]
        assert isinstance(line["pricePerUnitCents"], int) and not isinstance(line["pricePerUnitCents"], bool)
        assert line["pricePerUnitCents"] == _CARAMEL_PRICE_CENTS
        assert isinstance(line["quantity"], int) and not isinstance(line["quantity"], bool)
        assert int(line["quantity"]) == 2
        assert isinstance(line["subtotalCents"], int) and not isinstance(line["subtotalCents"], bool)
        assert line["subtotalCents"] == line["quantity"] * line["pricePerUnitCents"]
        assert not (_collect_keys(line_rows) & _FORBIDDEN_ORDER_KEYS)

        # The inventory snapshot folds the order's unfulfilled gap into the
        # position: unfulfilledIndividualQty went 0 -> 2.
        def position_projected(data: dict[str, Any]) -> bool:
            view = data.get("unitCampaignInventory")
            if not isinstance(view, dict):
                return False
            return any(
                pos["productId"] == caramel_id and pos["unfulfilledIndividualQty"] == 2
                for pos in view.get("positions") or []
            )

        inventory = _poll_until(
            owner, _UNIT_CAMPAIGN_INVENTORY, {"unitCampaignId": unit_campaign_id}, position_projected
        )["unitCampaignInventory"]
        positions = {pos["productId"]: pos for pos in inventory["positions"]}
        assert int(positions[caramel_id]["unfulfilledIndividualQty"]) == 2
    finally:
        _finish_cleanup(cleaner, owner, profile_ids, catalog_id, "public-order dataset resources")
