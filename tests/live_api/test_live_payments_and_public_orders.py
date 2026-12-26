"""Live-API security contracts for payment-method QR isolation and the public
order surface.

Covers SEC-PAYMENT-QR-S3-OCC: payment methods are account-scoped, the QR image
is bound to the uploading account's S3 key prefix (a cross-account key is
FORBIDDEN, a missing own-prefix object is NOT_FOUND), QR visibility follows the
share level (owner/WRITE see the signed URL, READ sees names only), and the
optimistic lock on the preferences blob makes concurrent creates serialize
instead of losing writes.

Covers SEC-PUBLIC-ORDERS: the public offer/create/receipt fields are
@aws_api_key-only (a Cognito caller and an anonymous caller are both refused),
the share token is the only authorization (a bad, foreign, never-enabled, or
disabled token all answer the same NOT_FOUND so probing cannot distinguish
them), buyer PII never appears in the offer or receipt, the receipt token is
not selectable through the authenticated API, and the public order counter
counts public orders only.
"""

from __future__ import annotations

import json
import re
import time
import uuid
import warnings
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from tests.live_api.client import (
    GraphQLResult,
    LiveGraphQLClient,
    expect_data,
    expect_denied,
    s3_presigned_post_upload,
    security_contract,
)

_GSI_ATTEMPTS = 30
_GSI_DELAY_SECONDS = 1.0
_ORDER_DATE_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

# The real PNG the payment-methods integration suite uploads through the same
# pre-signed POST; the confirm step checks the object's magic numbers, so the
# upload must carry an actual image.
_QR_IMAGE_BYTES = (Path(__file__).resolve().parents[2] / "tests" / "e2e" / "fixtures" / "payment_qr.png").read_bytes()

# One message for every NOT_FOUND branch of the offer read
# (src/handlers/public_orders_offer.py), so probing cannot distinguish a bad
# token from a never-enabled or disabled campaign.
_OFFER_UNAVAILABLE = re.compile(r"not available|could not be placed|not found", re.IGNORECASE)

# One message for every NOT_FOUND branch of the public create path
# (js-resolvers/lib/public_order.js).
_CREATE_UNAVAILABLE = re.compile(r"order could not be placed", re.IGNORECASE)

