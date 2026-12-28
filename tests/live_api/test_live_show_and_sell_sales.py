"""Live-API security & numerical-oracle contracts for Show & Sell sales.

Slice 5 of the Show & Sell rebuild: sales, We Owe obligations, and
finalization. Three contract groups, each pinned against the deployed stack:

* **Tenant isolation** — every Slice 5 query/mutation re-reads the unit admin
  grant before touching an event, a sale, an obligation, or a finalization, so
  a contributor or readonly caller with no grant is denied (the unit-admin
  gate answers NOT_FOUND for callers without a grant; a hardened stack may surface
  FORBIDDEN/UNAUTHORIZED — all three count as denials) and no denied write may
  move the event's optimistic-lock version.
* **We Owe & sale revisions** — We Owe quantity on a We-Owe-disabled event is
  a CONFLICT; a custom payment method's snapshot is immutable once a sale
  carries it; a correction appends one revision and freezes the pre-correction
  buyer snapshot; reserve/fulfill moves move kernel stock exactly as the
  planner says (RESERVED_KERNEL spends the reserve, COUNCIL_DIRECT touches
  nothing); voiding a sale whose obligation is partially fulfilled is a
  CONFLICT; voiding a plain sale restores its stock.
* **Cash, rounding, reductions, reopen** — cash reconciliation refuses an
  unexplained adjustment or unexplained discrepancy (INVALID_INPUT) and
  records ``discrepancyCents == -100``; a $100 pool over three scouts splits
  3333/3333/3333 with 1 unassigned cent that blocks finalization until the
  rounding draft assigns it (CONFLICT otherwise, persisted draft via
  ``updateShowAndSellRoundingDraft``); finalizing the morning event
  automatically reduces the afternoon's over-assigned allocation
  (AUTOMATIC_ALLOCATION_REDUCTION, 3 -> 2); reopening supersedes the approved
  finalization, suspends scout credits to zero without moving stock, and a
  re-finalization lands as version 2 APPROVED with version 1 preserved as
  SUPERSEDED.

Contract-first posture: the Slice 5 handler layer is in flight, so the
oracles below are encoded from the committed schema, the pure domain rules
(``src/domain/show_and_sell_sales.py`` / ``money.py``), and the scenario
contracts (SS-SM-05b/07/08/09) they pin — the same numbers the domain unit
tests assert. Past-window events cannot take slots or signups through GraphQL
(those writes require SCHEDULED), so credit events seed their slot/signup rows
directly in DynamoDB and confirm work through the real mutation (ENDED allows
it).

Teardown is zero-Scan: every tracked partition (unit, unit campaign, join
code, membership guard, scout commitment, event lookup, We Owe lookup) is
swept with base-table Query + DeleteItem, then the scout profiles and the
catalog go through GraphQL. Failures warn, or hard-fail under
``LIVE_API_FAIL_ON_CLEANUP_ERROR=1`` — the same contract as ``resource_tracker``.
"""

from __future__ import annotations

import os
import time
import uuid
import warnings
from collections.abc import Iterator
from dataclasses import dataclass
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

# The partition-key prefixes the Show & Sell handlers actually write. A unit
# campaign's ledger rows (events, slots, signups, allocations, sales, We Owe
# obligations, movements) ride UC#<unitId>#<ucUuid>; event lookup pointers ride
# EVENT_LOOKUP#<eventId>; We Owe lookup pointers ride WE_OWE_LOOKUP#<weOweId>;
# scout commitment rows ride SCOUT_COMMIT#<profileId>.
_UNIT_PK = "UNIT#"
_LEDGER_PK = "UC#"
_JOIN_CODE_PK = "JOIN#"
_CAMPAIGN_JOIN_PK = "CAMPAIGN_JOIN#"
_EVENT_LOOKUP_PK = "EVENT_LOOKUP#"
_WE_OWE_LOOKUP_PK = "WE_OWE_LOOKUP#"
_SCOUT_COMMIT_PK = "SCOUT_COMMIT#"

# The contracts this module covers, on every class and test below.
_CONTRACTS = ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC")

# The denial vocabulary: a caller without a grant is refused at the unit-admin gate
# with NOT_FOUND ("Unit not found"); FORBIDDEN/UNAUTHORIZED are the hardened
# stack's equally valid refusals.
_DENIED_CODES = frozenset({"NOT_FOUND", "FORBIDDEN", "UNAUTHORIZED"})

# Catalog prices in cents for the numerical oracles: $30 / $20 / $25.
_CARAMEL_PRICE_CENTS = 3000
_BUTTER_PRICE_CENTS = 2000
_CHOCOLATE_PRICE_CENTS = 2500

# The canonical UTC instant format the domain's timestamps use.
_UTC_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


def _unique_suffix() -> str:
    """A short unique token so concurrent runs never collide on names or codes."""
    return uuid.uuid4().hex[:12]


def _unique_unit_number() -> int:
    """A positive unit number unlikely to collide with another run's Unit."""
    return uuid.uuid4().int % 900000 + 1000


def _idem() -> str:
    """A fresh idempotency key for one sales write."""
    return f"live-sales-{uuid.uuid4().hex}"


def _utc_iso(moment: datetime) -> str:
    """The canonical UTC instant string for event/slot windows."""
    return moment.astimezone(timezone.utc).strftime(_UTC_TIMESTAMP_FORMAT)


def _hours_ago(hours: int) -> str:
    """A canonical UTC instant *hours* before now, anchored to a whole minute."""
    base = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    return _utc_iso(base - timedelta(hours=hours))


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


def _line(product_id: str, immediate_qty: int, we_owe_qty: int) -> dict[str, Any]:
    """One sale line input naming a catalog product and its quantities."""
    return {
        "productId": product_id,
        "immediateQty": immediate_qty,
        "weOweQty": we_owe_qty,
    }


class _ShowSellResourceCleaner:
    """Zero-Scan cleanup for the sales surface (no delete mutations exist).

    For every tracked partition key, a base-table Query (``pk = :pk``) on BOTH
    unit tables (paginated) plus DeleteItem for every row found. No Scan is
    ever issued: each resource is tracked at creation, so the sweep knows
    exactly which partitions to visit.
    """

    def __init__(self) -> None:
        self._units: set[str] = set()
        self._unit_campaigns: set[str] = set()  # UC#-prefixed ids, swept as-is
        self._join_codes: set[str] = set()
        self._scout_campaigns: set[str] = set()  # CAMPAIGN_JOIN# tracked
        self._scout_profiles: set[str] = set()  # SCOUT_COMMIT# tracked
        self._event_ids: set[str] = set()  # EVENT_LOOKUP# tracked
        self._we_owe_ids: set[str] = set()  # WE_OWE_LOOKUP# tracked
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

    def track_we_owe(self, we_owe_id: str) -> None:
        self._we_owe_ids.add(we_owe_id)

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
        # CAMPAIGN_JOIN# scout-campaign membership guards.
        for campaign_id in self._scout_campaigns:
            for pk in self._pk_candidates(_CAMPAIGN_JOIN_PK, campaign_id):
                failures.extend(self._purge_partition(pk))
        # SCOUT_COMMIT# scout commitment rows and their GUARD version row.
        for profile_id in self._scout_profiles:
            for pk in self._pk_candidates(_SCOUT_COMMIT_PK, profile_id):
                failures.extend(self._purge_partition(pk))
        # EVENT_LOOKUP# and WE_OWE_LOOKUP# locator pointers.
        for event_id in self._event_ids:
            for pk in self._pk_candidates(_EVENT_LOOKUP_PK, event_id):
                failures.extend(self._purge_partition(pk))
        for we_owe_id in self._we_owe_ids:
            for pk in self._pk_candidates(_WE_OWE_LOOKUP_PK, we_owe_id):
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

_UNIT_QUERY = """query Unit($unitId: ID!) {
  unit(unitId: $unitId) {
    unitId
    version
  }
}"""

_UPSERT_PAYMENT_METHOD = """mutation UpsertUnitPaymentMethod($input: UpsertUnitPaymentMethodInput!) {
  upsertUnitPaymentMethod(input: $input) {
    paymentMethodId
    displayName
    isActive
    version
  }
}"""

