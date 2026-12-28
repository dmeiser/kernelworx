"""Live-API security contracts for the Show & Sell unit surface.

Covers the three unit contracts the manifest introduces for the rebuild
slice 2 (provenance: the Show & Sell design package, commit 111bb574 — there
is no legacy Vitest suite to inherit):

* SEC-UNIT-TENANT-ISOLATION — every Unit operation re-reads the caller's
  current ``UnitAccessGrant``: an id outside the caller's authorized Unit
  answers ``null``/``NOT_FOUND`` without disclosing existence, a global
  application ADMIN with no Unit grant gets no implicit access, a revoked
  grant cuts access immediately for the revoked account's still-valid
  session, the last grant of a Unit cannot be revoked (``CONFLICT``), a
  READ-only profile share cannot join its Scout Campaign (``FORBIDDEN``), a
  Scout Campaign admits at most one active membership (the second active
  join is ``CONFLICT``), and a catalog a Unit Campaign still references
  cannot be soft-deleted (``CatalogInUse``).
* SEC-UNIT-INVITE-THROTTLE — a single-use ``UnitInvite`` admits exactly one
  redemption under a concurrent race (``adminCount`` advances by exactly
  one, never two), the eleventh failed redemption by one account within one
  UTC hour answers ``RATE_LIMIT_EXCEEDED``, and an idempotent replay of a
  succeeded redemption returns the original grant without consuming the
  account's failed-attempt budget.
* SEC-UNIT-QR-S3-IMMUTABILITY — the upload pre-sign targets the Unit's
  ``uploads/`` prefix and the presigned POST enforces content type and size
  at the S3 edge, the confirm step re-validates the stored object (SHA-256
  digest and image magic bytes) and refuses another Unit's ``uploadS3Key``,
  a confirmed QR lands under the immutable ``attachments/`` key, and the
  download URL is signed only for a Unit Admin (a non-member gets
  ``NOT_FOUND``).

The unit surface has NO delete mutations, so cleanup is a direct DynamoDB
operation: for every tracked partition key, a base-table Query (zero Scan)
plus a DeleteItem per item found. The pk spellings are the ones the handlers
actually write (``UNIT#``, ``INVITE#``, ``JOIN#``, ``PROFILE#``): a unit
campaign and its memberships ride their unit's ``UNIT#`` partition, and a
join code's pointer row rides ``JOIN#``, so tracking a unit campaign tracks
its unit's partition. S3 objects under ``payment-qr-codes/units/<unitId>/``
are swept best-effort when the bucket is known (EXPORTS_BUCKET, or parsed
from a captured presigned upload URL). Cleanup failures warn, or hard-fail
under ``LIVE_API_FAIL_ON_CLEANUP_ERROR=1`` — the same contract as the
``resource_tracker`` fixture.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
import warnings
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import boto3
import pytest
from botocore.exceptions import ClientError

from tests.live_api.client import (
    GraphQLResult,
    LiveGraphQLClient,
    expect_data,
    expect_denied,
    s3_presigned_post_upload,
    security_contract,
)
from tests.live_api.conftest import resolve_table_name

# The real PNG the payment-methods live suite uploads; the unit QR confirm
# step checks the object's magic numbers, so the upload carries an image.
_QR_IMAGE_BYTES = (Path(__file__).resolve().parents[2] / "tests" / "e2e" / "fixtures" / "payment_qr.png").read_bytes()
_QR_MAX_BYTES = 5 * 1024 * 1024

# The unit-surface partition-key prefixes the handlers actually write
# (src/handlers/unit_operations.py and unit_campaign_ops.py): every unit
# row — metadata, grants, invites, unit campaigns, and their memberships —
# rides the unit's UNIT# partition, a join code's pointer rides JOIN#, an
# invite's pointer rides INVITE#, and a seller campaign's single-membership
# guard rides CAMPAIGN_JOIN#. Each tracked identifier is swept under its
# prefix on every exported unit table (the layout hedge).
_UNIT_PK = "UNIT#"
_INVITE_PK = "INVITE#"
_JOIN_CODE_PK = "JOIN#"
_CAMPAIGN_JOIN_PK = "CAMPAIGN_JOIN#"
_PROFILE_PK = "PROFILE#"

_GSI_TIMEOUT_SECONDS = 10.0
_GSI_POLL_SECONDS = 0.5

# --- Unit documents (the 18 Cognito-only unit operations) ------------------

_GET_UNIT = """query GetUnit($unitId: ID!) {
  unit(unitId: $unitId) {
    unitId
    adminCount
    version
    displayName
    city
    grants {
      accountId
      role
    }
    paymentMethods {
      paymentMethodId
      displayName
      hasQrCode
      version
    }
    campaigns {
      unitCampaignId
      joinCode
      isActive
    }
  }
}"""

_MY_UNITS = """query MyUnits {
  myUnits {
    unitId
    adminCount
  }
}"""

_CREATE_UNIT = """mutation CreateUnit($input: CreateUnitInput!) {
  createUnit(input: $input) {
    unitId
    adminCount
    version
    displayName
  }
}"""

_UPDATE_UNIT = """mutation UpdateUnit($input: UpdateUnitInput!) {
  updateUnit(input: $input) {
    unitId
    version
    displayName
    city
  }
}"""

_CREATE_INVITE = """mutation CreateUnitInvite($input: CreateUnitInviteInput!) {
  createUnitInvite(input: $input) {
    inviteCode
    unitId
    expiresAt
  }
}"""

_REVOKE_INVITE = """mutation RevokeUnitInvite($input: RevokeUnitInviteInput!) {
  revokeUnitInvite(input: $input)
}"""

_REDEEM_INVITE = """mutation RedeemUnitInvite($input: RedeemUnitInviteInput!) {
  redeemUnitInvite(input: $input) {
    unitId
    accountId
    role
  }
}"""

_REVOKE_GRANT = """mutation RevokeUnitAccessGrant($input: RevokeUnitAccessGrantInput!) {
  revokeUnitAccessGrant(input: $input)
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

_DELETE_QR_CODE = """mutation DeleteUnitPaymentMethodQrCode($input: DeleteUnitPaymentMethodQrCodeInput!) {
  deleteUnitPaymentMethodQrCode(input: $input) {
    paymentMethodId
    hasQrCode
  }
}"""

_QR_DOWNLOAD_URL = """query UnitPaymentMethodQrDownloadUrl($unitId: ID!, $paymentMethodId: ID!) {
  unitPaymentMethodQrDownloadUrl(unitId: $unitId, paymentMethodId: $paymentMethodId)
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

_UPDATE_UNIT_CAMPAIGN = """mutation UpdateUnitCampaign($input: UpdateUnitCampaignInput!) {
  updateUnitCampaign(input: $input) {
    unitCampaignId
    campaignName
    isActive
    version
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

_REMOVE_MEMBERSHIP = """mutation RemoveUnitCampaignMembership($input: RemoveUnitCampaignMembershipInput!) {
  removeUnitCampaignMembership(input: $input) {
    unitCampaignId
    profileId
    status
    version
  }
}"""

_JOIN_INFO = """query UnitCampaignJoinInfo($joinCode: String!) {
  unitCampaignJoinInfo(joinCode: $joinCode) {
    unitCampaignId
    unitId
    unitDisplayName
    campaignName
    campaignYear
    catalogId
    isActive
  }
}"""

# --- Seller-side documents (profiles, campaigns, catalogs, shares) ---------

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

_CREATE_CATALOG = """mutation CreateCatalog($input: CreateCatalogInput!) {
  createCatalog(input: $input) {
    catalogId
  }
}"""

_SHARE_PROFILE = """mutation ShareProfileDirect($input: ShareProfileDirectInput!) {
  shareProfileDirect(input: $input) {
    profileId
    targetAccountId
    permissions
  }
}"""

_DELETE_PROFILE = """mutation DeleteSellerProfile($profileId: ID!) {
  deleteSellerProfile(profileId: $profileId)
}"""

_DELETE_CATALOG = """mutation DeleteCatalog($catalogId: ID!) {
  deleteCatalog(catalogId: $catalogId)
}"""

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _unique_suffix() -> str:
    """A short unique token so concurrent runs never collide on names or codes."""
    return uuid.uuid4().hex[:12]


def _unique_unit_number() -> int:
    """A positive unit number unlikely to collide with another run's Unit."""
    return uuid.uuid4().int % 900000 + 1000


def _sha256_hex(data: bytes) -> str:
    """The lowercase SHA-256 hex digest the QR upload contract carries."""
    return hashlib.sha256(data).hexdigest()


def _pk_candidates(prefix: str, identifier: str) -> frozenset[str]:
    """Every plausible partition-key spelling for one identifier.

    The data model pins the prefix (``UNIT#`` etc.) but the handlers are not
    written yet, so whether the identifier is stored bare or already carries
    a prefix is unknown; both spellings are swept and whatever exists is
    deleted. A bare identifier collapses the two candidates to one.
    """
    bare = identifier.rsplit("#", 1)[-1]
    return frozenset({f"{prefix}{identifier}", f"{prefix}{bare}"})


def _create_unit(
    client: LiveGraphQLClient, cleaner: _UnitResourceCleaner | None = None, **overrides: Any
) -> dict[str, Any]:
    """createUnit with attempt-unique geography, tracked for cleanup."""
    payload: dict[str, Any] = {
        "unitType": "Pack",
        "unitNumber": _unique_unit_number(),
        "city": f"Sweepville {_unique_suffix()}",
        "state": "CO",
        "timezone": "America/Denver",
        "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
    }
    payload.update(overrides)
    result = client.execute(_CREATE_UNIT, {"input": payload})
    unit = expect_data(result, "createUnit")
    if cleaner is not None:
        cleaner.track_unit(str(unit["unitId"]))
    return unit


def _create_invite(client: LiveGraphQLClient, unit_id: str, cleaner: _UnitResourceCleaner) -> str:
    """createUnitInvite on *unit_id*; returns the 16-char code, tracked."""
    invite = expect_data(
        client.execute(
            _CREATE_INVITE,
            {"input": {"unitId": unit_id, "expiresInDays": 14, "idempotencyKey": f"live-units-{uuid.uuid4().hex}"}},
        ),
        "createUnitInvite",
    )
    code = str(invite["inviteCode"])
    cleaner.track_invite(code)
    return code


def _redeem(client: LiveGraphQLClient, code: str, idempotency_key: str | None = None) -> GraphQLResult:
    """redeemUnitInvite with a fresh idempotency key unless one is given."""
    return client.execute(
        _REDEEM_INVITE,
        {"input": {"inviteCode": code, "idempotencyKey": idempotency_key or f"live-units-{uuid.uuid4().hex}"}},
    )


def _unit(client: LiveGraphQLClient, unit_id: str) -> dict[str, Any] | None:
    """The *unit* query's payload, or None when the field answered null."""
    result = client.execute(_GET_UNIT, {"unitId": unit_id})
    if result.is_ok:
        return result.data.get("unit") if result.data else None
    return None


def _unit_version(client: LiveGraphQLClient, unit_id: str) -> int:
    """The current optimistic-lock version of *unit_id* (caller holds a grant)."""
    view = _unit(client, unit_id)
    assert view is not None, f"unit {unit_id} is not readable by the caller"
    return int(view["version"])


def _create_payment_method(client: LiveGraphQLClient, unit_id: str) -> tuple[str, int]:
    """Create a custom payment method; returns (paymentMethodId, unitVersionAfter)."""
    version = _unit_version(client, unit_id)
    method = expect_data(
        client.execute(
            _UPSERT_PAYMENT_METHOD,
            {
                "input": {
                    "unitId": unit_id,
                    "expectedUnitVersion": version,
                    "displayName": f"LiveVenmo {_unique_suffix()}",
                    "isActive": True,
                    "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                }
            },
        ),
        "upsertUnitPaymentMethod",
    )
    return str(method["paymentMethodId"]), _unit_version(client, unit_id)


def _poll_unit(client: LiveGraphQLClient, unit_id: str, settled: Any = None) -> dict[str, Any]:
    """Poll *unit* until it is readable (absorbs eventual-consistency lag)."""
    last: dict[str, Any] | None = None
    for _ in range(int(_GSI_TIMEOUT_SECONDS / _GSI_POLL_SECONDS)):
        last = _unit(client, unit_id)
        if last is not None and (settled is None or settled(last)):
            return last
        time.sleep(_GSI_POLL_SECONDS)
    raise AssertionError(f"polling unit {unit_id} timed out; last result: {last!r}")


def _bucket_from_url(url: str) -> str | None:
    """The S3 bucket name carried by a pre-signed upload URL.

    Handles both the virtual-hosted style (``<bucket>.s3[.<region>].amazonaws.com``)
    and the path style (``s3[.<region>].amazonaws.com/<bucket>/<key>``).
    """
    parsed = urlparse(url)
    labels = parsed.hostname.split(".") if parsed.hostname else []
    if "s3" in labels:
        idx = labels.index("s3")
        if idx > 0:
            return labels[0]
        return parsed.path.lstrip("/").split("/")[0] or None
    return None


def _object_key_from_url(url: str) -> str | None:
    """The S3 object key a pre-signed URL points at, percent-decoded.

    Mirrors :func:`_bucket_from_url`'s two styles: the virtual-hosted style
    carries the whole key in the path, the path style carries
    ``<bucket>/<key>``. The signature rides the query, so it is not part of
    the key; a payment-method id's ``#`` arrives percent-encoded and is
    decoded back here.
    """
    parsed = urlparse(url)
    labels = parsed.hostname.split(".") if parsed.hostname else []
    if "s3" in labels:
        idx = labels.index("s3")
        if idx > 0:
            return unquote(parsed.path.lstrip("/")) or None
        parts = parsed.path.lstrip("/").split("/", 1)
        return unquote(parts[1]) if len(parts) > 1 else None
    return None


def _resolve_exports_bucket(upload_url: str | None = None) -> str | None:
    """The exports bucket: EXPORTS_BUCKET when set, else parsed from *upload_url*."""
    configured = os.getenv("EXPORTS_BUCKET", "")
    if configured:
        return configured
    if upload_url:
        return _bucket_from_url(upload_url)
    return None


def _reset_throttle_window(account_id: str, region: str) -> None:
    """Delete the account's current-hour invite-redemption throttle window row.

    Best-effort: the table name always resolves (the exported override or the
    naming convention via ``conftest.resolve_table_name``), but a stack that
    lacks the table (an older stack, a hand-rolled environment) fails the
    DeleteItem, which is swallowed as a warning — the caller then relies on a
    fresh run-scoped account starting with an empty window. Both accountId
    spellings are deleted — a DeleteItem on a missing key is a no-op, so the
    hedge cannot over-delete.
    """
    table_name = resolve_table_name("PUBLIC_ORDER_THROTTLES_TABLE_NAME", "public-order-throttles")
    window = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H")
    client = boto3.client("dynamodb", region_name=region)
    for identifier in (account_id, account_id.rsplit("#", 1)[-1]):
        key = f"UNIT_INVITE_REDEMPTION#{identifier}#WINDOW#{window}"
        try:
            client.delete_item(TableName=table_name, Key={"key": {"S": key}})
        except Exception as error:  # noqa: BLE001
            warnings.warn(f"throttle window reset for {identifier} failed: {error}", stacklevel=1)


class _UnitResourceCleaner:
    """Zero-Scan cleanup for the unit surface (no delete mutations exist).

    For every tracked partition key, a base-table Query (``pk = :pk``) on the
    units and unit-campaign-ledger tables plus a DeleteItem per item found.
    Each identifier is swept under every plausible pk spelling and on BOTH
    tables, because the handlers are written after this contract and the exact
    layout is not yet pinned. S3 objects under ``payment-qr-codes/units/``
    are swept best-effort when the bucket is known.
    """

    def __init__(self) -> None:
        self._units: set[str] = set()
        self._invites: set[str] = set()
        self._join_codes: set[str] = set()
        self._scout_campaigns: set[str] = set()
        self._profiles: set[str] = set()
        self._bucket: str | None = None
        self._ddb: Any = None

    def track_unit(self, unit_id: str) -> None:
        self._units.add(unit_id)

    def track_invite(self, invite_code: str) -> None:
        self._invites.add(invite_code)

    def track_unit_campaign(self, unit_campaign_id: str) -> None:
        # A unit campaign's row and its memberships ride the unit's UNIT#
        # partition, and the id encodes the unit (UC#<unitId>#<uuid>), so
        # tracking the campaign tracks its unit's partition.
        self.track_unit(unit_campaign_id.split("#")[1])

    def track_join_code(self, join_code: str) -> None:
        self._join_codes.add(join_code)

    def track_scout_campaign(self, campaign_id: str) -> None:
        self._scout_campaigns.add(campaign_id)

    def track_profile(self, profile_id: str) -> None:
        self._profiles.add(profile_id)

    def remember_bucket(self, upload_url: str | None) -> None:
        """Pin the exports bucket from a captured presigned upload URL."""
        self._bucket = _resolve_exports_bucket(upload_url) or self._bucket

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

    def purge_catalog_references(self, catalog_id: str) -> list[str]:
        """Delete every units-table row whose catalogId-index points at *catalog_id*.

        The deleteCatalog unit-campaign usage gate reads this index, so clearing
        it is what lets the catalog soft-delete succeed afterwards.
        """
        failures: list[str] = []
        table = self._table(resolve_table_name("UNITS_TABLE_NAME", "units"))
        if table is None:
            return failures
        try:
            response = table.query(
                IndexName="catalogId-index",
                KeyConditionExpression="catalogId = :cid",
                ExpressionAttributeValues={":cid": catalog_id},
            )
            for item in response.get("Items", []):
                table.delete_item(Key={"pk": item["pk"], "sk": item["sk"]})
        except Exception as error:  # noqa: BLE001
            failures.append(f"purge catalog references {catalog_id}: {error}")
        return failures

    def _sweep_s3(self) -> list[str]:
        """Best-effort delete of every QR object under the tracked units' prefixes."""
        failures: list[str] = []
        bucket = self._bucket or _resolve_exports_bucket()
        if not bucket:
            return failures
        s3 = boto3.client("s3", region_name=os.environ.get("TEST_REGION", "us-east-1"))
        for unit_id in self._units:
            for prefix in {
                f"payment-qr-codes/units/{unit_id}/",
                f"payment-qr-codes/units/{unit_id.rsplit('#', 1)[-1]}/",
            }:
                try:
                    paginator = s3.get_paginator("list_objects_v2")
                    keys = [
                        obj["Key"]
                        for page in paginator.paginate(Bucket=bucket, Prefix=prefix)
                        for obj in page.get("Contents", [])
                    ]
                    if keys:
                        s3.delete_objects(Bucket=bucket, Delete={"Objects": [{"Key": key} for key in keys]})
                except Exception as error:  # noqa: BLE001
                    failures.append(f"s3 sweep {prefix}: {error}")
        return failures

    def cleanup(self) -> list[str]:
        """Sweep every tracked partition key and QR prefix; return failure strings."""
        failures: list[str] = []
        by_prefix = {
            _UNIT_PK: self._units,
            _INVITE_PK: self._invites,
            _JOIN_CODE_PK: self._join_codes,
            _CAMPAIGN_JOIN_PK: self._scout_campaigns,
            _PROFILE_PK: self._profiles,
        }
        for prefix, identifiers in by_prefix.items():
            for identifier in identifiers:
                for pk in _pk_candidates(prefix, identifier):
                    failures.extend(self._purge_partition(pk))
        failures.extend(self._sweep_s3())
        return failures


# ---------------------------------------------------------------------------
# Shared stack
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _UnitStack:
    """The module-scoped resources every unit test reads.

    The owner holds the main unit (with a custom payment method) and two unit
    campaigns; the contributor holds a foreign unit so the global-admin and
    cross-unit-key cases have a real target. Each test that needs more (a
    fresh unit, an invite race, a profile share) builds it from the clients
    and tracks it with the cleaner.
    """

    owner: LiveGraphQLClient
    contributor: LiveGraphQLClient
    readonly: LiveGraphQLClient
    cleaner: _UnitResourceCleaner
    unit_id: str
    payment_method_id: str
    foreign_unit_id: str
    catalog_id: str
    uc1_id: str
    uc1_join_code: str
    uc2_id: str
    uc2_join_code: str


@pytest.fixture(scope="module")
def unit_stack(live_clients: dict[str, LiveGraphQLClient]) -> Iterator[_UnitStack]:
    """Build the unit stack once and tear it down with the zero-Scan cleaner.

    Owner creates the main unit plus a custom payment method and two unit
    campaigns over one catalog; the contributor creates a foreign unit. The
    campaigns are tracked so the cleaner purges their rows before the catalog
    is soft-deleted at teardown (the deleteCatalog usage gate would otherwise
    refuse while a campaign still references it).
    """
    owner = live_clients["owner"]
    contributor = live_clients["contributor"]
    readonly = live_clients["readonly"]
    cleaner = _UnitResourceCleaner()
    suffix = _unique_suffix()

    unit = _create_unit(owner, cleaner)
    unit_id = str(unit["unitId"])
    payment_method_id, _ = _create_payment_method(owner, unit_id)

    foreign_unit = _create_unit(contributor, cleaner)
    foreign_unit_id = str(foreign_unit["unitId"])

    catalog = expect_data(
        owner.execute(
            _CREATE_CATALOG,
            {
                "input": {
                    "catalogName": f"Live Unit Catalog {suffix}",
                    "isPublic": False,
                    "products": [{"productName": f"Live Corn {suffix}", "priceCents": 1250, "sortOrder": 1}],
                }
            },
        ),
        "createCatalog",
    )
    catalog_id = str(catalog["catalogId"])

    uc1 = expect_data(
        owner.execute(
            _CREATE_UNIT_CAMPAIGN,
            {
                "input": {
                    "unitId": unit_id,
                    "campaignName": f"Live Fall One {suffix}",
                    "campaignYear": 2026,
                    "catalogId": catalog_id,
                    "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                }
            },
        ),
        "createUnitCampaign",
    )
    uc1_id = str(uc1["unitCampaignId"])
    uc1_join_code = str(uc1["joinCode"])
    cleaner.track_unit_campaign(uc1_id)
    cleaner.track_join_code(uc1_join_code)

    uc2 = expect_data(
        owner.execute(
            _CREATE_UNIT_CAMPAIGN,
            {
                "input": {
                    "unitId": unit_id,
                    "campaignName": f"Live Fall Two {suffix}",
                    "campaignYear": 2026,
                    "catalogId": catalog_id,
                    "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                }
            },
        ),
        "createUnitCampaign",
    )
    uc2_id = str(uc2["unitCampaignId"])
    uc2_join_code = str(uc2["joinCode"])
    cleaner.track_unit_campaign(uc2_id)
    cleaner.track_join_code(uc2_join_code)

    yield _UnitStack(
        owner=owner,
        contributor=contributor,
        readonly=readonly,
        cleaner=cleaner,
        unit_id=unit_id,
        payment_method_id=payment_method_id,
        foreign_unit_id=foreign_unit_id,
        catalog_id=catalog_id,
        uc1_id=uc1_id,
        uc1_join_code=uc1_join_code,
        uc2_id=uc2_id,
        uc2_join_code=uc2_join_code,
    )

    # Teardown: purge every unit/ledger row first (so no campaign still
    # references the catalog), then soft-delete the catalog. Failures warn,
    # or hard-fail under LIVE_API_FAIL_ON_CLEANUP_ERROR=1.
    failures = cleaner.cleanup()
    # Belt-and-suspenders: clear any catalogId-index rows that outlive the
    # partition purge, so the usage gate cannot see a stale reference.
    failures.extend(cleaner.purge_catalog_references(catalog_id))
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
            failures.append(f"catalog {catalog_id}: {catalog_result.errors!r}")
            break
        time.sleep(0.5)
    if failures:
        detail = "; ".join(failures)
        if os.getenv("LIVE_API_FAIL_ON_CLEANUP_ERROR") == "1":
            pytest.fail(f"unit resource cleanup failed: {detail}")
        warnings.warn(f"unit resource cleanup failed: {detail}", stacklevel=1)


def _create_seller_profile(client: LiveGraphQLClient, suffix: str) -> str:
    """Create a seller profile and return its id."""
    profile = expect_data(
        client.execute(_CREATE_PROFILE, {"input": {"sellerName": f"Live Scout {suffix}"}}),
        "createSellerProfile",
    )
    return str(profile["profileId"])


def _create_seller_campaign(client: LiveGraphQLClient, profile_id: str, catalog_id: str) -> str:
    """Create a seller campaign on *profile_id* selling from *catalog_id*.

    createCampaign requires a catalogId, and joining a unit campaign now
    requires the seller campaign's catalog to match the unit campaign's, so
    callers pass the stack's catalog for joins that should succeed.
    """
    campaign = expect_data(
        client.execute(
            _CREATE_CAMPAIGN,
            {
                "input": {
                    "profileId": profile_id,
                    "campaignName": "Live Campaign",
                    "campaignYear": 2026,
                    "catalogId": catalog_id,
                }
            },
        ),
        "createCampaign",
    )
    return str(campaign["campaignId"])


def _join_unit_campaign(client: LiveGraphQLClient, join_code: str, profile_id: str, campaign_id: str) -> GraphQLResult:
    """joinUnitCampaign with a fresh idempotency key."""
    return client.execute(
        _JOIN_UNIT_CAMPAIGN,
        {
            "input": {
                "joinCode": join_code,
                "profileId": profile_id,
                "campaignId": campaign_id,
                "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
            }
        },
    )


@pytest.mark.live_api
@security_contract("SEC-UNIT-TENANT-ISOLATION")
class TestUnitTenantIsolation:
    """Every unit operation re-reads the caller's current access grant: an id
    outside the caller's authorized unit answers null/NOT_FOUND without
    disclosing existence, global ADMIN confers no implicit unit access, a
    revoked grant cuts access immediately, the last grant cannot be revoked,
    a READ share cannot join, a scout campaign admits one active membership,
    and a referenced catalog cannot be soft-deleted."""

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-TENANT-ISOLATION")
    def test_cross_tenant_reads_and_writes_are_denied(self, unit_stack: _UnitStack, resource_tracker: Any) -> None:
        stack = unit_stack
        # A read outside the caller's grant answers null — no existence leak.
        read = stack.contributor.execute(_GET_UNIT, {"unitId": stack.unit_id})
        expect_denied(read, ["NOT_FOUND", "FORBIDDEN"], allow_null_field="unit")
        # myUnits never lists a unit the caller holds no grant to.
        mine = expect_data(stack.contributor.execute(_MY_UNITS, {}), "myUnits")
        assert stack.unit_id not in {unit["unitId"] for unit in mine}
        # A write is NOT_FOUND, and the owner's version is untouched.
        before = _unit_version(stack.owner, stack.unit_id)
        write = stack.contributor.execute(
            _UPDATE_UNIT,
            {
                "input": {
                    "unitId": stack.unit_id,
                    "expectedVersion": before,
                    "displayName": "Hostile",
                    "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                }
            },
        )
        expect_denied(write, ["NOT_FOUND"])
        assert _unit_version(stack.owner, stack.unit_id) == before

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-TENANT-ISOLATION")
    def test_global_admin_has_no_implicit_unit_access(self, unit_stack: _UnitStack) -> None:
        stack = unit_stack
        # The owner is a global application ADMIN but holds no grant to the
        # contributor's unit; global ADMIN does not imply unit access.
        read = stack.owner.execute(_GET_UNIT, {"unitId": stack.foreign_unit_id})
        expect_denied(read, ["NOT_FOUND", "FORBIDDEN"], allow_null_field="unit")
        before = _unit_version(stack.contributor, stack.foreign_unit_id)
        write = stack.owner.execute(
            _UPDATE_UNIT,
            {
                "input": {
                    "unitId": stack.foreign_unit_id,
                    "expectedVersion": before,
                    "displayName": "Hostile",
                    "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                }
            },
        )
        expect_denied(write, ["NOT_FOUND"])
        mine = expect_data(stack.owner.execute(_MY_UNITS, {}), "myUnits")
        assert stack.foreign_unit_id not in {unit["unitId"] for unit in mine}

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-TENANT-ISOLATION")
    def test_revoked_grant_cuts_access_immediately(self, unit_stack: _UnitStack, resource_tracker: Any) -> None:
        stack = unit_stack
        unit = _create_unit(stack.owner, stack.cleaner)
        fresh_unit_id = str(unit["unitId"])
        code = _create_invite(stack.owner, fresh_unit_id, stack.cleaner)
        grant = expect_data(_redeem(stack.contributor, code), "redeemUnitInvite")
        assert grant["role"] == "UNIT_ADMIN"
        # The contributor can read the unit while the grant stands.
        assert _unit(stack.contributor, fresh_unit_id) is not None
        # The owner revokes the grant.
        revoked = expect_data(
            stack.owner.execute(
                _REVOKE_GRANT,
                {
                    "input": {
                        "unitId": fresh_unit_id,
                        "targetAccountId": str(grant["accountId"]),
                        "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                    }
                },
            ),
            "revokeUnitAccessGrant",
        )
        assert revoked is True
        # The contributor's ID token is still valid, but access is cut: the
        # still-valid session now reads null and writes NOT_FOUND.
        read = stack.contributor.execute(_GET_UNIT, {"unitId": fresh_unit_id})
        expect_denied(read, ["NOT_FOUND", "FORBIDDEN"], allow_null_field="unit")

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-TENANT-ISOLATION")
    def test_last_grant_cannot_be_revoked(self, unit_stack: _UnitStack) -> None:
        stack = unit_stack
        unit = _create_unit(stack.owner, stack.cleaner)
        sole_unit_id = str(unit["unitId"])
        view = _unit(stack.owner, sole_unit_id)
        assert view is not None
        assert view["adminCount"] == 1
        grants = view["grants"]
        assert len(grants) == 1
        # Revoking the unit's only grant is refused: a unit must keep one.
        result = stack.owner.execute(
            _REVOKE_GRANT,
            {
                "input": {
                    "unitId": sole_unit_id,
                    "targetAccountId": str(grants[0]["accountId"]),
                    "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                }
            },
        )
        expect_denied(result, ["CONFLICT"])

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-TENANT-ISOLATION")
    def test_read_share_cannot_join_unit_campaign(self, unit_stack: _UnitStack, resource_tracker: Any) -> None:
        stack = unit_stack
        suffix = _unique_suffix()
        profile_id = _create_seller_profile(stack.owner, suffix)
        resource_tracker.track_profile(stack.owner, profile_id)
        campaign_id = _create_seller_campaign(stack.owner, profile_id, stack.catalog_id)
        resource_tracker.track_campaign(stack.owner, campaign_id)
        expect_data(
            stack.owner.execute(
                _SHARE_PROFILE,
                {
                    "input": {
                        "profileId": profile_id,
                        "targetAccountEmail": str(stack.readonly.email),
                        "permissions": ["READ"],
                    }
                },
            ),
            "shareProfileDirect",
        )
        # A READ share does not confer WRITE, so joining is FORBIDDEN.
        result = _join_unit_campaign(stack.readonly, stack.uc1_join_code, profile_id, campaign_id)
        expect_denied(result, ["FORBIDDEN"])

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-TENANT-ISOLATION")
    def test_second_active_membership_conflicts(self, unit_stack: _UnitStack, resource_tracker: Any) -> None:
        stack = unit_stack
        suffix = _unique_suffix()
        profile_id = _create_seller_profile(stack.contributor, suffix)
        resource_tracker.track_profile(stack.contributor, profile_id)
        campaign_id = _create_seller_campaign(stack.contributor, profile_id, stack.catalog_id)
        resource_tracker.track_campaign(stack.contributor, campaign_id)
        stack.cleaner.track_scout_campaign(campaign_id)
        # The scout campaign joins the first unit campaign.
        join1 = expect_data(
            _join_unit_campaign(stack.contributor, stack.uc1_join_code, profile_id, campaign_id), "joinUnitCampaign"
        )
        try:
            assert join1["status"] == "ACTIVE"
            # A second active join of the SAME scout campaign is CONFLICT: one
            # scout campaign admits at most one active membership.
            result = _join_unit_campaign(stack.contributor, stack.uc2_join_code, profile_id, campaign_id)
            expect_denied(result, ["CONFLICT"])
        finally:
            # Land the membership REMOVED before resource_tracker tears down
            # the campaign and profile: deleteCampaign/deleteSellerProfile
            # CONFLICT while a join is still ACTIVE.
            stack.owner.execute(
                _REMOVE_MEMBERSHIP,
                {
                    "input": {
                        "unitCampaignId": stack.uc1_id,
                        "profileId": profile_id,
                        "expectedVersion": int(join1["version"]),
                        "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                    }
                },
            )

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-TENANT-ISOLATION")
    def test_membership_removal_marks_removed(self, unit_stack: _UnitStack, resource_tracker: Any) -> None:
        stack = unit_stack
        suffix = _unique_suffix()
        profile_id = _create_seller_profile(stack.contributor, suffix)
        resource_tracker.track_profile(stack.contributor, profile_id)
        campaign_id = _create_seller_campaign(stack.contributor, profile_id, stack.catalog_id)
        resource_tracker.track_campaign(stack.contributor, campaign_id)
        stack.cleaner.track_scout_campaign(campaign_id)
        join1 = expect_data(
            _join_unit_campaign(stack.contributor, stack.uc1_join_code, profile_id, campaign_id), "joinUnitCampaign"
        )
        # The unit admin removes the membership; it lands REMOVED.
        removed = expect_data(
            stack.owner.execute(
                _REMOVE_MEMBERSHIP,
                {
                    "input": {
                        "unitCampaignId": stack.uc1_id,
                        "profileId": profile_id,
                        "expectedVersion": int(join1["version"]),
                        "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                    }
                },
            ),
            "removeUnitCampaignMembership",
        )
        assert removed["status"] == "REMOVED"

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-TENANT-ISOLATION")
    def test_join_with_mismatched_catalog_conflicts(self, unit_stack: _UnitStack, resource_tracker: Any) -> None:
        stack = unit_stack
        suffix = _unique_suffix()
        profile_id = _create_seller_profile(stack.contributor, suffix)
        resource_tracker.track_profile(stack.contributor, profile_id)
        # A seller campaign selling from a different catalog cannot join: the
        # membership binds the campaign to the unit campaign's catalog. (The
        # missing-catalog branch is unreachable through the API -- createCampaign
        # requires a catalogId -- and stays covered by the unit tests.)
        campaign_id = _create_seller_campaign(stack.contributor, profile_id, f"CATALOG#foreign-{suffix}")
        resource_tracker.track_campaign(stack.contributor, campaign_id)
        result = _join_unit_campaign(stack.contributor, stack.uc1_join_code, profile_id, campaign_id)
        expect_denied(result, ["CONFLICT"])

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-TENANT-ISOLATION")
    def test_revoked_invite_cannot_be_redeemed(self, unit_stack: _UnitStack) -> None:
        stack = unit_stack
        unit = _create_unit(stack.owner, stack.cleaner)
        fresh_unit_id = str(unit["unitId"])
        code = _create_invite(stack.owner, fresh_unit_id, stack.cleaner)
        # The owner revokes the unused invite; it returns true.
        revoked = expect_data(
            stack.owner.execute(
                _REVOKE_INVITE,
                {
                    "input": {
                        "unitId": fresh_unit_id,
                        "inviteCode": code,
                        "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                    }
                },
            ),
            "revokeUnitInvite",
        )
        assert revoked is True
        # The revoked code cannot be redeemed.
        result = _redeem(stack.contributor, code)
        expect_denied(result, ["NOT_FOUND"])

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-TENANT-ISOLATION")
    def test_unit_campaign_update_and_join_info(self, unit_stack: _UnitStack) -> None:
        stack = unit_stack
        suffix = _unique_suffix()
        created = expect_data(
            stack.owner.execute(
                _CREATE_UNIT_CAMPAIGN,
                {
                    "input": {
                        "unitId": stack.unit_id,
                        "campaignName": f"Live Update {suffix}",
                        "campaignYear": 2026,
                        "catalogId": stack.catalog_id,
                        "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                    }
                },
            ),
            "createUnitCampaign",
        )
        uc_id = str(created["unitCampaignId"])
        uc_version = int(created["version"])
        join_code = str(created["joinCode"])
        stack.cleaner.track_unit_campaign(uc_id)
        stack.cleaner.track_join_code(join_code)
        # The join code resolves the join page data.
        info = expect_data(stack.owner.execute(_JOIN_INFO, {"joinCode": join_code}), "unitCampaignJoinInfo")
        assert info["unitCampaignId"] == uc_id
        assert info["isActive"] is True
        # The admin renames and deactivates the campaign.
        updated = expect_data(
            stack.owner.execute(
                _UPDATE_UNIT_CAMPAIGN,
                {
                    "input": {
                        "unitCampaignId": uc_id,
                        "expectedVersion": uc_version,
                        "campaignName": f"Live Renamed {suffix}",
                        "isActive": False,
                        "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                    }
                },
            ),
            "updateUnitCampaign",
        )
        assert updated["campaignName"] == f"Live Renamed {suffix}"
        assert updated["isActive"] is False
        # A deactivated unit campaign discloses nothing (SEC-2(2)): the join
        # code no longer resolves to it.
        info_after = stack.owner.execute(_JOIN_INFO, {"joinCode": join_code})
        expect_denied(info_after, ["NOT_FOUND"])

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-TENANT-ISOLATION")
    def test_unit_campaign_catalog_cannot_be_deleted(self, unit_stack: _UnitStack) -> None:
        stack = unit_stack
        suffix = _unique_suffix()
        catalog = expect_data(
            stack.owner.execute(
                _CREATE_CATALOG,
                {
                    "input": {
                        "catalogName": f"Live Guarded {suffix}",
                        "isPublic": False,
                        "products": [{"productName": f"Live Corn {suffix}", "priceCents": 1250, "sortOrder": 1}],
                    }
                },
            ),
            "createCatalog",
        )
        catalog_id = str(catalog["catalogId"])
        created = expect_data(
            stack.owner.execute(
                _CREATE_UNIT_CAMPAIGN,
                {
                    "input": {
                        "unitId": stack.unit_id,
                        "campaignName": f"Live Guarded Fall {suffix}",
                        "campaignYear": 2026,
                        "catalogId": catalog_id,
                        "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                    }
                },
            ),
            "createUnitCampaign",
        )
        uc_id = str(created["unitCampaignId"])
        join_code = str(created["joinCode"])
        stack.cleaner.track_unit_campaign(uc_id)
        stack.cleaner.track_join_code(join_code)
        try:
            # A catalog a unit campaign still references cannot be deleted.
            result = stack.owner.execute(_DELETE_CATALOG, {"catalogId": catalog_id})
            expect_denied(result, ["CatalogInUse"])
        finally:
            # Clear the usage gate's index rows, then the catalog deletes.
            stack.cleaner.purge_catalog_references(catalog_id)
            for _ in range(15):
                result = stack.owner.execute(_DELETE_CATALOG, {"catalogId": catalog_id})
                if result.is_ok:
                    break
                time.sleep(_GSI_POLL_SECONDS)
            else:
                warnings.warn(f"cleanup: deleteCatalog {catalog_id} failed: {result.errors!r}")


@pytest.mark.live_api
@security_contract("SEC-UNIT-INVITE-THROTTLE")
class TestUnitInviteThrottle:
    """A single-use invite admits exactly one redemption under a race, the
    eleventh failed redemption in one UTC hour is RATE_LIMIT_EXCEEDED, and an
    idempotent replay of a succeeded redemption returns the original grant
    without consuming the failed-attempt budget."""

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-INVITE-THROTTLE")
    def test_concurrent_redemption_race(self, unit_stack: _UnitStack) -> None:
        stack = unit_stack
        unit = _create_unit(stack.owner, stack.cleaner)
        fresh_unit_id = str(unit["unitId"])
        code = _create_invite(stack.owner, fresh_unit_id, stack.cleaner)
        before = _poll_unit(stack.owner, fresh_unit_id)["adminCount"]
        assert before == 1

        # Contributor and readonly redeem the same code concurrently.
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda client: _redeem(client, code), (stack.contributor, stack.readonly)))

        # Exactly one wins with a UNIT_ADMIN grant. The loser either read the
        # invite after the winner's commit deleted it (NOT_FOUND) or its own
        # transaction cancelled on the winner's deletes (INVITE_ALREADY_USED);
        # a grant-put conflict is impossible between two different redeemers.
        winners = [client for client, result in zip((stack.contributor, stack.readonly), results) if result.is_ok]
        assert len(winners) == 1, f"exactly one redemption must win, got {len(winners)}"
        winner_grant = expect_data(results[0] if results[0].is_ok else results[1], "redeemUnitInvite")
        assert winner_grant["role"] == "UNIT_ADMIN"
        loser = results[1] if results[0].is_ok else results[0]
        expect_denied(loser, ["NOT_FOUND", "INVITE_ALREADY_USED", "RESOURCE_BUSY"])

        # adminCount advanced by exactly one — never two.
        after = _poll_unit(stack.owner, fresh_unit_id, settled=lambda view: view["adminCount"] != before)["adminCount"]
        assert after == before + 1

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-INVITE-THROTTLE")
    def test_eleventh_failed_redemption_is_throttled(self, unit_stack: _UnitStack) -> None:
        stack = unit_stack
        region = os.environ.get("TEST_REGION", "us-east-1")
        # The owner's window starts clean: reset it best-effort — the reset
        # warns and moves on when the stack lacks the throttle table.
        _reset_throttle_window(str(stack.owner.account_id), region)

        try:
            # Ten bad codes each answer NOT_FOUND and consume the failed budget.
            # The fakes are 16 characters — the same shape as an issued invite —
            # so the handler's lookup, not a format check, is what rejects them.
            for attempt in range(10):
                result = stack.owner.execute(
                    _REDEEM_INVITE,
                    {
                        "input": {
                            "inviteCode": f"SmokeBad{attempt:02d}{uuid.uuid4().hex[:6]}",
                            "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                        }
                    },
                )
                expect_denied(result, ["NOT_FOUND"])

            # The eleventh failed redemption in this UTC hour is RATE_LIMIT_EXCEEDED.
            result = stack.owner.execute(
                _REDEEM_INVITE,
                {
                    "input": {
                        "inviteCode": f"SmokeBad{uuid.uuid4().hex[:8]}",
                        "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                    }
                },
            )
            expect_denied(result, ["RATE_LIMIT_EXCEEDED"])
        finally:
            # Leave the window clean even when an assertion fails mid-test, so
            # a later run inside the same UTC hour starts from zero attempts.
            _reset_throttle_window(str(stack.owner.account_id), region)

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-INVITE-THROTTLE")
    def test_idempotent_replay_returns_original_grant(self, unit_stack: _UnitStack) -> None:
        stack = unit_stack
        unit = _create_unit(stack.owner, stack.cleaner)
        fresh_unit_id = str(unit["unitId"])
        code = _create_invite(stack.owner, fresh_unit_id, stack.cleaner)

        # A deterministic winner redeems with a fixed idempotency key.
        replay_key = f"live-units-replay-{uuid.uuid4().hex}"
        first = expect_data(
            stack.contributor.execute(_REDEEM_INVITE, {"input": {"inviteCode": code, "idempotencyKey": replay_key}}),
            "redeemUnitInvite",
        )
        assert first["role"] == "UNIT_ADMIN"
        before_count = _poll_unit(stack.owner, fresh_unit_id)["adminCount"]

        # Replaying the SAME code + key returns the original grant: the invite
        # is not double-consumed and adminCount does not advance.
        replay = expect_data(
            stack.contributor.execute(_REDEEM_INVITE, {"input": {"inviteCode": code, "idempotencyKey": replay_key}}),
            "redeemUnitInvite",
        )
        assert replay["accountId"] == first["accountId"]
        assert replay["role"] == first["role"]
        assert _poll_unit(stack.owner, fresh_unit_id)["adminCount"] == before_count

        # The replay did not consume the failed-attempt budget: when the
        # throttle table is readable, the contributor's window counter is
        # unchanged across the replay.
        throttle_table = resolve_table_name("PUBLIC_ORDER_THROTTLES_TABLE_NAME", "public-order-throttles")
        if throttle_table:
            window = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H")
            key = f"UNIT_INVITE_REDEMPTION#{stack.contributor.account_id}#WINDOW#{window}"
            client = boto3.client("dynamodb", region_name=os.environ.get("TEST_REGION", "us-east-1"))
            attempts_before = (
                client.get_item(TableName=throttle_table, Key={"key": {"S": key}})
                .get("Item", {})
                .get("attempts", {})
                .get("N")
            )
            # A third redemption attempt (still the same key) must not move it.
            stack.contributor.execute(_REDEEM_INVITE, {"input": {"inviteCode": code, "idempotencyKey": replay_key}})
            attempts_after = (
                client.get_item(TableName=throttle_table, Key={"key": {"S": key}})
                .get("Item", {})
                .get("attempts", {})
                .get("N")
            )
            assert attempts_before == attempts_after


@pytest.mark.live_api
@security_contract("SEC-UNIT-QR-S3-IMMUTABILITY")
class TestUnitPaymentMethodQrImmutability:
    """The upload pre-sign targets the unit's uploads/ prefix and the S3 edge
    enforces content type and size; confirm re-validates the stored object and
    refuses another unit's key; a confirmed QR lands under the immutable
    attachments/ key; and the download URL is signed only for a unit admin."""

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-QR-S3-IMMUTABILITY")
    def test_upload_targets_uploads_prefix_and_confirm_lands_attachments(self, unit_stack: _UnitStack) -> None:
        stack = unit_stack
        pm_id, _ = _create_payment_method(stack.owner, stack.unit_id)
        upload = expect_data(
            stack.owner.execute(
                _REQUEST_QR_UPLOAD,
                {
                    "input": {
                        "unitId": stack.unit_id,
                        "paymentMethodId": pm_id,
                        "contentType": "image/png",
                        "sha256Hex": _sha256_hex(_QR_IMAGE_BYTES),
                        "fileSizeBytes": len(_QR_IMAGE_BYTES),
                        "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                    }
                },
            ),
            "requestUnitPaymentMethodQrUpload",
        )
        stack.cleaner.remember_bucket(upload["uploadUrl"])
        s3_key = str(upload["s3Key"])
        # The pre-sign targets the unit's uploads/ prefix.
        assert s3_key.startswith("payment-qr-codes/units/")
        assert "/uploads/" in s3_key
        status, _body = s3_presigned_post_upload(
            upload["uploadUrl"], json.loads(upload["fields"]), _QR_IMAGE_BYTES, "image/png"
        )
        assert status in (200, 204), f"the presigned POST rejected the QR upload: HTTP {status}"
        confirmed = expect_data(
            stack.owner.execute(
                _CONFIRM_QR_UPLOAD,
                {
                    "input": {
                        "unitId": stack.unit_id,
                        "paymentMethodId": pm_id,
                        "expectedUnitVersion": _unit_version(stack.owner, stack.unit_id),
                        "uploadS3Key": s3_key,
                        "expectedSha256Hex": _sha256_hex(_QR_IMAGE_BYTES),
                        "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                    }
                },
            ),
            "confirmUnitPaymentMethodQrUpload",
        )
        assert confirmed["hasQrCode"] is True
        # The confirmed QR's download URL points at the immutable attachments/
        # key, never the in-flight uploads/ staging key.
        download_url = expect_data(
            stack.owner.execute(_QR_DOWNLOAD_URL, {"unitId": stack.unit_id, "paymentMethodId": pm_id}),
            "unitPaymentMethodQrDownloadUrl",
        )
        assert "/attachments/" in str(download_url)
        assert "/uploads/" not in str(download_url)

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-QR-S3-IMMUTABILITY")
    def test_presigned_post_enforces_content_type_and_size(self, unit_stack: _UnitStack) -> None:
        stack = unit_stack
        # An unsupported content type is refused at the request.
        result = stack.owner.execute(
            _REQUEST_QR_UPLOAD,
            {
                "input": {
                    "unitId": stack.unit_id,
                    "paymentMethodId": stack.payment_method_id,
                    "contentType": "application/pdf",
                    "sha256Hex": _sha256_hex(_QR_IMAGE_BYTES),
                    "fileSizeBytes": len(_QR_IMAGE_BYTES),
                    "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                }
            },
        )
        expect_denied(result, ["INVALID_INPUT"])
        # A valid request, then an oversized upload is refused at the S3 edge.
        upload = expect_data(
            stack.owner.execute(
                _REQUEST_QR_UPLOAD,
                {
                    "input": {
                        "unitId": stack.unit_id,
                        "paymentMethodId": stack.payment_method_id,
                        "contentType": "image/png",
                        "sha256Hex": _sha256_hex(_QR_IMAGE_BYTES),
                        "fileSizeBytes": len(_QR_IMAGE_BYTES),
                        "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                    }
                },
            ),
            "requestUnitPaymentMethodQrUpload",
        )
        stack.cleaner.remember_bucket(upload["uploadUrl"])
        oversized = b"x" * (_QR_MAX_BYTES + 1)
        status, body = s3_presigned_post_upload(
            upload["uploadUrl"], json.loads(upload["fields"]), oversized, "image/png"
        )
        assert status in (400, 403), f"the S3 edge must reject an oversized upload, got HTTP {status}: {body[:200]}"
        if status == 400:
            assert "EntityTooLarge" in body or "exceeds the maximum allowed size" in body, (
                f"expected S3 size-cap rejection on HTTP 400, got: {body[:300]}"
            )

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-QR-S3-IMMUTABILITY")
    def test_confirm_rejects_payload_that_is_not_the_image(self, unit_stack: _UnitStack) -> None:
        stack = unit_stack
        pm_id, _ = _create_payment_method(stack.owner, stack.unit_id)
        # Garbage bytes that are NOT a PNG, uploaded under a valid pre-sign.
        garbage = b"this is not a png image at all"
        upload = expect_data(
            stack.owner.execute(
                _REQUEST_QR_UPLOAD,
                {
                    "input": {
                        "unitId": stack.unit_id,
                        "paymentMethodId": pm_id,
                        "contentType": "image/png",
                        "sha256Hex": _sha256_hex(garbage),
                        "fileSizeBytes": len(garbage),
                        "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                    }
                },
            ),
            "requestUnitPaymentMethodQrUpload",
        )
        stack.cleaner.remember_bucket(upload["uploadUrl"])
        # The S3 edge accepts it (the form field says image/png and the size is
        # in range) — S3 validates the form field, not the object's bytes.
        status, _body = s3_presigned_post_upload(
            upload["uploadUrl"], json.loads(upload["fields"]), garbage, "image/png"
        )
        assert status in (200, 204), f"the presigned POST accepted the upload: HTTP {status}"
        # The confirm step re-validates the stored object's magic bytes and
        # refuses a payload that is not the image it claims to be.
        result = stack.owner.execute(
            _CONFIRM_QR_UPLOAD,
            {
                "input": {
                    "unitId": stack.unit_id,
                    "paymentMethodId": pm_id,
                    "expectedUnitVersion": _unit_version(stack.owner, stack.unit_id),
                    "uploadS3Key": str(upload["s3Key"]),
                    "expectedSha256Hex": _sha256_hex(garbage),
                    "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                }
            },
        )
        expect_denied(result, ["INVALID_INPUT"])

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-QR-S3-IMMUTABILITY")
    def test_confirm_rejects_foreign_unit_upload_key(self, unit_stack: _UnitStack) -> None:
        stack = unit_stack
        # The contributor mints a well-formed upload key on THEIR unit.
        foreign_pm_id, _ = _create_payment_method(stack.contributor, stack.foreign_unit_id)
        foreign_upload = expect_data(
            stack.contributor.execute(
                _REQUEST_QR_UPLOAD,
                {
                    "input": {
                        "unitId": stack.foreign_unit_id,
                        "paymentMethodId": foreign_pm_id,
                        "contentType": "image/png",
                        "sha256Hex": _sha256_hex(_QR_IMAGE_BYTES),
                        "fileSizeBytes": len(_QR_IMAGE_BYTES),
                        "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                    }
                },
            ),
            "requestUnitPaymentMethodQrUpload",
        )
        stack.cleaner.remember_bucket(foreign_upload["uploadUrl"])
        foreign_key = str(foreign_upload["s3Key"])
        # The owner confirming another unit's key is FORBIDDEN: the key must
        # bind to the caller's own unit and method.
        result = stack.owner.execute(
            _CONFIRM_QR_UPLOAD,
            {
                "input": {
                    "unitId": stack.unit_id,
                    "paymentMethodId": stack.payment_method_id,
                    "expectedUnitVersion": _unit_version(stack.owner, stack.unit_id),
                    "uploadS3Key": foreign_key,
                    "expectedSha256Hex": _sha256_hex(_QR_IMAGE_BYTES),
                    "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                }
            },
        )
        expect_denied(result, ["FORBIDDEN"])

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-QR-S3-IMMUTABILITY")
    def test_confirm_rejects_stale_unit_version(self, unit_stack: _UnitStack) -> None:
        stack = unit_stack
        pm_id, version_after_upsert = _create_payment_method(stack.owner, stack.unit_id)
        upload = expect_data(
            stack.owner.execute(
                _REQUEST_QR_UPLOAD,
                {
                    "input": {
                        "unitId": stack.unit_id,
                        "paymentMethodId": pm_id,
                        "contentType": "image/png",
                        "sha256Hex": _sha256_hex(_QR_IMAGE_BYTES),
                        "fileSizeBytes": len(_QR_IMAGE_BYTES),
                        "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                    }
                },
            ),
            "requestUnitPaymentMethodQrUpload",
        )
        stack.cleaner.remember_bucket(upload["uploadUrl"])
        status, _body = s3_presigned_post_upload(
            upload["uploadUrl"], json.loads(upload["fields"]), _QR_IMAGE_BYTES, "image/png"
        )
        assert status in (200, 204), f"the presigned POST rejected the QR upload: HTTP {status}"
        # A stale expectedUnitVersion (the pre-upsert version) is CONFLICT.
        result = stack.owner.execute(
            _CONFIRM_QR_UPLOAD,
            {
                "input": {
                    "unitId": stack.unit_id,
                    "paymentMethodId": pm_id,
                    "expectedUnitVersion": version_after_upsert - 1,
                    "uploadS3Key": str(upload["s3Key"]),
                    "expectedSha256Hex": _sha256_hex(_QR_IMAGE_BYTES),
                    "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                }
            },
        )
        expect_denied(result, ["CONFLICT"])

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-QR-S3-IMMUTABILITY")
    def test_download_url_is_unit_admin_only(self, unit_stack: _UnitStack) -> None:
        stack = unit_stack
        pm_id, _ = _create_payment_method(stack.owner, stack.unit_id)
        upload = expect_data(
            stack.owner.execute(
                _REQUEST_QR_UPLOAD,
                {
                    "input": {
                        "unitId": stack.unit_id,
                        "paymentMethodId": pm_id,
                        "contentType": "image/png",
                        "sha256Hex": _sha256_hex(_QR_IMAGE_BYTES),
                        "fileSizeBytes": len(_QR_IMAGE_BYTES),
                        "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                    }
                },
            ),
            "requestUnitPaymentMethodQrUpload",
        )
        stack.cleaner.remember_bucket(upload["uploadUrl"])
        status, _body = s3_presigned_post_upload(
            upload["uploadUrl"], json.loads(upload["fields"]), _QR_IMAGE_BYTES, "image/png"
        )
        assert status in (200, 204), f"the presigned POST rejected the QR upload: HTTP {status}"
        expect_data(
            stack.owner.execute(
                _CONFIRM_QR_UPLOAD,
                {
                    "input": {
                        "unitId": stack.unit_id,
                        "paymentMethodId": pm_id,
                        "expectedUnitVersion": _unit_version(stack.owner, stack.unit_id),
                        "uploadS3Key": str(upload["s3Key"]),
                        "expectedSha256Hex": _sha256_hex(_QR_IMAGE_BYTES),
                        "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                    }
                },
            ),
            "confirmUnitPaymentMethodQrUpload",
        )
        # The unit admin gets the signed download URL.
        admin_url = expect_data(
            stack.owner.execute(_QR_DOWNLOAD_URL, {"unitId": stack.unit_id, "paymentMethodId": pm_id}),
            "unitPaymentMethodQrDownloadUrl",
        )
        assert str(admin_url).startswith("https://")
        # A non-member gets NOT_FOUND — the grant check precedes any signing.
        result = stack.readonly.execute(_QR_DOWNLOAD_URL, {"unitId": stack.unit_id, "paymentMethodId": pm_id})
        expect_denied(result, ["NOT_FOUND"])

    @pytest.mark.live_api
    @security_contract("SEC-UNIT-QR-S3-IMMUTABILITY")
    def test_delete_qr_code_removes_the_object(self, unit_stack: _UnitStack) -> None:
        stack = unit_stack
        pm_id, _ = _create_payment_method(stack.owner, stack.unit_id)
        upload = expect_data(
            stack.owner.execute(
                _REQUEST_QR_UPLOAD,
                {
                    "input": {
                        "unitId": stack.unit_id,
                        "paymentMethodId": pm_id,
                        "contentType": "image/png",
                        "sha256Hex": _sha256_hex(_QR_IMAGE_BYTES),
                        "fileSizeBytes": len(_QR_IMAGE_BYTES),
                        "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                    }
                },
            ),
            "requestUnitPaymentMethodQrUpload",
        )
        stack.cleaner.remember_bucket(upload["uploadUrl"])
        s3_key = str(upload["s3Key"])
        status, _body = s3_presigned_post_upload(
            upload["uploadUrl"], json.loads(upload["fields"]), _QR_IMAGE_BYTES, "image/png"
        )
        assert status in (200, 204), f"the presigned POST rejected the QR upload: HTTP {status}"
        confirmed = expect_data(
            stack.owner.execute(
                _CONFIRM_QR_UPLOAD,
                {
                    "input": {
                        "unitId": stack.unit_id,
                        "paymentMethodId": pm_id,
                        "expectedUnitVersion": _unit_version(stack.owner, stack.unit_id),
                        "uploadS3Key": s3_key,
                        "expectedSha256Hex": _sha256_hex(_QR_IMAGE_BYTES),
                        "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                    }
                },
            ),
            "confirmUnitPaymentMethodQrUpload",
        )
        # Deleting the QR clears the reference AND removes the S3 object.
        deleted = expect_data(
            stack.owner.execute(
                _DELETE_QR_CODE,
                {
                    "input": {
                        "unitId": stack.unit_id,
                        "paymentMethodId": pm_id,
                        "expectedUnitVersion": _unit_version(stack.owner, stack.unit_id),
                        "idempotencyKey": f"live-units-{uuid.uuid4().hex}",
                    }
                },
            ),
            "deleteUnitPaymentMethodQrCode",
        )
        assert deleted["hasQrCode"] is False
        bucket = _resolve_exports_bucket(upload["uploadUrl"])
        if bucket:
            # The confirmed attachment copy is gone server-side. Its key
            # carries a server-generated uuid4, so it is parsed from the
            # confirm response's pre-signed download URL -- the upload key's
            # filename would never match.
            attachment_key = _object_key_from_url(str(confirmed["qrCodeUrl"]))
            assert attachment_key is not None, "the confirm response carried no pre-signed download URL"
            s3_client = boto3.client("s3", region_name=os.environ.get("TEST_REGION", "us-east-1"))
            try:
                s3_client.head_object(Bucket=bucket, Key=attachment_key)
                pytest.fail(f"the QR object {attachment_key} must be deleted server-side")
            except ClientError as error:
                code = str(error.response.get("Error", {}).get("Code", ""))
                assert code in ("404", "NoSuchKey", "403", "AccessDenied"), f"unexpected S3 error: {code}"