# The single message both payment-method rejections share: the submitted name
# never appears, so the mutation cannot enumerate the seller's stored methods.
_METHOD_UNAVAILABLE = re.compile(r"payment method is not available for this seller", re.IGNORECASE)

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
    catalogId
    isActive
  }
}"""

_GET_CAMPAIGN = """query GetCampaign($campaignId: ID!) {
  getCampaign(campaignId: $campaignId) {
    campaignId
    profileId
    catalogId
    isActive
  }
}"""

_GET_PROFILE = """query GetProfile($profileId: ID!) {
  getProfile(profileId: $profileId) {
    profileId
    sellerName
  }
}"""

_SHARE_PROFILE_DIRECT = """mutation ShareProfileDirect($input: ShareProfileDirectInput!) {
  shareProfileDirect(input: $input) {
    shareId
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

_MY_PAYMENT_METHODS = """query MyPaymentMethods {
  myPaymentMethods {
    name
    qrCodeUrl
  }
}"""

_PAYMENT_METHODS_FOR_PROFILE = """query PaymentMethodsForProfile($profileId: ID!) {
  paymentMethodsForProfile(profileId: $profileId) {
    name
    qrCodeUrl
  }
}"""

_CREATE_PAYMENT_METHOD = """mutation CreatePaymentMethod($name: String!) {
  createPaymentMethod(name: $name) {
    name
    qrCodeUrl
  }
}"""

_UPDATE_PAYMENT_METHOD = """mutation UpdatePaymentMethod($currentName: String!, $newName: String!) {
  updatePaymentMethod(currentName: $currentName, newName: $newName) {
    name
    qrCodeUrl
  }
}"""

_DELETE_PAYMENT_METHOD = """mutation DeletePaymentMethod($name: String!) {
  deletePaymentMethod(name: $name)
}"""

_REQUEST_QR_UPLOAD = """mutation RequestPaymentMethodQRCodeUpload($paymentMethodName: String!) {
  requestPaymentMethodQRCodeUpload(paymentMethodName: $paymentMethodName) {
    uploadUrl
    fields
    s3Key
  }
}"""

_CONFIRM_QR_UPLOAD = """mutation ConfirmPaymentMethodQRCodeUpload($paymentMethodName: String!, $s3Key: String!) {
  confirmPaymentMethodQRCodeUpload(paymentMethodName: $paymentMethodName, s3Key: $s3Key) {
    name
    qrCodeUrl
  }
}"""

_GET_PUBLIC_SETTINGS = """query GetCampaignPublicOrderSettings($campaignId: ID!) {
  getCampaignPublicOrderSettings(campaignId: $campaignId) {
    enabled
    campaignId
    campaignName
    campaignState
    allowedPaymentMethods
    shareToken
    publicOrderCount
    acknowledgedAt
    ackVersion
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

_PUBLIC_OFFER = """query PublicGetOrderOffer($campaignId: ID!, $token: String!) {
  publicGetOrderOffer(campaignId: $campaignId, token: $token) {
    sellerName
    campaignId
    campaignName
    products {
      productId
      productName
      priceCents
      sortOrder
    }
    paymentMethods {
      name
      qrCodeUrl
    }
    remainingOrders
    isSoldOut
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

_PUBLIC_GET_RECEIPT = """query PublicGetOrderReceipt($campaignId: ID!, $orderSuffix: String!, $receiptToken: String!) {
  publicGetOrderReceipt(campaignId: $campaignId, orderSuffix: $orderSuffix, receiptToken: $receiptToken) {
    sellerName
    orderId
    orderDate
    lineItems {
      productId
      productName
      quantity
      pricePerUnitCents
      subtotalCents
    }
    totalAmountCents
    paymentMethodName
    status
    buyerFirstName
    buyerLastName
  }
}"""

_CREATE_ORDER = """mutation CreateOrder($input: CreateOrderInput!) {
  createOrder(input: $input) {
    orderId
    status
    totalAmountCents
  }
}"""

_UPDATE_ORDER = """mutation UpdateOrder($input: UpdateOrderInput!) {
  updateOrder(input: $input) {
    orderId
    status
  }
}"""

_DELETE_ORDER = """mutation DeleteOrder($orderId: ID!) {
  deleteOrder(orderId: $orderId)
}"""

_LIST_ORDERS_BY_CAMPAIGN = """query ListOrdersByCampaign($campaignId: ID!) {
  listOrdersByCampaign(campaignId: $campaignId) {
    orders {
      orderId
      customerName
      status
    }
    nextToken
  }
}"""

# The receipt capability rides only in the buyer's receipt link; a query that
# could read it back through the authenticated API would defeat that, so the
# field must not exist on the Order type.
_PROBE_ORDER_RECEIPT_TOKEN = """query ProbeOrderReceiptToken($orderId: ID!) {
  getOrder(orderId: $orderId) {
    orderId
    receiptToken
  }
}"""


def _unique_suffix() -> str:
    """A short unique token so concurrent runs never collide on names or codes."""
    return uuid.uuid4().hex[:12]


def _order_date() -> str:
    """An AWSDateTime-compatible timestamp for order inputs."""
    return datetime.now(timezone.utc).strftime(_ORDER_DATE_FORMAT)


def _bare_id(id_value: str) -> str:
    """Strip the CAMPAIGN#/PROFILE# prefix the public fields take as input."""
    return id_value.split("#", 2)[1]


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

    The offer/create pipelines locate the campaign through the eventually
    consistent campaignId-index GSI, so a freshly created campaign can be
    invisible for a few seconds; polling turns that race into a deterministic
    wait instead of a flaky assertion.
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
) -> dict[str, Any]:
    """createCampaign that retries the transient GSI projection miss and fails
    loudly on any other error, so setup never masks a real failure."""
    payload: dict[str, Any] = {
        "profileId": profile_id,
        "catalogId": catalog_id,
        "campaignName": campaign_name,
        "campaignYear": campaign_year,
    }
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


def _upload_qr(client: LiveGraphQLClient, method_name: str) -> None:
    """Upload the fixture PNG through the pre-signed POST and confirm it, so
    the method carries a real QR object the offer can pre-sign."""
    upload = expect_data(
        client.execute(_REQUEST_QR_UPLOAD, {"paymentMethodName": method_name}),
        "requestPaymentMethodQRCodeUpload",
    )
    status, _body = s3_presigned_post_upload(
        upload["uploadUrl"], json.loads(upload["fields"]), _QR_IMAGE_BYTES, "image/png"
    )
    assert status in (200, 204), f"the presigned POST rejected the QR upload: HTTP {status}"
    expect_data(
        client.execute(_CONFIRM_QR_UPLOAD, {"paymentMethodName": method_name, "s3Key": upload["s3Key"]}),
        "confirmPaymentMethodQRCodeUpload",
    )


def _wait_for_stable_denial(client: LiveGraphQLClient, profile_id: str) -> GraphQLResult:
    """Poll paymentMethodsForProfile until the profile is GSI-locatable, so the
    assertion pins the share check's FORBIDDEN rather than the locator's
    transient NOT_FOUND."""
    for _ in range(_GSI_ATTEMPTS):
        result = client.execute(_PAYMENT_METHODS_FOR_PROFILE, {"profileId": profile_id})
        if result.errors and not any("profile not found" in message.lower() for message in result.error_messages):
            return result
        time.sleep(_GSI_DELAY_SECONDS)
    raise AssertionError("paymentMethodsForProfile never produced a stable denial")


@dataclass(frozen=True)
class _PaymentPublicStack:
    """The shared, module-scoped resources every test in this module reads."""

    owner: LiveGraphQLClient
    contributor: LiveGraphQLClient
    readonly: LiveGraphQLClient
    shared_profile_id: str
    private_profile_id: str
    pub_profile_id: str
    pub_profile_name: str
    pub_catalog_id: str
    pub_product_id: str
    pub_product_price_cents: int
    campaign_id: str
    never_campaign_id: str
    share_token: str


@pytest.fixture(scope="module")
def payment_public_stack(live_clients: dict[str, LiveGraphQLClient]) -> Iterator[_PaymentPublicStack]:
    """Build the payment and public-order stacks once, tear them down after.

    Three profiles, one per boundary under test: a shared profile (READ for
    readonly, WRITE for contributor) for the payment visibility matrix, an
    unshared profile for the stranger denials, and the public-order profile
    with an enabled campaign plus a never-enabled one for the token
    indistinguishability cases.
    """
    owner = live_clients["owner"]
    suffix = _unique_suffix()

    shared_profile = expect_data(
        owner.execute(_CREATE_PROFILE, {"input": {"sellerName": f"Live Pay Shared {suffix}"}}),
        "createSellerProfile",
    )
    shared_profile_id = str(shared_profile["profileId"])
    expect_data(
        owner.execute(
            _SHARE_PROFILE_DIRECT,
            {
                "input": {
                    "profileId": shared_profile_id,
                    "targetAccountEmail": str(live_clients["readonly"].email),
                    "permissions": ["READ"],
                }
            },
        ),
        "shareProfileDirect",
    )
    expect_data(
        owner.execute(
            _SHARE_PROFILE_DIRECT,
            {
                "input": {
                    "profileId": shared_profile_id,
                    "targetAccountEmail": str(live_clients["contributor"].email),
                    "permissions": ["WRITE"],
                }
            },
        ),
        "shareProfileDirect",
    )

    private_profile = expect_data(
        owner.execute(_CREATE_PROFILE, {"input": {"sellerName": f"Live Pay Private {suffix}"}}),
        "createSellerProfile",
    )
    private_profile_id = str(private_profile["profileId"])

    pub_profile = expect_data(
        owner.execute(_CREATE_PROFILE, {"input": {"sellerName": f"Live Public Seller {suffix}"}}),
        "createSellerProfile",
    )
    pub_profile_id = str(pub_profile["profileId"])
    pub_profile_name = f"Live Public Seller {suffix}"

    catalog = expect_data(
        owner.execute(
            _CREATE_CATALOG,
            {
                "input": {
                    "catalogName": f"Live Public Catalog {suffix}",
                    "isPublic": False,
                    "products": [{"productName": "Live Public Corn", "priceCents": 1250, "sortOrder": 1}],
                }
            },
        ),
        "createCatalog",
    )
    pub_catalog_id = str(catalog["catalogId"])
    pub_product_id = str(catalog["products"][0]["productId"])
    pub_product_price_cents = int(catalog["products"][0]["priceCents"])

    campaign_name = f"Live Public Fall {suffix}"
    campaign = _create_campaign(owner, pub_profile_id, pub_catalog_id, campaign_name=campaign_name, campaign_year=2026)
    campaign_id = str(campaign["campaignId"])
    _poll_until(
        owner,
        _GET_CAMPAIGN,
        {"campaignId": campaign_id},
        lambda data: data.get("getCampaign") is not None,
    )
    # Cash is a global pseudo-method that never lives in preferences, so the
    # buyer flow has a valid allowlist entry without creating account methods.
    enabled = expect_data(
        owner.execute(
            _UPDATE_PUBLIC_SETTINGS,
            {
                "input": {
                    "campaignId": campaign_id,
                    "enabled": True,
                    "allowedPaymentMethods": ["Cash"],
                    "acknowledgementsAccepted": True,
                }
            },
        ),
        "updateCampaignPublicOrderSettings",
    )
    share_token = str(enabled["shareToken"])

    never_campaign = _create_campaign(
        owner, pub_profile_id, pub_catalog_id, campaign_name=f"Live Never Fall {suffix}", campaign_year=2026
    )
    never_campaign_id = str(never_campaign["campaignId"])
    _poll_until(
        owner,
        _GET_CAMPAIGN,
        {"campaignId": never_campaign_id},
        lambda data: data.get("getCampaign") is not None,
    )

    yield _PaymentPublicStack(
        owner=owner,
        contributor=live_clients["contributor"],
        readonly=live_clients["readonly"],
        shared_profile_id=shared_profile_id,
        private_profile_id=private_profile_id,
        pub_profile_id=pub_profile_id,
        pub_profile_name=pub_profile_name,
        pub_catalog_id=pub_catalog_id,
        pub_product_id=pub_product_id,
        pub_product_price_cents=pub_product_price_cents,
        campaign_id=campaign_id,
        never_campaign_id=never_campaign_id,
        share_token=share_token,
    )

    # Teardown is best-effort and reverse-ordered: profiles first (their delete
    # cascades campaigns, orders, and shares), then the catalog.
    for stale_profile_id in (shared_profile_id, private_profile_id, pub_profile_id):
        result = owner.execute(_DELETE_PROFILE, {"profileId": stale_profile_id})
        if not result.is_ok:
            warnings.warn(f"cleanup: deleteSellerProfile {stale_profile_id} failed: {result.errors!r}")
    _delete_catalog_with_retry(owner, pub_catalog_id)


@pytest.mark.live_api
@security_contract("SEC-PAYMENT-QR-S3-OCC")
class TestPaymentMethodQrIsolation:
    """Payment methods are account-scoped: the QR object is bound to the
    uploading account's S3 key prefix, visibility follows the share level, and
    concurrent creates serialize on the preferences optimistic lock."""

    @pytest.mark.live_api
    @security_contract("SEC-PAYMENT-QR-S3-OCC")
    def test_owner_sees_own_methods_and_qr_upload_round_trip(
        self, payment_public_stack: _PaymentPublicStack, resource_tracker: Any
    ) -> None:
        stack = payment_public_stack
        owner = stack.owner
        name = f"LiveQR-{_unique_suffix()}"
        created = expect_data(owner.execute(_CREATE_PAYMENT_METHOD, {"name": name}), "createPaymentMethod")
        assert created["name"] == name
        assert created["qrCodeUrl"] is None  # no QR code until one is confirmed
        resource_tracker.track_payment_method(owner, name)

        upload = expect_data(
            owner.execute(_REQUEST_QR_UPLOAD, {"paymentMethodName": name}),
            "requestPaymentMethodQRCodeUpload",
        )
        s3_key = str(upload["s3Key"])
        # The key is UUID-based under the owner's own prefix, never derived
        # from the (user-controllable) method name.
        assert s3_key.startswith("payment-qr-codes/")
        assert s3_key.endswith(".png")
        assert s3_key.split("/")[1] == owner.sub

        status, _body = s3_presigned_post_upload(
            upload["uploadUrl"], json.loads(upload["fields"]), _QR_IMAGE_BYTES, "image/png"
        )
        assert status in (200, 204), f"the presigned POST rejected the QR upload: HTTP {status}"

        confirmed = expect_data(
            owner.execute(_CONFIRM_QR_UPLOAD, {"paymentMethodName": name, "s3Key": s3_key}),
            "confirmPaymentMethodQRCodeUpload",
        )
        # The confirm pipeline's batch step resolves the key to a pre-signed
        # GET URL, not the raw key.
        assert str(confirmed["qrCodeUrl"]).startswith("https://")

        mine = expect_data(owner.execute(_MY_PAYMENT_METHODS, {}), "myPaymentMethods")
        names = [method["name"] for method in mine]
        assert name in names
        assert "Cash" in names and "Check" in names

        for_profile = expect_data(
            owner.execute(_PAYMENT_METHODS_FOR_PROFILE, {"profileId": stack.shared_profile_id}),
            "paymentMethodsForProfile",
        )
        entry = next(method for method in for_profile if method["name"] == name)
        assert str(entry["qrCodeUrl"]).startswith("https://")

    @pytest.mark.live_api
    @security_contract("SEC-PAYMENT-QR-S3-OCC")
    def test_unshared_caller_is_denied_and_auth_modes_are_exclusive(
        self, payment_public_stack: _PaymentPublicStack, live_clients: dict[str, LiveGraphQLClient]
    ) -> None:
        stack = payment_public_stack
        # An unshared Cognito caller is refused by the share check, with the
        # message that pins the denial to authorization rather than lookup.
        for client in (stack.contributor, stack.readonly):
            result = _wait_for_stable_denial(client, stack.private_profile_id)
            expect_denied(result, ["FORBIDDEN"])
            assert any("unauthorized access to profile" in message.lower() for message in result.error_messages)
        # The API-key mode cannot reach the Cognito-default field.
        result = live_clients["api_key"].execute(_PAYMENT_METHODS_FOR_PROFILE, {"profileId": stack.private_profile_id})
        expect_denied(result, ["UNAUTHORIZED"])
        # An anonymous caller is refused at the HTTP layer.
        result = live_clients["anonymous"].execute(
            _PAYMENT_METHODS_FOR_PROFILE, {"profileId": stack.private_profile_id}
        )
        expect_denied(result)

    @pytest.mark.live_api
    @security_contract("SEC-PAYMENT-QR-S3-OCC")
    def test_qr_visibility_follows_the_share_level(
        self, payment_public_stack: _PaymentPublicStack, resource_tracker: Any
    ) -> None:
        stack = payment_public_stack
        owner = stack.owner
        name = f"LiveQRVis-{_unique_suffix()}"
        expect_data(owner.execute(_CREATE_PAYMENT_METHOD, {"name": name}), "createPaymentMethod")
        resource_tracker.track_payment_method(owner, name)
        _upload_qr(owner, name)

        # The owner sees the pre-signed QR URL.
        owner_view = expect_data(
            owner.execute(_PAYMENT_METHODS_FOR_PROFILE, {"profileId": stack.shared_profile_id}),
            "paymentMethodsForProfile",
        )
        owner_entry = next(method for method in owner_view if method["name"] == name)
        assert str(owner_entry["qrCodeUrl"]).startswith("https://")

        # A WRITE collaborator sees the QR too.
        contributor_view = _poll_until(
            stack.contributor,
            _PAYMENT_METHODS_FOR_PROFILE,
            {"profileId": stack.shared_profile_id},
            lambda d: any(method["name"] == name for method in d.get("paymentMethodsForProfile") or []),
        )["paymentMethodsForProfile"]
        contributor_entry = next(method for method in contributor_view if method["name"] == name)
        assert str(contributor_entry["qrCodeUrl"]).startswith("https://")

        # A READ collaborator sees the name but never the QR: the null happens
        # before the signing step, so the key is never signed for them.
        readonly_view = _poll_until(
            stack.readonly,
            _PAYMENT_METHODS_FOR_PROFILE,
            {"profileId": stack.shared_profile_id},
            lambda d: any(method["name"] == name for method in d.get("paymentMethodsForProfile") or []),
        )["paymentMethodsForProfile"]
        readonly_entry = next(method for method in readonly_view if method["name"] == name)
        assert readonly_entry["qrCodeUrl"] is None
        # The global pseudo-methods never carry a QR for anyone.
        for method in readonly_view:
            if method["name"] in ("Cash", "Check"):
                assert method["qrCodeUrl"] is None

    @pytest.mark.live_api
    @security_contract("SEC-PAYMENT-QR-S3-OCC")
    def test_payment_method_names_are_validated(
        self, payment_public_stack: _PaymentPublicStack, resource_tracker: Any
    ) -> None:
        stack = payment_public_stack
        owner = stack.owner
        suffix = _unique_suffix()

        # Reserved names are rejected case-insensitively.
        result = owner.execute(_CREATE_PAYMENT_METHOD, {"name": "Cash"})
        expect_denied(result, ["INVALID_INPUT"])
        assert any("reserved" in message.lower() for message in result.error_messages)
        result = owner.execute(_CREATE_PAYMENT_METHOD, {"name": "check"})
        expect_denied(result, ["INVALID_INPUT"])
        assert any("reserved" in message.lower() for message in result.error_messages)

        # An empty name and an over-length name are rejected.
        result = owner.execute(_CREATE_PAYMENT_METHOD, {"name": ""})
        expect_denied(result, ["INVALID_INPUT"])
        result = owner.execute(_CREATE_PAYMENT_METHOD, {"name": "A" * 51})
        expect_denied(result, ["INVALID_INPUT"])
        assert any("50 characters" in message.lower() for message in result.error_messages)

        # A unique name is accepted, then a duplicate — even a case-variant —
        # is rejected.
        name = f"LivePay-{suffix}"
        expect_data(owner.execute(_CREATE_PAYMENT_METHOD, {"name": name}), "createPaymentMethod")
        resource_tracker.track_payment_method(owner, name)
        result = owner.execute(_CREATE_PAYMENT_METHOD, {"name": name})
        expect_denied(result, ["INVALID_INPUT"])
        assert any("already exists" in message.lower() for message in result.error_messages)
        result = owner.execute(_CREATE_PAYMENT_METHOD, {"name": name.lower()})
        expect_denied(result, ["INVALID_INPUT"])
        assert any("already exists" in message.lower() for message in result.error_messages)

        # Reserved and missing methods are rejected on delete; renaming to a
        # reserved name or a missing current name is rejected on update.
        result = owner.execute(_DELETE_PAYMENT_METHOD, {"name": "Cash"})
        expect_denied(result, ["INVALID_INPUT"])
        assert any("reserved" in message.lower() for message in result.error_messages)
        result = owner.execute(_DELETE_PAYMENT_METHOD, {"name": f"GhostPay-{suffix}"})
        expect_denied(result, ["NOT_FOUND"])
        result = owner.execute(_UPDATE_PAYMENT_METHOD, {"currentName": f"GhostPay-{suffix}", "newName": "Cash"})
        expect_denied(result, ["INVALID_INPUT"])
        assert any("reserved" in message.lower() for message in result.error_messages)
        result = owner.execute(
            _UPDATE_PAYMENT_METHOD, {"currentName": f"GhostPay-{suffix}", "newName": f"NewName-{suffix}"}
        )
        expect_denied(result, ["NOT_FOUND"])

    @pytest.mark.live_api
    @security_contract("SEC-PAYMENT-QR-S3-OCC")
    def test_qr_s3_keys_are_owner_bound(self, payment_public_stack: _PaymentPublicStack, resource_tracker: Any) -> None:
        stack = payment_public_stack
        owner = stack.owner
        contributor = stack.contributor
        suffix = _unique_suffix()

        owner_name = f"LiveBound-{suffix}"
        contributor_name = f"LiveBound-{suffix}-c"
        expect_data(owner.execute(_CREATE_PAYMENT_METHOD, {"name": owner_name}), "createPaymentMethod")
        resource_tracker.track_payment_method(owner, owner_name)
        expect_data(contributor.execute(_CREATE_PAYMENT_METHOD, {"name": contributor_name}), "createPaymentMethod")
        resource_tracker.track_payment_method(contributor, contributor_name)

        # The contributor's upload key carries the contributor's own prefix.
        upload = expect_data(
            contributor.execute(_REQUEST_QR_UPLOAD, {"paymentMethodName": contributor_name}),
            "requestPaymentMethodQRCodeUpload",
        )
        foreign_key = str(upload["s3Key"])
        assert foreign_key.split("/")[1] == contributor.sub

        # Confirming another account's key is FORBIDDEN: the key's prefix must
        # be the caller's own, so a seller cannot claim a QR they do not own.
        result = owner.execute(_CONFIRM_QR_UPLOAD, {"paymentMethodName": owner_name, "s3Key": foreign_key})
        expect_denied(result, ["FORBIDDEN"])
        assert any("access denied" in message.lower() for message in result.error_messages)

        # A well-formed key under the caller's own prefix that names no stored
        # object is NOT_FOUND, not a silent success.
        missing_key = f"payment-qr-codes/{owner.sub}/{uuid.uuid4().hex}.png"
        result = owner.execute(_CONFIRM_QR_UPLOAD, {"paymentMethodName": owner_name, "s3Key": missing_key})
        expect_denied(result, ["NOT_FOUND"])
        assert any("upload not found" in message.lower() for message in result.error_messages)

        # A malformed key fails the prefix check before any S3 call.
        result = owner.execute(_CONFIRM_QR_UPLOAD, {"paymentMethodName": owner_name, "s3Key": "../../../etc/passwd"})
        expect_denied(result, ["FORBIDDEN"])

    @pytest.mark.live_api
    @security_contract("SEC-PAYMENT-QR-S3-OCC")
    def test_concurrent_payment_method_creates_serialize(
        self, payment_public_stack: _PaymentPublicStack, resource_tracker: Any
    ) -> None:
        stack = payment_public_stack
        owner = stack.owner
        names = [f"LiveRace-{index}-{_unique_suffix()}" for index in range(3)]

        def create(name: str) -> GraphQLResult:
            return owner.execute(_CREATE_PAYMENT_METHOD, {"name": name})

        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(create, names))

        # The preferences optimistic lock admits at least one writer and turns
        # every loser into a retryable conflict — never a silent lost write.
        succeeded = [name for name, result in zip(names, results) if result.is_ok]
        assert succeeded, "at least one concurrent create must win the optimistic lock"
        for name, result in zip(names, results):
            if not result.is_ok:
                expect_denied(result, ["CONFLICT", "RESOURCE_BUSY"])

        # Every winner is persisted, none overwriting another.
        persisted = _poll_until(
            owner,
            _MY_PAYMENT_METHODS,
            {},
            lambda d: {method["name"] for method in d.get("myPaymentMethods") or []} >= set(succeeded),
        )["myPaymentMethods"]
        persisted_names = {method["name"] for method in persisted}
        assert set(succeeded) <= persisted_names
        for name in succeeded:
            resource_tracker.track_payment_method(owner, name)


@pytest.mark.live_api
@security_contract("SEC-PUBLIC-ORDERS")
class TestPublicOrderSurface:
    """The public order surface: API-key-only fields, token-as-authorization
    with no existence oracle, buyer PII boundaries, and the public counter."""

    @pytest.mark.live_api
    @security_contract("SEC-PUBLIC-ORDERS")
    def test_settings_are_owner_only_and_validated(
        self, payment_public_stack: _PaymentPublicStack, resource_tracker: Any
    ) -> None:
        stack = payment_public_stack
        owner = stack.owner

        settings = expect_data(
            owner.execute(_GET_PUBLIC_SETTINGS, {"campaignId": stack.campaign_id}),
            "getCampaignPublicOrderSettings",
        )
        assert settings["enabled"] is True
        assert settings["campaignId"] == stack.campaign_id
        assert settings["campaignState"] == "OK"
        assert settings["shareToken"] == stack.share_token
        assert "Cash" in settings["allowedPaymentMethods"]
        assert settings["acknowledgedAt"] is not None
        assert settings["ackVersion"] is not None

        # A WRITE-share collaborator passes the write-access pair and is still
        # refused by the owner gate: FORBIDDEN, not NOT_FOUND.
        result = stack.contributor.execute(_GET_PUBLIC_SETTINGS, {"campaignId": stack.campaign_id})
        expect_denied(result, ["FORBIDDEN"])
        assert any("profile owner" in message.lower() for message in result.error_messages)
        result = stack.contributor.execute(
            _UPDATE_PUBLIC_SETTINGS, {"input": {"campaignId": stack.campaign_id, "enabled": False}}
        )
        expect_denied(result, ["FORBIDDEN"])
        assert any("profile owner" in message.lower() for message in result.error_messages)

        # An unshared stranger gets the same FORBIDDEN: no existence oracle.
        result = stack.readonly.execute(_GET_PUBLIC_SETTINGS, {"campaignId": stack.campaign_id})
        expect_denied(result, ["FORBIDDEN"])
        assert any("profile owner" in message.lower() for message in result.error_messages)

        # An empty method list cannot enable the surface.
        result = owner.execute(
            _UPDATE_PUBLIC_SETTINGS,
            {"input": {"campaignId": stack.campaign_id, "enabled": True, "allowedPaymentMethods": []}},
        )
        expect_denied(result, ["INVALID_INPUT"])
        assert any("at least one payment method" in message.lower() for message in result.error_messages)

        # A fresh campaign demands the acknowledgements before enabling.
        suffix = _unique_suffix()
        fresh = _create_campaign(
            owner,
            stack.pub_profile_id,
            stack.pub_catalog_id,
            campaign_name=f"Live Ack Gate {suffix}",
            campaign_year=2026,
        )
        fresh_id = str(fresh["campaignId"])
        resource_tracker.track_campaign(owner, fresh_id)
        _poll_until(
            owner,
            _GET_CAMPAIGN,
            {"campaignId": fresh_id},
            lambda d: d.get("getCampaign") is not None,
        )
        result = owner.execute(
            _UPDATE_PUBLIC_SETTINGS,
            {"input": {"campaignId": fresh_id, "enabled": True, "allowedPaymentMethods": ["Cash"]}},
        )
        expect_denied(result, ["INVALID_INPUT"])
        assert any("acknowledgements must be accepted" in message.lower() for message in result.error_messages)

    @pytest.mark.live_api
    @security_contract("SEC-PUBLIC-ORDERS")
    def test_offer_is_api_key_only_and_leaks_no_pii(
        self, payment_public_stack: _PaymentPublicStack, live_clients: dict[str, LiveGraphQLClient]
    ) -> None:
        stack = payment_public_stack
        api_key = live_clients["api_key"]

        offer = expect_data(
            api_key.execute(_PUBLIC_OFFER, {"campaignId": _bare_id(stack.campaign_id), "token": stack.share_token}),
            "publicGetOrderOffer",
        )
        assert offer["sellerName"] == stack.pub_profile_name
        assert offer["campaignId"] == _bare_id(stack.campaign_id)
        assert any(product["productId"] == stack.pub_product_id for product in offer["products"])
        assert "Cash" in [method["name"] for method in offer["paymentMethods"]]

        # The offer carries no owner identity: no email, no ACCOUNT# id, no
        # raw Cognito sub anywhere in the buyer's view.
        raw_offer = json.dumps(offer)
        assert stack.owner.email not in raw_offer
        assert "ACCOUNT#" not in raw_offer
        assert stack.owner.sub not in raw_offer

        # A Cognito caller cannot reach the API-key-only field (directive
        # exclusivity, measured in the spike): the input is COMPLETE so the
        # refusal is the auth layer's, not a variable-validation coercion.
        result = stack.owner.execute(
            _PUBLIC_OFFER, {"campaignId": _bare_id(stack.campaign_id), "token": stack.share_token}
        )
        expect_denied(result, ["UNAUTHORIZED"])
        # An anonymous caller is refused outright.
        result = live_clients["anonymous"].execute(
            _PUBLIC_OFFER, {"campaignId": _bare_id(stack.campaign_id), "token": stack.share_token}
        )
        expect_denied(result)
        # The API key cannot reach the Cognito-only settings field either.
        result = api_key.execute(_GET_PUBLIC_SETTINGS, {"campaignId": stack.campaign_id})
        expect_denied(result, ["UNAUTHORIZED"])

    @pytest.mark.live_api
    @security_contract("SEC-PUBLIC-ORDERS")
    def test_bad_never_enabled_and_disabled_offers_are_indistinguishable(
        self, payment_public_stack: _PaymentPublicStack, live_clients: dict[str, LiveGraphQLClient]
    ) -> None:
        stack = payment_public_stack
        api_key = live_clients["api_key"]
        # A wrong token, a never-enabled campaign, and a disabled campaign all
        # answer the same NOT_FOUND with the same message, so probing cannot
        # tell them apart.
        result = api_key.execute(_PUBLIC_OFFER, {"campaignId": _bare_id(stack.campaign_id), "token": "deadbeef" * 4})
        expect_denied(result, ["NOT_FOUND"])
        assert any(_OFFER_UNAVAILABLE.search(message) for message in result.error_messages)

        result = api_key.execute(
            _PUBLIC_OFFER, {"campaignId": _bare_id(stack.never_campaign_id), "token": stack.share_token}
        )
        expect_denied(result, ["NOT_FOUND"])
        assert any(_OFFER_UNAVAILABLE.search(message) for message in result.error_messages)

        # Disabling keeps the token but stops serving; the same token then
        # answers the identical NOT_FOUND.
        enabled = expect_data(
            stack.owner.execute(
                _UPDATE_PUBLIC_SETTINGS,
                {
                    "input": {
                        "campaignId": stack.never_campaign_id,
                        "enabled": True,
                        "allowedPaymentMethods": ["Cash"],
                        "acknowledgementsAccepted": True,
                    }
                },
            ),
            "updateCampaignPublicOrderSettings",
        )
        disabled_token = str(enabled["shareToken"])
        disabled = expect_data(
            stack.owner.execute(
                _UPDATE_PUBLIC_SETTINGS, {"input": {"campaignId": stack.never_campaign_id, "enabled": False}}
            ),
            "updateCampaignPublicOrderSettings",
        )
        assert disabled["enabled"] is False
        assert disabled["shareToken"] == disabled_token
        result = api_key.execute(
            _PUBLIC_OFFER, {"campaignId": _bare_id(stack.never_campaign_id), "token": disabled_token}
        )
        expect_denied(result, ["NOT_FOUND"])
        assert any(_OFFER_UNAVAILABLE.search(message) for message in result.error_messages)

    @pytest.mark.live_api
    @security_contract("SEC-PUBLIC-ORDERS")
    def test_public_order_buyer_flow_receipt_and_status(
        self,
        payment_public_stack: _PaymentPublicStack,
        live_clients: dict[str, LiveGraphQLClient],
        resource_tracker: Any,
    ) -> None:
        stack = payment_public_stack
        api_key = live_clients["api_key"]
        owner = stack.owner
        suffix = _unique_suffix()
        buyer_email = f"live-buyer-{suffix}@example.com"

        receipt = expect_data(
            api_key.execute(
                _PUBLIC_CREATE_ORDER,
                {
                    "input": {
                        "campaignId": _bare_id(stack.campaign_id),
                        "token": stack.share_token,
                        "acknowledgementsAccepted": True,
                        "firstName": "Ivy",
                        "lastName": "Buyer",
                        "phone": "5551234567",
                        "email": buyer_email,
                        "address": {"street": "1 Main St", "city": "Springfield", "state": "IL", "zipCode": "62701"},
                        "notes": "Leave at the door",
                        "paymentMethod": "Cash",
                        "lineItems": [{"productId": stack.pub_product_id, "quantity": 2}],
                    }
                },
            ),
            "publicCreateOrder",
        )
        order_id = str(receipt["orderId"])
        parts = order_id.split("#")
        # ORDER#<bare campaign id>#<suffix>: the receipt route's two segments.
        assert len(parts) == 3
        assert parts[0] == "ORDER"
        assert parts[1] == _bare_id(stack.campaign_id)
        assert parts[2]
        assert receipt["totalAmountCents"] == stack.pub_product_price_cents * 2
        assert receipt["buyerEmailProvided"] is True
        assert isinstance(receipt["confirmationEmailSent"], bool)
        assert str(receipt["receiptUrl"]).startswith("/r/")
        receipt_token = str(receipt["receiptUrl"]).split("/")[4]
        resource_tracker.track_order(owner, order_id)

        # The owner sees the public order with a NEW status.
        listed = _poll_until(
            owner,
            _LIST_ORDERS_BY_CAMPAIGN,
            {"campaignId": stack.campaign_id},
            lambda d: any(order["orderId"] == order_id for order in d.get("listOrdersByCampaign")["orders"]),
        )["listOrdersByCampaign"]
        row = next(order for order in listed["orders"] if order["orderId"] == order_id)
        assert row["status"] == "NEW"

        # The buyer's receipt, served by the receipt token alone.
        view = expect_data(
            api_key.execute(
                _PUBLIC_GET_RECEIPT,
                {"campaignId": _bare_id(stack.campaign_id), "orderSuffix": parts[2], "receiptToken": receipt_token},
            ),
            "publicGetOrderReceipt",
        )
        assert view["orderId"] == order_id
        assert view["sellerName"] == stack.pub_profile_name
        assert view["status"] == "NEW"
        assert view["buyerFirstName"] == "Ivy"
        assert view["buyerLastName"] == "Buyer"
        assert view["paymentMethodName"] == "Cash"
        assert view["totalAmountCents"] == stack.pub_product_price_cents * 2
        # The buyer already supplied their own contact details; the view must
        # not echo them, and it must never echo the receipt token.
        raw_view = json.dumps(view)
        assert receipt_token not in raw_view
        assert buyer_email not in raw_view
        assert "5551234567" not in raw_view
        assert "+15551234567" not in raw_view

        # The receipt token is not selectable through the authenticated API.
        probe = owner.execute(_PROBE_ORDER_RECEIPT_TOKEN, {"orderId": order_id})
        assert probe.errors
        assert any(
            "receipttoken" in message.lower() or "cannot query field" in message.lower()
            for message in probe.error_messages
        )

        # The seller confirms the order; the buyer receipt follows; the
        # transition is one-way.
        confirmed = expect_data(
            owner.execute(_UPDATE_ORDER, {"input": {"orderId": order_id, "status": "CONFIRMED"}}),
            "updateOrder",
        )
        assert confirmed["status"] == "CONFIRMED"
        confirmed_view = expect_data(
            api_key.execute(
                _PUBLIC_GET_RECEIPT,
                {"campaignId": _bare_id(stack.campaign_id), "orderSuffix": parts[2], "receiptToken": receipt_token},
            ),
            "publicGetOrderReceipt",
        )
        assert confirmed_view["status"] == "CONFIRMED"
        again = owner.execute(_UPDATE_ORDER, {"input": {"orderId": order_id, "status": "CONFIRMED"}})
        expect_denied(again, ["INVALID_INPUT"])

    @pytest.mark.live_api
    @security_contract("SEC-PUBLIC-ORDERS")
    def test_authenticated_orders_stay_out_of_the_public_surface(
        self, payment_public_stack: _PaymentPublicStack, resource_tracker: Any
    ) -> None:
        stack = payment_public_stack
        owner = stack.owner
        suffix = _unique_suffix()

        before = expect_data(
            owner.execute(_GET_PUBLIC_SETTINGS, {"campaignId": stack.campaign_id}),
            "getCampaignPublicOrderSettings",
        )["publicOrderCount"]
        created = expect_data(
            owner.execute(
                _CREATE_ORDER,
                {
                    "input": {
                        "profileId": stack.pub_profile_id,
                        "campaignId": stack.campaign_id,
                        "customerName": f"Authenticated Buyer {suffix}",
                        "orderDate": _order_date(),
                        "paymentMethod": "Cash",
                        "lineItems": [{"productId": stack.pub_product_id, "quantity": 1}],
                    }
                },
            ),
            "createOrder",
        )
        auth_order_id = str(created["orderId"])
        resource_tracker.track_order(owner, auth_order_id)
        # An authenticated order carries no public status.
        assert created["status"] is None
        # And it never touches the public counter.
        after = expect_data(
            owner.execute(_GET_PUBLIC_SETTINGS, {"campaignId": stack.campaign_id}),
            "getCampaignPublicOrderSettings",
        )["publicOrderCount"]
        assert after == before
        # The public status transition is rejected on it.
        result = owner.execute(_UPDATE_ORDER, {"input": {"orderId": auth_order_id, "status": "CONFIRMED"}})
        expect_denied(result, ["INVALID_INPUT"])

    @pytest.mark.live_api
    @security_contract("SEC-PUBLIC-ORDERS")
    def test_public_order_input_bounds_are_enforced(
        self, payment_public_stack: _PaymentPublicStack, live_clients: dict[str, LiveGraphQLClient]
    ) -> None:
        stack = payment_public_stack
        api_key = live_clients["api_key"]
        base: dict[str, Any] = {
            "campaignId": _bare_id(stack.campaign_id),
            "token": stack.share_token,
            "acknowledgementsAccepted": True,
            "firstName": "Ivy",
            "lastName": "Buyer",
            "phone": "5551234567",
            "paymentMethod": "Cash",
            "lineItems": [{"productId": stack.pub_product_id, "quantity": 1}],
        }
        no_contact = dict(base)
        del no_contact["phone"]
        cases: list[tuple[dict[str, Any], re.Pattern[str]]] = [
            (
                dict(base, lineItems=[{"productId": "no-such-product", "quantity": 1}]),
                re.compile("product", re.IGNORECASE),
            ),
            (no_contact, re.compile("phone number or a complete address", re.IGNORECASE)),
            (dict(base, phone="12345"), re.compile("phone", re.IGNORECASE)),
            (dict(base, acknowledgementsAccepted=False), re.compile("terms must be accepted", re.IGNORECASE)),
            (dict(base, lineItems=[]), re.compile("at least one line item", re.IGNORECASE)),
            (
                dict(base, lineItems=[{"productId": stack.pub_product_id, "quantity": 1}] * 21),
                re.compile("at most 20 line items", re.IGNORECASE),
            ),
            (
                dict(base, lineItems=[{"productId": stack.pub_product_id, "quantity": 1000}]),
                re.compile("between 1 and 999", re.IGNORECASE),
            ),
            (dict(base, notes="x" * 501), re.compile("notes must be at most 500", re.IGNORECASE)),
            (dict(base, firstName="   "), re.compile("first name is required", re.IGNORECASE)),
            (dict(base, email="buyer@nodot"), re.compile("email address is not valid", re.IGNORECASE)),
            # The not-allowlisted and the no-longer-exist rejections share one
            # message, so iterating the mutation cannot enumerate the seller's
            # stored method names.
            (dict(base, paymentMethod="NotOnThisAccount"), _METHOD_UNAVAILABLE),
        ]
        for payload, pattern in cases:
            result = api_key.execute(_PUBLIC_CREATE_ORDER, {"input": payload})
            expect_denied(result, ["INVALID_INPUT"])
            assert any(pattern.search(message) for message in result.error_messages), (
                f"case {payload!r}: {result.error_messages!r}"
            )

    @pytest.mark.live_api
    @security_contract("SEC-PUBLIC-ORDERS")
    def test_bad_and_foreign_tokens_are_indistinguishable(
        self, payment_public_stack: _PaymentPublicStack, live_clients: dict[str, LiveGraphQLClient]
    ) -> None:
        stack = payment_public_stack
        api_key = live_clients["api_key"]
        base: dict[str, Any] = {
            "campaignId": _bare_id(stack.campaign_id),
            "token": stack.share_token,
            "acknowledgementsAccepted": True,
            "firstName": "Ivy",
            "lastName": "Buyer",
            "paymentMethod": "Cash",
            "lineItems": [{"productId": stack.pub_product_id, "quantity": 1}],
        }

        # A bad token is the same NOT_FOUND as any other refusal.
        result = api_key.execute(_PUBLIC_CREATE_ORDER, {"input": dict(base, token="deadbeef" * 4)})
        expect_denied(result, ["NOT_FOUND"])
        assert any(_CREATE_UNAVAILABLE.search(message) for message in result.error_messages)

        # A foreign token cannot be steered onto the campaign: the campaign is
        # the anchor, so another campaign's token is just as dead here.
        enabled = expect_data(
            stack.owner.execute(
                _UPDATE_PUBLIC_SETTINGS,
                {
                    "input": {
                        "campaignId": stack.never_campaign_id,
                        "enabled": True,
                        "allowedPaymentMethods": ["Cash"],
                        "acknowledgementsAccepted": True,
                    }
                },
            ),
            "updateCampaignPublicOrderSettings",
        )
        foreign_token = str(enabled["shareToken"])
        result = api_key.execute(_PUBLIC_CREATE_ORDER, {"input": dict(base, token=foreign_token)})
        expect_denied(result, ["NOT_FOUND"])
        assert any(_CREATE_UNAVAILABLE.search(message) for message in result.error_messages)

    @pytest.mark.live_api
    @security_contract("SEC-PUBLIC-ORDERS")
    def test_api_key_cannot_reach_cognito_fields(
        self, payment_public_stack: _PaymentPublicStack, live_clients: dict[str, LiveGraphQLClient]
    ) -> None:
        stack = payment_public_stack
        api_key = live_clients["api_key"]
        # The API-key mode cannot reach the Cognito-default profile field.
        result = api_key.execute(_GET_PROFILE, {"profileId": stack.pub_profile_id})
        expect_denied(result, ["UNAUTHORIZED"])
        # Nor the campaign read.
        result = api_key.execute(_GET_CAMPAIGN, {"campaignId": stack.campaign_id})
        expect_denied(result, ["UNAUTHORIZED"])
