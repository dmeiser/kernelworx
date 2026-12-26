"""Live-API security contracts for campaign and order authorization.

Covers SEC-CAMPAIGN-ORDER-AUTHZ against a deployed stack: the campaign/order
read surface is isolated per profile share (owner, WRITE contributor, READ
contributor, unshared stranger), every write mutation re-checks authorization
at the resolver, and denials use the vocabulary the frontend maps
(FORBIDDEN for a failed permission on an authenticated caller, NOT_FOUND for a
missing reference). List queries answer an unshared caller with a successful
empty page instead of an error, so profile existence is never disclosed; those
assertions pin the empty result, not a denial.

Every read-after-write here crosses an eventually consistent GSI
(campaignId-index, profileId-index, unitCampaignKey-index), so freshly created
resources are polled into visibility instead of assumed projected. The write
mutations of an unshared caller tolerate NOT_FOUND "Profile not found" because
the two-phase ownership check locates the profile through that same GSI before
the share check can run.
"""

from __future__ import annotations

import time
import uuid
import warnings
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import pytest

from tests.live_api.client import GraphQLResult, LiveGraphQLClient, expect_data, expect_denied, security_contract

_GSI_ATTEMPTS = 30
_GSI_DELAY_SECONDS = 1.0
_ORDER_DATE_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