_RECEIPT = """mutation RecordInventoryReceipt($input: RecordInventoryReceiptInput!) {
  recordInventoryReceipt(input: $input) {
    productId
    kernelPhysicalQty
    soldInPossessionQty
    sellableKernelQty
    assignedOpenQty
    unassignedKernelQty
  }
}"""

_UNIT_CAMPAIGN_INVENTORY = """query UnitCampaignInventory($unitCampaignId: ID!) {
  unitCampaignInventory(unitCampaignId: $unitCampaignId) {
    positions {
      productId
      productName
      kernelPhysicalQty
      soldInPossessionQty
      sellableKernelQty
      assignedOpenQty
      unassignedKernelQty
      version
    }
  }
}"""

_DELETE_PROFILE = """mutation DeleteSellerProfile($profileId: ID!) {
  deleteSellerProfile(profileId: $profileId)
}"""

_DELETE_CATALOG = """mutation DeleteCatalog($catalogId: ID!) {
  deleteCatalog(catalogId: $catalogId)
}"""

# ---------------------------------------------------------------------------
# Slice 5 documents: sales, We Owe, rounding draft, finalization, reopen
# ---------------------------------------------------------------------------

# The sale view every sale mutation returns; composed into the three sale
# mutations and the dataset query below.
_SALE_FIELDS = """\
    saleId
    showAndSellId
    status
    revision
    buyerName
    buyerPhone
    buyerEmail
    paymentMethodSnapshot {
      methodCode
      displayName
      otherDetails
    }
    lineItems {
      lineItemId
      productId
      productNameSnapshot
      unitPriceCentsSnapshot
      immediateQty
      weOweQty
      subtotalCents
    }
    totalCents
    priorRevisions {
      revision
      saleAt
      buyerName
      paymentMethodSnapshot {
        methodCode
        displayName
        otherDetails
      }
      lineItems {
        productId
        immediateQty
        weOweQty
        subtotalCents
      }
      totalCents
      reason
    }
    enteredByAccountId
    voidedByAccountId
    voidedAt
    voidReason
    version
"""

_OBLIGATION_FIELDS = """\
    weOweId
    saleId
    productId
    productNameSnapshot
    unitPriceCentsSnapshot
    buyerName
    buyerPhone
    buyerEmail
    originalQty
    fulfilledQty
    cancelledQty
    remainingQty
    reservedQty
    uncoveredQty
    totalValueCents
    status
    closeReason
    fulfillments {
      quantity
      source
    }
    version
"""

_FINALIZATION_FIELDS = """\
    finalizationId
    versionNumber
    status
    previousFinalizationId
    sourceEventVersion
    wholePoolCents
    splitMethod
    cash {
      calculatedExpectedCashCents
      manualAdjustmentCents
      manualAdjustmentReason
      adjustedExpectedCashCents
      actualCashCents
      discrepancyCents
      discrepancyExplanation
    }
    returnLines {
      productId
      productName
      expectedReturnQty
      actualReturnQty
      varianceQty
      reason
    }
    credits {
      profileId
      campaignId
      actualMinutes
      baseShareCents
      roundingCents
      totalCreditCents
    }
    warnings {
      code
      productId
      productName
      sellableKernelQty
      totalAssignedQty
      overageQty
      message
    }
    saleCount
    totalConfirmedMinutes
"""

_CREATE_SALE = f"""mutation CreateShowAndSellSale($input: CreateShowAndSellSaleInput!) {{
  createShowAndSellSale(input: $input) {{
{_SALE_FIELDS}  }}
}}"""

_CORRECT_SALE = f"""mutation CorrectShowAndSellSale($input: CorrectShowAndSellSaleInput!) {{
  correctShowAndSellSale(input: $input) {{
{_SALE_FIELDS}  }}
}}"""

_VOID_SALE = f"""mutation VoidShowAndSellSale($input: VoidShowAndSellSaleInput!) {{
  voidShowAndSellSale(input: $input) {{
{_SALE_FIELDS}  }}
}}"""

_SET_WE_OWE_RESERVATION = """mutation SetWeOweReservation($input: SetWeOweReservationInput!) {
  setWeOweReservation(input: $input) {
    obligation {
      weOweId
      remainingQty
      reservedQty
      uncoveredQty
      fulfilledQty
      status
      closeReason
      version
    }
    position {
      productId
      productName
      kernelPhysicalQty
      soldInPossessionQty
      sellableKernelQty
      unassignedKernelQty
    }
  }
}"""

_FULFILL_WE_OWE = """mutation FulfillWeOwe($input: FulfillWeOweInput!) {
  fulfillWeOwe(input: $input) {
    obligation {
      weOweId
      remainingQty
      reservedQty
      uncoveredQty
      fulfilledQty
      status
      closeReason
      fulfillments {
        quantity
        source
      }
      version
    }
    position {
      productId
      productName
      kernelPhysicalQty
      soldInPossessionQty
      sellableKernelQty
      unassignedKernelQty
    }
  }
}"""

_ASSIGN_SHOW_AND_SELL_INVENTORY = """mutation AssignShowAndSellInventory($input: AssignShowAndSellInventoryInput!) {
  assignShowAndSellInventory(input: $input) {
    event {
      showAndSellId
      version
    }
    allocations {
      productId
      productName
      allocatedQty
      soldQty
      releasedQty
      remainingQty
      status
    }
    positions {
      productId
      productName
      kernelPhysicalQty
      soldInPossessionQty
      sellableKernelQty
      assignedOpenQty
      unassignedKernelQty
    }
    warnings {
      code
      productId
      productName
      sellableKernelQty
      totalAssignedQty
      overageQty
      message
    }
  }
}"""

_CREATE_SHOW_AND_SELL = """mutation CreateShowAndSell($input: CreateShowAndSellInput!) {
  createShowAndSell(input: $input) {
    showAndSellId
    status
    effectiveStatus
    version
    weOweEnabled
    splitMethod
    startAt
    endAt
  }
}"""

_UPDATE_ROUNDING_DRAFT = """mutation UpdateShowAndSellRoundingDraft($input: UpdateShowAndSellRoundingDraftInput!) {
  updateShowAndSellRoundingDraft(input: $input) {
    showAndSellId
    version
    roundingDraft {
      profileId
      cents
    }
  }
}"""

_FINALIZE_SHOW_AND_SELL = f"""mutation FinalizeShowAndSell($input: FinalizeShowAndSellInput!) {{
  finalizeShowAndSell(input: $input) {{
    event {{
      showAndSellId
      status
      effectiveStatus
      version
    }}
    finalization {{
{_FINALIZATION_FIELDS}    }}
    warnings {{
      code
      productId
      productName
      sellableKernelQty
      totalAssignedQty
      overageQty
      message
    }}
    positions {{
      productId
      productName
      kernelPhysicalQty
      soldInPossessionQty
      sellableKernelQty
      assignedOpenQty
      unassignedKernelQty
    }}
  }}
}}"""

_REOPEN_SHOW_AND_SELL = """mutation ReopenShowAndSell($input: ReopenShowAndSellInput!) {
  reopenShowAndSell(input: $input) {
    event {
      showAndSellId
      status
      effectiveStatus
      version
    }
    finalization {
      finalizationId
      versionNumber
      status
      previousFinalizationId
    }
  }
}"""

_CONFIRM_SHOW_AND_SELL_WORK = """mutation ConfirmShowAndSellWork($input: ConfirmShowAndSellWorkInput!) {
  confirmShowAndSellWork(input: $input) {
    profileId
    slotId
    status
    actualMinutes
    version
    confirmedByAccountId
  }
}"""

_SHOW_AND_SELL_DATASET = f"""query ShowAndSellDataset($showAndSellId: ID!, $finalizationVersion: Int) {{
  showAndSellDataset(showAndSellId: $showAndSellId, finalizationVersion: $finalizationVersion) {{
    event {{
      showAndSellId
      status
      effectiveStatus
      version
      weOweEnabled
      splitMethod
      startAt
      endAt
      roundingDraft {{
        profileId
        cents
      }}
    }}
    allocations {{
      productId
      productName
      allocatedQty
      soldQty
      releasedQty
      remainingQty
      status
      version
    }}
    signups {{
      profileId
      slotId
      status
      actualMinutes
      version
    }}
    sales {{
{_SALE_FIELDS}    }}
    weOweObligations {{
{_OBLIGATION_FIELDS}    }}
    finalizationPreview {{
      wholePoolCents
      calculatedExpectedCashCents
      splitMethod
      totalConfirmedMinutes
      unassignedCents
      expectedReturns {{
        productId
        productName
        expectedReturnQty
      }}
      scoutPreviews {{
        profileId
        campaignId
        actualMinutes
        baseShareCents
        roundingCents
        totalCreditCents
      }}
      openWeOweCount
      canFinalize
      blockingReasons
    }}
    finalizations {{
{_FINALIZATION_FIELDS}    }}
    selectedFinalization {{
{_FINALIZATION_FIELDS}    }}
  }}
}}"""

