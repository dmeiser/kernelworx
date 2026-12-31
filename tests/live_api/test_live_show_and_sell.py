"""Live-API security contracts for the Show & Sell scheduling surface
(rebuild slice 3B).

Covers the three contracts the manifest introduces for this slice (provenance:
the Show & Sell design package, commit 111bb574 — there is no legacy Vitest
suite to inherit):

* SEC-UNIT-TENANT-ISOLATION — the Show & Sell admin surface is grant-bound:
  every admin query and mutation re-reads the caller's current
  ``UnitAccessGrant``, so a cross-Unit user and a global application ADMIN
  with no Unit grant both answer ``NOT_FOUND``/``FORBIDDEN`` without
  disclosing existence, a READ-share holder and a scout participant cannot
  call admin mutations, and a refused write never advances the event's
  ``version``.
* SEC-PARTICIPANT-PROJECTION — the scout-facing surface
  (``scoutCampaignOpportunities``, ``signupScoutForShowAndSellSlot``,
  ``cancelShowAndSellSignup``) returns whitelisted participant-safe shapes
  only: a recursive raw-JSON scan of every participant response proves ZERO
  forbidden keys (stock quantities, buyer identity, confirmation actors,
  other-scout data, finalization ids) appear at any depth; an unjoined scout
  is refused, a READ-only share cannot sign up, a participant cannot cancel
  another scout's signup, and on an ACTIVE event a participant can cancel an
  upcoming slot's signup but not a started slot's.
* SEC-INVENTORY-CUSTODY-OCC — allocations move ledger stock through bounded
  windows: a candidate that would push CONCURRENT assignments past the
  sellable kernel stock is a ``CONFLICT`` (with zero partial writes), while
  sequential windows that over-assign in total land with a
  ``SEQUENTIAL_OVER_ASSIGNMENT`` warning; overlapping slots are refused while
  adjacent (half-open) slots succeed; a capacity race yields exactly one
  winner and one ``CONFLICT`` loser; an unlocked-event cancellation releases
  allocations and signups (pre-start or mid-event), a FINALIZED or CANCELLED
  event refuses cancellation,
  and work confirmation is bounded to ``0..slot duration`` and refused while
  the event is still SCHEDULED.

The Show & Sell surface has NO delete mutations, so cleanup is a direct
DynamoDB operation: for every tracked partition key, a base-table Query
(zero Scan) on BOTH the units table and the unit-campaign-ledger table plus
a DeleteItem per item found. The pk spellings follow the slice's data model:
unit campaigns and their memberships ride the unit's ``UNIT#`` partition,
ledger rows ride ``UC#<unitId>#<ucUuid>`` (swept as-is — the id already
carries the prefix), a join code's pointer rides ``JOIN#``, a scout campaign's
membership guard rides ``CAMPAIGN_JOIN#``, an event's allocation and signup
rows ride ``EVENT_LOOKUP#<showAndSellId>`` and ``SCOUT_COMMIT#<profileId>``,
and scout orders ride the orders table by campaignId. Cleanup failures warn,
or hard-fail under ``LIVE_API_FAIL_ON_CLEANUP_ERROR=1`` — the same contract
as ``resource_tracker``.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
import warnings
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import urlopen
from zoneinfo import ZoneInfo

import boto3
import pytest

from tests.live_api.client import (
    GraphQLResult,
    LiveGraphQLClient,
    expect_data,
    expect_denied,
    s3_presigned_post_upload,
    security_contract,
)
from tests.live_api.conftest import resolve_table_name

# The partition-key prefixes the Show & Sell handlers actually write. A unit
# campaign's metadata/memberships ride the unit's UNIT# partition; the ledger
# rows ride UC#<unitId>#<ucUuid>; a join code's pointer rides JOIN#; a scout
# campaign's membership guard rides CAMPAIGN_JOIN#; an event's allocation and
# signup rows ride EVENT_LOOKUP#<showAndSellId> and SCOUT_COMMIT#<profileId>.
_UNIT_PK = "UNIT#"
_LEDGER_PK = "UC#"
_JOIN_CODE_PK = "JOIN#"
_CAMPAIGN_JOIN_PK = "CAMPAIGN_JOIN#"
_EVENT_PK = "EVENT_LOOKUP#"
_SCOUT_COMMIT_PK = "SCOUT_COMMIT#"

# AWSDateTime-compatible timestamp format for event/slot windows.
_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_CANONICAL_TS = "%Y-%m-%dT%H:%M:%S.%fZ"  # the format the domain canonicalizes and the API stores

# The keys a participant response must NEVER carry at any depth: stock
# quantities, buyer identity, confirmation actors, other-scout data, and
# finalization ids. The participant projections whitelist their shapes; this
# list is the negative half of that contract, scanned recursively over the
# raw wire body.
_FORBIDDEN_PARTICIPANT_KEYS = frozenset(
    {
        "confirmedByAccountId",
        "confirmedAt",
        "actorAccountId",
        "signedUpByAccountId",
        "allocatedQty",
        "remainingQty",
        "kernelPhysicalQty",
        "customerName",
        "customerPhone",
        "otherDetails",
        "approvedFinalizationId",
        "otherScoutProfileId",
    }
)


def _unique_suffix() -> str:
    """A short unique token so concurrent runs never collide on names or codes."""
    return uuid.uuid4().hex[:12]


def _unique_unit_number() -> int:
    """A positive unit number unlikely to collide with another run's Unit."""
    return uuid.uuid4().int % 900000 + 1000


def _idem() -> str:
    """A fresh idempotency key for one Show & Sell write."""
    return f"live-show-sell-{uuid.uuid4().hex}"


def _at_offset(minutes: int) -> str:
    """An AWSDateTime instant *minutes* from now.

    Whole-minute offsets keep every event/slot window a whole-minute span
    (the domain rejects sub-minute and non-whole-minute windows), and the
    truncation to whole seconds never moves a window across a status
    boundary that the tests pin (offsets are ±60 minutes or more).
    """
    moment = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    return moment.strftime(_TIME_FORMAT)


class _ShowAndSellResourceCleaner:
    """Zero-Scan cleanup for the Show & Sell surface (no delete mutations exist).

    For every tracked partition key, a base-table Query (``pk = :pk``) on BOTH
    the units table and the unit-campaign-ledger table plus a DeleteItem per
    item found. Each identifier is swept under its prefix and on both tables;
    a unit campaign id already carries its ``UC#`` prefix, so it is swept
    as-is — never double-prefixed. Show & Sell rows ride the ledger: event
    allocations/signups key off ``EVENT_LOOKUP#``/``SCOUT_COMMIT#`` partitions
    and scout orders are swept from the orders table by campaignId.
    """

    def __init__(self) -> None:
        self._units: set[str] = set()
        self._unit_campaigns: set[str] = set()  # UC#-prefixed ids, swept as-is
        self._join_codes: set[str] = set()
        self._scout_campaigns: set[str] = set()  # CAMPAIGN_JOIN# tracked
        self._scout_profiles: set[str] = set()  # SCOUT_COMMIT# tracked
        self._events: set[str] = set()  # EVENT_LOOKUP# tracked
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
        # Signup rows ride SCOUT_COMMIT#<profileId> on the ledger.
        self._scout_profiles.add(profile_id)

    def track_show_and_sell(self, show_and_sell_id: str) -> None:
        # Allocation and signup rows ride EVENT_LOOKUP#<showAndSellId>.
        self._events.add(show_and_sell_id)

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
        # EVENT_LOOKUP# event allocation/signup rows.
        for show_and_sell_id in self._events:
            for pk in self._pk_candidates(_EVENT_PK, show_and_sell_id):
                failures.extend(self._purge_partition(pk))
        # SCOUT_COMMIT# scout signup rows.
        for profile_id in self._scout_profiles:
            for pk in self._pk_candidates(_SCOUT_COMMIT_PK, profile_id):
                failures.extend(self._purge_partition(pk))
        return failures


# ---------------------------------------------------------------------------
# Stack-setup documents (unit, catalog, unit campaign, scout profile/campaign, share)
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

_SHARE_PROFILE = """mutation ShareProfileDirect($input: ShareProfileDirectInput!) {
  shareProfileDirect(input: $input) {
    profileId
    targetAccountId
    permissions
  }
}"""

_REVOKE_SHARE = """mutation RevokeShare($input: RevokeShareInput!) {
  revokeShare(input: $input)
}"""

_DELETE_PROFILE = """mutation DeleteSellerProfile($profileId: ID!) {
  deleteSellerProfile(profileId: $profileId)
}"""

_DELETE_CATALOG = """mutation DeleteCatalog($catalogId: ID!) {
  deleteCatalog(catalogId: $catalogId)
}"""

# ---------------------------------------------------------------------------
# Show & Sell query documents
# ---------------------------------------------------------------------------

_UNIT_CAMPAIGN_SHOW_AND_SELLS = """query UnitCampaignShowAndSells($unitCampaignId: ID!) {
  unitCampaignShowAndSells(unitCampaignId: $unitCampaignId) {
    showAndSellId
    unitId
    unitCampaignId
    locationName
    startAt
    endAt
    status
    effectiveStatus
    version
    slots {
      slotId
      label
      startAt
      endAt
      capacity
      activeCount
      version
    }
  }
}"""

_SHOW_AND_SELL_SCHEDULE = """query ShowAndSellSchedule($showAndSellId: ID!) {
  showAndSellSchedule(showAndSellId: $showAndSellId) {
    event {
      showAndSellId
      unitId
      unitCampaignId
      status
      effectiveStatus
      version
      cancellationReason
    }
    unitTimezone
    allocations {
      productId
      productName
      status
      allocatedQty
      soldQty
      releasedQty
      remainingQty
      version
    }
    signups {
      profileId
      slotId
      campaignId
      status
      actualMinutes
      confirmedByAccountId
      confirmedAt
      version
    }
  }
}"""

_SCOUT_OPPORTUNITIES = """query ScoutCampaignOpportunities($campaignId: ID!, $includePast: Boolean) {
  scoutCampaignOpportunities(campaignId: $campaignId, includePast: $includePast) {
    showAndSellId
    unitId
    unitDisplayName
    unitTimezone
    unitCampaignId
    campaignName
    locationName
    address
    startAt
    endAt
    effectiveStatus
    slots {
      slotId
      label
      startAt
      endAt
      capacity
      activeCount
      version
    }
    mySignups {
      showAndSellId
      slotId
      unitCampaignId
      profileId
      campaignId
      status
      actualMinutes
      version
    }
  }
}"""

# ---------------------------------------------------------------------------
# Unit payment QR documents (the participant QR download surface)
# ---------------------------------------------------------------------------

_UNIT_VERSION_QUERY = """query UnitVersion($unitId: ID!) {
  unit(unitId: $unitId) {
    version
  }
}"""

_UPSERT_PAYMENT_METHOD = """mutation UpsertUnitPaymentMethod($input: UpsertUnitPaymentMethodInput!) {
  upsertUnitPaymentMethod(input: $input) {
    paymentMethodId
    displayName
    hasQrCode
    version
  }
}"""

_REQUEST_QR_UPLOAD = """mutation RequestUnitPaymentMethodQrUpload($input: RequestUnitPaymentMethodQrUploadInput!) {
  requestUnitPaymentMethodQrUpload(input: $input) {
    uploadUrl
    fields
    s3Key
    paymentMethodId
  }
}"""

_CONFIRM_QR_UPLOAD = """mutation ConfirmUnitPaymentMethodQrUpload($input: ConfirmUnitPaymentMethodQrUploadInput!) {
  confirmUnitPaymentMethodQrUpload(input: $input) {
    paymentMethodId
    hasQrCode
    qrCodeUrl
    version
  }
}"""

_PARTICIPANT_QR_DOWNLOAD_URL = """query ParticipantPaymentMethodQrDownloadUrl($campaignId: ID!, $paymentMethodId: ID!) {
  participantPaymentMethodQrDownloadUrl(campaignId: $campaignId, paymentMethodId: $paymentMethodId)
}"""

# ---------------------------------------------------------------------------
# Show & Sell mutation documents
# ---------------------------------------------------------------------------

_RECEIPT = """mutation RecordInventoryReceipt($input: RecordInventoryReceiptInput!) {
  recordInventoryReceipt(input: $input) {
    productId
    kernelPhysicalQty
    sellableKernelQty
    unassignedKernelQty
    version
  }
}"""

_CREATE_EVENT = """mutation CreateShowAndSell($input: CreateShowAndSellInput!) {
  createShowAndSell(input: $input) {
    showAndSellId
    unitId
    unitCampaignId
    locationName
    startAt
    endAt
    status
    effectiveStatus
    version
  }
}"""

_CANCEL_EVENT = """mutation CancelShowAndSell($input: CancelShowAndSellInput!) {
  cancelShowAndSell(input: $input) {
    showAndSellId
    status
    effectiveStatus
    version
    cancellationReason
  }
}"""

_UPDATE_EVENT = """mutation UpdateShowAndSell($input: UpdateShowAndSellInput!) {
  updateShowAndSell(input: $input) {
    showAndSellId
    startAt
    endAt
    status
    effectiveStatus
    version
    slots {
      slotId
      label
      startAt
      endAt
      capacity
      activeCount
      version
    }
  }
}"""