_CREATE_PROFILE = """mutation CreateSellerProfile($input: CreateSellerProfileInput!) {
  createSellerProfile(input: $input) {
    profileId
    sellerName
    ownerAccountId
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

_CREATE_CAMPAIGN = """mutation CreateCampaign($input: CreateCampaignInput!) {
  createCampaign(input: $input) {
    campaignId
    profileId
    campaignName
    campaignYear
    catalogId
    isActive
  }
}"""

_GET_CAMPAIGN = """query GetCampaign($campaignId: ID!) {
  getCampaign(campaignId: $campaignId) {
    campaignId
    profileId
    campaignName
    campaignYear
    catalogId
    isActive
    totalOrders
    totalRevenueCents
    catalog {
      catalogId
      products {
        productId
        productName
        priceCents
      }
    }
  }
}"""

_LIST_CAMPAIGNS_BY_PROFILE = """query ListCampaignsByProfile($profileId: ID!) {
  listCampaignsByProfile(profileId: $profileId) {
    campaigns {
      campaignId
      campaignName
      isActive
    }
    nextToken
  }
}"""

_UPDATE_CAMPAIGN = """mutation UpdateCampaign($input: UpdateCampaignInput!) {
  updateCampaign(input: $input) {
    campaignId
    campaignName
    isActive
  }
}"""

_DELETE_CAMPAIGN = """mutation DeleteCampaign($campaignId: ID!) {
  deleteCampaign(campaignId: $campaignId)
}"""

_CREATE_ORDER = """mutation CreateOrder($input: CreateOrderInput!) {
  createOrder(input: $input) {
    orderId
    profileId
    campaignId
    customerName
    paymentMethod
    orderDate
    status
    totalAmountCents
    lineItems {
      productId
      productName
      quantity
      pricePerUnitCents
      subtotalCents
    }
  }
}"""

_GET_ORDER = """query GetOrder($orderId: ID!) {
  getOrder(orderId: $orderId) {
    orderId
    profileId
    campaignId
    customerName
    paymentMethod
    status
    totalAmountCents
    lineItems {
      productId
      quantity
      subtotalCents
    }
  }
}"""

_LIST_ORDERS_BY_CAMPAIGN = """query ListOrdersByCampaign($campaignId: ID!) {
  listOrdersByCampaign(campaignId: $campaignId) {
    orders {
      orderId
      customerName
      status
      totalAmountCents
    }
    nextToken
  }
}"""

_UPDATE_ORDER = """mutation UpdateOrder($input: UpdateOrderInput!) {
  updateOrder(input: $input) {
    orderId
    customerName
    status
    totalAmountCents
    lineItems {
      productId
      quantity
      subtotalCents
    }
  }
}"""

_DELETE_ORDER = """mutation DeleteOrder($orderId: ID!) {
  deleteOrder(orderId: $orderId)
}"""

_SHARE_PROFILE_DIRECT = """mutation ShareProfileDirect($input: ShareProfileDirectInput!) {
  shareProfileDirect(input: $input) {
    shareId
    profileId
    targetAccountId
    permissions
  }
}"""

_GET_UNIT_REPORT = """query GetUnitReport(
  $unitType: String!
  $unitNumber: Int!
  $city: String
  $state: String
  $campaignName: String!
  $campaignYear: Int!
  $catalogId: ID!
) {
  getUnitReport(
    unitType: $unitType
    unitNumber: $unitNumber
    city: $city
    state: $state
    campaignName: $campaignName
    campaignYear: $campaignYear
    catalogId: $catalogId
  ) {
    unitType
    unitNumber
    campaignName
    campaignYear
    sellers {
      profileId
      sellerName
      totalSales
      orderCount
      orders {
        orderId
        customerName
        totalAmount
      }
    }
    totalSales
    totalOrders
  }
}"""

_DELETE_PROFILE = """mutation DeleteSellerProfile($profileId: ID!) {
  deleteSellerProfile(profileId: $profileId)
}"""

_DELETE_CATALOG = """mutation DeleteCatalog($catalogId: ID!) {
  deleteCatalog(catalogId: $catalogId)
}"""


def _unique_suffix() -> str:
    """A short unique token so concurrent runs never collide on names."""
    return uuid.uuid4().hex[:12]


def _order_date() -> str:
    """An AWSDateTime-compatible timestamp for order inputs."""
    return datetime.now(timezone.utc).strftime(_ORDER_DATE_FORMAT)


def _poll_until(
    client: LiveGraphQLClient,
    query: str,
    variables: dict[str, Any],
    settled: Callable[[dict[str, Any]], bool],
    *,
    attempts: int = _GSI_ATTEMPTS,
    delay: float = _GSI_DELAY_SECONDS,
) -> dict[str, Any]:
    """Poll *query* until *settled* accepts its data, absorbing GSI lag.

    A read that races an eventual-consistency projection returns a valid but
    stale answer (null campaign, empty page); polling turns that race into a
    deterministic wait instead of a flaky assertion.
    """
    last: GraphQLResult | None = None
    for _ in range(attempts):
        last = client.execute(query, variables)
        if last.is_ok and settled(last.data or {}):
            return last.data or {}
        time.sleep(delay)
    detail = last.raw_body[:300] if last else "no result"
    raise AssertionError(f"polling {query.splitlines()[0].strip()} timed out; last result: {detail}")


def _is_profile_projection_miss(result: GraphQLResult) -> bool:
    """True for the transient NOT_FOUND the write pipeline raises before a
    fresh profile projects on the profileId-index GSI. A failed create wrote
    nothing, so the caller may retry safely."""
    return "NOT_FOUND" in result.error_codes and any(
        "profile not found" in message.lower() for message in result.error_messages
    )


def _create_campaign(
    client: LiveGraphQLClient,
    profile_id: str,
    catalog_id: str,
    *,
    campaign_name: str,
    campaign_year: int,
    unit_type: str | None = None,
    unit_number: int | None = None,
    city: str | None = None,
    state: str | None = None,
) -> dict[str, Any]:
    """createCampaign that retries the transient GSI projection miss and fails
    loudly on any other error, so setup never masks a real failure."""
    payload: dict[str, Any] = {
        "profileId": profile_id,
        "catalogId": catalog_id,
        "campaignName": campaign_name,
        "campaignYear": campaign_year,
    }
    if unit_type is not None:
        payload.update({"unitType": unit_type, "unitNumber": unit_number, "city": city, "state": state})
    for _ in range(_GSI_ATTEMPTS):
        result = client.execute(_CREATE_CAMPAIGN, {"input": payload})
        if result.is_ok:
            return expect_data(result, "createCampaign")
        if _is_profile_projection_miss(result):
            time.sleep(_GSI_DELAY_SECONDS)
            continue
        raise AssertionError(f"createCampaign failed: {result.errors!r} ({result.raw_body[:300]})")
    raise AssertionError("createCampaign never saw the profile's GSI projection")


def _delete_catalog_with_retry(client: LiveGraphQLClient, catalog_id: str) -> None:
    """deleteCatalog tolerates the reference check lagging a profile delete."""
    result: GraphQLResult | None = None
    for _ in range(_GSI_ATTEMPTS):
        result = client.execute(_DELETE_CATALOG, {"catalogId": catalog_id})
        if result.is_ok:
            return
        time.sleep(_GSI_DELAY_SECONDS)
    if result is not None:
        warnings.warn(f"cleanup: deleteCatalog {catalog_id} failed: {result.errors!r}")


@dataclass(frozen=True)
class _CampaignOrderStack:
    """The shared, module-scoped resources every test in this module reads."""

    owner: LiveGraphQLClient
    contributor: LiveGraphQLClient
    readonly: LiveGraphQLClient
    profile_id: str
    catalog_id: str
    campaign_name: str
    product_a_id: str
    product_b_id: str
    campaign_id: str
    unit_profile_id: str
    unit_catalog_id: str
    unit_product_id: str
    unit_campaign_name: str
    unit_campaign_id: str


@pytest.fixture(scope="module")
def campaign_order_stack(live_clients: dict[str, LiveGraphQLClient]) -> Iterator[_CampaignOrderStack]:
    """Build the shared profile/catalog/campaign stack once, tear it down after.

    The stack is deliberately shared: every test here exercises the same
    deployed authorization graph, and rebuilding profiles, catalogs, and shares
    per test would multiply the GSI waits without adding coverage. Per-test
    resources (orders, extra campaigns) go through
    *resource_tracker* instead, which cleans them in reverse dependency order.
    """
    owner = live_clients["owner"]
    suffix = _unique_suffix()

    profile = expect_data(
        owner.execute(_CREATE_PROFILE, {"input": {"sellerName": f"Live CO Seller {suffix}"}}),
        "createSellerProfile",
    )
    profile_id = str(profile["profileId"])

    catalog = expect_data(
        owner.execute(
            _CREATE_CATALOG,
            {
                "input": {
                    "catalogName": f"Live CO Catalog {suffix}",
                    "isPublic": False,
                    "products": [
                        {"productName": "Caramel Corn", "priceCents": 2000, "sortOrder": 1},
                        {"productName": "Popcorn Tin", "priceCents": 1000, "sortOrder": 2},
                    ],
                }
            },
        ),
        "createCatalog",
    )
    catalog_id = str(catalog["catalogId"])
    product_a_id = str(catalog["products"][0]["productId"])
    product_b_id = str(catalog["products"][1]["productId"])

    # Share the profile the way the UI does: READ for the readonly user, WRITE
    # for the contributor. The share row is strongly consistent, so
    # collaborators are authorized immediately; only the profile's GSI
    # projection lags.
    for email, permissions in (
        (str(live_clients["readonly"].email), ["READ"]),
        (str(live_clients["contributor"].email), ["WRITE"]),
    ):
        expect_data(
            owner.execute(
                _SHARE_PROFILE_DIRECT,
                {"input": {"profileId": profile_id, "targetAccountEmail": email, "permissions": permissions}},
            ),
            "shareProfileDirect",
        )

    campaign_name = f"Live Fall {suffix}"
    campaign = _create_campaign(owner, profile_id, catalog_id, campaign_name=campaign_name, campaign_year=2026)
    campaign_id = str(campaign["campaignId"])
    _poll_until(
        owner,
        _GET_CAMPAIGN,
        {"campaignId": campaign_id},
        lambda data: data.get("getCampaign") is not None,
    )

    # A second, UNSHARED profile+catalog+campaign with unit fields: the
    # stranger-caller isolation cases and the unit-report scoping cases both
    # need a target nobody else can read.
    unit_profile = expect_data(
        owner.execute(_CREATE_PROFILE, {"input": {"sellerName": f"Live Unit Seller {suffix}"}}),
        "createSellerProfile",
    )
    unit_profile_id = str(unit_profile["profileId"])
    unit_catalog = expect_data(
        owner.execute(
            _CREATE_CATALOG,
            {
                "input": {
                    "catalogName": f"Live Unit Catalog {suffix}",
                    "isPublic": False,
                    "products": [{"productName": "Unit Corn", "priceCents": 750, "sortOrder": 1}],
                }
            },
        ),
        "createCatalog",
    )
    unit_catalog_id = str(unit_catalog["catalogId"])
    unit_product_id = str(unit_catalog["products"][0]["productId"])
    unit_campaign_name = f"Live Unit Fall {suffix}"
    unit_campaign = _create_campaign(
        owner,
        unit_profile_id,
        unit_catalog_id,
        campaign_name=unit_campaign_name,
        campaign_year=2026,
        unit_type="Pack",
        unit_number=158,
        city="Springfield",
        state="IL",
    )
    unit_campaign_id = str(unit_campaign["campaignId"])
    _poll_until(
        owner,
        _GET_CAMPAIGN,
        {"campaignId": unit_campaign_id},
        lambda data: data.get("getCampaign") is not None,
    )

    # getUnitReport lists only sellers that have orders (campaign_reporting.py
    # skips a seller with no orders and no sales), so the unshared unit campaign
    # needs one seeded order or the unit-report scoping cases see no sellers.
    unit_order = expect_data(
        owner.execute(
            _CREATE_ORDER,
            {
                "input": {
                    "profileId": unit_profile_id,
                    "campaignId": unit_campaign_id,
                    "customerName": "Unit Buyer",
                    "orderDate": _order_date(),
                    "paymentMethod": "Cash",
                    "lineItems": [{"productId": unit_product_id, "quantity": 1}],
                }
            },
        ),
        "createOrder",
    )
    unit_order_id = str(unit_order["orderId"])

    yield _CampaignOrderStack(
        owner=owner,
        contributor=live_clients["contributor"],
        readonly=live_clients["readonly"],
        profile_id=profile_id,
        catalog_id=catalog_id,
        campaign_name=campaign_name,
        product_a_id=product_a_id,
        product_b_id=product_b_id,
        campaign_id=campaign_id,
        unit_profile_id=unit_profile_id,
        unit_catalog_id=unit_catalog_id,
        unit_product_id=unit_product_id,
        unit_campaign_name=unit_campaign_name,
        unit_campaign_id=unit_campaign_id,
    )

    # Teardown is best-effort and reverse-ordered: the seeded unit order goes
    # first, then profiles (their delete cascades campaigns, orders, shares,
    # and invites), then the catalogs, which refuse deletion while a campaign
    # still references them.
    result = owner.execute(_DELETE_ORDER, {"orderId": unit_order_id})
    if not result.is_ok:
        warnings.warn(f"cleanup: deleteOrder {unit_order_id} failed: {result.errors!r}")
    for stale_profile_id in (profile_id, unit_profile_id):
        result = owner.execute(_DELETE_PROFILE, {"profileId": stale_profile_id})
        if not result.is_ok:
            warnings.warn(f"cleanup: deleteSellerProfile {stale_profile_id} failed: {result.errors!r}")
    for stale_catalog_id in (catalog_id, unit_catalog_id):
        _delete_catalog_with_retry(owner, stale_catalog_id)


@pytest.mark.live_api
@security_contract("SEC-CAMPAIGN-ORDER-AUTHZ")
class TestCampaignAuthorization:
    """The campaign read/write surface under owner, WRITE-share, READ-share,
    and unshared callers."""

    @pytest.mark.live_api
    @security_contract("SEC-CAMPAIGN-ORDER-AUTHZ")
    def test_owner_reads_the_full_campaign(self, campaign_order_stack: _CampaignOrderStack) -> None:
        stack = campaign_order_stack
        data = _poll_until(
            stack.owner,
            _GET_CAMPAIGN,
            {"campaignId": stack.campaign_id},
            lambda d: d.get("getCampaign") is not None,
        )
        campaign = data["getCampaign"]
        assert campaign["campaignId"] == stack.campaign_id
        assert campaign["profileId"] == stack.profile_id
        assert campaign["campaignName"] == stack.campaign_name
        assert campaign["campaignYear"] == 2026
        assert campaign["catalogId"] == stack.catalog_id
        assert campaign["isActive"] is True
        product_ids = {product["productId"] for product in campaign["catalog"]["products"]}
        assert product_ids == {stack.product_a_id, stack.product_b_id}

        listed = expect_data(
            stack.owner.execute(_LIST_CAMPAIGNS_BY_PROFILE, {"profileId": stack.profile_id}),
            "listCampaignsByProfile",
        )
        assert stack.campaign_id in [campaign["campaignId"] for campaign in listed["campaigns"]]

    @pytest.mark.live_api
    @security_contract("SEC-CAMPAIGN-ORDER-AUTHZ")
    def test_write_collaborator_has_full_campaign_crud(
        self, campaign_order_stack: _CampaignOrderStack, resource_tracker: Any
    ) -> None:
        stack = campaign_order_stack
        contributor = stack.contributor
        # Reads the shared profile's campaign and lists it.
        campaign = _poll_until(
            contributor,
            _GET_CAMPAIGN,
            {"campaignId": stack.campaign_id},
            lambda d: d.get("getCampaign") is not None,
        )["getCampaign"]
        assert campaign["campaignId"] == stack.campaign_id
        listed = expect_data(
            contributor.execute(_LIST_CAMPAIGNS_BY_PROFILE, {"profileId": stack.profile_id}),
            "listCampaignsByProfile",
        )
        assert stack.campaign_id in [campaign["campaignId"] for campaign in listed["campaigns"]]
        # Creates its own campaign on the shared profile, attaching a public
        # catalog it owns — the reference shape every campaign-create path in
        # this suite uses.
        suffix = _unique_suffix()
        public_catalog = expect_data(
            stack.owner.execute(
                _CREATE_CATALOG,
                {
                    "input": {
                        "catalogName": f"Live Contributor Catalog {suffix}",
                        "isPublic": True,
                        "products": [{"productName": "Contributor Kiosk", "priceCents": 500, "sortOrder": 1}],
                    }
                },
            ),
            "createCatalog",
        )
        public_catalog_id = str(public_catalog["catalogId"])
        resource_tracker.track_catalog(stack.owner, public_catalog_id)
        created = _create_campaign(
            contributor,
            stack.profile_id,
            public_catalog_id,
            campaign_name=f"Live Contributor Fall {suffix}",
            campaign_year=2026,
        )
        new_id = str(created["campaignId"])
        resource_tracker.track_campaign(contributor, new_id)
        _poll_until(
            contributor,
            _GET_CAMPAIGN,
            {"campaignId": new_id},
            lambda d: d.get("getCampaign") is not None,
        )
        # Updates it, deactivates it, and deletes it — all authorized by the
        # WRITE share.
        renamed = f"Live Contributor Renamed {suffix}"
        updated = expect_data(
            contributor.execute(_UPDATE_CAMPAIGN, {"input": {"campaignId": new_id, "campaignName": renamed}}),
            "updateCampaign",
        )
        assert updated["campaignName"] == renamed
        deactivated = expect_data(
            contributor.execute(_UPDATE_CAMPAIGN, {"input": {"campaignId": new_id, "isActive": False}}),
            "updateCampaign",
        )
        assert deactivated["isActive"] is False
        deleted = expect_data(contributor.execute(_DELETE_CAMPAIGN, {"campaignId": new_id}), "deleteCampaign")
        assert deleted is True

    @pytest.mark.live_api
    @security_contract("SEC-CAMPAIGN-ORDER-AUTHZ")
    def test_read_collaborator_is_denied_every_campaign_write(self, campaign_order_stack: _CampaignOrderStack) -> None:
        stack = campaign_order_stack
        readonly = stack.readonly
        # Reads are allowed through the READ share.
        campaign = _poll_until(
            readonly,
            _GET_CAMPAIGN,
            {"campaignId": stack.campaign_id},
            lambda d: d.get("getCampaign") is not None,
        )["getCampaign"]
        assert campaign["campaignId"] == stack.campaign_id
        listed = expect_data(
            readonly.execute(_LIST_CAMPAIGNS_BY_PROFILE, {"profileId": stack.profile_id}),
            "listCampaignsByProfile",
        )
        assert stack.campaign_id in [campaign["campaignId"] for campaign in listed["campaigns"]]
        # Every write is denied. NOT_FOUND is tolerated only because the
        # two-phase ownership check locates the profile through an eventually
        # consistent GSI before the share check runs.
        suffix = _unique_suffix()
        result = readonly.execute(
            _CREATE_CAMPAIGN,
            {
                "input": {
                    "profileId": stack.profile_id,
                    "catalogId": stack.catalog_id,
                    "campaignName": f"Live {suffix}",
                    "campaignYear": 2026,
                }
            },
        )
        expect_denied(result, ["FORBIDDEN", "NOT_FOUND"])
        result = readonly.execute(_UPDATE_CAMPAIGN, {"input": {"campaignId": stack.campaign_id, "isActive": False}})
        expect_denied(result, ["FORBIDDEN", "NOT_FOUND"])
        result = readonly.execute(_DELETE_CAMPAIGN, {"campaignId": stack.campaign_id})
        expect_denied(result, ["FORBIDDEN", "NOT_FOUND"])

    @pytest.mark.live_api
    @security_contract("SEC-CAMPAIGN-ORDER-AUTHZ")
    def test_unshared_caller_sees_no_campaign_existence(self, campaign_order_stack: _CampaignOrderStack) -> None:
        stack = campaign_order_stack
        readonly = stack.readonly
        # The single-campaign read answers null: no existence oracle.
        result = readonly.execute(_GET_CAMPAIGN, {"campaignId": stack.unit_campaign_id})
        expect_denied(result, allow_null_field="getCampaign")
        # The list query answers a successful empty page: isolation, not an
        # error, so the target's campaigns are asserted absent.
        listed = expect_data(
            readonly.execute(_LIST_CAMPAIGNS_BY_PROFILE, {"profileId": stack.unit_profile_id}),
            "listCampaignsByProfile",
        )
        assert listed["campaigns"] == []
        # Every write against the unshared profile is denied.
        suffix = _unique_suffix()
        result = readonly.execute(
            _CREATE_CAMPAIGN,
            {
                "input": {
                    "profileId": stack.unit_profile_id,
                    "catalogId": stack.unit_catalog_id,
                    "campaignName": f"Live {suffix}",
                    "campaignYear": 2026,
                }
            },
        )
        expect_denied(result, ["FORBIDDEN", "NOT_FOUND"])
        result = readonly.execute(
            _UPDATE_CAMPAIGN, {"input": {"campaignId": stack.unit_campaign_id, "isActive": False}}
        )
        expect_denied(result, ["FORBIDDEN", "NOT_FOUND"])
        result = readonly.execute(_DELETE_CAMPAIGN, {"campaignId": stack.unit_campaign_id})
        expect_denied(result, ["FORBIDDEN", "NOT_FOUND"])


@pytest.mark.live_api
@security_contract("SEC-CAMPAIGN-ORDER-AUTHZ")
class TestOrderAuthorization:
    """The order surface: owner/WRITE/READ/unshared access plus the denormalized
    campaign totals every order write must maintain."""

    @pytest.mark.live_api
    @security_contract("SEC-CAMPAIGN-ORDER-AUTHZ")
    def test_owner_order_lifecycle_moves_campaign_totals(
        self, campaign_order_stack: _CampaignOrderStack, resource_tracker: Any
    ) -> None:
        stack = campaign_order_stack
        owner = stack.owner

        def totals_settled(expected_orders: int, expected_revenue_cents: int) -> Callable[[dict[str, Any]], bool]:
            def settled(data: dict[str, Any]) -> bool:
                campaign = data.get("getCampaign") or {}
                orders = campaign.get("totalOrders")
                revenue = campaign.get("totalRevenueCents")
                # Integer cents: the counters are exact ints, so the check is
                # equality — no float tolerance.
                return orders == expected_orders and revenue == expected_revenue_cents

            return settled

        baseline = _poll_until(
            owner,
            _GET_CAMPAIGN,
            {"campaignId": stack.campaign_id},
            lambda d: d.get("getCampaign") is not None,
        )["getCampaign"]
        base_orders = int(baseline.get("totalOrders") or 0)
        base_revenue_cents = int(baseline.get("totalRevenueCents") or 0)

        # One order of product A (2000 cents) at quantity 1.
        first = expect_data(
            owner.execute(
                _CREATE_ORDER,
                {
                    "input": {
                        "profileId": stack.profile_id,
                        "campaignId": stack.campaign_id,
                        "customerName": "First Buyer",
                        "orderDate": _order_date(),
                        "paymentMethod": "Cash",
                        "lineItems": [{"productId": stack.product_a_id, "quantity": 1}],
                    }
                },
            ),
            "createOrder",
        )
        resource_tracker.track_order(owner, str(first["orderId"]))
        assert first["status"] is None  # authenticated orders carry no public status
        assert first["totalAmountCents"] == 2000
        _poll_until(
            owner,
            _GET_CAMPAIGN,
            {"campaignId": stack.campaign_id},
            totals_settled(base_orders + 1, base_revenue_cents + 2000),
        )

        # A second order of product B (1000 cents) at quantity 1.
        second = expect_data(
            owner.execute(
                _CREATE_ORDER,
                {
                    "input": {
                        "profileId": stack.profile_id,
                        "campaignId": stack.campaign_id,
                        "customerName": "Second Buyer",
                        "orderDate": _order_date(),
                        "paymentMethod": "Cash",
                        "lineItems": [{"productId": stack.product_b_id, "quantity": 1}],
                    }
                },
            ),
            "createOrder",
        )
        resource_tracker.track_order(owner, str(second["orderId"]))
        assert second["totalAmountCents"] == 1000
        _poll_until(
            owner,
            _GET_CAMPAIGN,
            {"campaignId": stack.campaign_id},
            totals_settled(base_orders + 2, base_revenue_cents + 3000),
        )

        # Replacing the second order's line items (B at quantity 2 = 2000
        # cents) changes revenue but not the order count.
        updated = expect_data(
            owner.execute(
                _UPDATE_ORDER,
                {
                    "input": {
                        "orderId": str(second["orderId"]),
                        "customerName": "Renamed Buyer",
                        "lineItems": [{"productId": stack.product_b_id, "quantity": 2}],
                    }
                },
            ),
            "updateOrder",
        )
        assert updated["customerName"] == "Renamed Buyer"
        assert updated["totalAmountCents"] == 2000
        _poll_until(
            owner,
            _GET_CAMPAIGN,
            {"campaignId": stack.campaign_id},
            totals_settled(base_orders + 2, base_revenue_cents + 4000),
        )

        # Deleting the first order decrements both counters.
        deleted = expect_data(owner.execute(_DELETE_ORDER, {"orderId": str(first["orderId"])}), "deleteOrder")
        assert deleted is True
        _poll_until(
            owner,
            _GET_CAMPAIGN,
            {"campaignId": stack.campaign_id},
            totals_settled(base_orders + 1, base_revenue_cents + 2000),
        )

    @pytest.mark.live_api
    @security_contract("SEC-CAMPAIGN-ORDER-AUTHZ")
    def test_write_collaborator_has_full_order_crud(
        self, campaign_order_stack: _CampaignOrderStack, resource_tracker: Any
    ) -> None:
        stack = campaign_order_stack
        owner = stack.owner
        contributor = stack.contributor

        seeded = expect_data(
            owner.execute(
                _CREATE_ORDER,
                {
                    "input": {
                        "profileId": stack.profile_id,
                        "campaignId": stack.campaign_id,
                        "customerName": "Seeded Buyer",
                        "orderDate": _order_date(),
                        "paymentMethod": "Cash",
                        "lineItems": [{"productId": stack.product_a_id, "quantity": 1}],
                    }
                },
            ),
            "createOrder",
        )
        seeded_id = str(seeded["orderId"])
        resource_tracker.track_order(owner, seeded_id)

        # Reads through the WRITE share.
        fetched = expect_data(contributor.execute(_GET_ORDER, {"orderId": seeded_id}), "getOrder")
        assert fetched["orderId"] == seeded_id
        listed = expect_data(
            contributor.execute(_LIST_ORDERS_BY_CAMPAIGN, {"campaignId": stack.campaign_id}),
            "listOrdersByCampaign",
        )
        assert seeded_id in [order["orderId"] for order in listed["orders"]]

        # Creates, updates, and deletes its own order.
        suffix = _unique_suffix()
        created = expect_data(
            contributor.execute(
                _CREATE_ORDER,
                {
                    "input": {
                        "profileId": stack.profile_id,
                        "campaignId": stack.campaign_id,
                        "customerName": f"Contributor Buyer {suffix}",
                        "orderDate": _order_date(),
                        "paymentMethod": "Cash",
                        "lineItems": [{"productId": stack.product_b_id, "quantity": 1}],
                    }
                },
            ),
            "createOrder",
        )
        created_id = str(created["orderId"])
        resource_tracker.track_order(contributor, created_id)
        updated = expect_data(
            contributor.execute(_UPDATE_ORDER, {"input": {"orderId": created_id, "customerName": f"Renamed {suffix}"}}),
            "updateOrder",
        )
        assert updated["customerName"] == f"Renamed {suffix}"
        deleted = expect_data(contributor.execute(_DELETE_ORDER, {"orderId": created_id}), "deleteOrder")
        assert deleted is True
        # The deleted order reads back as null (no existence oracle).
        _poll_until(
            contributor,
            _GET_ORDER,
            {"orderId": created_id},
            lambda d: d.get("getOrder") is None,
        )

    @pytest.mark.live_api
    @security_contract("SEC-CAMPAIGN-ORDER-AUTHZ")
    def test_read_collaborator_reads_orders_but_cannot_write(
        self, campaign_order_stack: _CampaignOrderStack, resource_tracker: Any
    ) -> None:
        stack = campaign_order_stack
        owner = stack.owner
        readonly = stack.readonly

        seeded = expect_data(
            owner.execute(
                _CREATE_ORDER,
                {
                    "input": {
                        "profileId": stack.profile_id,
                        "campaignId": stack.campaign_id,
                        "customerName": "Seeded Buyer",
                        "orderDate": _order_date(),
                        "paymentMethod": "Cash",
                        "lineItems": [{"productId": stack.product_a_id, "quantity": 1}],
                    }
                },
            ),
            "createOrder",
        )
        seeded_id = str(seeded["orderId"])
        resource_tracker.track_order(owner, seeded_id)

        # Reads through the READ share.
        fetched = expect_data(readonly.execute(_GET_ORDER, {"orderId": seeded_id}), "getOrder")
        assert fetched["orderId"] == seeded_id
        listed = expect_data(
            readonly.execute(_LIST_ORDERS_BY_CAMPAIGN, {"campaignId": stack.campaign_id}),
            "listOrdersByCampaign",
        )
        assert seeded_id in [order["orderId"] for order in listed["orders"]]

        # Every write is denied.
        suffix = _unique_suffix()
        result = readonly.execute(
            _CREATE_ORDER,
            {
                "input": {
                    "profileId": stack.profile_id,
                    "campaignId": stack.campaign_id,
                    "customerName": f"Readonly Buyer {suffix}",
                    "orderDate": _order_date(),
                    "paymentMethod": "Cash",
                    "lineItems": [{"productId": stack.product_b_id, "quantity": 1}],
                }
            },
        )
        expect_denied(result, ["FORBIDDEN", "NOT_FOUND"])
        result = readonly.execute(_UPDATE_ORDER, {"input": {"orderId": seeded_id, "customerName": "Hijack Attempt"}})
        expect_denied(result, ["FORBIDDEN", "NOT_FOUND"])
        result = readonly.execute(_DELETE_ORDER, {"orderId": seeded_id})
        expect_denied(result, ["FORBIDDEN", "NOT_FOUND"])

    @pytest.mark.live_api
    @security_contract("SEC-CAMPAIGN-ORDER-AUTHZ")
    def test_unshared_caller_order_isolation(
        self, campaign_order_stack: _CampaignOrderStack, resource_tracker: Any
    ) -> None:
        stack = campaign_order_stack
        owner = stack.owner
        readonly = stack.readonly

        # An order on the unshared unit campaign.
        seeded = expect_data(
            owner.execute(
                _CREATE_ORDER,
                {
                    "input": {
                        "profileId": stack.unit_profile_id,
                        "campaignId": stack.unit_campaign_id,
                        "customerName": "Unit Buyer",
                        "orderDate": _order_date(),
                        "paymentMethod": "Cash",
                        "lineItems": [{"productId": stack.unit_product_id, "quantity": 1}],
                    }
                },
            ),
            "createOrder",
        )
        seeded_id = str(seeded["orderId"])
        resource_tracker.track_order(owner, seeded_id)

        # The single-order read answers null for the unshared caller.
        result = readonly.execute(_GET_ORDER, {"orderId": seeded_id})
        expect_denied(result, allow_null_field="getOrder")
        # The list query answers a successful empty page: isolation, not an
        # error.
        listed = expect_data(
            readonly.execute(_LIST_ORDERS_BY_CAMPAIGN, {"campaignId": stack.unit_campaign_id}),
            "listOrdersByCampaign",
        )
        assert listed["orders"] == []
        # Every write against the unshared campaign/order is denied.
        suffix = _unique_suffix()
        result = readonly.execute(
            _CREATE_ORDER,
            {
                "input": {
                    "profileId": stack.unit_profile_id,
                    "campaignId": stack.unit_campaign_id,
                    "customerName": f"Stranger Buyer {suffix}",
                    "orderDate": _order_date(),
                    "paymentMethod": "Cash",
                    "lineItems": [{"productId": stack.unit_product_id, "quantity": 1}],
                }
            },
        )
        expect_denied(result, ["FORBIDDEN", "NOT_FOUND"])
        result = readonly.execute(_UPDATE_ORDER, {"input": {"orderId": seeded_id, "customerName": "Hijack Attempt"}})
        expect_denied(result, ["FORBIDDEN", "NOT_FOUND"])
        result = readonly.execute(_DELETE_ORDER, {"orderId": seeded_id})
        expect_denied(result, ["FORBIDDEN", "NOT_FOUND"])

    @pytest.mark.live_api
    @security_contract("SEC-CAMPAIGN-ORDER-AUTHZ")
    def test_order_input_validation_and_missing_references(self, campaign_order_stack: _CampaignOrderStack) -> None:
        stack = campaign_order_stack
        owner = stack.owner

        # A product outside the catalog is rejected with the catalog's own
        # vocabulary.
        result = owner.execute(
            _CREATE_ORDER,
            {
                "input": {
                    "profileId": stack.profile_id,
                    "campaignId": stack.campaign_id,
                    "customerName": "Bad Product Buyer",
                    "orderDate": _order_date(),
                    "paymentMethod": "Cash",
                    "lineItems": [{"productId": "PRODUCT#no-such-product", "quantity": 1}],
                }
            },
        )
        expect_denied(result, ["INVALID_INPUT"])
        assert any("not found in catalog" in message.lower() for message in result.error_messages)

        # An empty line-item list is rejected.
        result = owner.execute(
            _CREATE_ORDER,
            {
                "input": {
                    "profileId": stack.profile_id,
                    "campaignId": stack.campaign_id,
                    "customerName": "Empty Buyer",
                    "orderDate": _order_date(),
                    "paymentMethod": "Cash",
                    "lineItems": [],
                }
            },
        )
        expect_denied(result, ["INVALID_INPUT"])
        assert any("at least one line item" in message.lower() for message in result.error_messages)

        # A phone number that is not a 10-digit US number is rejected.
        result = owner.execute(
            _CREATE_ORDER,
            {
                "input": {
                    "profileId": stack.profile_id,
                    "campaignId": stack.campaign_id,
                    "customerName": "Bad Phone Buyer",
                    "orderDate": _order_date(),
                    "customerPhone": "12345",
                    "paymentMethod": "Cash",
                    "lineItems": [{"productId": stack.product_a_id, "quantity": 1}],
                }
            },
        )
        expect_denied(result, ["INVALID_INPUT"])
        assert any("10-digit us" in message.lower() for message in result.error_messages)

        # A zero quantity is rejected.
        result = owner.execute(
            _CREATE_ORDER,
            {
                "input": {
                    "profileId": stack.profile_id,
                    "campaignId": stack.campaign_id,
                    "customerName": "Zero Qty Buyer",
                    "orderDate": _order_date(),
                    "paymentMethod": "Cash",
                    "lineItems": [{"productId": stack.product_a_id, "quantity": 0}],
                }
            },
        )
        expect_denied(result, ["INVALID_INPUT"])

        # A campaign that does not exist is NOT_FOUND.
        result = owner.execute(
            _CREATE_ORDER,
            {
                "input": {
                    "profileId": stack.profile_id,
                    "campaignId": "CAMPAIGN#no-such-campaign",
                    "customerName": "Ghost Buyer",
                    "orderDate": _order_date(),
                    "paymentMethod": "Cash",
                    "lineItems": [{"productId": stack.product_a_id, "quantity": 1}],
                }
            },
        )
        expect_denied(result, ["NOT_FOUND"])

        # Updating an order that does not exist is NOT_FOUND.
        result = owner.execute(
            _UPDATE_ORDER, {"input": {"orderId": "ORDER#no-such-campaign#no-such-order", "customerName": "Ghost"}}
        )
        expect_denied(result, ["NOT_FOUND"])

        # Deleting an order that does not exist is idempotent: true, no error.
        deleted = expect_data(
            owner.execute(_DELETE_ORDER, {"orderId": "ORDER#no-such-campaign#no-such-order"}), "deleteOrder"
        )
        assert deleted is True

        # Reading an order that does not exist answers null: no existence
        # oracle.
        result = owner.execute(_GET_ORDER, {"orderId": "ORDER#no-such-campaign#no-such-order"})
        expect_denied(result, allow_null_field="getOrder")


@pytest.mark.live_api
@security_contract("SEC-CAMPAIGN-ORDER-AUTHZ")
class TestUnitReportScoping:
    """getUnitReport covers only the sellers the caller can read: the owner
    sees the scoped unit's data, an unshared caller sees an empty report —
    never an error and never another seller's numbers."""

    _UNIT_ARGS = {
        "unitType": "Pack",
        "unitNumber": 158,
        "city": "Springfield",
        "state": "IL",
    }

    @pytest.mark.live_api
    @security_contract("SEC-CAMPAIGN-ORDER-AUTHZ")
    def test_owner_sees_the_scoped_unit_report(self, campaign_order_stack: _CampaignOrderStack) -> None:
        stack = campaign_order_stack
        variables = {
            **self._UNIT_ARGS,
            "campaignName": stack.unit_campaign_name,
            "campaignYear": 2026,
            "catalogId": stack.unit_catalog_id,
        }
        data = _poll_until(
            stack.owner,
            _GET_UNIT_REPORT,
            variables,
            lambda d: any(
                seller["profileId"] == stack.unit_profile_id
                for seller in (d.get("getUnitReport") or {}).get("sellers") or []
            ),
        )
        report = data["getUnitReport"]
        seller_ids = [seller["profileId"] for seller in report["sellers"]]
        assert stack.unit_profile_id in seller_ids
        assert report["totalOrders"] >= 1
        assert report["totalSales"] > 0

    @pytest.mark.live_api
    @security_contract("SEC-CAMPAIGN-ORDER-AUTHZ")
    def test_unshared_caller_gets_an_empty_unit_report(self, campaign_order_stack: _CampaignOrderStack) -> None:
        stack = campaign_order_stack
        variables = {
            **self._UNIT_ARGS,
            "campaignName": stack.unit_campaign_name,
            "campaignYear": 2026,
            "catalogId": stack.unit_catalog_id,
        }
        # The report answers successfully but covers no sellers: isolation is
        # an empty report, not an error and not another seller's data.
        report = expect_data(stack.readonly.execute(_GET_UNIT_REPORT, variables), "getUnitReport")
        assert report["sellers"] == []
        assert report["totalOrders"] == 0
        assert report["totalSales"] == 0