_UNIT_CAMPAIGN_WE_OWE_OBLIGATIONS = """query UnitCampaignWeOweObligations($unitCampaignId: ID!) {
  unitCampaignWeOweObligations(unitCampaignId: $unitCampaignId) {
    weOweId
    status
    closeReason
    originalQty
    fulfilledQty
    remainingQty
    reservedQty
    buyerName
    productId
    totalValueCents
    version
  }
}"""

_UNIT_CAMPAIGN_CREDIT_SUMMARIES = """query UnitCampaignCreditSummaries($unitCampaignId: ID!) {
  unitCampaignCreditSummaries(unitCampaignId: $unitCampaignId) {
    unitCampaignId
    campaignId
    profileId
    sellerName
    approvedAmountCents
    entries {
      showAndSellId
      finalizationId
      amountCents
      actualMinutes
    }
    version
  }
}"""


@dataclass
class _Scout:
    """One joined scout: the profile, its seller campaign, and display name."""

    profile_id: str
    campaign_id: str
    seller_name: str


@dataclass
class _ShowSellStack:
    """The owner-built stack every sales test runs on: unit, campaign, catalog, scouts.

    The owner administers the unit and the unit campaign; the contributor owns
    the three joined scout profiles (one seller campaign each). Events, stock,
    sales, and finalizations are built per test on top of this stack.
    """

    owner: LiveGraphQLClient
    contributor: LiveGraphQLClient
    readonly: LiveGraphQLClient
    cleaner: _ShowSellResourceCleaner
    unit_id: str
    unit_campaign_id: str
    join_code: str
    catalog_id: str
    caramel_id: str
    butter_id: str
    chocolate_id: str
    scouts: list[_Scout]

    # -- reads ---------------------------------------------------------------

    def dataset(self, event_id: str, finalization_version: int | None = None) -> dict[str, Any]:
        """The owner's full dataset for one event."""
        return expect_data(
            self.owner.execute(
                _SHOW_AND_SELL_DATASET,
                {"showAndSellId": event_id, "finalizationVersion": finalization_version},
            ),
            "showAndSellDataset",
        )

    def event_version(self, event_id: str) -> int:
        """The event's current optimistic-lock version, read fresh."""
        return int(self.dataset(event_id)["event"]["version"])

    def sale(self, event_id: str, sale_id: str) -> dict[str, Any]:
        """One sale row from the event's dataset."""
        return next(row for row in self.dataset(event_id)["sales"] if row["saleId"] == sale_id)

    def obligation(self, event_id: str, we_owe_id: str) -> dict[str, Any]:
        """One We Owe obligation row from the event's dataset."""
        return next(row for row in self.dataset(event_id)["weOweObligations"] if row["weOweId"] == we_owe_id)

    def positions(self) -> dict[str, dict[str, Any]]:
        """The unit campaign's inventory positions keyed by productId."""
        snapshot = expect_data(
            self.owner.execute(_UNIT_CAMPAIGN_INVENTORY, {"unitCampaignId": self.unit_campaign_id}),
            "unitCampaignInventory",
        )
        return {row["productId"]: row for row in snapshot["positions"]}

    def position(self, product_id: str) -> dict[str, Any]:
        """One product's inventory position."""
        return self.positions()[product_id]

    def credit_summaries(self) -> dict[str, int]:
        """Each scout profile's approved credit total, keyed by profileId."""
        rows = expect_data(
            self.owner.execute(_UNIT_CAMPAIGN_CREDIT_SUMMARIES, {"unitCampaignId": self.unit_campaign_id}),
            "unitCampaignCreditSummaries",
        )
        return {row["profileId"]: row["approvedAmountCents"] for row in rows}

    def we_owe_obligations(self) -> list[dict[str, Any]]:
        """Every We Owe obligation on the unit campaign (owner read)."""
        return expect_data(
            self.owner.execute(_UNIT_CAMPAIGN_WE_OWE_OBLIGATIONS, {"unitCampaignId": self.unit_campaign_id}),
            "unitCampaignWeOweObligations",
        )

    # -- seeding writes ------------------------------------------------------

    def create_event(
        self, *, we_owe_enabled: bool, start_hours_ago: int, end_hours_ago: int, location: str
    ) -> dict[str, Any]:
        """Create a past-window event; the effective status derives to ENDED."""
        event = expect_data(
            self.owner.execute(
                _CREATE_SHOW_AND_SELL,
                {
                    "input": {
                        "unitCampaignId": self.unit_campaign_id,
                        "locationName": location,
                        "startAt": _hours_ago(start_hours_ago),
                        "endAt": _hours_ago(end_hours_ago),
                        "splitMethod": "EQUAL",
                        "weOweEnabled": we_owe_enabled,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "createShowAndSell",
        )
        self.cleaner.track_event(str(event["showAndSellId"]))
        return event

    def receipt(self, product_id: str, quantity: int) -> dict[str, Any]:
        """Record stock received into the unit campaign's ledger."""
        return expect_data(
            self.owner.execute(
                _RECEIPT,
                {
                    "input": {
                        "unitCampaignId": self.unit_campaign_id,
                        "productId": product_id,
                        "quantity": quantity,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "recordInventoryReceipt",
        )

    def assign(self, event_id: str, product_id: str, quantity: int) -> dict[str, Any]:
        """Assign kernel stock to one event's product; returns allocations, positions, warnings."""
        return expect_data(
            self.owner.execute(
                _ASSIGN_SHOW_AND_SELL_INVENTORY,
                {
                    "input": {
                        "showAndSellId": event_id,
                        "items": [{"productId": product_id, "quantity": quantity}],
                        "expectedVersion": self.event_version(event_id),
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "assignShowAndSellInventory",
        )

    def upsert_payment_method(self, display_name: str, payment_method_id: str | None = None) -> dict[str, Any]:
        """Create or rename one custom payment method on the unit."""
        return expect_data(
            self.owner.execute(
                _UPSERT_PAYMENT_METHOD,
                {
                    "input": {
                        "unitId": self.unit_id,
                        "expectedUnitVersion": self.unit_version(),
                        "paymentMethodId": payment_method_id,
                        "displayName": display_name,
                        "isActive": True,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "upsertUnitPaymentMethod",
        )

    def unit_version(self) -> int:
        """The unit record's version, read fresh for the optimistic-lock guard."""
        return int(expect_data(self.owner.execute(_UNIT_QUERY, {"unitId": self.unit_id}), "unit")["version"])

    # -- sales and We Owe writes (each re-reads its version guards) -----------

    def create_sale(
        self,
        event_id: str,
        *,
        payment_method_code: str,
        line_items: list[dict[str, Any]],
        buyer_name: str | None = None,
        buyer_phone: str | None = None,
        buyer_email: str | None = None,
        other_details: str | None = None,
    ) -> dict[str, Any]:
        """Record a sale at the event under a fresh event-version guard."""
        return expect_data(
            self.owner.execute(
                _CREATE_SALE,
                {
                    "input": {
                        "showAndSellId": event_id,
                        "paymentMethodCode": payment_method_code,
                        "otherDetails": other_details,
                        "buyerName": buyer_name,
                        "buyerPhone": buyer_phone,
                        "buyerEmail": buyer_email,
                        "lineItems": line_items,
                        "expectedEventVersion": self.event_version(event_id),
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "createShowAndSellSale",
        )

    def correct_sale(
        self,
        event_id: str,
        sale_id: str,
        *,
        payment_method_code: str,
        line_items: list[dict[str, Any]],
        buyer_name: str | None = None,
        other_details: str | None = None,
        reason: str,
    ) -> dict[str, Any]:
        """Correct a recorded sale under fresh sale- and event-version guards."""
        sale_version = int(self.sale(event_id, sale_id)["version"])
        return expect_data(
            self.owner.execute(
                _CORRECT_SALE,
                {
                    "input": {
                        "showAndSellId": event_id,
                        "saleId": sale_id,
                        "paymentMethodCode": payment_method_code,
                        "otherDetails": other_details,
                        "buyerName": buyer_name,
                        "lineItems": line_items,
                        "reason": reason,
                        "expectedSaleVersion": sale_version,
                        "expectedEventVersion": self.event_version(event_id),
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "correctShowAndSellSale",
        )

    def void_sale(self, event_id: str, sale_id: str, reason: str) -> GraphQLResult:
        """Void a recorded sale; returns the raw result (probes expect refusals)."""
        sale_version = int(self.sale(event_id, sale_id)["version"])
        return self.owner.execute(
            _VOID_SALE,
            {
                "input": {
                    "showAndSellId": event_id,
                    "saleId": sale_id,
                    "reason": reason,
                    "expectedSaleVersion": sale_version,
                    "expectedEventVersion": self.event_version(event_id),
                    "idempotencyKey": _idem(),
                }
            },
        )

    def set_reservation(self, event_id: str, we_owe_id: str, reserved_qty: int) -> dict[str, Any]:
        """Reserve kernel stock for a We Owe obligation under its version guard."""
        obligation_version = int(self.obligation(event_id, we_owe_id)["version"])
        return expect_data(
            self.owner.execute(
                _SET_WE_OWE_RESERVATION,
                {
                    "input": {
                        "weOweId": we_owe_id,
                        "reservedQty": reserved_qty,
                        "expectedVersion": obligation_version,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "setWeOweReservation",
        )

    def fulfill_we_owe(self, event_id: str, we_owe_id: str, quantity: int, source: str) -> dict[str, Any]:
        """Deliver stock against a We Owe obligation under its version guard."""
        obligation_version = int(self.obligation(event_id, we_owe_id)["version"])
        return expect_data(
            self.owner.execute(
                _FULFILL_WE_OWE,
                {
                    "input": {
                        "weOweId": we_owe_id,
                        "quantity": quantity,
                        "source": source,
                        "expectedVersion": obligation_version,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "fulfillWeOwe",
        )

    def confirm_work(self, event_id: str, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Confirm the scouts' logged work under a fresh event-version guard."""
        return expect_data(
            self.owner.execute(
                _CONFIRM_SHOW_AND_SELL_WORK,
                {
                    "input": {
                        "showAndSellId": event_id,
                        "work": entries,
                        "expectedVersion": self.event_version(event_id),
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "confirmShowAndSellWork",
        )

    def update_rounding_draft(self, event_id: str, assignments: list[dict[str, Any]]) -> dict[str, Any]:
        """Persist the event's draft rounding assignments under its version guard."""
        return expect_data(
            self.owner.execute(
                _UPDATE_ROUNDING_DRAFT,
                {
                    "input": {
                        "showAndSellId": event_id,
                        "roundingAssignments": assignments,
                        "expectedVersion": self.event_version(event_id),
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "updateShowAndSellRoundingDraft",
        )

    def finalize(
        self,
        event_id: str,
        *,
        returns: list[dict[str, Any]],
        manual_cash_adjustment_cents: int,
        actual_cash_cents: int,
        rounding_assignments: list[dict[str, Any]],
        manual_cash_adjustment_reason: str | None = None,
        cash_discrepancy_explanation: str | None = None,
    ) -> GraphQLResult:
        """Finalize the event under a fresh version guard; returns the raw result."""
        return self.owner.execute(
            _FINALIZE_SHOW_AND_SELL,
            {
                "input": {
                    "showAndSellId": event_id,
                    "returns": returns,
                    "manualCashAdjustmentCents": manual_cash_adjustment_cents,
                    "manualCashAdjustmentReason": manual_cash_adjustment_reason,
                    "actualCashCents": actual_cash_cents,
                    "cashDiscrepancyExplanation": cash_discrepancy_explanation,
                    "roundingAssignments": rounding_assignments,
                    "expectedVersion": self.event_version(event_id),
                    "idempotencyKey": _idem(),
                }
            },
        )

    def reopen(self, event_id: str, reason: str) -> dict[str, Any]:
        """Reopen a finalized event under a fresh version guard."""
        return expect_data(
            self.owner.execute(
                _REOPEN_SHOW_AND_SELL,
                {
                    "input": {
                        "showAndSellId": event_id,
                        "reason": reason,
                        "expectedVersion": self.event_version(event_id),
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "reopenShowAndSell",
        )


def _seed_slots_and_signups(
    stack: _ShowSellStack,
    event_id: str,
    slot_id: str,
    label: str,
    signups: list[_Scout],
) -> None:
    """Seed one slot and its ACTIVE signups straight into the ledger.

    Slot upsert and scout signup both require a SCHEDULED effective status,
    which a past-window (ENDED) event can never hold — so the credit event's
    slot map (written onto the event row) and its signup rows (the exact shape
    ``_signup_row`` builds) land via direct DynamoDB writes, and the real
    ``confirmShowAndSellWork`` mutation — allowed on ENDED — supplies the
    confirmed minutes the payout rules read.
    """
    table = stack.cleaner.ledger_table()
    if table is None:
        raise RuntimeError("UNIT_CAMPAIGN_LEDGER_TABLE_NAME is unset; cannot seed credit-event signups")
    now = _utc_iso(datetime.now(timezone.utc))
    # The slot spans the event's whole window, so the confirmable minutes
    # (bounded by the slot's duration) cover every scout's entry.
    event = stack.dataset(event_id)["event"]
    slot: dict[str, Any] = {
        "slotId": slot_id,
        "label": label,
        "startAt": event["startAt"],
        "endAt": event["endAt"],
        "capacity": len(signups),
        "activeCount": len(signups),
        "version": 1,
    }
    table.update_item(
        Key={"pk": stack.unit_campaign_id, "sk": f"EVENT#{event_id}"},
        UpdateExpression="SET slots = :slots",
        ExpressionAttributeValues={":slots": [slot]},
    )
    for scout in signups:
        table.put_item(
            Item={
                "pk": stack.unit_campaign_id,
                "sk": f"SIGNUP#{event_id}#{slot_id}#{scout.profile_id}",
                "status": "ACTIVE",
                "actualMinutes": 0,
                "version": 1,
                "campaignId": scout.campaign_id,
                "profileId": scout.profile_id,
                "showAndSellId": event_id,
                "slotId": slot_id,
                "unitCampaignId": stack.unit_campaign_id,
                "createdAt": now,
                "updatedAt": now,
            }
        )


def _delete_catalog_with_retry(client: LiveGraphQLClient, catalog_id: str) -> list[str]:
    """Delete a catalog, retrying transient CatalogInUse errors from GSI lag.

    Mirrors conftest's ``ResourceTracker._delete_catalog``: campaign deletion
    confirms on the base table while the catalog's usage check queries the
    eventually-consistent catalogId-index GSI, so an immediate delete can
    transiently report a just-deleted campaign as still referencing the
    catalog.
    """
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


@pytest.fixture
def show_sell_sales_stack(live_clients: dict[str, LiveGraphQLClient]) -> Iterator[_ShowSellStack]:
    """Build the sales stack once and tear it down with the zero-Scan cleaner.

    The owner creates the unit plus a PUBLIC catalog (Caramel $30, Butter $20,
    Chocolate $25) and the unit campaign; the contributor creates three scout
    profiles — one seller campaign each, all joined to the unit campaign — and
    the scouts are sorted by profileId so the payout oracles (which sort
    eligible scouts the same way) are deterministic.
    """
    owner = live_clients["owner"]
    contributor = live_clients["contributor"]
    readonly = live_clients["readonly"]
    cleaner = _ShowSellResourceCleaner()
    suffix = _unique_suffix()

    unit = expect_data(
        owner.execute(
            _CREATE_UNIT,
            {
                "input": {
                    "unitType": "Pack",
                    "unitNumber": _unique_unit_number(),
                    "city": f"Springfield {suffix}",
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
                    "catalogName": f"Live Sales Catalog {suffix}",
                    "isPublic": True,
                    "products": [
                        {"productName": f"Caramel {suffix}", "priceCents": _CARAMEL_PRICE_CENTS, "sortOrder": 1},
                        {"productName": f"Butter {suffix}", "priceCents": _BUTTER_PRICE_CENTS, "sortOrder": 2},
                        {"productName": f"Chocolate {suffix}", "priceCents": _CHOCOLATE_PRICE_CENTS, "sortOrder": 3},
                    ],
                }
            },
        ),
        "createCatalog",
    )
    catalog_id = str(catalog["catalogId"])
    by_name = {row["productName"]: str(row["productId"]) for row in catalog["products"]}
    caramel_id = by_name[f"Caramel {suffix}"]
    butter_id = by_name[f"Butter {suffix}"]
    chocolate_id = by_name[f"Chocolate {suffix}"]

    unit_campaign = expect_data(
        owner.execute(
            _CREATE_UNIT_CAMPAIGN,
            {
                "input": {
                    "unitId": unit_id,
                    "campaignName": f"Live Sales Season {suffix}",
                    "campaignYear": 2026,
                    "catalogId": catalog_id,
                    "idempotencyKey": _idem(),
                }
            },
        ),
        "createUnitCampaign",
    )
    unit_campaign_id = str(unit_campaign["unitCampaignId"])
    join_code = str(unit_campaign["joinCode"])
    cleaner.track_unit_campaign(unit_campaign_id)
    cleaner.track_join_code(join_code)

    scouts: list[_Scout] = []
    for index in range(1, 4):
        profile = expect_data(
            contributor.execute(_CREATE_PROFILE, {"input": {"sellerName": f"Sales Scout {index} {suffix}"}}),
            "createSellerProfile",
        )
        profile_id = str(profile["profileId"])
        cleaner.track_scout_profile(profile_id)
        campaign = expect_data(
            contributor.execute(
                _CREATE_CAMPAIGN,
                {
                    "input": {
                        "profileId": profile_id,
                        "campaignName": f"Sales Scout Campaign {index} {suffix}",
                        "campaignYear": 2026,
                        "catalogId": catalog_id,
                    }
                },
            ),
            "createCampaign",
        )
        campaign_id = str(campaign["campaignId"])
        cleaner.track_scout_campaign(campaign_id)
        join = expect_data(
            contributor.execute(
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
        scouts.append(_Scout(profile_id=profile_id, campaign_id=campaign_id, seller_name=str(profile["sellerName"])))
    # The payout rules sort eligible scouts by profileId; keep the same order.
    scouts.sort(key=lambda scout: scout.profile_id)

    stack = _ShowSellStack(
        owner=owner,
        contributor=contributor,
        readonly=readonly,
        cleaner=cleaner,
        unit_id=unit_id,
        unit_campaign_id=unit_campaign_id,
        join_code=join_code,
        catalog_id=catalog_id,
        caramel_id=caramel_id,
        butter_id=butter_id,
        chocolate_id=chocolate_id,
        scouts=scouts,
    )

    try:
        yield stack
    finally:
        # Purge unit/ledger/join/membership/commitment/locator rows FIRST
        # (deleteSellerProfile refuses active memberships), then delete the
        # scout profiles and soft-delete the catalog. Failures warn, or
        # hard-fail under LIVE_API_FAIL_ON_CLEANUP_ERROR=1.
        failures: list[str] = cleaner.cleanup()
        for scout in scouts:
            profile_result = contributor.execute(_DELETE_PROFILE, {"profileId": scout.profile_id})
            if not profile_result.is_ok:
                failures.append(f"deleteSellerProfile {scout.profile_id}: {profile_result.errors!r}")
        failures.extend(_delete_catalog_with_retry(owner, catalog_id))
        if failures:
            detail = "; ".join(failures)
            if os.getenv("LIVE_API_FAIL_ON_CLEANUP_ERROR") == "1":
                pytest.fail(f"show-and-sell sales resource cleanup failed: {detail}")
            warnings.warn(f"show-and-sell sales resource cleanup failed: {detail}", stacklevel=1)


def _echo_returns(preview: dict[str, Any]) -> list[dict[str, Any]]:
    """Return-reconciliation rows echoing the preview's expected returns.

    Finalization demands an exact 1-to-1 coverage of the expected products,
    so echoing each ``expectedReturnQty`` as the actual quantity is the
    zero-variance reconciliation that is well-formed under any check order.
    """
    return [
        {"productId": row["productId"], "actualReturnQty": row["expectedReturnQty"]}
        for row in preview["expectedReturns"]
    ]


def _credits_by_profile(finalization: dict[str, Any]) -> dict[str, int]:
    """The finalization's scout credits keyed by profileId -> totalCreditCents."""
    return {row["profileId"]: row["totalCreditCents"] for row in finalization["credits"]}


def _rounding_by_profile(finalization: dict[str, Any]) -> dict[str, int]:
    """The finalization's rounding cents keyed by profileId -> roundingCents."""
    return {row["profileId"]: row["roundingCents"] for row in finalization["credits"]}


@pytest.mark.live_api
@security_contract(*_CONTRACTS)
class TestSalesSurfaceTenantIsolation:
    """Every Slice 5 sales-surface operation is grant-bound.

    Each Slice 5 query and mutation re-reads the unit-admin grant before it
    touches an event, a sale, an obligation, or a finalization, so a
    contributor or readonly caller without a grant is denied — the gate
    answers NOT_FOUND for callers without a grant, and a hardened stack's
    FORBIDDEN/UNAUTHORIZED refusals count equally — and no denied call moves
    any optimistic-lock version.
    """

    @pytest.mark.live_api
    @security_contract(*_CONTRACTS)
    def test_non_admin_denied_on_sales_we_owe_and_finalization(self, show_sell_sales_stack: _ShowSellStack) -> None:
        stack = show_sell_sales_stack
        event = stack.create_event(
            we_owe_enabled=True, start_hours_ago=4, end_hours_ago=1, location="Isolation Probe Field"
        )
        event_id = str(event["showAndSellId"])
        stack.receipt(stack.chocolate_id, 4)
        stack.assign(event_id, stack.chocolate_id, 3)
        sale1 = stack.create_sale(event_id, payment_method_code="CHECK", line_items=[_line(stack.chocolate_id, 1, 0)])
        sale1_id = str(sale1["saleId"])
        # sale2's we-owe line opens the event's single obligation.
        stack.create_sale(
            event_id,
            payment_method_code="CHECK",
            line_items=[_line(stack.chocolate_id, 0, 1)],
            buyer_name="Probe Buyer",
        )
        obligations = stack.dataset(event_id)["weOweObligations"]
        assert len(obligations) == 1, f"sale2's we-owe line must create exactly one obligation: {obligations!r}"
        obligation_id = str(obligations[0]["weOweId"])

        # The versions are read once: every probe below is denied, so no version
        # moves across the 22 calls, and owner-fresh versions keep each probe's
        # input well-formed even where a validation check could precede the
        # authz gate.
        event_version = stack.event_version(event_id)
        sale_version = int(stack.sale(event_id, sale1_id)["version"])
        obligation_version = int(stack.obligation(event_id, obligation_id)["version"])

        probes: list[tuple[str, str, dict[str, Any]]] = [
            ("showAndSellDataset", _SHOW_AND_SELL_DATASET, {"showAndSellId": event_id}),
            (
                "unitCampaignWeOweObligations",
                _UNIT_CAMPAIGN_WE_OWE_OBLIGATIONS,
                {"unitCampaignId": stack.unit_campaign_id},
            ),
            (
                "unitCampaignCreditSummaries",
                _UNIT_CAMPAIGN_CREDIT_SUMMARIES,
                {"unitCampaignId": stack.unit_campaign_id},
            ),
            (
                "createShowAndSellSale",
                _CREATE_SALE,
                {
                    "input": {
                        "showAndSellId": event_id,
                        "paymentMethodCode": "CHECK",
                        "lineItems": [_line(stack.chocolate_id, 1, 0)],
                        "expectedEventVersion": event_version,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            (
                "correctShowAndSellSale",
                _CORRECT_SALE,
                {
                    "input": {
                        "showAndSellId": event_id,
                        "saleId": sale1_id,
                        "paymentMethodCode": "CHECK",
                        "lineItems": [_line(stack.chocolate_id, 1, 0)],
                        "reason": "Probe correction",
                        "expectedSaleVersion": sale_version,
                        "expectedEventVersion": event_version,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            (
                "voidShowAndSellSale",
                _VOID_SALE,
                {
                    "input": {
                        "showAndSellId": event_id,
                        "saleId": sale1_id,
                        "reason": "Probe void",
                        "expectedSaleVersion": sale_version,
                        "expectedEventVersion": event_version,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            (
                "setWeOweReservation",
                _SET_WE_OWE_RESERVATION,
                {
                    "input": {
                        "weOweId": obligation_id,
                        "reservedQty": 1,
                        "expectedVersion": obligation_version,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            (
                "fulfillWeOwe",
                _FULFILL_WE_OWE,
                {
                    "input": {
                        "weOweId": obligation_id,
                        "quantity": 1,
                        "source": "COUNCIL_DIRECT",
                        "expectedVersion": obligation_version,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            (
                "updateShowAndSellRoundingDraft",
                _UPDATE_ROUNDING_DRAFT,
                {
                    "input": {
                        "showAndSellId": event_id,
                        "roundingAssignments": [],
                        "expectedVersion": event_version,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            (
                "finalizeShowAndSell",
                _FINALIZE_SHOW_AND_SELL,
                {
                    "input": {
                        "showAndSellId": event_id,
                        # The event's only expected return (allocation 3 minus
                        # the 2 sold), so the reconciliation is exact under any
                        # check order; both sales are CHECK, so the cash pool is
                        # 0 and cash 0/0/0 reconciles with zero discrepancy.
                        "returns": [{"productId": stack.chocolate_id, "actualReturnQty": 1}],
                        "manualCashAdjustmentCents": 0,
                        "actualCashCents": 0,
                        "roundingAssignments": [],
                        "expectedVersion": event_version,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            (
                # The one probe whose semantic precondition cannot be met: the
                # event is ENDED but never finalized, so a handler checking
                # finalization status before the authz gate would CONFLICT.
                # Every Slice 5 handler gates on the unit admin first, so this
                # probe relies on that documented gate order.
                "reopenShowAndSell",
                _REOPEN_SHOW_AND_SELL,
                {
                    "input": {
                        "showAndSellId": event_id,
                        "reason": "Probe reopen",
                        "expectedVersion": event_version,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
        ]
        assert len(probes) == 11, "the Slice 5 surface has exactly 11 grant-bound operations"

        for caller in (stack.contributor, stack.readonly):
            for label, document, variables in probes:
                expect_denied(caller.execute(document, variables), _DENIED_CODES)

        # No denied call moved any optimistic-lock version.
        assert stack.event_version(event_id) == event_version
        assert int(stack.sale(event_id, sale1_id)["version"]) == sale_version
        assert int(stack.obligation(event_id, obligation_id)["version"]) == obligation_version


@pytest.mark.live_api
@security_contract(*_CONTRACTS)
class TestWeOweSalesAndPaymentSnapshots:
    """We Owe sales, payment snapshots, corrections, and void boundaries.

    Scenario contracts SS-SM-07/08: a We Owe quantity on a We-Owe-disabled
    event is a CONFLICT; a custom payment method's snapshot is frozen once a
    sale carries it, so renaming the method later must not rewrite history;
    a correction appends exactly one prior revision carrying the
    pre-correction buyer snapshot; reserve/fulfill moves move kernel stock
    exactly as the planner says (RESERVED_KERNEL spends the reserve,
    COUNCIL_DIRECT touches nothing); voiding a sale whose obligation is only
    partially fulfilled is a CONFLICT, while voiding a plain sale restores
    its stock.
    """

    @pytest.mark.live_api
    @security_contract(*_CONTRACTS)
    def test_sales_we_owe_other_payment_and_rename_immutability(self, show_sell_sales_stack: _ShowSellStack) -> None:
        stack = show_sell_sales_stack
        disabled = stack.create_event(
            we_owe_enabled=False, start_hours_ago=4, end_hours_ago=1, location="Disabled Event Field"
        )
        disabled_id = str(disabled["showAndSellId"])
        owe = stack.create_event(we_owe_enabled=True, start_hours_ago=4, end_hours_ago=1, location="We Owe Field")
        owe_id = str(owe["showAndSellId"])
        # Receipt 5, assign 4: one unit stays in unassigned kernel stock so
        # the reservation below has something to reserve.
        stack.receipt(stack.chocolate_id, 5)
        stack.receipt(stack.butter_id, 2)
        stack.assign(owe_id, stack.chocolate_id, 4)
        stack.assign(owe_id, stack.butter_id, 2)

        # SS-SM-07: a We Owe quantity on a We-Owe-disabled event is a CONFLICT
        # ("We Owe is disabled for this Show & Sell"). The disabled event holds
        # no allocation, so an allocation-coverage check would CONFLICT too —
        # whichever check runs first, the probe lands on CONFLICT.
        oversell = stack.owner.execute(
            _CREATE_SALE,
            {
                "input": {
                    "showAndSellId": disabled_id,
                    "paymentMethodCode": "CHECK",
                    "lineItems": [_line(stack.chocolate_id, 1, 2)],
                    "expectedEventVersion": stack.event_version(disabled_id),
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(oversell, "CONFLICT")

        sale1 = stack.create_sale(owe_id, payment_method_code="CHECK", line_items=[_line(stack.chocolate_id, 1, 0)])
        sale1_id = str(sale1["saleId"])
        assert sale1["totalCents"] == _CHOCOLATE_PRICE_CENTS
        assert sale1["paymentMethodSnapshot"]["methodCode"] == "CHECK"
        assert stack.position(stack.chocolate_id)["kernelPhysicalQty"] == 4

        # A custom payment method joins the unit.
        venmo = stack.upsert_payment_method("Venmo")
        venmo_id = str(venmo["paymentMethodId"])

        # An immediate + owed sale under the custom method: the owed quantity
        # opens one obligation carrying the buyer's snapshot.
        sale2 = stack.create_sale(
            owe_id,
            payment_method_code=venmo_id,
            line_items=[_line(stack.chocolate_id, 1, 2)],
            buyer_name="Quinn",
        )
        sale2_id = str(sale2["saleId"])
        assert sale2["totalCents"] == 3 * _CHOCOLATE_PRICE_CENTS  # 1 immediate + 2 owed, $25 each
        assert stack.position(stack.chocolate_id)["kernelPhysicalQty"] == 3
        obligation = next(row for row in stack.dataset(owe_id)["weOweObligations"] if row["saleId"] == sale2_id)
        obligation_id = str(obligation["weOweId"])
        assert obligation["buyerName"] == "Quinn"
        assert obligation["buyerPhone"] is None
        assert obligation["buyerEmail"] is None
        assert obligation["originalQty"] == 2
        assert obligation["fulfilledQty"] == 0
        assert obligation["remainingQty"] == 2
        assert obligation["status"] == "OPEN"
        assert obligation["totalValueCents"] == 2 * _CHOCOLATE_PRICE_CENTS

        # SS-SM-08: the payment-method snapshot is immutable — renaming the
        # method after the sale must not rewrite the sale's history.
        stack.upsert_payment_method("Venmo Renamed", payment_method_id=venmo_id)
        reloaded_sale2 = stack.sale(owe_id, sale2_id)
        assert reloaded_sale2["paymentMethodSnapshot"]["methodCode"] == venmo_id
        assert reloaded_sale2["paymentMethodSnapshot"]["displayName"] == "Venmo"

        # A correction appends one revision and freezes the pre-correction
        # buyer snapshot (sale1 was recorded without a buyer name).
        corrected = stack.correct_sale(
            owe_id,
            sale1_id,
            payment_method_code="CHECK",
            line_items=[_line(stack.chocolate_id, 1, 0)],
            buyer_name="Renamed Buyer",
            reason="Buyer name corrected at the register",
        )
        assert corrected["revision"] == 2
        assert len(corrected["priorRevisions"]) == 1
        prior = corrected["priorRevisions"][0]
        assert prior["revision"] == 1
        assert prior["buyerName"] is None
        assert prior["paymentMethodSnapshot"]["methodCode"] == "CHECK"
        assert corrected["buyerName"] == "Renamed Buyer"

        # Reserving kernel stock spends the reserve: the reserved unit leaves
        # sellable stock and lands in sold-in-possession; physical stays put.
        stack.set_reservation(owe_id, obligation_id, 1)
        assert stack.obligation(owe_id, obligation_id)["reservedQty"] == 1
        assert stack.position(stack.chocolate_id)["kernelPhysicalQty"] == 3
        assert stack.position(stack.chocolate_id)["soldInPossessionQty"] == 1

        # Fulfilling from the reserve delivers the reserved unit.
        stack.fulfill_we_owe(owe_id, obligation_id, 1, "RESERVED_KERNEL")
        mid = stack.obligation(owe_id, obligation_id)
        assert mid["fulfilledQty"] == 1
        assert mid["remainingQty"] == 1
        assert mid["status"] == "OPEN"
        assert stack.position(stack.chocolate_id)["kernelPhysicalQty"] == 2
        assert stack.position(stack.chocolate_id)["soldInPossessionQty"] == 0

        # Voiding a sale whose obligation is only partially fulfilled is a
        # CONFLICT — the probe sits between the two fulfillments.
        partial_void = stack.void_sale(owe_id, sale2_id, "Buyer returned the goods early")
        _expect_error(partial_void, "CONFLICT")

        # The council-direct fulfillment closes the obligation without touching
        # kernel stock.
        stack.fulfill_we_owe(owe_id, obligation_id, 1, "COUNCIL_DIRECT")
        closed = stack.obligation(owe_id, obligation_id)
        assert closed["fulfilledQty"] == 2
        assert closed["remainingQty"] == 0
        assert closed["status"] == "CLOSED"
        assert closed["closeReason"] == "FULFILLED"
        assert stack.position(stack.chocolate_id)["kernelPhysicalQty"] == 2
        assert stack.position(stack.chocolate_id)["soldInPossessionQty"] == 0

        # An OTHER payment sale snapshots its free-text details.
        sale3 = stack.create_sale(
            owe_id,
            payment_method_code="OTHER",
            line_items=[_line(stack.butter_id, 1, 0)],
            other_details="Check number 4242",
        )
        sale3_id = str(sale3["saleId"])
        assert sale3["totalCents"] == _BUTTER_PRICE_CENTS
        assert sale3["paymentMethodSnapshot"]["methodCode"] == "OTHER"
        assert sale3["paymentMethodSnapshot"]["otherDetails"] == "Check number 4242"
        assert stack.position(stack.butter_id)["kernelPhysicalQty"] == 1

        # Voiding a plain sale restores its stock.
        voided = expect_data(stack.void_sale(owe_id, sale3_id, "Buyer paid in a later visit"), "voidShowAndSellSale")
        assert voided["status"] == "VOIDED"
        assert voided["voidReason"] == "Buyer paid in a later visit"
        assert stack.position(stack.butter_id)["kernelPhysicalQty"] == 2


@pytest.mark.live_api
@security_contract(*_CONTRACTS)
class TestCashRoundingReductionAndReopen:
    """Cash reconciliation, the rounding block, auto-reduction, and reopen.

    Scenario contracts SS-SM-05b/07/08/09: cash reconciliation refuses an
    unexplained adjustment or an unexplained discrepancy (INVALID_INPUT) and
    records ``discrepancyCents == -100``; a $100 pool over three scouts splits
    3333/3333/3333 with one unassigned cent that blocks finalization until the
    rounding draft assigns it (CONFLICT otherwise, persisted draft via
    ``updateShowAndSellRoundingDraft``); finalizing the morning event
    automatically reduces the afternoon's over-assigned allocation
    (AUTOMATIC_ALLOCATION_REDUCTION, 3 -> 2); reopening supersedes the
    approved finalization and suspends scout credits to zero without moving
    stock, and the re-finalization lands as version 2 APPROVED with version 1
    preserved as SUPERSEDED.
    """

    @pytest.mark.live_api
    @security_contract(*_CONTRACTS)
    def test_cash_reconciliation_rounding_block_auto_reduce_and_reopen(
        self, show_sell_sales_stack: _ShowSellStack
    ) -> None:
        stack = show_sell_sales_stack
        first, middle, last = stack.scouts
        cash_event = stack.create_event(
            we_owe_enabled=False, start_hours_ago=8, end_hours_ago=7, location="Council Room"
        )
        cash_id = str(cash_event["showAndSellId"])
        credit_event = stack.create_event(
            we_owe_enabled=False, start_hours_ago=7, end_hours_ago=6, location="Community Center"
        )
        credit_id = str(credit_event["showAndSellId"])
        morning_event = stack.create_event(
            we_owe_enabled=True, start_hours_ago=5, end_hours_ago=3, location="Morning Market"
        )
        morning_id = str(morning_event["showAndSellId"])
        afternoon_event = stack.create_event(
            we_owe_enabled=False, start_hours_ago=2, end_hours_ago=1, location="Afternoon Fair"
        )
        afternoon_id = str(afternoon_event["showAndSellId"])

        # SS-SM-07 cash reconciliation: an adjustment demands a reason, and a
        # discrepancy demands an explanation. The cash event has no sales, so
        # the calculated pool is 0 and returns reconcile against an empty plan.
        adjustment_no_reason = stack.finalize(
            cash_id,
            returns=[],
            manual_cash_adjustment_cents=1000,
            actual_cash_cents=1000,
            rounding_assignments=[],
        )
        _expect_error(adjustment_no_reason, "INVALID_INPUT")
        unexplained = stack.finalize(
            cash_id,
            returns=[],
            manual_cash_adjustment_cents=1000,
            manual_cash_adjustment_reason="Deposit counted twice",
            actual_cash_cents=900,
            rounding_assignments=[],
        )
        _expect_error(unexplained, "INVALID_INPUT")
        explained = stack.finalize(
            cash_id,
            returns=[],
            manual_cash_adjustment_cents=1000,
            manual_cash_adjustment_reason="Deposit counted twice",
            actual_cash_cents=900,
            cash_discrepancy_explanation="Drawer short a ten-dollar bill",
            rounding_assignments=[],
        )
        cash_summary = expect_data(explained, "finalizeShowAndSell")["finalization"]["cash"]
        assert cash_summary["calculatedExpectedCashCents"] == 0
        assert cash_summary["manualAdjustmentCents"] == 1000
        assert cash_summary["adjustedExpectedCashCents"] == 1000
        assert cash_summary["actualCashCents"] == 900
        assert cash_summary["discrepancyCents"] == -100
        assert cash_summary["discrepancyExplanation"] == "Drawer short a ten-dollar bill"

        # The credit event: stock sold in full, three scouts confirmed for 30
        # minutes each, a $100 cash sale. Past-window events cannot take slots
        # or signups through GraphQL, so the slot/signup rows are seeded
        # directly and the real confirm mutation supplies the minutes.
        stack.receipt(stack.chocolate_id, 4)
        stack.assign(credit_id, stack.chocolate_id, 4)
        slot_id = f"slot-{_unique_suffix()}"
        _seed_slots_and_signups(stack, credit_id, slot_id, "Council Shift", stack.scouts)
        work = stack.confirm_work(
            credit_id,
            [{"slotId": slot_id, "profileId": scout.profile_id, "actualMinutes": 30} for scout in stack.scouts],
        )
        assert len(work) == 3
        sale = stack.create_sale(credit_id, payment_method_code="CASH", line_items=[_line(stack.chocolate_id, 4, 0)])
        assert sale["totalCents"] == 4 * _CHOCOLATE_PRICE_CENTS  # $100
        assert stack.position(stack.chocolate_id)["kernelPhysicalQty"] == 0

        # The pool splits 3333/3333/3333 with one unassigned cent, which blocks
        # finalization until the rounding assignments cover it.
        preview = stack.dataset(credit_id)["finalizationPreview"]
        assert preview["wholePoolCents"] == 4 * _CHOCOLATE_PRICE_CENTS
        assert preview["calculatedExpectedCashCents"] == 4 * _CHOCOLATE_PRICE_CENTS
        assert preview["unassignedCents"] == 1
        assert len(preview["scoutPreviews"]) == 3
        assert {row["profileId"] for row in preview["scoutPreviews"]} == {
            first.profile_id,
            middle.profile_id,
            last.profile_id,
        }
        assert all(row["baseShareCents"] == 3333 for row in preview["scoutPreviews"])
        assert preview["canFinalize"] is False
        assert any("unassigned cent" in reason for reason in preview["blockingReasons"])

        blocked = stack.finalize(
            credit_id,
            returns=_echo_returns(preview),
            manual_cash_adjustment_cents=0,
            actual_cash_cents=4 * _CHOCOLATE_PRICE_CENTS,
            rounding_assignments=[],
        )
        _expect_error(blocked, "CONFLICT")

        # A draft assignment beyond the unassigned balance is refused.
        overdraft = stack.owner.execute(
            _UPDATE_ROUNDING_DRAFT,
            {
                "input": {
                    "showAndSellId": credit_id,
                    "roundingAssignments": [{"profileId": first.profile_id, "cents": 2}],
                    "expectedVersion": stack.event_version(credit_id),
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(overdraft, "INVALID_INPUT")

        # The valid draft persists on the event and on a fresh dataset read.
        draft = stack.update_rounding_draft(credit_id, [{"profileId": middle.profile_id, "cents": 1}])
        assert draft["roundingDraft"] == [{"profileId": middle.profile_id, "cents": 1}]
        assert stack.dataset(credit_id)["event"]["roundingDraft"] == [{"profileId": middle.profile_id, "cents": 1}]

        # Finalization v1: the middle scout absorbs the unassigned cent.
        finalized_v1 = expect_data(
            stack.finalize(
                credit_id,
                returns=_echo_returns(preview),
                manual_cash_adjustment_cents=0,
                actual_cash_cents=4 * _CHOCOLATE_PRICE_CENTS,
                rounding_assignments=[{"profileId": middle.profile_id, "cents": 1}],
            ),
            "finalizeShowAndSell",
        )["finalization"]
        assert finalized_v1["versionNumber"] == 1
        assert finalized_v1["status"] == "APPROVED"
        credits_v1 = _credits_by_profile(finalized_v1)
        assert credits_v1 == {first.profile_id: 3333, middle.profile_id: 3334, last.profile_id: 3333}
        assert _rounding_by_profile(finalized_v1) == {
            first.profile_id: 0,
            middle.profile_id: 1,
            last.profile_id: 0,
        }
        assert stack.credit_summaries() == credits_v1

        # Reopening suspends the approved finalization and zeroes the scouts'
        # credits without moving any stock. Run this BEFORE morning_id settles
        # so sum(credit_summaries) isolates credit_id cleanly.
        before = stack.position(stack.chocolate_id)
        reopened = stack.reopen(credit_id, "Council asked for a re-count")
        assert reopened["event"]["effectiveStatus"] == "REOPENED"
        assert reopened["finalization"]["finalizationId"] == finalized_v1["finalizationId"]
        assert reopened["finalization"]["versionNumber"] == 1
        after = stack.position(stack.chocolate_id)
        for field in ("kernelPhysicalQty", "soldInPossessionQty", "assignedOpenQty", "unassignedKernelQty"):
            assert after[field] == before[field], f"reopen moved {field}: {before[field]} -> {after[field]}"
        # Credits suspend to zero; the assertion is robust to rows being
        # removed outright or zeroed in place.
        assert sum(stack.credit_summaries().values()) == 0

        # The re-finalization lands as version 2: the first scout absorbs the
        # cent this time, version 1 is preserved as SUPERSEDED, and the
        # summaries are restored.
        preview_v2 = stack.dataset(credit_id)["finalizationPreview"]
        finalized_v2 = expect_data(
            stack.finalize(
                credit_id,
                returns=_echo_returns(preview_v2),
                manual_cash_adjustment_cents=0,
                actual_cash_cents=4 * _CHOCOLATE_PRICE_CENTS,
                rounding_assignments=[{"profileId": first.profile_id, "cents": 1}],
            ),
            "finalizeShowAndSell",
        )["finalization"]
        assert finalized_v2["versionNumber"] == 2
        assert finalized_v2["status"] == "APPROVED"
        assert finalized_v2["previousFinalizationId"] == finalized_v1["finalizationId"]
        credits_v2 = _credits_by_profile(finalized_v2)
        assert credits_v2 == {first.profile_id: 3334, middle.profile_id: 3333, last.profile_id: 3333}
        assert stack.credit_summaries() == credits_v2
        superseded = stack.dataset(credit_id, finalization_version=1)["selectedFinalization"]
        assert superseded is not None
        assert superseded["status"] == "SUPERSEDED"
        history = stack.dataset(credit_id)["finalizations"]
        assert len(history) == 2
        assert {row["status"] for row in history} == {"APPROVED", "SUPERSEDED"}

        # The morning event buys stock back (physical 0 -> 4) and assigns 3
        # cleanly; the afternoon event's assignment of 3 then over-assigns the
        # 4-unit stock across both windows and warns SEQUENTIAL_OVER_ASSIGNMENT.
        stack.receipt(stack.chocolate_id, 4)
        morning_assign = stack.assign(morning_id, stack.chocolate_id, 3)
        assert morning_assign["warnings"] == []
        afternoon_assign = stack.assign(afternoon_id, stack.chocolate_id, 3)
        over_assigned = [
            warning for warning in afternoon_assign["warnings"] if warning["code"] == "SEQUENTIAL_OVER_ASSIGNMENT"
        ]
        assert len(over_assigned) == 1
        warning = over_assigned[0]
        assert warning["productId"] == stack.chocolate_id
        assert warning["sellableKernelQty"] == 4
        assert warning["totalAssignedQty"] == 6
        assert warning["overageQty"] == 2

        # SS-SM-05b: confirm one scout for the $50 morning sale, then sell 2
        # immediate boxes (CHECK payment so cash reconciliation stays 0/0/0).
        # Physical stock drops immediately from 4 -> 2, and remaining morning
        # allocation drops from 3 -> 1.
        morning_slot_id = f"slot-{_unique_suffix()}"
        _seed_slots_and_signups(stack, morning_id, morning_slot_id, "Morning Shift", [first])
        stack.confirm_work(
            morning_id,
            [{"slotId": morning_slot_id, "profileId": first.profile_id, "actualMinutes": 60}],
        )
        morning_sale = stack.create_sale(
            morning_id,
            payment_method_code="CHECK",
            line_items=[_line(stack.chocolate_id, 2, 0)],
            buyer_name="Nora Cash",
        )
        assert morning_sale["totalCents"] == 2 * _CHOCOLATE_PRICE_CENTS
        assert stack.position(stack.chocolate_id)["kernelPhysicalQty"] == 2
        morning_allocation = next(
            row for row in stack.dataset(morning_id)["allocations"] if row["productId"] == stack.chocolate_id
        )
        assert morning_allocation["soldQty"] == 2
        assert morning_allocation["remainingQty"] == 1

        # Finalizing the morning event with actual return == expected return (1,
        # variance 0) leaves physical at 2 and automatically reduces the
        # afternoon's over-assigned allocation from 3 to 2.
        morning_preview = stack.dataset(morning_id)["finalizationPreview"]
        assert morning_preview["wholePoolCents"] == 2 * _CHOCOLATE_PRICE_CENTS
        assert morning_preview["canFinalize"] is True
        settled = expect_data(
            stack.finalize(
                morning_id,
                returns=_echo_returns(morning_preview),
                manual_cash_adjustment_cents=0,
                actual_cash_cents=0,
                rounding_assignments=[],
            ),
            "finalizeShowAndSell",
        )
        reduction = [item for item in settled["warnings"] if item["code"] == "AUTOMATIC_ALLOCATION_REDUCTION"]
        assert len(reduction) == 1
        reduced = reduction[0]
        assert reduced["productId"] == stack.chocolate_id
        # AllocationWarning carries no event id; the message names the reduced event.
        assert afternoon_id in reduced["message"]
        assert reduced["sellableKernelQty"] == 2
        assert reduced["totalAssignedQty"] == 3
        assert reduced["overageQty"] == 1
        settled_positions = {row["productId"]: row for row in settled["positions"]}
        assert settled_positions[stack.chocolate_id]["kernelPhysicalQty"] == 2

        afternoon_allocation = next(
            row for row in stack.dataset(afternoon_id)["allocations"] if row["productId"] == stack.chocolate_id
        )
        assert afternoon_allocation["allocatedQty"] == 3
        assert afternoon_allocation["soldQty"] == 0
        assert afternoon_allocation["remainingQty"] == 2
        assert afternoon_allocation["releasedQty"] == 1
        assert afternoon_allocation["status"] == "OPEN"