_ASSIGN = """mutation AssignShowAndSellInventory($input: AssignShowAndSellInventoryInput!) {
  assignShowAndSellInventory(input: $input) {
    event {
      showAndSellId
      version
    }
    allocations {
      productId
      productName
      status
      allocatedQty
      soldQty
      releasedQty
      remainingQty
      version
    }
    positions {
      productId
      productName
      kernelPhysicalQty
      sellableKernelQty
      unassignedKernelQty
      version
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

_UPSERT_SLOT = """mutation UpsertShowAndSellSlot($input: UpsertShowAndSellSlotInput!) {
  upsertShowAndSellSlot(input: $input) {
    showAndSellId
    version
    slots {
      slotId
      label
      startAt
      endAt
      capacity
      activeCount
      version
    }
  }
}"""

_CREATE_SLOTS = """mutation CreateShowAndSellSlots($input: CreateShowAndSellSlotsInput!) {
  createShowAndSellSlots(input: $input) {
    showAndSellId
    version
    slots {
      slotId
      label
      startAt
      endAt
      capacity
      activeCount
      version
    }
  }
}"""

_SIGNUP = """mutation SignupScoutForShowAndSellSlot($input: SignupScoutForShowAndSellSlotInput!) {
  signupScoutForShowAndSellSlot(input: $input) {
    showAndSellId
    slotId
    unitCampaignId
    profileId
    campaignId
    status
    actualMinutes
    version
  }
}"""

_CANCEL_SIGNUP = """mutation CancelShowAndSellSignup($input: CancelShowAndSellSignupInput!) {
  cancelShowAndSellSignup(input: $input) {
    showAndSellId
    slotId
    profileId
    status
    actualMinutes
    version
  }
}"""

_CONFIRM_WORK = """mutation ConfirmShowAndSellWork($input: ConfirmShowAndSellWorkInput!) {
  confirmShowAndSellWork(input: $input) {
    profileId
    slotId
    status
    actualMinutes
    confirmedByAccountId
    confirmedAt
    version
  }
}"""

# A sale is recorded against an already-open event; the cancellation guard
# (ARCH-1) refuses to cancel an event that still carries a non-VOIDED sale.
_CREATE_SALE = """mutation CreateShowAndSellSale($input: CreateShowAndSellSaleInput!) {
  createShowAndSellSale(input: $input) {
    saleId
    status
    totalCents
    version
  }
}"""

_VOID_SALE = """mutation VoidShowAndSellSale($input: VoidShowAndSellSaleInput!) {
  voidShowAndSellSale(input: $input) {
    saleId
    status
    version
  }
}"""


# ---------------------------------------------------------------------------
# Show & Sell read/write helpers
# ---------------------------------------------------------------------------


def _schedule(client: LiveGraphQLClient, show_and_sell_id: str) -> dict[str, Any]:
    """The admin schedule view (event + allocations + every signup) for one event."""
    return expect_data(
        client.execute(_SHOW_AND_SELL_SCHEDULE, {"showAndSellId": show_and_sell_id}), "showAndSellSchedule"
    )


def _event_version(client: LiveGraphQLClient, show_and_sell_id: str) -> int:
    """The event's current version, read through the admin schedule view."""
    return int(_schedule(client, show_and_sell_id)["event"]["version"])


def _wall_window_on_next_date(start_at: str, end_at: str) -> tuple[str, str]:
    """The same wall-clock window resolved onto the next America/Chicago date.

    The live stack's unit runs America/Chicago, so rescheduling the window
    onto the next local date shifts every slot's wall time onto that date --
    a deterministic cross-date reschedule for the test. The start lands on
    the target date's wall time; the end preserves the exact span (an
    instant offset, so a window that crosses local midnight stays a window
    that crosses local midnight on the new date). Both instants come back
    canonicalized, the format the API stores and returns.
    """
    zone = ZoneInfo("America/Chicago")
    start = datetime.fromisoformat(start_at.replace("Z", "+00:00"))
    end = datetime.fromisoformat(end_at.replace("Z", "+00:00"))
    local = start.astimezone(zone)
    target = local.date() + timedelta(days=1)
    new_start = local.replace(year=target.year, month=target.month, day=target.day)
    new_end = new_start.astimezone(timezone.utc) + (end - start)
    fmt_start = new_start.astimezone(timezone.utc).strftime(_CANONICAL_TS)
    fmt_end = new_end.astimezone(timezone.utc).strftime(_CANONICAL_TS)
    return fmt_start, fmt_end


def _scout_commitments(stack: _ShowAndSellStack, profile_id: str, event_id: str, slot_id: str) -> list[dict[str, Any]]:
    """The scout's commitment rows for one event+slot, read straight from the ledger.

    The commitment's sort key carries the slot's stored start instant, so a
    reschedule moves it to a new key; the partition query finds whatever
    carries the event+slot pair regardless of the key's window stamp.
    """
    table = stack.cleaner.ledger_table()
    if table is None:
        raise RuntimeError("UNIT_CAMPAIGN_LEDGER_TABLE_NAME is unset; cannot read commitments")
    response = table.query(
        KeyConditionExpression="pk = :pk",
        ExpressionAttributeValues={":pk": f"{_SCOUT_COMMIT_PK}{profile_id}"},
    )
    return [
        item
        for item in response.get("Items", [])
        if item.get("showAndSellId") == event_id and item.get("slotId") == slot_id
    ]


def _allocation_row(stack: _ShowAndSellStack, event_id: str, product_id: str) -> dict[str, Any]:
    """One event allocation row read straight from the ledger (the window the reschedule rewrote)."""
    table = stack.cleaner.ledger_table()
    if table is None:
        raise RuntimeError("UNIT_CAMPAIGN_LEDGER_TABLE_NAME is unset; cannot read allocations")
    response = table.get_item(Key={"pk": stack.unit_campaign_id, "sk": f"ALLOC#{product_id}#{event_id}"})
    item = response.get("Item")
    if item is None:
        raise AssertionError(f"no allocation row for {product_id} on {event_id}")
    return item


def _create_event(
    client: LiveGraphQLClient,
    cleaner: _ShowAndSellResourceCleaner,
    unit_campaign_id: str,
    start_at: str,
    end_at: str,
    location: str = "Community Center",
) -> dict[str, Any]:
    """createShowAndSell, tracked for zero-Scan cleanup; returns the created event."""
    event = expect_data(
        client.execute(
            _CREATE_EVENT,
            {
                "input": {
                    "unitCampaignId": unit_campaign_id,
                    "locationName": location,
                    "startAt": start_at,
                    "endAt": end_at,
                    "idempotencyKey": _idem(),
                }
            },
        ),
        "createShowAndSell",
    )
    cleaner.track_show_and_sell(str(event["showAndSellId"]))
    return event


def _create_fresh_unit_campaign(
    owner: LiveGraphQLClient,
    cleaner: _ShowAndSellResourceCleaner,
    unit_id: str,
    catalog_id: str,
) -> str:
    """A fresh unit campaign on *unit_id* with its own ledger.

    Stock is per unit campaign, so an allocation test that needs an exact
    sellable balance creates its own campaign instead of inheriting whatever
    stock an earlier test in the module left behind.
    """
    uc = expect_data(
        owner.execute(
            _CREATE_UNIT_CAMPAIGN,
            {
                "input": {
                    "unitId": unit_id,
                    "campaignName": f"Live Scheduling {_unique_suffix()}",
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
    return unit_campaign_id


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


def _upsert_slot(
    client: LiveGraphQLClient,
    show_and_sell_id: str,
    start_at: str,
    end_at: str,
    capacity: int,
    event_version: int,
    slot_id: str | None = None,
    label: str | None = None,
    expected_slot_version: int | None = None,
) -> dict[str, Any]:
    """upsertShowAndSellSlot; returns the updated event with its slots."""
    payload: dict[str, Any] = {
        "showAndSellId": show_and_sell_id,
        "startAt": start_at,
        "endAt": end_at,
        "capacity": capacity,
        "expectedEventVersion": event_version,
        "idempotencyKey": _idem(),
    }
    if slot_id is not None:
        payload["slotId"] = slot_id
    if label is not None:
        payload["label"] = label
    if expected_slot_version is not None:
        payload["expectedSlotVersion"] = expected_slot_version
    return expect_data(client.execute(_UPSERT_SLOT, {"input": payload}), "upsertShowAndSellSlot")


def _create_slots(
    client: LiveGraphQLClient,
    show_and_sell_id: str,
    items: list[dict[str, Any]],
    event_version: int,
    idem: str | None = None,
) -> GraphQLResult:
    """createShowAndSellSlots; returns the RAW result because the denial and
    CONFLICT arcs of the bulk creation are part of the contract under test.
    """
    payload: dict[str, Any] = {
        "showAndSellId": show_and_sell_id,
        "slots": items,
        "expectedEventVersion": event_version,
        "idempotencyKey": idem if idem is not None else _idem(),
    }
    return client.execute(_CREATE_SLOTS, {"input": payload})


def _slot_of(view: dict[str, Any], slot_id: str) -> dict[str, Any]:
    """One stored slot by id from a view that carries slots, or an assertion failure.

    Slots ride the EVENT (``unitCampaignShowAndSells``), not the schedule
    view — read them through ``_event_slots``; pointing this at a schedule
    response raises KeyError (live run 52480258552).
    """
    for slot in view["slots"]:
        if slot["slotId"] == slot_id:
            return slot
    raise AssertionError(f"slot {slot_id} missing from {view['slots']!r}")


def _slot_by_label(view: dict[str, Any], label: str) -> dict[str, Any]:
    """One stored slot by label from an event view, or an assertion failure."""
    for slot in view["slots"]:
        if slot["label"] == label:
            return slot
    raise AssertionError(f"slot {label} missing from {view['slots']!r}")


def _event_slots(client: LiveGraphQLClient, show_and_sell_id: str) -> dict[str, Any]:
    """One event's entry — with its slots — from the admin event list.

    Slots ride the event (``unitCampaignShowAndSells``), not the schedule
    view; the schedule's event carries the unit campaign id to re-read it.
    """
    schedule = _schedule(client, show_and_sell_id)
    unit_campaign_id = str(schedule["event"]["unitCampaignId"])
    listed = expect_data(
        client.execute(_UNIT_CAMPAIGN_SHOW_AND_SELLS, {"unitCampaignId": unit_campaign_id}),
        "unitCampaignShowAndSells",
    )
    return [entry for entry in listed if entry["showAndSellId"] == show_and_sell_id][0]


def slot_duration(client: LiveGraphQLClient, show_and_sell_id: str, slot_id: str) -> int:
    """The whole-minute duration of one stored slot, read through the admin surface."""
    event = _event_slots(client, show_and_sell_id)
    slot = _slot_of(event, slot_id)
    # The backend can return canonical microsecond ISO strings (....000000Z),
    # which strptime's whole-second format rejects; fromisoformat accepts both.
    start = datetime.fromisoformat(str(slot["startAt"]).replace("Z", "+00:00"))
    end = datetime.fromisoformat(str(slot["endAt"]).replace("Z", "+00:00"))
    return int((end - start).total_seconds() // 60)


def _assign(
    client: LiveGraphQLClient,
    show_and_sell_id: str,
    product_id: str,
    quantity: int,
    event_version: int,
) -> dict[str, Any]:
    """Assign kernel stock to an event; returns the full assignment result."""
    return expect_data(
        client.execute(
            _ASSIGN,
            {
                "input": {
                    "showAndSellId": show_and_sell_id,
                    "items": [{"productId": product_id, "quantity": quantity}],
                    "expectedVersion": event_version,
                    "idempotencyKey": _idem(),
                }
            },
        ),
        "assignShowAndSellInventory",
    )


def _signup(
    client: LiveGraphQLClient,
    show_and_sell_id: str,
    slot_id: str,
    profile_id: str,
    campaign_id: str,
) -> dict[str, Any]:
    """Sign one of the caller's profiles up for a slot; returns the participant-safe signup."""
    return expect_data(
        client.execute(
            _SIGNUP,
            {
                "input": {
                    "showAndSellId": show_and_sell_id,
                    "slotId": slot_id,
                    "campaignId": campaign_id,
                    "profileId": profile_id,
                    "idempotencyKey": _idem(),
                }
            },
        ),
        "signupScoutForShowAndSellSlot",
    )


def _seed_slot_and_signup(
    stack: _ShowAndSellStack,
    event_id: str,
    slot_id: str,
    label: str,
    start_at: str,
    end_at: str,
    profile_id: str,
    campaign_id: str,
) -> None:
    """Seed one slot and one ACTIVE signup straight into the ledger.

    Slot upsert and scout signup both require a SCHEDULED effective status,
    so an ACTIVE (already-started) event can never take a slot or a signup
    through GraphQL — the slot map (written onto the event row) and the
    signup row (the exact shape the signup mutation builds) land via direct
    DynamoDB writes instead, mirroring ``_seed_slots_and_signups`` in the
    sales module. The rows ride the unit campaign's ledger partition, which
    the cleaner's ``track_unit_campaign`` sweep already covers.
    """
    table = stack.cleaner.ledger_table()
    if table is None:
        raise RuntimeError("UNIT_CAMPAIGN_LEDGER_TABLE_NAME is unset; cannot seed active-event signup")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    slot: dict[str, Any] = {
        "slotId": slot_id,
        "label": label,
        "startAt": start_at,
        "endAt": end_at,
        "capacity": 2,
        "activeCount": 1,
        "version": 1,
    }
    table.update_item(
        Key={"pk": stack.unit_campaign_id, "sk": f"EVENT#{event_id}"},
        UpdateExpression="SET slots = :slots",
        ExpressionAttributeValues={":slots": [slot]},
    )
    table.put_item(
        Item={
            "pk": stack.unit_campaign_id,
            "sk": f"SIGNUP#{event_id}#{slot_id}#{profile_id}",
            "status": "ACTIVE",
            "actualMinutes": 0,
            "version": 1,
            "campaignId": campaign_id,
            "profileId": profile_id,
            "showAndSellId": event_id,
            "slotId": slot_id,
            "unitCampaignId": stack.unit_campaign_id,
            "createdAt": now,
            "updatedAt": now,
        }
    )


def _seed_slots_and_scout_signups(
    stack: _ShowAndSellStack,
    event_id: str,
    entries: list[tuple[str, str, str, str]],
) -> None:
    """Seed several slots, each with one ACTIVE scout signup, straight into the ledger.

    Mirrors ``_seed_slot_and_signup`` (an ACTIVE event cannot take a
    participant's own signup for a started slot, so the rows land via direct
    DynamoDB writes), but writes every slot in one ``SET slots`` so a
    multi-slot fixture does not overwrite itself. Each entry is
    ``(slot_id, label, start_at, end_at)``; the signup is the stack scout's,
    version 1, in the exact shape the signup mutation builds. The rows ride
    the unit campaign's ledger partition, which the cleaner's
    ``track_unit_campaign`` sweep already covers.
    """
    table = stack.cleaner.ledger_table()
    if table is None:
        raise RuntimeError("UNIT_CAMPAIGN_LEDGER_TABLE_NAME is unset; cannot seed active-event signups")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    slots: list[dict[str, Any]] = [
        {
            "slotId": slot_id,
            "label": label,
            "startAt": start_at,
            "endAt": end_at,
            "capacity": 2,
            "activeCount": 1,
            "version": 1,
        }
        for slot_id, label, start_at, end_at in entries
    ]
    table.update_item(
        Key={"pk": stack.unit_campaign_id, "sk": f"EVENT#{event_id}"},
        UpdateExpression="SET slots = :slots",
        ExpressionAttributeValues={":slots": slots},
    )
    for slot_id, _label, _start_at, _end_at in entries:
        table.put_item(
            Item={
                "pk": stack.unit_campaign_id,
                "sk": f"SIGNUP#{event_id}#{slot_id}#{stack.scout_profile_id}",
                "status": "ACTIVE",
                "actualMinutes": 0,
                "version": 1,
                "campaignId": stack.scout_campaign_id,
                "profileId": stack.scout_profile_id,
                "showAndSellId": event_id,
                "slotId": slot_id,
                "unitCampaignId": stack.unit_campaign_id,
                "createdAt": now,
                "updatedAt": now,
            }
        )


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
    """Every JSON object key at any depth of *payload* (the participant scan)."""
    keys: set[str] = set()
    if isinstance(payload, dict):
        for key, value in payload.items():
            keys.add(str(key))
            keys |= _all_json_keys(value)
    elif isinstance(payload, list):
        for item in payload:
            keys |= _all_json_keys(item)
    return keys


def _scan_participant_body(result: GraphQLResult) -> None:
    """Assert a successful participant response carries ZERO forbidden keys.

    The scan runs over the RAW wire body — not a hand-picked selection set —
    so a resolver that smuggles a stock quantity, buyer PII, confirmation
    actor, or other-scout id past the projection fails here instead of
    shipping.
    """
    assert result.is_ok, f"expected a successful participant response: {result.raw_body[:500]}"
    parsed = json.loads(result.raw_body)
    found = _all_json_keys(parsed) & _FORBIDDEN_PARTICIPANT_KEYS
    assert not found, f"participant response leaks forbidden keys {sorted(found)}: {result.raw_body[:500]}"


# ---------------------------------------------------------------------------
# Shared stack
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _ShowAndSellStack:
    """The module-scoped resources every Show & Sell test reads.

    The owner administers the main unit (and its PUBLIC catalog, whose single
    Caramel product is the stock every allocation test receipts); the
    contributor holds a joined scout profile/campaign plus a foreign unit
    whose unit campaign is the isolation target a global ADMIN holds no grant
    to; the readonly user holds a SECOND joined scout (the capacity-race
    opponent) and a READ share of the contributor's scout profile (the
    share-escalation probe).
    """

    owner: LiveGraphQLClient
    contributor: LiveGraphQLClient
    readonly: LiveGraphQLClient
    cleaner: _ShowAndSellResourceCleaner
    unit_id: str
    catalog_id: str
    caramel_id: str
    unit_campaign_id: str
    join_code: str
    scout_profile_id: str
    scout_campaign_id: str
    other_scout_profile_id: str
    other_scout_campaign_id: str
    foreign_unit_id: str
    foreign_unit_campaign_id: str


@pytest.fixture(scope="module")
def show_and_sell_stack(live_clients: dict[str, LiveGraphQLClient]) -> Iterator[_ShowAndSellStack]:
    """Build the Show & Sell stack once and tear it down with the zero-Scan cleaner.

    The owner creates the unit plus a PUBLIC catalog (one Caramel product) and
    the main unit campaign; the contributor and the readonly user each create
    a scout profile/campaign that joins it; the contributor shares their scout
    profile with the readonly user as READ (the share-escalation probe); and
    the contributor administers a foreign unit whose campaign is the isolation
    target.
    """
    owner = live_clients["owner"]
    contributor = live_clients["contributor"]
    readonly = live_clients["readonly"]
    cleaner = _ShowAndSellResourceCleaner()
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
                    "catalogName": f"Live Show & Sell Catalog {suffix}",
                    "isPublic": True,
                    "products": [{"productName": f"Caramel Corn {suffix}", "priceCents": 1500, "sortOrder": 1}],
                }
            },
        ),
        "createCatalog",
    )
    catalog_id = str(catalog["catalogId"])
    caramel_id = str(catalog["products"][0]["productId"])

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

    # Two scouts join the main unit campaign: the contributor's (the primary
    # participant) and the readonly user's (the capacity-race opponent and the
    # holder of the READ share of the primary scout profile).
    scout_profile = expect_data(
        contributor.execute(_CREATE_PROFILE, {"input": {"sellerName": f"Live Scout {suffix}"}}),
        "createSellerProfile",
    )
    scout_profile_id = str(scout_profile["profileId"])
    cleaner.track_scout_profile(scout_profile_id)
    scout_campaign = expect_data(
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
    scout_campaign_id = str(scout_campaign["campaignId"])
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

    other_profile = expect_data(
        readonly.execute(_CREATE_PROFILE, {"input": {"sellerName": f"Live Scout Two {suffix}"}}),
        "createSellerProfile",
    )
    other_scout_profile_id = str(other_profile["profileId"])
    cleaner.track_scout_profile(other_scout_profile_id)
    other_campaign = expect_data(
        readonly.execute(
            _CREATE_CAMPAIGN,
            {
                "input": {
                    "profileId": other_scout_profile_id,
                    "campaignName": f"Live Scout Two Campaign {suffix}",
                    "campaignYear": 2026,
                    "catalogId": catalog_id,
                }
            },
        ),
        "createCampaign",
    )
    other_scout_campaign_id = str(other_campaign["campaignId"])
    cleaner.track_scout_campaign(other_scout_campaign_id)
    other_join = expect_data(
        readonly.execute(
            _JOIN_UNIT_CAMPAIGN,
            {
                "input": {
                    "joinCode": join_code,
                    "profileId": other_scout_profile_id,
                    "campaignId": other_scout_campaign_id,
                    "idempotencyKey": _idem(),
                }
            },
        ),
        "joinUnitCampaign",
    )
    assert other_join["status"] == "ACTIVE", f"second scout did not join: {other_join!r}"

    # A READ share of the primary scout profile: the share-escalation probe's
    # target. A READ share grants view access only — it must not confer signup
    # rights or any unit-admin right.
    expect_data(
        contributor.execute(
            _SHARE_PROFILE,
            {
                "input": {
                    "profileId": scout_profile_id,
                    "targetAccountEmail": str(readonly.email),
                    "permissions": ["READ"],
                }
            },
        ),
        "shareProfileDirect",
    )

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

    yield _ShowAndSellStack(
        owner=owner,
        contributor=contributor,
        readonly=readonly,
        cleaner=cleaner,
        unit_id=unit_id,
        catalog_id=catalog_id,
        caramel_id=caramel_id,
        unit_campaign_id=unit_campaign_id,
        join_code=join_code,
        scout_profile_id=scout_profile_id,
        scout_campaign_id=scout_campaign_id,
        other_scout_profile_id=other_scout_profile_id,
        other_scout_campaign_id=other_scout_campaign_id,
        foreign_unit_id=foreign_unit_id,
        foreign_unit_campaign_id=foreign_unit_campaign_id,
    )

    # Teardown: purge unit/ledger/join/membership/event/signup rows and
    # unit-linked orders FIRST (deleteSellerProfile refuses active memberships
    # and unit-linked orders), then revoke the READ share, delete both scout
    # profiles, and soft-delete the catalog. Failures warn, or hard-fail under
    # LIVE_API_FAIL_ON_CLEANUP_ERROR=1.
    failures: list[str] = []
    failures.extend(cleaner.cleanup())
    share_result = contributor.execute(
        _REVOKE_SHARE, {"input": {"profileId": scout_profile_id, "targetAccountId": readonly.account_id}}
    )
    if not share_result.is_ok:
        failures.append(f"revokeShare {scout_profile_id}: {share_result.errors!r}")
    for client, profile_id in ((contributor, scout_profile_id), (readonly, other_scout_profile_id)):
        profile_result = client.execute(_DELETE_PROFILE, {"profileId": profile_id})
        if not profile_result.is_ok:
            failures.append(f"deleteSellerProfile {profile_id}: {profile_result.errors!r}")
    # The catalog's usage check queries the eventually-consistent catalogId-index
    # GSI, so an immediate delete can transiently report a just-swept campaign as
    # still using it: retry CatalogInUse up to 15 times, 0.5s apart (mirrors
    # conftest's ResourceTracker._delete_catalog).
    catalog_result = owner.execute(_DELETE_CATALOG, {"catalogId": catalog_id})
    for attempt in range(15):
        if catalog_result.is_ok:
            break
        in_use = "CatalogInUse" in catalog_result.error_codes or any(
            "using it" in msg.lower() for msg in catalog_result.error_messages
        )
        if not in_use or attempt == 14:
            break
        time.sleep(0.5)
        catalog_result = owner.execute(_DELETE_CATALOG, {"catalogId": catalog_id})
    if not catalog_result.is_ok:
        failures.append(f"deleteCatalog {catalog_id}: {catalog_result.errors!r}")
    if failures:
        detail = "; ".join(failures)
        if os.getenv("LIVE_API_FAIL_ON_CLEANUP_ERROR") == "1":
            pytest.fail(f"show & sell resource cleanup failed: {detail}")
        warnings.warn(f"show & sell resource cleanup failed: {detail}", stacklevel=1)


# ============================================================================
# SEC-UNIT-TENANT-ISOLATION: the admin surface is grant-bound
# ============================================================================


def _admin_probe(
    client: LiveGraphQLClient,
    unit_campaign_id: str,
    show_and_sell_id: str,
    event_version: int,
) -> None:
    """Every Show & Sell admin op against one caller's reach; each must be denied.

    The six admin operations re-read the caller's UnitAccessGrant, so a caller
    without a grant on *unit_campaign_id* is refused on the queries AND the
    mutations — the denial vocabulary is NOT_FOUND/FORBIDDEN, never a data
    leak and never a silent success.
    """
    read = client.execute(_UNIT_CAMPAIGN_SHOW_AND_SELLS, {"unitCampaignId": unit_campaign_id})
    expect_denied(read, ["NOT_FOUND", "FORBIDDEN"])
    schedule = client.execute(_SHOW_AND_SELL_SCHEDULE, {"showAndSellId": show_and_sell_id})
    expect_denied(schedule, ["NOT_FOUND", "FORBIDDEN"])
    create = client.execute(
        _CREATE_EVENT,
        {
            "input": {
                "unitCampaignId": unit_campaign_id,
                "locationName": "Probe Center",
                "startAt": _at_offset(120),
                "endAt": _at_offset(240),
                "idempotencyKey": _idem(),
            }
        },
    )
    expect_denied(create, ["NOT_FOUND", "FORBIDDEN"])
    cancel = client.execute(
        _CANCEL_EVENT,
        {
            "input": {
                "showAndSellId": show_and_sell_id,
                "expectedVersion": event_version,
                "reason": "Probe cancellation",
                "idempotencyKey": _idem(),
            }
        },
    )
    expect_denied(cancel, ["NOT_FOUND", "FORBIDDEN"])
    assign = client.execute(
        _ASSIGN,
        {
            "input": {
                "showAndSellId": show_and_sell_id,
                "items": [{"productId": "PRODUCT#probe", "quantity": 1}],
                "expectedVersion": event_version,
                "idempotencyKey": _idem(),
            }
        },
    )
    expect_denied(assign, ["NOT_FOUND", "FORBIDDEN"])
    confirm = client.execute(
        _CONFIRM_WORK,
        {
            "input": {
                "showAndSellId": show_and_sell_id,
                "work": [{"slotId": "slot#probe", "profileId": "PROFILE#probe", "actualMinutes": 0}],
                "expectedVersion": event_version,
                "idempotencyKey": _idem(),
            }
        },
    )
    expect_denied(confirm, ["NOT_FOUND", "FORBIDDEN"])


@pytest.mark.live_api
@security_contract("SEC-UNIT-TENANT-ISOLATION")
class TestShowAndSellTenantIsolation:
    """The Show & Sell admin surface re-reads the caller's Unit access.

    A cross-Unit user, a caller holding no Unit at all (and only a READ share
    of a joined scout profile), and a global application ADMIN with no Unit
    grant are all refused on every admin query and mutation — without
    disclosing existence — and a refused write never advances the event's
    ``version``.
    """

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-TENANT-ISOLATION")
    def test_cross_unit_user_and_share_holder_are_denied(self, show_and_sell_stack: _ShowAndSellStack) -> None:
        stack = show_and_sell_stack
        # One event on the main unit campaign, owned by the grant-holder.
        event = _create_event(stack.owner, stack.cleaner, stack.unit_campaign_id, _at_offset(120), _at_offset(240))
        event_id = str(event["showAndSellId"])
        version_before = int(event["version"])
        events_before = expect_data(
            stack.owner.execute(_UNIT_CAMPAIGN_SHOW_AND_SELLS, {"unitCampaignId": stack.unit_campaign_id}),
            "unitCampaignShowAndSells",
        )

        # The cross-Unit user: the contributor administers only the FOREIGN
        # unit (and holds a scout membership on the main one — a scout
        # participant, not a unit admin). Every admin op on the main campaign
        # and event is refused without an existence leak.
        _admin_probe(stack.contributor, stack.unit_campaign_id, event_id, version_before)

        # The READ-share holder: the readonly user holds no Unit at all and
        # only a READ share of the joined scout profile — a share confers no
        # unit-admin right, so every admin op is refused the same way.
        _admin_probe(stack.readonly, stack.unit_campaign_id, event_id, version_before)

        # The refused writes left the event untouched: the authorized read
        # still sees the same event at the same version, and no probe event
        # was created.
        view = _schedule(stack.owner, event_id)
        assert int(view["event"]["version"]) == version_before, "a denied write advanced the event version"
        assert view["event"]["status"] == event["status"], "a denied write changed the event status"
        events_after = expect_data(
            stack.owner.execute(_UNIT_CAMPAIGN_SHOW_AND_SELLS, {"unitCampaignId": stack.unit_campaign_id}),
            "unitCampaignShowAndSells",
        )
        assert len(events_after) == len(events_before), "a denied createShowAndSell created an event"

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-TENANT-ISOLATION")
    def test_global_admin_has_no_implicit_access(self, show_and_sell_stack: _ShowAndSellStack) -> None:
        stack = show_and_sell_stack
        # An event on the FOREIGN unit campaign, created by the contributor
        # (its grant-holder). The owner is a global application ADMIN but holds
        # no grant to the foreign unit: global ADMIN confers no implicit unit
        # access, so every admin op there is refused — reads AND writes.
        foreign_event = _create_event(
            stack.contributor, stack.cleaner, stack.foreign_unit_campaign_id, _at_offset(120), _at_offset(240)
        )
        foreign_event_id = str(foreign_event["showAndSellId"])
        version_before = int(foreign_event["version"])
        _admin_probe(stack.owner, stack.foreign_unit_campaign_id, foreign_event_id, version_before)
        # The refused writes left the foreign event untouched.
        view = _schedule(stack.contributor, foreign_event_id)
        assert int(view["event"]["version"]) == version_before, "a denied write advanced the foreign event version"


# ============================================================================
# SEC-PARTICIPANT-PROJECTION: the scout-facing surface is projection-safe
# ============================================================================


@pytest.mark.live_api
@security_contract("SEC-PARTICIPANT-PROJECTION")
class TestParticipantProjection:
    """The participant surface returns whitelisted shapes and nothing else.

    A recursive raw-JSON scan of every participant response proves ZERO
    forbidden keys — stock quantities, buyer identity, confirmation actors,
    other-scout data, finalization ids — appear at any depth; an unjoined
    scout is refused; a READ-only share cannot sign up; a participant cannot
    cancel another scout's signup; and on an ACTIVE event a participant can
    cancel an upcoming slot's signup but not a started slot's.
    """

    @pytest.mark.live_api
    @security_contract("SEC-PARTICIPANT-PROJECTION")
    def test_participant_responses_carry_no_forbidden_keys(self, show_and_sell_stack: _ShowAndSellStack) -> None:
        stack = show_and_sell_stack
        # A scheduled event with one slot: signups and cancellations are open
        # while the event is SCHEDULED, so the full participant flow runs here.
        event = _create_event(stack.owner, stack.cleaner, stack.unit_campaign_id, _at_offset(120), _at_offset(240))
        event_id = str(event["showAndSellId"])
        slot_event = _upsert_slot(stack.owner, event_id, _at_offset(130), _at_offset(190), 2, int(event["version"]))
        slot_id = str(slot_event["slots"][0]["slotId"])

        # The signup response: participant-safe by construction.
        signup_result = stack.contributor.execute(
            _SIGNUP,
            {
                "input": {
                    "showAndSellId": event_id,
                    "slotId": slot_id,
                    "campaignId": stack.scout_campaign_id,
                    "profileId": stack.scout_profile_id,
                    "idempotencyKey": _idem(),
                }
            },
        )
        _scan_participant_body(signup_result)

        # The opportunities query, with and without the past window: the
        # caller's own signup rides along in mySignups, still projection-safe.
        opportunities = stack.contributor.execute(
            _SCOUT_OPPORTUNITIES, {"campaignId": stack.scout_campaign_id, "includePast": False}
        )
        _scan_participant_body(opportunities)
        opportunities_past = stack.contributor.execute(
            _SCOUT_OPPORTUNITIES, {"campaignId": stack.scout_campaign_id, "includePast": True}
        )
        _scan_participant_body(opportunities_past)
        # Sanity: the projection actually carries the event and the caller's
        # own signup (the scan is not passing on an empty response).
        listed = expect_data(opportunities, "scoutCampaignOpportunities")
        own = [opp for opp in listed if opp["showAndSellId"] == event_id]
        assert own, f"the scheduled event is missing from the opportunities: {listed!r}"
        assert own[0]["mySignups"], "the scout's own signup is missing from mySignups"

        # The cancel-signup response: still participant-safe, and the cancel
        # stands (pre-start cancellations are allowed).
        cancel_result = stack.contributor.execute(
            _CANCEL_SIGNUP,
            {
                "input": {
                    "showAndSellId": event_id,
                    "slotId": slot_id,
                    "profileId": stack.scout_profile_id,
                    "expectedVersion": int(signup_result.data["signupScoutForShowAndSellSlot"]["version"]),
                    "idempotencyKey": _idem(),
                }
            },
        )
        _scan_participant_body(cancel_result)
        assert cancel_result.data["cancelShowAndSellSignup"]["status"] == "CANCELLED"

    @pytest.mark.live_api
    @security_contract("SEC-PARTICIPANT-PROJECTION")
    def test_unjoined_scout_is_denied(self, show_and_sell_stack: _ShowAndSellStack, resource_tracker: Any) -> None:
        stack = show_and_sell_stack
        # A scout that never joined any unit campaign: its opportunities query
        # legitimately answers with an empty list — its own unjoined campaign
        # discloses no unit events, so there is no existence leak there — while
        # its signup is refused outright: no signup without a membership.
        profile = expect_data(
            stack.owner.execute(_CREATE_PROFILE, {"input": {"sellerName": f"Unjoined Scout {_unique_suffix()}"}}),
            "createSellerProfile",
        )
        unjoined_profile_id = str(profile["profileId"])
        resource_tracker.track_profile(stack.owner, unjoined_profile_id)
        campaign = expect_data(
            stack.owner.execute(
                _CREATE_CAMPAIGN,
                {
                    "input": {
                        "profileId": unjoined_profile_id,
                        "campaignName": f"Unjoined Campaign {_unique_suffix()}",
                        "campaignYear": 2026,
                        "catalogId": stack.catalog_id,
                    }
                },
            ),
            "createCampaign",
        )
        unjoined_campaign_id = str(campaign["campaignId"])

        event = _create_event(stack.owner, stack.cleaner, stack.unit_campaign_id, _at_offset(120), _at_offset(240))
        event_id = str(event["showAndSellId"])
        slot_event = _upsert_slot(stack.owner, event_id, _at_offset(130), _at_offset(190), 2, int(event["version"]))
        slot_id = str(slot_event["slots"][0]["slotId"])

        opportunities = stack.owner.execute(_SCOUT_OPPORTUNITIES, {"campaignId": unjoined_campaign_id})
        _scan_participant_body(opportunities)
        assert expect_data(opportunities, "scoutCampaignOpportunities") == []
        signup = stack.owner.execute(
            _SIGNUP,
            {
                "input": {
                    "showAndSellId": event_id,
                    "slotId": slot_id,
                    "campaignId": unjoined_campaign_id,
                    "profileId": unjoined_profile_id,
                    "idempotencyKey": _idem(),
                }
            },
        )
        expect_denied(signup, ["NOT_FOUND", "FORBIDDEN"])

    @pytest.mark.live_api
    @security_contract("SEC-PARTICIPANT-PROJECTION")
    def test_read_share_cannot_signup(self, show_and_sell_stack: _ShowAndSellStack) -> None:
        stack = show_and_sell_stack
        # The readonly user holds a READ share of the contributor's joined
        # scout profile. A READ share grants view access only: signing up
        # through the shared profile is FORBIDDEN even though the profile is
        # a real member of the event's unit campaign.
        event = _create_event(stack.owner, stack.cleaner, stack.unit_campaign_id, _at_offset(120), _at_offset(240))
        event_id = str(event["showAndSellId"])
        slot_event = _upsert_slot(stack.owner, event_id, _at_offset(130), _at_offset(190), 2, int(event["version"]))
        slot_id = str(slot_event["slots"][0]["slotId"])
        result = stack.readonly.execute(
            _SIGNUP,
            {
                "input": {
                    "showAndSellId": event_id,
                    "slotId": slot_id,
                    "campaignId": stack.scout_campaign_id,
                    "profileId": stack.scout_profile_id,
                    "idempotencyKey": _idem(),
                }
            },
        )
        expect_denied(result, ["FORBIDDEN"])

    @pytest.mark.live_api
    @security_contract("SEC-PARTICIPANT-PROJECTION")
    def test_participant_cannot_cancel_another_scout_signup(self, show_and_sell_stack: _ShowAndSellStack) -> None:
        stack = show_and_sell_stack
        # Scout one signs up; scout two tries to cancel that signup. The
        # signup is not scout two's to cancel: the cancellation is refused and
        # scout one's signup still stands. The window is disjoint from every
        # other test's signup windows — the scouts' commitment rows persist
        # across the module, and overlapping windows would CONFLICT.
        event = _create_event(stack.owner, stack.cleaner, stack.unit_campaign_id, _at_offset(300), _at_offset(420))
        event_id = str(event["showAndSellId"])
        slot_event = _upsert_slot(stack.owner, event_id, _at_offset(310), _at_offset(370), 2, int(event["version"]))
        slot_id = str(slot_event["slots"][0]["slotId"])
        signup = _signup(stack.contributor, event_id, slot_id, stack.scout_profile_id, stack.scout_campaign_id)
        attempt = stack.readonly.execute(
            _CANCEL_SIGNUP,
            {
                "input": {
                    "showAndSellId": event_id,
                    "slotId": slot_id,
                    "profileId": stack.scout_profile_id,
                    "expectedVersion": int(signup["version"]),
                    "idempotencyKey": _idem(),
                }
            },
        )
        expect_denied(attempt, ["FORBIDDEN", "NOT_FOUND"])
        # Scout one's signup is untouched.
        view = _schedule(stack.owner, event_id)
        standing = [entry for entry in view["signups"] if entry["profileId"] == stack.scout_profile_id]
        assert standing and all(entry["status"] == "ACTIVE" for entry in standing), (
            f"the refused cancel changed scout one's signup: {view['signups']!r}"
        )

    @pytest.mark.live_api
    @security_contract("SEC-PARTICIPANT-PROJECTION")
    def test_participant_cancel_future_allowed_started_denied(self, show_and_sell_stack: _ShowAndSellStack) -> None:
        stack = show_and_sell_stack
        # An ACTIVE event (its window has started) cannot take a participant's
        # own signup for a started slot — the self-service gate refuses it —
        # so the slot and its signup seed straight into the ledger, mirroring
        # the sales module's direct-write pattern. The participant's
        # self-cancel window is the same gate the signup obeys: a slot still
        # ahead of now may be cancelled by its scout, while a slot that has
        # already started may not — only a unit admin can release it. Both
        # halves ride one event, so the boundary is proven against live state.
        event = _create_event(stack.owner, stack.cleaner, stack.unit_campaign_id, _at_offset(-60), _at_offset(180))
        event_id = str(event["showAndSellId"])
        assert event["effectiveStatus"] == "ACTIVE", f"the event is not active: {event!r}"
        started_slot, upcoming_slot = str(uuid.uuid4()), str(uuid.uuid4())
        _seed_slots_and_scout_signups(
            stack,
            event_id,
            [
                (started_slot, "Started Slot", _at_offset(-60), _at_offset(-15)),
                (upcoming_slot, "Upcoming Slot", _at_offset(10), _at_offset(50)),
            ],
        )
        # Half one: the started slot refuses the participant's cancel with
        # CONFLICT, and both signups stand untouched.
        started_attempt = stack.contributor.execute(
            _CANCEL_SIGNUP,
            {
                "input": {
                    "showAndSellId": event_id,
                    "slotId": started_slot,
                    "profileId": stack.scout_profile_id,
                    "expectedVersion": 1,
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(started_attempt, "CONFLICT")
        view = _schedule(stack.owner, event_id)
        standing = [entry for entry in view["signups"] if entry["profileId"] == stack.scout_profile_id]
        assert len(standing) == 2 and all(entry["status"] == "ACTIVE" for entry in standing), (
            f"the refused cancel changed the signups: {view['signups']!r}"
        )
        # Half two: the upcoming slot on the same ACTIVE event cancels —
        # CANCELLED comes back in the participant-safe projection at version 2,
        # and the admin views persist it (the signup flips to CANCELLED in the
        # schedule view; the slot's count drops 1 -> 0 in the event view) while
        # the started slot's signup and count stand.
        cancelled = expect_data(
            stack.contributor.execute(
                _CANCEL_SIGNUP,
                {
                    "input": {
                        "showAndSellId": event_id,
                        "slotId": upcoming_slot,
                        "profileId": stack.scout_profile_id,
                        "expectedVersion": 1,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "cancelShowAndSellSignup",
        )
        assert cancelled["status"] == "CANCELLED"
        assert cancelled["version"] == 2
        assert cancelled["slotId"] == upcoming_slot
        view = _schedule(stack.owner, event_id)
        by_slot = {entry["slotId"]: entry for entry in view["signups"] if entry["profileId"] == stack.scout_profile_id}
        assert by_slot[upcoming_slot]["status"] == "CANCELLED", "the successful cancel did not persist"
        assert by_slot[started_slot]["status"] == "ACTIVE", "the successful cancel touched the started slot's signup"
        event_view = _event_slots(stack.owner, event_id)
        assert _slot_of(event_view, upcoming_slot)["activeCount"] == 0, "the cancelled signup did not free its seat"
        assert _slot_of(event_view, started_slot)["activeCount"] == 1, (
            "the refused cancel changed the started slot's count"
        )


# ============================================================================
# SEC-UNIT-QR-S3-IMMUTABILITY + SEC-UNIT-TENANT-ISOLATION: the participant
# QR download surface
# ============================================================================

_QR_IMAGE_BYTES = (Path(__file__).resolve().parents[2] / "tests" / "e2e" / "fixtures" / "payment_qr.png").read_bytes()


def _sha256_hex(data: bytes) -> str:
    """The lowercase SHA-256 hex digest the QR upload contract carries."""
    return hashlib.sha256(data).hexdigest()


def _unit_version(client: LiveGraphQLClient, unit_id: str) -> int:
    """The current optimistic-lock version of *unit_id* (the caller holds a grant)."""
    view = expect_data(client.execute(_UNIT_VERSION_QUERY, {"unitId": unit_id}), "unit")
    assert view is not None, f"unit {unit_id} is not readable by the caller"
    return int(view["version"])


def _exports_bucket(upload_url: str | None = None) -> str | None:
    """The exports bucket: EXPORTS_BUCKET when set, else parsed from *upload_url*.

    Handles both the virtual-hosted style (``<bucket>.s3[.<region>].amazonaws.com``)
    and the path style (``s3[.<region>].amazonaws.com/<bucket>/<key>``).
    """
    configured = os.getenv("EXPORTS_BUCKET", "")
    if configured:
        return configured
    if not upload_url:
        return None
    parsed = urlparse(upload_url)
    labels = parsed.hostname.split(".") if parsed.hostname else []
    if "s3" not in labels:
        return None
    idx = labels.index("s3")
    return labels[0] if idx > 0 else (parsed.path.lstrip("/").split("/")[0] or None)


def _create_qr_payment_method(client: LiveGraphQLClient, unit_id: str) -> tuple[str, str | None]:
    """Create a custom unit payment method with a confirmed QR image.

    The unit's admin creates the method with an upsert, pre-signs an S3 POST
    upload into the unit's uploads/ prefix, and confirms — which lands the
    immutable attachments/ copy and deletes the staging object. Returns
    ``(paymentMethodId, uploadUrl)``; the upload URL pins the exports bucket
    for the run's QR-object cleanup.
    """
    method = expect_data(
        client.execute(
            _UPSERT_PAYMENT_METHOD,
            {
                "input": {
                    "unitId": unit_id,
                    "expectedUnitVersion": _unit_version(client, unit_id),
                    "displayName": f"LiveQR Venmo {_unique_suffix()}",
                    "isActive": True,
                    "idempotencyKey": f"live-ss-{uuid.uuid4().hex}",
                }
            },
        ),
        "upsertUnitPaymentMethod",
    )
    payment_method_id = str(method["paymentMethodId"])
    upload = expect_data(
        client.execute(
            _REQUEST_QR_UPLOAD,
            {
                "input": {
                    "unitId": unit_id,
                    "paymentMethodId": payment_method_id,
                    "contentType": "image/png",
                    "sha256Hex": _sha256_hex(_QR_IMAGE_BYTES),
                    "fileSizeBytes": len(_QR_IMAGE_BYTES),
                    "idempotencyKey": f"live-ss-{uuid.uuid4().hex}",
                }
            },
        ),
        "requestUnitPaymentMethodQrUpload",
    )
    s3_key = str(upload["s3Key"])
    assert "/uploads/" in s3_key, f"the pre-sign must target the uploads/ prefix: {s3_key}"
    status, _body = s3_presigned_post_upload(
        str(upload["uploadUrl"]), json.loads(str(upload["fields"])), _QR_IMAGE_BYTES, "image/png"
    )
    assert status in (200, 204), f"the presigned POST rejected the QR upload: HTTP {status}"
    confirmed = expect_data(
        client.execute(
            _CONFIRM_QR_UPLOAD,
            {
                "input": {
                    "unitId": unit_id,
                    "paymentMethodId": payment_method_id,
                    "expectedUnitVersion": _unit_version(client, unit_id),
                    "uploadS3Key": s3_key,
                    "expectedSha256Hex": _sha256_hex(_QR_IMAGE_BYTES),
                    "idempotencyKey": f"live-ss-{uuid.uuid4().hex}",
                }
            },
        ),
        "confirmUnitPaymentMethodQrUpload",
    )
    assert confirmed["hasQrCode"] is True
    return payment_method_id, str(upload["uploadUrl"])


def _purge_qr_objects(bucket: str, unit_id: str, payment_method_id: str) -> list[str]:
    """Best-effort delete of every QR object under one payment method's prefix.

    The confirmed attachments/ object rides the shared exports bucket for the
    whole run, so this test removes its own objects; the units-table METADATA
    rows ride the stack cleaner's UNIT# partition sweep.
    """
    prefix = f"payment-qr-codes/units/{unit_id}/{payment_method_id}/"
    s3 = boto3.client("s3", region_name=os.environ.get("TEST_REGION", "us-east-1"))
    failures: list[str] = []
    try:
        paginator = s3.get_paginator("list_objects_v2")
        keys = [
            obj["Key"] for page in paginator.paginate(Bucket=bucket, Prefix=prefix) for obj in page.get("Contents", [])
        ]
        if keys:
            s3.delete_objects(Bucket=bucket, Delete={"Objects": [{"Key": key} for key in keys]})
    except Exception as error:  # noqa: BLE001 - cleanup is best-effort
        failures.append(f"s3 purge {prefix}: {error}")
    return failures


@security_contract("SEC-UNIT-QR-S3-IMMUTABILITY", "SEC-UNIT-TENANT-ISOLATION")
class TestParticipantPaymentMethodQrDownload:
    """The participant-scoped QR download: profile READ access, an active join, and an active method.

    The owner (the unit's admin) stages a custom payment method with a
    confirmed QR image on the main unit; the contributor's joined scout
    campaign resolves that unit through the join guard, so its participant
    download returns the presigned attachments/ URL — and the bytes behind it
    are the confirmed QR image, never the uploads/ staging key. The READ-share
    holder passes the same profile check and gets the same view. A global
    ADMIN with no relationship to the seller's profile is refused before any
    unit data is read; a method without a QR, an unknown method id, and an
    unknown campaign all disclose nothing; and deactivating the method flips
    the answer to null until it is reactivated.
    """

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-QR-S3-IMMUTABILITY", "SEC-UNIT-TENANT-ISOLATION")
    def test_participant_download_serves_the_confirmed_qr(self, show_and_sell_stack: _ShowAndSellStack) -> None:
        stack = show_and_sell_stack
        payment_method_id, upload_url = _create_qr_payment_method(stack.owner, stack.unit_id)
        bucket = _exports_bucket(upload_url)
        try:
            # The joined scout's participant download: the presigned URL for
            # the immutable attachments/ copy, and the bytes behind it are the
            # confirmed QR image itself.
            url = expect_data(
                stack.contributor.execute(
                    _PARTICIPANT_QR_DOWNLOAD_URL,
                    {"campaignId": stack.scout_campaign_id, "paymentMethodId": payment_method_id},
                ),
                "participantPaymentMethodQrDownloadUrl",
            )
            assert url, "the participant download must return a presigned URL"
            assert "/attachments/" in str(url)
            assert "/uploads/" not in str(url)
            with urlopen(str(url)) as response:  # noqa: S310 - the URL is an S3 presign we just minted
                assert response.status == 200
                assert response.read() == _QR_IMAGE_BYTES

            # The READ-share holder passes the same profile READ check and gets
            # the same view (a fresh presign: the signature rides the query).
            shared_url = expect_data(
                stack.readonly.execute(
                    _PARTICIPANT_QR_DOWNLOAD_URL,
                    {"campaignId": stack.scout_campaign_id, "paymentMethodId": payment_method_id},
                ),
                "participantPaymentMethodQrDownloadUrl",
            )
            assert shared_url and "/attachments/" in str(shared_url)

            # Tenant isolation: a global ADMIN with no relationship to the
            # seller's profile cannot download the unit's QR — the profile
            # access check refuses before any unit data is read.
            expect_denied(
                stack.owner.execute(
                    _PARTICIPANT_QR_DOWNLOAD_URL,
                    {"campaignId": stack.scout_campaign_id, "paymentMethodId": payment_method_id},
                ),
                ["FORBIDDEN"],
            )

            # A method without a QR answers null, not an error: the shape is
            # stable and discloses nothing.
            bare = expect_data(
                stack.owner.execute(
                    _UPSERT_PAYMENT_METHOD,
                    {
                        "input": {
                            "unitId": stack.unit_id,
                            "expectedUnitVersion": _unit_version(stack.owner, stack.unit_id),
                            "displayName": f"LiveQR Cash {_unique_suffix()}",
                            "isActive": True,
                            "idempotencyKey": f"live-ss-{uuid.uuid4().hex}",
                        }
                    },
                ),
                "upsertUnitPaymentMethod",
            )
            assert (
                expect_data(
                    stack.contributor.execute(
                        _PARTICIPANT_QR_DOWNLOAD_URL,
                        {"campaignId": stack.scout_campaign_id, "paymentMethodId": str(bare["paymentMethodId"])},
                    ),
                    "participantPaymentMethodQrDownloadUrl",
                )
                is None
            )

            # Deactivating the QR-carrying method flips the participant answer
            # to null; reactivating restores the URL. The gate is the active
            # flag, not a stale projection.
            deactivated = expect_data(
                stack.owner.execute(
                    _UPSERT_PAYMENT_METHOD,
                    {
                        "input": {
                            "unitId": stack.unit_id,
                            "expectedUnitVersion": _unit_version(stack.owner, stack.unit_id),
                            "paymentMethodId": payment_method_id,
                            "isActive": False,
                            "idempotencyKey": f"live-ss-{uuid.uuid4().hex}",
                        }
                    },
                ),
                "upsertUnitPaymentMethod",
            )
            assert deactivated["hasQrCode"] is True, "deactivation must not drop the stored QR"
            assert (
                expect_data(
                    stack.contributor.execute(
                        _PARTICIPANT_QR_DOWNLOAD_URL,
                        {"campaignId": stack.scout_campaign_id, "paymentMethodId": payment_method_id},
                    ),
                    "participantPaymentMethodQrDownloadUrl",
                )
                is None
            )
            expect_data(
                stack.owner.execute(
                    _UPSERT_PAYMENT_METHOD,
                    {
                        "input": {
                            "unitId": stack.unit_id,
                            "expectedUnitVersion": _unit_version(stack.owner, stack.unit_id),
                            "paymentMethodId": payment_method_id,
                            "isActive": True,
                            "idempotencyKey": f"live-ss-{uuid.uuid4().hex}",
                        }
                    },
                ),
                "upsertUnitPaymentMethod",
            )
            assert expect_data(
                stack.contributor.execute(
                    _PARTICIPANT_QR_DOWNLOAD_URL,
                    {"campaignId": stack.scout_campaign_id, "paymentMethodId": payment_method_id},
                ),
                "participantPaymentMethodQrDownloadUrl",
            )

            # Unknown method ids and unknown campaigns disclose nothing: the
            # method lookup is NOT_FOUND, and so is the campaign lookup.
            expect_denied(
                stack.contributor.execute(
                    _PARTICIPANT_QR_DOWNLOAD_URL,
                    {"campaignId": stack.scout_campaign_id, "paymentMethodId": f"PM#ghost-{_unique_suffix()}"},
                ),
                ["NOT_FOUND"],
            )
            expect_denied(
                stack.contributor.execute(
                    _PARTICIPANT_QR_DOWNLOAD_URL,
                    {"campaignId": f"CAMPAIGN#ghost-{_unique_suffix()}", "paymentMethodId": payment_method_id},
                ),
                ["NOT_FOUND"],
            )
        finally:
            # The QR objects ride the shared exports bucket: purge this
            # method's prefix so the run leaves nothing behind.
            if bucket:
                purge_failures = _purge_qr_objects(bucket, stack.unit_id, payment_method_id)
                if purge_failures:
                    detail = "; ".join(purge_failures)
                    if os.getenv("LIVE_API_FAIL_ON_CLEANUP_ERROR") == "1":
                        pytest.fail(f"QR object cleanup failed: {detail}")
                    warnings.warn(f"QR object cleanup failed: {detail}", stacklevel=1)


# ============================================================================
# SEC-INVENTORY-CUSTODY-OCC: allocation windows and slot bounds
# ============================================================================


def _open_allocated_qty(view: dict[str, Any], product_id: str) -> int:
    """The total OPEN allocated quantity for one product in a schedule view."""
    return sum(
        int(alloc["allocatedQty"])
        for alloc in view["allocations"]
        if alloc["productId"] == product_id and alloc["status"] == "OPEN"
    )


@pytest.mark.live_api
@security_contract("SEC-INVENTORY-CUSTODY-OCC")
class TestAllocationWindows:
    """Allocations move ledger stock through bounded half-open windows.

    Four boxes of Caramel stock: a morning event takes 3, an adjacent
    afternoon event takes 3 more and lands with a SEQUENTIAL_OVER_ASSIGNMENT
    warning (sequential windows never overlap, so the stock is expected to
    come back between them), and an event overlapping both is refused with a
    CONFLICT and zero partial writes — concurrent assignments past the
    sellable stock can never land. A real-thread race of two overlapping
    events yields exactly one winner and one CONFLICT loser.
    """

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_four_box_sequential_vs_concurrent_allocation(self, show_and_sell_stack: _ShowAndSellStack) -> None:
        stack = show_and_sell_stack
        # A fresh unit campaign so the sellable balance is exactly the four
        # boxes this test receipts (stock is per unit campaign).
        campaign_id = _create_fresh_unit_campaign(stack.owner, stack.cleaner, stack.unit_id, stack.catalog_id)
        _receipt(stack.owner, campaign_id, stack.caramel_id, 4, "Four-box stock")

        # Morning [T+2h, T+4h): 3 units land clean — peak 3 <= 4 sellable.
        morning = _create_event(stack.owner, stack.cleaner, campaign_id, _at_offset(120), _at_offset(240))
        morning_id = str(morning["showAndSellId"])
        morning_result = _assign(stack.owner, morning_id, stack.caramel_id, 3, int(morning["version"]))
        assert morning_result["warnings"] == [], f"the morning assignment warned: {morning_result['warnings']!r}"
        assert _open_allocated_qty(_schedule(stack.owner, morning_id), stack.caramel_id) == 3

        # Afternoon [T+4h, T+6h): adjacent to morning (half-open windows never
        # overlap), so 3 more units land — 6 total past 4 sellable is a
        # SEQUENTIAL_OVER_ASSIGNMENT warning, never a refusal.
        afternoon = _create_event(stack.owner, stack.cleaner, campaign_id, _at_offset(240), _at_offset(360))
        afternoon_id = str(afternoon["showAndSellId"])
        afternoon_result = _assign(stack.owner, afternoon_id, stack.caramel_id, 3, int(afternoon["version"]))
        codes = [warning["code"] for warning in afternoon_result["warnings"]]
        assert "SEQUENTIAL_OVER_ASSIGNMENT" in codes, f"the over-assignment did not warn: {codes!r}"

        # Overlap [T+3h, T+5h): overlaps BOTH morning and afternoon, so the
        # peak concurrent assignment (6) exceeds the 4 sellable boxes — a
        # CONFLICT, and zero partial writes.
        overlap = _create_event(stack.owner, stack.cleaner, campaign_id, _at_offset(180), _at_offset(300))
        overlap_id = str(overlap["showAndSellId"])
        overlap_result = stack.owner.execute(
            _ASSIGN,
            {
                "input": {
                    "showAndSellId": overlap_id,
                    "items": [{"productId": stack.caramel_id, "quantity": 3}],
                    "expectedVersion": int(overlap["version"]),
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(overlap_result, "CONFLICT")
        # Zero partial writes: the overlap event holds no allocation, and the
        # two landed allocations are untouched.
        assert _schedule(stack.owner, overlap_id)["allocations"] == [], (
            "the refused assignment wrote a partial allocation"
        )
        assert _open_allocated_qty(_schedule(stack.owner, morning_id), stack.caramel_id) == 3
        assert _open_allocated_qty(_schedule(stack.owner, afternoon_id), stack.caramel_id) == 3

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_concurrent_overlapping_allocation_race_has_one_winner(
        self, show_and_sell_stack: _ShowAndSellStack
    ) -> None:
        stack = show_and_sell_stack
        # Fresh campaign, four boxes of stock.
        campaign_id = _create_fresh_unit_campaign(stack.owner, stack.cleaner, stack.unit_id, stack.catalog_id)
        _receipt(stack.owner, campaign_id, stack.caramel_id, 4, "Race stock")
        # Two OVERLAPPING events, each trying to take 3 of the 4 boxes. The
        # first to land sees peak 3 <= 4 and wins; the loser's candidate peak
        # is 6 > 4 — a CONFLICT, never an over-allocation. The barrier widens
        # the race window to its worst case; each thread carries its OWN
        # event's version (the race is on the shared product stock, not one
        # event row) and its own idempotency key.
        first = _create_event(stack.owner, stack.cleaner, campaign_id, _at_offset(120), _at_offset(240))
        second = _create_event(stack.owner, stack.cleaner, campaign_id, _at_offset(180), _at_offset(300))
        first_id, second_id = str(first["showAndSellId"]), str(second["showAndSellId"])
        barrier = threading.Barrier(2)

        def _contend(show_and_sell_id: str, event_version: int) -> GraphQLResult:
            barrier.wait()
            return stack.owner.execute(
                _ASSIGN,
                {
                    "input": {
                        "showAndSellId": show_and_sell_id,
                        "items": [{"productId": stack.caramel_id, "quantity": 3}],
                        "expectedVersion": event_version,
                        "idempotencyKey": _idem(),
                    }
                },
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [
                future.result()
                for future in [
                    pool.submit(_contend, first_id, int(first["version"])),
                    pool.submit(_contend, second_id, int(second["version"])),
                ]
            ]
        winners = [result for result in results if result.is_ok]
        losers = [result for result in results if not result.is_ok]
        assert len(winners) == 1, f"expected exactly one winner, got {len(winners)}: {results!r}"
        assert len(losers) == 1, f"expected exactly one loser, got {len(losers)}"
        tokens = losers[0].error_codes
        assert any(kind in token.lower() for token in tokens for kind in ("conflict", "resource_busy")), (
            f"loser tokens {tokens!r}"
        )
        # No over-allocation: exactly the winner's 3 units are open; the
        # loser's event holds nothing.
        winner_id = winners[0].data["assignShowAndSellInventory"]["event"]["showAndSellId"]
        loser_id = first_id if winner_id == second_id else second_id
        assert _open_allocated_qty(_schedule(stack.owner, winner_id), stack.caramel_id) == 3
        assert _schedule(stack.owner, loser_id)["allocations"] == [], (
            "the loser's refused assignment wrote a partial allocation"
        )

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_cross_slot_overlap_is_blocked_and_adjacent_slots_succeed(
        self, show_and_sell_stack: _ShowAndSellStack
    ) -> None:
        stack = show_and_sell_stack
        # A wide scheduled event carries three slots: overlapping SLOTS are
        # valid (each slot upsert lands), but overlapping scout SIGNUPS are
        # what the domain refuses — the same scout cannot hold two ACTIVE
        # signups in overlapping windows (a CONFLICT), while an adjacent
        # signup — half-open, so it starts exactly when the first ends — lands.
        event = _create_event(stack.owner, stack.cleaner, stack.unit_campaign_id, _at_offset(500), _at_offset(740))
        event_id = str(event["showAndSellId"])
        morning = _upsert_slot(
            stack.owner, event_id, _at_offset(510), _at_offset(570), 2, int(event["version"]), label="Morning"
        )
        morning_slot_id = str(_slot_by_label(morning, "Morning")["slotId"])
        # Overlapping slot [T+540m, T+600m) crosses Morning [T+510m, T+570m):
        # the slot upsert still lands — slots may overlap on one event.
        overlap = _upsert_slot(
            stack.owner,
            event_id,
            _at_offset(540),
            _at_offset(600),
            2,
            _event_version(stack.owner, event_id),
            label="Overlapping",
        )
        overlap_slot_id = str(_slot_by_label(overlap, "Overlapping")["slotId"])
        # Adjacent slot [T+570m, T+630m): starts exactly when Morning ends —
        # half-open windows never overlap — so it lands too.
        adjacent = _upsert_slot(
            stack.owner,
            event_id,
            _at_offset(570),
            _at_offset(630),
            2,
            _event_version(stack.owner, event_id),
            label="Adjacent",
        )
        adjacent_slot_id = str(_slot_by_label(adjacent, "Adjacent")["slotId"])
        slot_ids = {str(slot["slotId"]) for slot in adjacent["slots"]}
        assert slot_ids == {morning_slot_id, overlap_slot_id, adjacent_slot_id}, (
            f"the event's slot map drifted: {adjacent['slots']!r}"
        )

        # The scout signs up for Morning [T+510m, T+570): it lands.
        _signup(stack.contributor, event_id, morning_slot_id, stack.scout_profile_id, stack.scout_campaign_id)
        # The SAME scout signs up for Overlapping [T+540m, T+600): the signup
        # windows overlap, so the signup is a CONFLICT — zero partial writes.
        overlap_signup = stack.contributor.execute(
            _SIGNUP,
            {
                "input": {
                    "showAndSellId": event_id,
                    "slotId": overlap_slot_id,
                    "campaignId": stack.scout_campaign_id,
                    "profileId": stack.scout_profile_id,
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(overlap_signup, "CONFLICT")
        # Adjacent [T+570m, T+630) starts exactly when Morning ends — half-open
        # windows never overlap — so the same scout's adjacent signup lands.
        _signup(stack.contributor, event_id, adjacent_slot_id, stack.scout_profile_id, stack.scout_campaign_id)


# ============================================================================
# SEC-INVENTORY-CUSTODY-OCC: signup capacity races
# ============================================================================


@pytest.mark.live_api
@security_contract("SEC-INVENTORY-CUSTODY-OCC")
class TestSignupCapacity:
    """A slot's capacity is enforced under a real concurrency race.

    Two scouts race for the last spot of a capacity-1 slot: exactly one
    signup lands ACTIVE and the other is refused with a CONFLICT — the slot's
    ``activeCount`` never exceeds its capacity.
    """

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_concurrent_signup_race_for_last_spot_has_one_winner(self, show_and_sell_stack: _ShowAndSellStack) -> None:
        stack = show_and_sell_stack
        # A scheduled event with a single capacity-1 slot; both scouts of the
        # stack are joined members, so both signups are well-formed and the
        # only arbiter is the slot's capacity. The window is disjoint from
        # every other test's signup windows — the scouts' commitment rows
        # persist across the module. The barrier widens the race to its worst
        # case; each racer carries its own idempotency key.
        event = _create_event(stack.owner, stack.cleaner, stack.unit_campaign_id, _at_offset(800), _at_offset(920))
        event_id = str(event["showAndSellId"])
        slot_event = _upsert_slot(stack.owner, event_id, _at_offset(810), _at_offset(870), 1, int(event["version"]))
        slot_id = str(slot_event["slots"][0]["slotId"])
        barrier = threading.Barrier(2)

        def _contend(client: LiveGraphQLClient, profile_id: str, campaign_id: str) -> GraphQLResult:
            barrier.wait()
            return client.execute(
                _SIGNUP,
                {
                    "input": {
                        "showAndSellId": event_id,
                        "slotId": slot_id,
                        "campaignId": campaign_id,
                        "profileId": profile_id,
                        "idempotencyKey": _idem(),
                    }
                },
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [
                future.result()
                for future in [
                    pool.submit(_contend, stack.contributor, stack.scout_profile_id, stack.scout_campaign_id),
                    pool.submit(_contend, stack.readonly, stack.other_scout_profile_id, stack.other_scout_campaign_id),
                ]
            ]
        winners = [result for result in results if result.is_ok]
        losers = [result for result in results if not result.is_ok]
        assert len(winners) == 1, f"expected exactly one winner, got {len(winners)}: {results!r}"
        assert len(losers) == 1, f"expected exactly one loser, got {len(losers)}"
        tokens = losers[0].error_codes
        assert any(kind in token.lower() for token in tokens for kind in ("conflict", "resource_busy")), (
            f"loser tokens {tokens!r}"
        )
        # The slot holds exactly the winner: activeCount == 1, never 2.
        events = expect_data(
            stack.owner.execute(_UNIT_CAMPAIGN_SHOW_AND_SELLS, {"unitCampaignId": stack.unit_campaign_id}),
            "unitCampaignShowAndSells",
        )
        listed = [entry for entry in events if entry["showAndSellId"] == event_id][0]
        slot = [entry for entry in listed["slots"] if entry["slotId"] == slot_id][0]
        assert int(slot["activeCount"]) == 1, f"the slot over-committed: {slot!r}"


# ============================================================================
# SEC-INVENTORY-CUSTODY-OCC: event lifecycle and work confirmation
# ============================================================================


@pytest.mark.live_api
@security_contract("SEC-INVENTORY-CUSTODY-OCC")
class TestEventLifecycle:
    """Cancellation and work confirmation are bounded by the event's state.

    Cancellation is open to every unlocked status: a pre-start cancellation
    and an ACTIVE (mid-event) cancellation each release the event's
    allocations and signups, while FINALIZED and CANCELLED events refuse it
    with a CONFLICT and a second cancellation of an already-CANCELLED event
    is refused instead of repeated; work confirmation is bounded to
    ``0..slot duration`` and refused while the event is still SCHEDULED.
    """

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_pre_start_cancellation_releases_allocations_and_signups(
        self, show_and_sell_stack: _ShowAndSellStack
    ) -> None:
        stack = show_and_sell_stack
        # Stock and signups on the main campaign: nothing else in this module
        # allocates on it, so the balance is exactly what this test receipts.
        # The signup window is disjoint from every other test's — the scouts'
        # commitment rows persist across the module.
        _receipt(stack.owner, stack.unit_campaign_id, stack.caramel_id, 2, "Cancellation stock")
        event = _create_event(stack.owner, stack.cleaner, stack.unit_campaign_id, _at_offset(1000), _at_offset(1120))
        event_id = str(event["showAndSellId"])
        assert event["effectiveStatus"] == "SCHEDULED", f"the event is not scheduled: {event!r}"
        slot_event = _upsert_slot(stack.owner, event_id, _at_offset(1010), _at_offset(1070), 2, int(event["version"]))
        slot_id = str(slot_event["slots"][0]["slotId"])
        _assign(stack.owner, event_id, stack.caramel_id, 2, _event_version(stack.owner, event_id))
        _signup(stack.contributor, event_id, slot_id, stack.scout_profile_id, stack.scout_campaign_id)
        _signup(stack.readonly, event_id, slot_id, stack.other_scout_profile_id, stack.other_scout_campaign_id)
        # The owner cancels the scheduled, pre-start event.
        cancel = stack.owner.execute(
            _CANCEL_EVENT,
            {
                "input": {
                    "showAndSellId": event_id,
                    "expectedVersion": _event_version(stack.owner, event_id),
                    "reason": "Weather forecast",
                    "idempotencyKey": _idem(),
                }
            },
        )
        assert cancel.is_ok, f"the scheduled cancellation failed: {cancel.raw_body[:500]}"
        assert cancel.data["cancelShowAndSell"]["status"] == "CANCELLED"
        assert cancel.data["cancelShowAndSell"]["cancellationReason"] == "Weather forecast"
        # The cancellation released the allocation and both signups.
        view = _schedule(stack.owner, event_id)
        assert all(alloc["status"] == "CANCELLED" for alloc in view["allocations"]), (
            f"the cancelled event still holds an open allocation: {view['allocations']!r}"
        )
        assert view["signups"], "the cancelled event's signups vanished from the schedule"
        assert all(entry["status"] == "CANCELLED" for entry in view["signups"]), (
            f"a signup survived the cancellation: {view['signups']!r}"
        )

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_cancellation_without_reason_records_none(self, show_and_sell_stack: _ShowAndSellStack) -> None:
        stack = show_and_sell_stack
        # The cancellation reason is optional: omitting the field entirely
        # cancels cleanly and records no reason (the response carries null).
        event = _create_event(stack.owner, stack.cleaner, stack.unit_campaign_id, _at_offset(1000), _at_offset(1120))
        event_id = str(event["showAndSellId"])
        cancel = stack.owner.execute(
            _CANCEL_EVENT,
            {
                "input": {
                    "showAndSellId": event_id,
                    "expectedVersion": int(event["version"]),
                    "idempotencyKey": _idem(),
                }
            },
        )
        assert cancel.is_ok, f"the reason-less cancellation failed: {cancel.raw_body[:500]}"
        assert cancel.data["cancelShowAndSell"]["status"] == "CANCELLED"
        assert cancel.data["cancelShowAndSell"]["cancellationReason"] is None

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_active_event_cancellation_releases_allocations_and_signups(
        self, show_and_sell_stack: _ShowAndSellStack
    ) -> None:
        stack = show_and_sell_stack
        # An ACTIVE event (window already open) cancels exactly like a
        # pre-start one: the cancellation releases the allocation and the
        # signups, and the event settles into CANCELLED. A second
        # cancellation under a fresh key is refused — a CANCELLED event
        # offers no duplicate work.
        _receipt(stack.owner, stack.unit_campaign_id, stack.caramel_id, 2, "Active cancellation stock")
        event = _create_event(stack.owner, stack.cleaner, stack.unit_campaign_id, _at_offset(-60), _at_offset(180))
        event_id = str(event["showAndSellId"])
        assert event["effectiveStatus"] == "ACTIVE", f"the event is not active: {event!r}"
        # The slot's start stays ahead of now: the event is ACTIVE but the
        # scouts' self-service signup window requires a not-yet-started slot.
        slot_event = _upsert_slot(stack.owner, event_id, _at_offset(30), _at_offset(90), 2, int(event["version"]))
        slot_id = str(slot_event["slots"][0]["slotId"])
        _assign(stack.owner, event_id, stack.caramel_id, 2, _event_version(stack.owner, event_id))
        _signup(stack.contributor, event_id, slot_id, stack.scout_profile_id, stack.scout_campaign_id)
        _signup(stack.readonly, event_id, slot_id, stack.other_scout_profile_id, stack.other_scout_campaign_id)
        cancel = stack.owner.execute(
            _CANCEL_EVENT,
            {
                "input": {
                    "showAndSellId": event_id,
                    "expectedVersion": _event_version(stack.owner, event_id),
                    "reason": "Event called off mid-window",
                    "idempotencyKey": _idem(),
                }
            },
        )
        assert cancel.is_ok, f"the active cancellation failed: {cancel.raw_body[:500]}"
        assert cancel.data["cancelShowAndSell"]["status"] == "CANCELLED"
        assert cancel.data["cancelShowAndSell"]["cancellationReason"] == "Event called off mid-window"
        view = _schedule(stack.owner, event_id)
        assert all(alloc["status"] == "CANCELLED" for alloc in view["allocations"]), (
            f"the cancelled event still holds an open allocation: {view['allocations']!r}"
        )
        assert view["signups"], "the cancelled event's signups vanished from the schedule"
        assert all(entry["status"] == "CANCELLED" for entry in view["signups"]), (
            f"a signup survived the cancellation: {view['signups']!r}"
        )
        refused = stack.owner.execute(
            _CANCEL_EVENT,
            {
                "input": {
                    "showAndSellId": event_id,
                    "expectedVersion": int(view["event"]["version"]),
                    "reason": "Duplicate cancellation",
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(refused, "CONFLICT")
        assert _schedule(stack.owner, event_id)["event"]["effectiveStatus"] == "CANCELLED"

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_cancellation_refused_while_a_sale_is_active_then_succeeds_once_voided(
        self, show_and_sell_stack: _ShowAndSellStack
    ) -> None:
        stack = show_and_sell_stack
        # A fresh unit campaign keeps this sale's stock receipts and OPEN
        # allocation isolated from every other test's running balance.
        campaign_id = _create_fresh_unit_campaign(stack.owner, stack.cleaner, stack.unit_id, stack.catalog_id)
        _receipt(stack.owner, campaign_id, stack.caramel_id, 2, "Active-sale cancellation stock")
        # An ENDED event (sales are allowed on it) with stock assigned, so an
        # immediate sale fits the OPEN allocation.
        event = _create_event(stack.owner, stack.cleaner, campaign_id, _at_offset(-120), _at_offset(-60))
        event_id = str(event["showAndSellId"])
        assert event["effectiveStatus"] == "ENDED", f"the event is not ended: {event!r}"
        _assign(stack.owner, event_id, stack.caramel_id, 2, _event_version(stack.owner, event_id))
        sale = expect_data(
            stack.owner.execute(
                _CREATE_SALE,
                {
                    "input": {
                        "showAndSellId": event_id,
                        "paymentMethodCode": "CASH",
                        "lineItems": [{"productId": stack.caramel_id, "immediateQty": 1, "weOweQty": 0}],
                        "expectedEventVersion": _event_version(stack.owner, event_id),
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "createShowAndSellSale",
        )
        sale_id, sale_version = str(sale["saleId"]), int(sale["version"])
        # The active sale refuses the cancellation with a CONFLICT, and the
        # refused write leaves the event untouched (still ENDED).
        refused = stack.owner.execute(
            _CANCEL_EVENT,
            {
                "input": {
                    "showAndSellId": event_id,
                    "expectedVersion": _event_version(stack.owner, event_id),
                    "reason": "Cannot cancel over a live sale",
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(refused, "CONFLICT")
        assert _schedule(stack.owner, event_id)["event"]["effectiveStatus"] == "ENDED"
        # Voiding the sale settles it (status VOIDED), which releases the guard.
        voided = expect_data(
            stack.owner.execute(
                _VOID_SALE,
                {
                    "input": {
                        "showAndSellId": event_id,
                        "saleId": sale_id,
                        "reason": "Buyer paid on a later visit",
                        "expectedSaleVersion": sale_version,
                        "expectedEventVersion": _event_version(stack.owner, event_id),
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "voidShowAndSellSale",
        )
        assert voided["status"] == "VOIDED"
        # With the sale voided, the cancellation now succeeds.
        cancel = stack.owner.execute(
            _CANCEL_EVENT,
            {
                "input": {
                    "showAndSellId": event_id,
                    "expectedVersion": _event_version(stack.owner, event_id),
                    "reason": "Sale voided; the event is now safe to cancel",
                    "idempotencyKey": _idem(),
                }
            },
        )
        assert cancel.is_ok, f"the cancellation after voiding the sale failed: {cancel.raw_body[:500]}"
        assert cancel.data["cancelShowAndSell"]["status"] == "CANCELLED"
        assert _schedule(stack.owner, event_id)["event"]["status"] == "CANCELLED"

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_finalized_event_cancellation_is_rejected(self, show_and_sell_stack: _ShowAndSellStack) -> None:
        stack = show_and_sell_stack
        # A FINALIZED event is financially settled: cancellation answers a
        # CONFLICT and the event stays finalized (reopen it first). The
        # stored status is seeded straight into the event row the way
        # ``_seed_slot_and_signup`` seeds states GraphQL cannot reach for a
        # past-window event — the finalize flow itself is proved in the
        # sales module.
        event = _create_event(stack.owner, stack.cleaner, stack.unit_campaign_id, _at_offset(-300), _at_offset(-180))
        event_id = str(event["showAndSellId"])
        table = stack.cleaner.ledger_table()
        if table is None:
            raise RuntimeError("UNIT_CAMPAIGN_LEDGER_TABLE_NAME is unset; cannot seed a finalized event")
        table.update_item(
            Key={"pk": stack.unit_campaign_id, "sk": f"EVENT#{event_id}"},
            UpdateExpression="SET #status = :finalized",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":finalized": "FINALIZED"},
        )
        cancel = stack.owner.execute(
            _CANCEL_EVENT,
            {
                "input": {
                    "showAndSellId": event_id,
                    "expectedVersion": int(event["version"]),
                    "reason": "Too late",
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(cancel, "CONFLICT")
        view = _schedule(stack.owner, event_id)
        assert view["event"]["status"] == "FINALIZED", "the refused cancellation changed the event state"

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_work_confirmation_bounds_and_scheduled_refusal(self, show_and_sell_stack: _ShowAndSellStack) -> None:
        stack = show_and_sell_stack
        # An ACTIVE event with a 60-minute slot and one signed-up scout. The
        # event has started, so the signup mutation (SCHEDULED-only) cannot
        # run: the slot and its ACTIVE signup seed straight into the ledger.
        event = _create_event(stack.owner, stack.cleaner, stack.unit_campaign_id, _at_offset(-120), _at_offset(120))
        event_id = str(event["showAndSellId"])
        slot_id = str(uuid.uuid4())
        _seed_slot_and_signup(
            stack,
            event_id,
            slot_id,
            "Confirmation Slot",
            _at_offset(-90),
            _at_offset(-30),
            stack.scout_profile_id,
            stack.scout_campaign_id,
        )
        assert slot_duration(stack.owner, event_id, slot_id) == 60

        # Bounds: a minute past the slot's duration is INVALID_INPUT, and so
        # is a negative entry; 0 and the full duration are inside the bound.
        over = stack.owner.execute(
            _CONFIRM_WORK,
            {
                "input": {
                    "showAndSellId": event_id,
                    "work": [{"slotId": slot_id, "profileId": stack.scout_profile_id, "actualMinutes": 61}],
                    "expectedVersion": _event_version(stack.owner, event_id),
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(over, "INVALID_INPUT")
        negative = stack.owner.execute(
            _CONFIRM_WORK,
            {
                "input": {
                    "showAndSellId": event_id,
                    "work": [{"slotId": slot_id, "profileId": stack.scout_profile_id, "actualMinutes": -1}],
                    "expectedVersion": _event_version(stack.owner, event_id),
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(negative, "INVALID_INPUT")
        # Inside the bounds: zero minutes and the full 60 both land, and the
        # admin view records the confirming unit admin (the participant view
        # never carries that actor — see the projection tests).
        zero = stack.owner.execute(
            _CONFIRM_WORK,
            {
                "input": {
                    "showAndSellId": event_id,
                    "work": [{"slotId": slot_id, "profileId": stack.scout_profile_id, "actualMinutes": 0}],
                    "expectedVersion": _event_version(stack.owner, event_id),
                    "idempotencyKey": _idem(),
                }
            },
        )
        assert zero.is_ok, f"the zero-minute confirmation failed: {zero.raw_body[:500]}"
        full = stack.owner.execute(
            _CONFIRM_WORK,
            {
                "input": {
                    "showAndSellId": event_id,
                    "work": [{"slotId": slot_id, "profileId": stack.scout_profile_id, "actualMinutes": 60}],
                    "expectedVersion": _event_version(stack.owner, event_id),
                    "idempotencyKey": _idem(),
                }
            },
        )
        assert full.is_ok, f"the full-duration confirmation failed: {full.raw_body[:500]}"
        for entry in full.data["confirmShowAndSellWork"]:
            assert entry["confirmedByAccountId"] in {stack.owner.account_id, stack.owner.sub}, (
                f"the confirmation is not attributed to the unit admin: {entry!r}"
            )
            assert entry["confirmedAt"], "the confirmation carries no instant"

        # A SCHEDULED event refuses work confirmation outright: work is only
        # confirmable once the event's window has opened (ACTIVE/ENDED). Its
        # signup window is disjoint from every other test's in the module.
        scheduled = _create_event(
            stack.owner, stack.cleaner, stack.unit_campaign_id, _at_offset(1200), _at_offset(1320)
        )
        scheduled_id = str(scheduled["showAndSellId"])
        scheduled_slot = _upsert_slot(
            stack.owner, scheduled_id, _at_offset(1210), _at_offset(1270), 2, int(scheduled["version"])
        )
        scheduled_slot_id = str(scheduled_slot["slots"][0]["slotId"])
        _signup(stack.contributor, scheduled_id, scheduled_slot_id, stack.scout_profile_id, stack.scout_campaign_id)
        refused = stack.owner.execute(
            _CONFIRM_WORK,
            {
                "input": {
                    "showAndSellId": scheduled_id,
                    "work": [{"slotId": scheduled_slot_id, "profileId": stack.scout_profile_id, "actualMinutes": 30}],
                    "expectedVersion": _event_version(stack.owner, scheduled_id),
                    "idempotencyKey": _idem(),
                }
            },
        )
        _expect_error(refused, "CONFLICT")


class TestEventReschedule:
    """Rescheduling moves the event window, the slot, the commitment, and the allocation.

    The unit runs America/Chicago: the reschedule targets the next local
    date, so the slot's wall time shifts onto the new date (version bumped),
    the scout's commitment follows the shifted window, and the OPEN
    allocation's window rides the new event window -- one transaction, proven
    through the deployed stack. The signup itself survives the move.
    """

    @pytest.mark.live_api
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_reschedule_moves_the_window_slot_commitment_and_allocation(
        self, show_and_sell_stack: _ShowAndSellStack
    ) -> None:
        stack = show_and_sell_stack
        _receipt(stack.owner, stack.unit_campaign_id, stack.caramel_id, 2, "Reschedule stock")
        old_start, old_end = _at_offset(1000), _at_offset(1120)
        event = _create_event(stack.owner, stack.cleaner, stack.unit_campaign_id, old_start, old_end)
        event_id = str(event["showAndSellId"])
        assert event["effectiveStatus"] == "SCHEDULED", f"the event is not scheduled: {event!r}"
        slot_start, slot_end = _at_offset(1010), _at_offset(1070)
        slot_event = _upsert_slot(stack.owner, event_id, slot_start, slot_end, 2, int(event["version"]))
        slot_id = str(slot_event["slots"][0]["slotId"])
        _assign(stack.owner, event_id, stack.caramel_id, 2, _event_version(stack.owner, event_id))
        _signup(stack.contributor, event_id, slot_id, stack.scout_profile_id, stack.scout_campaign_id)
        # The new window is the old window's wall time on the next local date:
        # a deterministic cross-date reschedule for a Chicago unit.
        new_start, new_end = _wall_window_on_next_date(old_start, old_end)
        before_version = _event_version(stack.owner, event_id)
        updated = expect_data(
            stack.owner.execute(
                _UPDATE_EVENT,
                {
                    "input": {
                        "showAndSellId": event_id,
                        "startAt": new_start,
                        "endAt": new_end,
                        "expectedVersion": before_version,
                        "idempotencyKey": _idem(),
                    }
                },
            ),
            "updateShowAndSell",
        )
        assert updated["startAt"] == new_start
        assert updated["endAt"] == new_end
        assert updated["version"] == before_version + 1
        # The slot shifted onto the new date: same wall time, bumped version,
        # still inside the new window, same duration.
        listed = _event_slots(stack.owner, event_id)
        slot = _slot_of(listed, slot_id)
        assert slot["version"] == 2, "the shifted slot did not bump its version"
        assert slot["startAt"] != slot_event["slots"][0]["startAt"], "the slot did not move"
        assert slot_duration(stack.owner, event_id, slot_id) == 60, "the slot's duration changed"
        slot_begin = datetime.fromisoformat(str(slot["startAt"]).replace("Z", "+00:00"))
        slot_finish = datetime.fromisoformat(str(slot["endAt"]).replace("Z", "+00:00"))
        window_begin = datetime.fromisoformat(new_start.replace("Z", "+00:00"))
        window_finish = datetime.fromisoformat(new_end.replace("Z", "+00:00"))
        assert window_begin <= slot_begin and slot_finish <= window_finish, (
            f"the shifted slot left the new window: {slot!r}"
        )
        # The signup survived and its commitment now carries the shifted window.
        view = _schedule(stack.owner, event_id)
        assert view["signups"][0]["status"] == "ACTIVE", "the reschedule lost the signup"
        commitments = _scout_commitments(stack, stack.scout_profile_id, event_id, slot_id)
        assert len(commitments) == 1, f"the commitment did not follow the slot: {commitments!r}"
        assert commitments[0]["startAt"] == slot["startAt"]
        assert commitments[0]["endAt"] == slot["endAt"]
        # The OPEN allocation's window rode the new event window.
        alloc = _allocation_row(stack, event_id, stack.caramel_id)
        assert alloc["startAt"] == new_start
        assert alloc["endAt"] == new_end
        assert alloc["status"] == "OPEN"


# ============================================================================
# Bulk slot creation: one atomic, version-guarded write (SEC-UNIT-TENANT-ISOLATION
# + SEC-INVENTORY-CUSTODY-OCC)
# ============================================================================


@pytest.mark.live_api
@security_contract("SEC-UNIT-TENANT-ISOLATION")
@security_contract("SEC-INVENTORY-CUSTODY-OCC")
class TestBulkSlotCreation:
    """createShowAndSellSlots lands one batch of slots under one version guard.

    The happy path creates four adjacent 2-hour slots on a SCHEDULED event in
    a single write; a retry under the same idempotency key replays the stored
    result instead of appending the batch a second time; a stale
    ``expectedEventVersion`` is a CONFLICT that leaves the event untouched;
    and a caller without the unit's admin grant is refused without writing --
    the same denial vocabulary as every other admin mutation.
    """

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-TENANT-ISOLATION")
    @security_contract("SEC-INVENTORY-CUSTODY-OCC")
    def test_bulk_slot_creation_happy_path_replay_and_guards(self, show_and_sell_stack: _ShowAndSellStack) -> None:
        stack = show_and_sell_stack
        # A 12-hour event window takes four adjacent 2-hour slots with room to
        # spare; the slot instants derive from the STORED event start so every
        # window is an exact whole-minute span (no wall-clock drift between
        # separate _at_offset calls).
        event = _create_event(stack.owner, stack.cleaner, stack.unit_campaign_id, _at_offset(120), _at_offset(840))
        event_id = str(event["showAndSellId"])
        version = int(event["version"])
        event_start = str(event["startAt"])

        def _shift(minutes: int) -> str:
            moment = datetime.fromisoformat(event_start.replace("Z", "+00:00")) + timedelta(minutes=minutes)
            return moment.strftime(_CANONICAL_TS)

        items = [
            {
                "label": f"Shift {index + 1}",
                "startAt": _shift(120 * index),
                "endAt": _shift(120 * (index + 1)),
                "capacity": 4,
            }
            for index in range(4)
        ]

        # The happy path: four slots land in one version-guarded write.
        created = expect_data(_create_slots(stack.owner, event_id, items, version), "createShowAndSellSlots")
        assert created["version"] == version + 1
        assert len(created["slots"]) == 4
        assert [slot["label"] for slot in created["slots"]] == ["Shift 1", "Shift 2", "Shift 3", "Shift 4"]
        for slot in created["slots"]:
            assert slot["activeCount"] == 0
            assert slot["version"] == 1
            assert slot["capacity"] == 4
        assert len({slot["slotId"] for slot in created["slots"]}) == 4

        # The replay: the same idempotency key returns the stored result, and
        # the event does not gain a second batch of slots.
        idem = _idem()
        first = expect_data(
            _create_slots(stack.owner, event_id, items, created["version"], idem=idem), "createShowAndSellSlots"
        )
        second = expect_data(
            _create_slots(stack.owner, event_id, items, created["version"], idem=idem), "createShowAndSellSlots"
        )
        assert second == first
        assert second["version"] == created["version"] + 1
        listed = _event_slots(stack.owner, event_id)
        assert len(listed["slots"]) == 8, "the replay appended the batch a second time"

        # The stale-version guard: a fresh key against the pre-write event
        # version is a CONFLICT, and the event stays exactly as it was.
        stale = _create_slots(stack.owner, event_id, items, version)
        _expect_error(stale, "CONFLICT")
        after_stale = _event_slots(stack.owner, event_id)
        assert len(after_stale["slots"]) == 8
        assert int(_schedule(stack.owner, event_id)["event"]["version"]) == int(second["version"])

        # The tenant-isolation guard: the contributor administers only the
        # FOREIGN unit, so the bulk creation on this event is refused without
        # an existence leak -- and the refused write lands nothing.
        denied = _create_slots(stack.contributor, event_id, items, int(second["version"]))
        expect_denied(denied, ["NOT_FOUND", "FORBIDDEN"])
        after_denied = _event_slots(stack.owner, event_id)
        assert len(after_denied["slots"]) == 8
        assert int(_schedule(stack.owner, event_id)["event"]["version"]) == int(second["version"]), (
            "a denied write advanced the event version"
        )
