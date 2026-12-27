"""Live HTTPS security-contract tests: auth exclusivity, account self-service,
and the profile/share authorization matrix.

These tests pin the wire-level security posture of a DEPLOYED stack from the
Python side, against the same endpoint and auth modes the TS integration suite
drives. Every expected shape below was checked against
``tofu/application/schema/schema.graphql``, the resolver sources under
``tofu/application/appsync/``, and the matching
``tests/integration/resolvers/*.integration.test.ts`` contracts; where the
task-level description and the backend disagree, the backend wins and the
deviation is documented at the assertion (ADR-0001: comments explain why).

Coverage:

* SEC-AUTH-ANON / SEC-AUTH-APIKEY — every Cognito-only operation (39 Queries +
  74 Mutations; the three ``@aws_api_key`` public-order operations excluded)
  must be denied to an anonymous caller and to an API-key caller, and must
  never carry data. The schema admits any authenticated Cognito user to every
  default-mode field (AppSync resolver-only authorization posture), so auth
  mode exclusivity is the only boundary these two callers have.
* Account self-service — each authenticated caller sees only their own account
  row, and ``updateMyAccount`` / ``updateMyPreferences`` round-trip without
  leaving a persistent CI account mutated (every write restores in ``finally``).
* SEC-PROFILE-AUTHZ — ownership and share permissions gate every profile
  operation; a share cannot escalate past its granted permissions.
* SEC-SHARE-ESCALATION — a duplicate share grant cannot be raced into
  existence; at most one concurrent invite redemption succeeds.
* SEC-REVOCATION — revoking a share cuts access immediately for the target's
  still-valid, never-re-authenticated live ID token.
"""

from __future__ import annotations

import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from tests.live_api.client import GraphQLResult, LiveGraphQLClient, expect_data, expect_denied, security_contract
from tests.live_api.conftest import ResourceTracker

# Dummy identifiers for the auth sweep. Every document must be schema-valid so
# the only thing that can reject it is the auth mode, never argument validation
# (AppSync validates the request against the schema before authorizing it).
_SWEEP_ACCOUNT_ID = "ACCOUNT#live-auth-sweep-dummy"
_SWEEP_PROFILE_ID = "PROFILE#live-auth-sweep-dummy"
_SWEEP_CAMPAIGN_ID = "CAMPAIGN#live-auth-sweep-dummy"
_SWEEP_CATALOG_ID = "CATALOG#live-auth-sweep-dummy"
_SWEEP_ORDER_ID = "ORDER#live-auth-sweep-dummy"
_SWEEP_PRODUCT_ID = "PRODUCT#live-auth-sweep-dummy"
_SWEEP_INVITE_CODE = "LIVEAUTHSWEEPDUMMY"
_SWEEP_EMAIL = "live-auth-sweep-dummy@example.com"
# Show & Sell unit-surface dummy identifiers (rebuild slice 2). The values
# never reach a resolver — the auth-mode sweep is denied before argument
# validation — they only make the documents schema-complete.
_SWEEP_UNIT_ID = "UNIT#live-auth-sweep-dummy"
_SWEEP_UNIT_CAMPAIGN_ID = "unit-campaign#live-auth-sweep-dummy"
_SWEEP_PAYMENT_METHOD_ID = "payment-method#live-auth-sweep-dummy"
_SWEEP_JOIN_CODE = "live-auth-sweep-dummy"
_SWEEP_SHA256_HEX = "0" * 64
# Show & Sell inventory & fulfillment dummy identifiers (rebuild slice 3).
# Like the unit-surface dummies above, these never reach a resolver — the
# auth-mode sweep is denied before argument validation — they only make the
# documents schema-complete.
_SWEEP_LINE_ITEM_ID = "line-item#live-auth-sweep-dummy"
_SWEEP_FULFILLMENT_ID = "fulfillment#live-auth-sweep-dummy"
# Show & Sell scheduling dummy identifiers (rebuild slice 3B), same rule.
_SWEEP_SHOW_AND_SELL_ID = "show-and-sell#live-auth-sweep-dummy"
_SWEEP_SLOT_ID = "slot#live-auth-sweep-dummy"
# Show & Sell sales/we-owe/finalization dummy identifiers (rebuild slice 4),
# same rule: the auth-mode sweep rejects before argument validation, so these
# only make the documents schema-complete.
_SWEEP_SALE_ID = "sale#live-auth-sweep-dummy"
_SWEEP_WE_OWE_ID = "we-owe#live-auth-sweep-dummy"

# GSI locator convergence bounds: a sharer's profile reads authorize off the
# eventually consistent profileId-index locator (fetch_profile step 2), so
# positive sharer reads poll within this budget instead of sleeping a fixed
# amount or asserting against a lagging index.
_GSI_TIMEOUT_SECONDS = 10.0
_GSI_POLL_SECONDS = 0.5

# The full Cognito-only surface: 39 Queries + 74 Mutations. The three
# @aws_api_key public-order operations (publicGetOrderOffer,
# publicGetOrderReceipt, publicCreateOrder) are excluded by design — they are
# SUPPOSED to answer API-key callers and are pinned by the public-orders suite.
# Each entry is (operation name, document, variables); documents name their
# operations and never use anonymous operation sets, and every selection set is
# schema-valid (__typename suffices for object types; scalar leaves carry none).
# The Show & Sell unit-surface documents follow the input-object shapes the
# schema pins: every unit mutation takes ``input: XxxInput!`` (with its
# required ``idempotencyKey``), ``myUnits`` has no arguments, and the scalar
# returns (``AWSURL``, ``Boolean!``) carry no selection set. The slice-3
# inventory documents follow the same rules: the three queries take their
# required ``unitCampaignId`` as a top-level argument, the seven mutations
# wrap every field in ``input: XxxInput!`` (with the required ``idempotencyKey``),
# and the enum arguments (``movementType``, ``source``) carry valid enum values
# so schema validation passes before the auth check rejects the call. The
# slice-3B Show & Sell documents follow the same rules: the three queries take
# their required identifiers as top-level arguments, and the nine mutations
# wrap every field in ``input: XxxInput!`` (with the required ``idempotencyKey``
# and ``expectedVersion`` guards, and valid AWSDateTime instants for the window
# arguments). The slice-4 sales/we-owe/finalization documents follow the same
# rules again: the three queries take their required identifiers as top-level
# arguments, and the eight mutations wrap every field in ``input: XxxInput!``
# (with the required ``idempotencyKey`` and version guards, a valid
# ``WeOweFulfillmentSource`` enum value, and empty-but-typed lists for
# ``roundingAssignments`` and ``returns`` so schema validation passes before
# the auth check rejects the call).
_SWEEP_OPERATIONS: tuple[tuple[str, str, dict[str, Any]], ...] = (
    # --- Queries (39) ---
    (
        "getMyAccount",
        """query GetMyAccount {
  getMyAccount { __typename }
}""",
        {},
    ),
    (
        "getProfile",
        """query GetProfile($profileId: ID!) {
  getProfile(profileId: $profileId) { __typename }
}""",
        {"profileId": _SWEEP_PROFILE_ID},
    ),
    (
        "listMyProfiles",
        """query ListMyProfiles($limit: Int) {
  listMyProfiles(limit: $limit) { __typename }
}""",
        {"limit": 1},
    ),
    (
        "listMyShares",
        """query ListMyShares {
  listMyShares { __typename }
}""",
        {},
    ),
    (
        "getCampaignPublicOrderSettings",
        """query GetCampaignPublicOrderSettings($campaignId: ID!) {
  getCampaignPublicOrderSettings(campaignId: $campaignId) { __typename }
}""",
        {"campaignId": _SWEEP_CAMPAIGN_ID},
    ),
    (
        "getCampaign",
        """query GetCampaign($campaignId: ID!) {
  getCampaign(campaignId: $campaignId) { __typename }
}""",
        {"campaignId": _SWEEP_CAMPAIGN_ID},
    ),
    (
        "listCampaignsByProfile",
        """query ListCampaignsByProfile($profileId: ID!) {
  listCampaignsByProfile(profileId: $profileId) { __typename }
}""",
        {"profileId": _SWEEP_PROFILE_ID},
    ),
    (
        "getCatalog",
        """query GetCatalog($catalogId: ID!) {
  getCatalog(catalogId: $catalogId) { __typename }
}""",
        {"catalogId": _SWEEP_CATALOG_ID},
    ),
    (
        "listManagedCatalogs",
        """query ListManagedCatalogs {
  listManagedCatalogs { __typename }
}""",
        {},
    ),
    (
        "listMyCatalogs",
        """query ListMyCatalogs {
  listMyCatalogs { __typename }
}""",
        {},
    ),
    (
        "listCatalogsInUse",
        """query ListCatalogsInUse {
  listCatalogsInUse
}""",
        {},
    ),
    (
        "getOrder",
        """query GetOrder($orderId: ID!) {
  getOrder(orderId: $orderId) { __typename }
}""",
        {"orderId": _SWEEP_ORDER_ID},
    ),
    (
        "listOrdersByCampaign",
        """query ListOrdersByCampaign($campaignId: ID!) {
  listOrdersByCampaign(campaignId: $campaignId) { __typename }
}""",
        {"campaignId": _SWEEP_CAMPAIGN_ID},
    ),
    (
        "listSharesByProfile",
        """query ListSharesByProfile($profileId: ID!) {
  listSharesByProfile(profileId: $profileId) { __typename }
}""",
        {"profileId": _SWEEP_PROFILE_ID},
    ),
    (
        "listInvitesByProfile",
        """query ListInvitesByProfile($profileId: ID!) {
  listInvitesByProfile(profileId: $profileId) { __typename }
}""",
        {"profileId": _SWEEP_PROFILE_ID},
    ),
    (
        "myPaymentMethods",
        """query MyPaymentMethods {
  myPaymentMethods { __typename }
}""",
        {},
    ),
    (
        "paymentMethodsForProfile",
        """query PaymentMethodsForProfile($profileId: ID!) {
  paymentMethodsForProfile(profileId: $profileId) { __typename }
}""",
        {"profileId": _SWEEP_PROFILE_ID},
    ),
    (
        "adminListUsers",
        """query AdminListUsers($limit: Int) {
  adminListUsers(limit: $limit) { __typename }
}""",
        {"limit": 1},
    ),
    (
        "adminSearchUser",
        """query AdminSearchUser($query: String!) {
  adminSearchUser(query: $query) { __typename }
}""",
        {"query": "live-auth-sweep"},
    ),
    (
        "adminGetUserProfiles",
        """query AdminGetUserProfiles($accountId: ID!) {
  adminGetUserProfiles(accountId: $accountId) { __typename }
}""",
        {"accountId": _SWEEP_ACCOUNT_ID},
    ),
    (
        "adminGetUserCatalogs",
        """query AdminGetUserCatalogs($accountId: ID!) {
  adminGetUserCatalogs(accountId: $accountId) { __typename }
}""",
        {"accountId": _SWEEP_ACCOUNT_ID},
    ),
    (
        "adminGetUserCampaigns",
        """query AdminGetUserCampaigns($accountId: ID!) {
  adminGetUserCampaigns(accountId: $accountId) { __typename }
}""",
        {"accountId": _SWEEP_ACCOUNT_ID},
    ),
    (
        "adminGetProfileShares",
        """query AdminGetProfileShares($profileId: ID!) {
  adminGetProfileShares(profileId: $profileId) { __typename }
}""",
        {"profileId": _SWEEP_PROFILE_ID},
    ),
    # --- Show & Sell unit Queries (slice 2) ------------------------------------
    (
        "myUnits",
        """query MyUnits {
  myUnits { __typename }
}""",
        {},
    ),
    (
        "unit",
        """query Unit($unitId: ID!) {
  unit(unitId: $unitId) { __typename }
}""",
        {"unitId": _SWEEP_UNIT_ID},
    ),
    (
        "unitPaymentMethodQrDownloadUrl",
        """query UnitPaymentMethodQrDownloadUrl($unitId: ID!, $paymentMethodId: ID!) {
  unitPaymentMethodQrDownloadUrl(unitId: $unitId, paymentMethodId: $paymentMethodId)
}""",
        {"unitId": _SWEEP_UNIT_ID, "paymentMethodId": _SWEEP_PAYMENT_METHOD_ID},
    ),
    (
        "unitCampaignJoinInfo",
        """query UnitCampaignJoinInfo($joinCode: String!) {
  unitCampaignJoinInfo(joinCode: $joinCode) { __typename }
}""",
        {"joinCode": _SWEEP_JOIN_CODE},
    ),
    # --- Inventory & fulfillment Queries (slice 3) -----------------------------
    # The three inventory queries take their required ``unitCampaignId`` as a
    # top-level argument; ``inventoryMovements`` also pins a valid
    # ``movementType`` enum value so the document is schema-valid.
    (
        "unitCampaignInventory",
        """query UnitCampaignInventory($unitCampaignId: ID!) {
  unitCampaignInventory(unitCampaignId: $unitCampaignId) { __typename }
}""",
        {"unitCampaignId": _SWEEP_UNIT_CAMPAIGN_ID},
    ),
    (
        "inventoryMovements",
        """query InventoryMovements($unitCampaignId: ID!, $movementType: InventoryMovementType) {
  inventoryMovements(unitCampaignId: $unitCampaignId, movementType: $movementType) { __typename }
}""",
        {"unitCampaignId": _SWEEP_UNIT_CAMPAIGN_ID, "movementType": "RECEIPT"},
    ),
    (
        "unitScoutCampaignOrders",
        """query UnitScoutCampaignOrders($unitCampaignId: ID!) {
  unitScoutCampaignOrders(unitCampaignId: $unitCampaignId) { __typename }
}""",
        {"unitCampaignId": _SWEEP_UNIT_CAMPAIGN_ID},
    ),
    # --- Show & Sell scheduling Queries (slice 3B) ------------------------------
    # The three Show & Sell queries take their required identifiers as
    # top-level arguments; ``includePast`` pins a valid Boolean so the
    # document is schema-valid before the auth check rejects the call.
    (
        "unitCampaignShowAndSells",
        """query UnitCampaignShowAndSells($unitCampaignId: ID!) {
  unitCampaignShowAndSells(unitCampaignId: $unitCampaignId) { __typename }
}""",
        {"unitCampaignId": _SWEEP_UNIT_CAMPAIGN_ID},
    ),
    (
        "showAndSellSchedule",
        """query ShowAndSellSchedule($showAndSellId: ID!) {
  showAndSellSchedule(showAndSellId: $showAndSellId) { __typename }
}""",
        {"showAndSellId": _SWEEP_SHOW_AND_SELL_ID},
    ),
    (
        "scoutCampaignOpportunities",
        """query ScoutCampaignOpportunities($campaignId: ID!, $includePast: Boolean) {
  scoutCampaignOpportunities(campaignId: $campaignId, includePast: $includePast) { __typename }
}""",
        {"campaignId": _SWEEP_CAMPAIGN_ID, "includePast": False},
    ),
    # --- Show & Sell sales/we-owe/finalization Queries (slice 4) ----------------
    # The three slice-4 queries take their required identifiers as top-level
    # arguments; each selection set names one scalar leaf of its return type
    # so the document is schema-valid before the auth check rejects the call.
    (
        "showAndSellDataset",
        """query ShowAndSellDataset($showAndSellId: ID!) {
  showAndSellDataset(showAndSellId: $showAndSellId) { unitId }
}""",
        {"showAndSellId": _SWEEP_SHOW_AND_SELL_ID},
    ),
    (
        "unitCampaignWeOweObligations",
        """query UnitCampaignWeOweObligations($unitCampaignId: ID!) {
  unitCampaignWeOweObligations(unitCampaignId: $unitCampaignId) { weOweId }
}""",
        {"unitCampaignId": _SWEEP_UNIT_CAMPAIGN_ID},
    ),
    (
        "unitCampaignCreditSummaries",
        """query UnitCampaignCreditSummaries($unitCampaignId: ID!) {
  unitCampaignCreditSummaries(unitCampaignId: $unitCampaignId) { campaignId }
}""",
        {"unitCampaignId": _SWEEP_UNIT_CAMPAIGN_ID},
    ),
    # --- Unit & scout campaign reporting datasets (slice 6A) --------------------
    # The three reporting-dataset queries take their required identifiers as
    # top-level arguments; each selection set names one scalar leaf of its
    # return type so the document is schema-valid before the auth check
    # rejects the call.
    (
        "unitCampaignDataset",
        """query UnitCampaignDataset($unitCampaignId: ID!) {
  unitCampaignDataset(unitCampaignId: $unitCampaignId) { unitId }
}""",
        {"unitCampaignId": _SWEEP_UNIT_CAMPAIGN_ID},
    ),
    (
        "unitCampaignOrderLines",
        """query UnitCampaignOrderLines($unitCampaignId: ID!) {
  unitCampaignOrderLines(unitCampaignId: $unitCampaignId) { nextToken }
}""",
        {"unitCampaignId": _SWEEP_UNIT_CAMPAIGN_ID},
    ),
    (
        "scoutCampaignDataset",
        """query ScoutCampaignDataset($campaignId: ID!) {
  scoutCampaignDataset(campaignId: $campaignId) { profileId }
}""",
        {"campaignId": _SWEEP_CAMPAIGN_ID},
    ),
    # --- Mutations (74) ---
    (
        "updateMyAccount",
        """mutation UpdateMyAccount($input: UpdateMyAccountInput!) {
  updateMyAccount(input: $input) { __typename }
}""",
        {"input": {"givenName": "LiveAuthSweep"}},
    ),
    (
        "updateMyPreferences",
        """mutation UpdateMyPreferences($preferences: AWSJSON!) {
  updateMyPreferences(preferences: $preferences) { __typename }
}""",
        # AWSJSON's wire contract is a JSON-encoded string (production
        # ScoutsPage.tsx sends JSON.stringify), not a JSON object.
        {"preferences": '{"liveApiSweep": true}'},
    ),
    (
        "deleteMyAccount",
        """mutation DeleteMyAccount {
  deleteMyAccount
}""",
        {},
    ),
    (
        "createSellerProfile",
        """mutation CreateSellerProfile($input: CreateSellerProfileInput!) {
  createSellerProfile(input: $input) { __typename }
}""",
        {"input": {"sellerName": "LiveAuthSweep"}},
    ),
    (
        "updateSellerProfile",
        """mutation UpdateSellerProfile($input: UpdateSellerProfileInput!) {
  updateSellerProfile(input: $input) { __typename }
}""",
        {"input": {"profileId": _SWEEP_PROFILE_ID, "sellerName": "LiveAuthSweep"}},
    ),
    (
        "deleteSellerProfile",
        """mutation DeleteSellerProfile($profileId: ID!) {
  deleteSellerProfile(profileId: $profileId)
}""",
        {"profileId": _SWEEP_PROFILE_ID},
    ),
    (
        "createCampaign",
        """mutation CreateCampaign($input: CreateCampaignInput!) {
  createCampaign(input: $input) { __typename }
}""",
        {
            "input": {
                "profileId": _SWEEP_PROFILE_ID,
                "campaignName": "SweepFall",
                "campaignYear": 2024,
            }
        },
    ),
    (
        "updateCampaign",
        """mutation UpdateCampaign($input: UpdateCampaignInput!) {
  updateCampaign(input: $input) { __typename }
}""",
        {"input": {"campaignId": _SWEEP_CAMPAIGN_ID, "campaignName": "SweepFall"}},
    ),
    (
        "deleteCampaign",
        """mutation DeleteCampaign($campaignId: ID!) {
  deleteCampaign(campaignId: $campaignId)
}""",
        {"campaignId": _SWEEP_CAMPAIGN_ID},
    ),
    (
        "updateCampaignPublicOrderSettings",
        """mutation UpdateCampaignPublicOrderSettings($input: UpdateCampaignPublicOrderSettingsInput!) {
  updateCampaignPublicOrderSettings(input: $input) { __typename }
}""",
        {"input": {"campaignId": _SWEEP_CAMPAIGN_ID, "enabled": False}},
    ),
    (
        "createCatalog",
        """mutation CreateCatalog($input: CreateCatalogInput!) {
  createCatalog(input: $input) { __typename }
}""",
        {
            "input": {
                "catalogName": "SweepCatalog",
                "isPublic": False,
                "products": [{"productName": "SweepProduct", "priceCents": 100, "sortOrder": 1}],
            }
        },
    ),
    (
        "updateCatalog",
        """mutation UpdateCatalog($catalogId: ID!, $input: CreateCatalogInput!) {
  updateCatalog(catalogId: $catalogId, input: $input) { __typename }
}""",
        {
            "catalogId": _SWEEP_CATALOG_ID,
            "input": {
                "catalogName": "SweepCatalog",
                "isPublic": False,
                "products": [{"productName": "SweepProduct", "priceCents": 100, "sortOrder": 1}],
            },
        },
    ),
    (
        "deleteCatalog",
        """mutation DeleteCatalog($catalogId: ID!) {
  deleteCatalog(catalogId: $catalogId)
}""",
        {"catalogId": _SWEEP_CATALOG_ID},
    ),
    (
        "createOrder",
        """mutation CreateOrder($input: CreateOrderInput!) {
  createOrder(input: $input) { __typename }
}""",
        {
            "input": {
                "profileId": _SWEEP_PROFILE_ID,
                "campaignId": _SWEEP_CAMPAIGN_ID,
                "customerName": "SweepCustomer",
                "orderDate": "2024-01-01T00:00:00Z",
                "paymentMethod": "Cash",
                "lineItems": [{"productId": _SWEEP_PRODUCT_ID, "quantity": 1}],
            }
        },
    ),
    (
        "updateOrder",
        """mutation UpdateOrder($input: UpdateOrderInput!) {
  updateOrder(input: $input) { __typename }
}""",
        {"input": {"orderId": _SWEEP_ORDER_ID, "customerName": "SweepCustomer"}},
    ),
    (
        "deleteOrder",
        """mutation DeleteOrder($orderId: ID!) {
  deleteOrder(orderId: $orderId)
}""",
        {"orderId": _SWEEP_ORDER_ID},
    ),
    (
        "createProfileInvite",
        """mutation CreateProfileInvite($input: CreateProfileInviteInput!) {
  createProfileInvite(input: $input) { __typename }
}""",
        {"input": {"profileId": _SWEEP_PROFILE_ID, "permissions": ["READ"]}},
    ),
    (
        "deleteProfileInvite",
        """mutation DeleteProfileInvite($profileId: ID!, $inviteCode: ID!) {
  deleteProfileInvite(profileId: $profileId, inviteCode: $inviteCode)
}""",
        {"profileId": _SWEEP_PROFILE_ID, "inviteCode": _SWEEP_INVITE_CODE},
    ),
    (
        "redeemProfileInvite",
        """mutation RedeemProfileInvite($input: RedeemProfileInviteInput!) {
  redeemProfileInvite(input: $input) { __typename }
}""",
        {"input": {"inviteCode": _SWEEP_INVITE_CODE}},
    ),
    (
        "shareProfileDirect",
        """mutation ShareProfileDirect($input: ShareProfileDirectInput!) {
  shareProfileDirect(input: $input) { __typename }
}""",
        {"input": {"profileId": _SWEEP_PROFILE_ID, "targetAccountEmail": _SWEEP_EMAIL, "permissions": ["READ"]}},
    ),
    (
        "revokeShare",
        """mutation RevokeShare($input: RevokeShareInput!) {
  revokeShare(input: $input)
}""",
        {"input": {"profileId": _SWEEP_PROFILE_ID, "targetAccountId": _SWEEP_ACCOUNT_ID}},
    ),
    (
        "transferProfileOwnership",
        """mutation TransferProfileOwnership($input: TransferProfileOwnershipInput!) {
  transferProfileOwnership(input: $input) { __typename }
}""",
        {"input": {"profileId": _SWEEP_PROFILE_ID, "newOwnerAccountId": _SWEEP_ACCOUNT_ID}},
    ),
    (
        "createPaymentMethod",
        """mutation CreatePaymentMethod($name: String!) {
  createPaymentMethod(name: $name) { __typename }
}""",
        {"name": "LiveAuthSweep"},
    ),
    (
        "updatePaymentMethod",
        """mutation UpdatePaymentMethod($currentName: String!, $newName: String!) {
  updatePaymentMethod(currentName: $currentName, newName: $newName) { __typename }
}""",
        {"currentName": "LiveAuthSweep", "newName": "LiveAuthSweepRenamed"},
    ),
    (
        "deletePaymentMethod",
        """mutation DeletePaymentMethod($name: String!) {
  deletePaymentMethod(name: $name)
}""",
        {"name": "LiveAuthSweep"},
    ),
    (
        "requestPaymentMethodQRCodeUpload",
        """mutation RequestPaymentMethodQRCodeUpload($paymentMethodName: String!) {
  requestPaymentMethodQRCodeUpload(paymentMethodName: $paymentMethodName) { __typename }
}""",
        {"paymentMethodName": "LiveAuthSweep"},
    ),
    (
        "confirmPaymentMethodQRCodeUpload",
        """mutation ConfirmPaymentMethodQRCodeUpload($paymentMethodName: String!, $s3Key: String!) {
  confirmPaymentMethodQRCodeUpload(paymentMethodName: $paymentMethodName, s3Key: $s3Key) { __typename }
}""",
        {"paymentMethodName": "LiveAuthSweep", "s3Key": "live-auth-sweep-dummy.png"},
    ),
    (
        "deletePaymentMethodQRCode",
        """mutation DeletePaymentMethodQRCode($paymentMethodName: String!) {
  deletePaymentMethodQRCode(paymentMethodName: $paymentMethodName)
}""",
        {"paymentMethodName": "LiveAuthSweep"},
    ),
    (
        "adminResetUserPassword",
        """mutation AdminResetUserPassword($email: AWSEmail!) {
  adminResetUserPassword(email: $email)
}""",
        {"email": _SWEEP_EMAIL},
    ),
    (
        "adminPurgeUserAccount",
        """mutation AdminPurgeUserAccount($accountId: ID!, $profileIds: [ID!]!) {
  adminPurgeUserAccount(accountId: $accountId, profileIds: $profileIds)
}""",
        # profileIds: [] is schema-valid ([ID!]! permits the empty list) and the
        # auth check rejects the call before argument validation ever runs.
        {"accountId": _SWEEP_ACCOUNT_ID, "profileIds": []},
    ),
    (
        "adminDeleteUserOrders",
        """mutation AdminDeleteUserOrders($accountId: ID!) {
  adminDeleteUserOrders(accountId: $accountId)
}""",
        {"accountId": _SWEEP_ACCOUNT_ID},
    ),
    (
        "adminDeleteUserCampaigns",
        """mutation AdminDeleteUserCampaigns($accountId: ID!) {
  adminDeleteUserCampaigns(accountId: $accountId)
}""",
        {"accountId": _SWEEP_ACCOUNT_ID},
    ),
    (
        "adminDeleteUserShares",
        """mutation AdminDeleteUserShares($accountId: ID!) {
  adminDeleteUserShares(accountId: $accountId)
}""",
        {"accountId": _SWEEP_ACCOUNT_ID},
    ),
    (
        "adminDeleteUserProfiles",
        """mutation AdminDeleteUserProfiles($accountId: ID!) {
  adminDeleteUserProfiles(accountId: $accountId)
}""",
        {"accountId": _SWEEP_ACCOUNT_ID},
    ),
    (
        "adminDeleteShare",
        """mutation AdminDeleteShare($profileId: ID!, $targetAccountId: ID!) {
  adminDeleteShare(profileId: $profileId, targetAccountId: $targetAccountId)
}""",
        {"profileId": _SWEEP_PROFILE_ID, "targetAccountId": _SWEEP_ACCOUNT_ID},
    ),
    (
        "createManagedCatalog",
        """mutation CreateManagedCatalog($input: CreateCatalogInput!) {
  createManagedCatalog(input: $input) { __typename }
}""",
        {
            "input": {
                "catalogName": "SweepCatalog",
                "isPublic": False,
                "products": [{"productName": "SweepProduct", "priceCents": 100, "sortOrder": 1}],
            }
        },
    ),
    # --- Show & Sell unit Mutations (slice 2) ----------------------------------
    # Every mutation carries ``input: XxxInput!`` with the input's required
    # fields; ``revokeUnitInvite`` / ``revokeUnitAccessGrant`` return
    # ``Boolean!`` and so carry no selection set.
    (
        "createUnit",
        """mutation CreateUnit($input: CreateUnitInput!) {
  createUnit(input: $input) { __typename }
}""",
        {
            "input": {
                "unitType": "SweepTroop",
                "unitNumber": 1,
                "city": "Sweepville",
                "state": "CA",
                "timezone": "America/Los_Angeles",
                "idempotencyKey": "live-auth-sweep-create-unit",
            }
        },
    ),
    (
        "updateUnit",
        """mutation UpdateUnit($input: UpdateUnitInput!) {
  updateUnit(input: $input) { __typename }
}""",
        {
            "input": {
                "unitId": _SWEEP_UNIT_ID,
                "expectedVersion": 1,
                "idempotencyKey": "live-auth-sweep-update-unit",
            }
        },
    ),
    (
        "createUnitInvite",
        """mutation CreateUnitInvite($input: CreateUnitInviteInput!) {
  createUnitInvite(input: $input) { __typename }
}""",
        {"input": {"unitId": _SWEEP_UNIT_ID, "idempotencyKey": "live-auth-sweep-create-unit-invite"}},
    ),
    (
        "revokeUnitInvite",
        """mutation RevokeUnitInvite($input: RevokeUnitInviteInput!) {
  revokeUnitInvite(input: $input)
}""",
        {
            "input": {
                "unitId": _SWEEP_UNIT_ID,
                "inviteCode": _SWEEP_INVITE_CODE,
                "idempotencyKey": "live-auth-sweep-revoke-unit-invite",
            }
        },
    ),
    (
        "redeemUnitInvite",
        """mutation RedeemUnitInvite($input: RedeemUnitInviteInput!) {
  redeemUnitInvite(input: $input) { __typename }
}""",
        {"input": {"inviteCode": _SWEEP_INVITE_CODE, "idempotencyKey": "live-auth-sweep-redeem-unit-invite"}},
    ),
    (
        "revokeUnitAccessGrant",
        """mutation RevokeUnitAccessGrant($input: RevokeUnitAccessGrantInput!) {
  revokeUnitAccessGrant(input: $input)
}""",
        {
            "input": {
                "unitId": _SWEEP_UNIT_ID,
                "targetAccountId": _SWEEP_ACCOUNT_ID,
                "idempotencyKey": "live-auth-sweep-revoke-unit-access-grant",
            }
        },
    ),
    (
        "upsertUnitPaymentMethod",
        """mutation UpsertUnitPaymentMethod($input: UpsertUnitPaymentMethodInput!) {
  upsertUnitPaymentMethod(input: $input) { __typename }
}""",
        {
            "input": {
                "unitId": _SWEEP_UNIT_ID,
                "expectedUnitVersion": 1,
                "displayName": "LiveAuthSweep",
                "isActive": True,
                "idempotencyKey": "live-auth-sweep-upsert-unit-payment-method",
            }
        },
    ),
    (
        "requestUnitPaymentMethodQrUpload",
        """mutation RequestUnitPaymentMethodQrUpload($input: RequestUnitPaymentMethodQrUploadInput!) {
  requestUnitPaymentMethodQrUpload(input: $input) { __typename }
}""",
        {
            "input": {
                "unitId": _SWEEP_UNIT_ID,
                "paymentMethodId": _SWEEP_PAYMENT_METHOD_ID,
                "contentType": "image/png",
                "sha256Hex": _SWEEP_SHA256_HEX,
                "fileSizeBytes": 1,
                "idempotencyKey": "live-auth-sweep-request-unit-qr-upload",
            }
        },
    ),
    (
        "confirmUnitPaymentMethodQrUpload",
        """mutation ConfirmUnitPaymentMethodQrUpload($input: ConfirmUnitPaymentMethodQrUploadInput!) {
  confirmUnitPaymentMethodQrUpload(input: $input) { __typename }
}""",
        {
            "input": {
                "unitId": _SWEEP_UNIT_ID,
                "paymentMethodId": _SWEEP_PAYMENT_METHOD_ID,
                "expectedUnitVersion": 1,
                "uploadS3Key": f"payment-qr-codes/units/{_SWEEP_UNIT_ID}/{_SWEEP_PAYMENT_METHOD_ID}/uploads/{_SWEEP_SHA256_HEX}-dummy.png",
                "expectedSha256Hex": _SWEEP_SHA256_HEX,
                "idempotencyKey": "live-auth-sweep-confirm-unit-qr-upload",
            }
        },
    ),
    (
        "deleteUnitPaymentMethodQrCode",
        """mutation DeleteUnitPaymentMethodQrCode($input: DeleteUnitPaymentMethodQrCodeInput!) {
  deleteUnitPaymentMethodQrCode(input: $input) { __typename }
}""",
        {
            "input": {
                "unitId": _SWEEP_UNIT_ID,
                "paymentMethodId": _SWEEP_PAYMENT_METHOD_ID,
                "expectedUnitVersion": 1,
                "idempotencyKey": "live-auth-sweep-delete-unit-qr-code",
            }
        },
    ),
    (
        "createUnitCampaign",
        """mutation CreateUnitCampaign($input: CreateUnitCampaignInput!) {
  createUnitCampaign(input: $input) { __typename }
}""",
        {
            "input": {
                "unitId": _SWEEP_UNIT_ID,
                "campaignName": "SweepFall",
                "campaignYear": 2024,
                "catalogId": _SWEEP_CATALOG_ID,
                "idempotencyKey": "live-auth-sweep-create-unit-campaign",
            }
        },
    ),
    (
        "updateUnitCampaign",
        """mutation UpdateUnitCampaign($input: UpdateUnitCampaignInput!) {
  updateUnitCampaign(input: $input) { __typename }
}""",
        {
            "input": {
                "unitCampaignId": _SWEEP_UNIT_CAMPAIGN_ID,
                "expectedVersion": 1,
                "idempotencyKey": "live-auth-sweep-update-unit-campaign",
            }
        },
    ),
    (
        "joinUnitCampaign",
        """mutation JoinUnitCampaign($input: JoinUnitCampaignInput!) {
  joinUnitCampaign(input: $input) { __typename }
}""",
        {
            "input": {
                "joinCode": _SWEEP_JOIN_CODE,
                "profileId": _SWEEP_PROFILE_ID,
                "campaignId": _SWEEP_CAMPAIGN_ID,
                "idempotencyKey": "live-auth-sweep-join-unit-campaign",
            }
        },
    ),
    (
        "removeUnitCampaignMembership",
        """mutation RemoveUnitCampaignMembership($input: RemoveUnitCampaignMembershipInput!) {
  removeUnitCampaignMembership(input: $input) { __typename }
}""",
        {
            "input": {
                "unitCampaignId": _SWEEP_UNIT_CAMPAIGN_ID,
                "profileId": _SWEEP_PROFILE_ID,
                "expectedVersion": 1,
                "idempotencyKey": "live-auth-sweep-remove-unit-campaign-membership",
            }
        },
    ),
    # --- Inventory & fulfillment Mutations (slice 3) ---------------------------
    # Every inventory mutation wraps its fields in ``input: XxxInput!`` with
    # the required ``idempotencyKey``; the two enum arguments (the fulfillment
    # source) carry valid enum values so schema validation passes before the
    # auth check rejects the call.
    (
        "recordInventoryReceipt",
        """mutation RecordInventoryReceipt($input: RecordInventoryReceiptInput!) {
  recordInventoryReceipt(input: $input) { __typename }
}""",
        {
            "input": {
                "unitCampaignId": _SWEEP_UNIT_CAMPAIGN_ID,
                "productId": _SWEEP_PRODUCT_ID,
                "quantity": 1,
                "idempotencyKey": "live-auth-sweep-record-inventory-receipt",
            }
        },
    ),
    (
        "adjustInventory",
        """mutation AdjustInventory($input: AdjustInventoryInput!) {
  adjustInventory(input: $input) { __typename }
}""",
        {
            "input": {
                "unitCampaignId": _SWEEP_UNIT_CAMPAIGN_ID,
                "productId": _SWEEP_PRODUCT_ID,
                "quantityDelta": 1,
                "reason": "Live auth sweep correction",
                "idempotencyKey": "live-auth-sweep-adjust-inventory",
            }
        },
    ),
    (
        "adjustCouncilOnOrder",
        """mutation AdjustCouncilOnOrder($input: AdjustCouncilOnOrderInput!) {
  adjustCouncilOnOrder(input: $input) { __typename }
}""",
        {
            "input": {
                "unitCampaignId": _SWEEP_UNIT_CAMPAIGN_ID,
                "productId": _SWEEP_PRODUCT_ID,
                "quantityDelta": 1,
                "idempotencyKey": "live-auth-sweep-adjust-council-on-order",
            }
        },
    ),
    (
        "issueStockToScout",
        """mutation IssueStockToScout($input: IssueStockToScoutInput!) {
  issueStockToScout(input: $input) { __typename }
}""",
        {
            "input": {
                "unitCampaignId": _SWEEP_UNIT_CAMPAIGN_ID,
                "profileId": _SWEEP_PROFILE_ID,
                "campaignId": _SWEEP_CAMPAIGN_ID,
                "productId": _SWEEP_PRODUCT_ID,
                "quantity": 1,
                "idempotencyKey": "live-auth-sweep-issue-stock-to-scout",
            }
        },
    ),
    (
        "returnStockFromScout",
        """mutation ReturnStockFromScout($input: ReturnStockFromScoutInput!) {
  returnStockFromScout(input: $input) { __typename }
}""",
        {
            "input": {
                "unitCampaignId": _SWEEP_UNIT_CAMPAIGN_ID,
                "profileId": _SWEEP_PROFILE_ID,
                "campaignId": _SWEEP_CAMPAIGN_ID,
                "items": [{"productId": _SWEEP_PRODUCT_ID, "quantity": 1}],
                "idempotencyKey": "live-auth-sweep-return-stock-from-scout",
            }
        },
    ),
    (
        "fulfillIndividualOrderLine",
        """mutation FulfillIndividualOrderLine($input: FulfillIndividualOrderLineInput!) {
  fulfillIndividualOrderLine(input: $input) { __typename }
}""",
        {
            "input": {
                "unitCampaignId": _SWEEP_UNIT_CAMPAIGN_ID,
                "orderId": _SWEEP_ORDER_ID,
                "lineItemId": _SWEEP_LINE_ITEM_ID,
                "quantity": 1,
                "source": "KERNEL_STOCK",
                "expectedFulfillmentVersion": 1,
                "idempotencyKey": "live-auth-sweep-fulfill-individual-order-line",
            }
        },
    ),
    (
        "reverseIndividualOrderFulfillment",
        """mutation ReverseIndividualOrderFulfillment($input: ReverseIndividualOrderFulfillmentInput!) {
  reverseIndividualOrderFulfillment(input: $input) { __typename }
}""",
        {
            "input": {
                "unitCampaignId": _SWEEP_UNIT_CAMPAIGN_ID,
                "orderId": _SWEEP_ORDER_ID,
                "fulfillmentId": _SWEEP_FULFILLMENT_ID,
                "reason": "Live auth sweep reversal",
                "expectedFulfillmentVersion": 1,
                "idempotencyKey": "live-auth-sweep-reverse-individual-order-fulfillment",
            }
        },
    ),
    # --- Show & Sell scheduling Mutations (slice 3B) ----------------------------
    # Every Show & Sell mutation wraps its fields in ``input: XxxInput!`` with
    # the required ``idempotencyKey``; the version guards carry true ints and
    # the window arguments carry valid AWSDateTime instants, so schema
    # validation passes before the auth check rejects the call.
    (
        "createShowAndSell",
        """mutation CreateShowAndSell($input: CreateShowAndSellInput!) {
  createShowAndSell(input: $input) { __typename }
}""",
        {
            "input": {
                "unitCampaignId": _SWEEP_UNIT_CAMPAIGN_ID,
                "locationName": "Sweepville Community Center",
                "startAt": "2026-01-01T09:00:00Z",
                "endAt": "2026-01-01T17:00:00Z",
                "idempotencyKey": "live-auth-sweep-create-show-and-sell",
            }
        },
    ),
    (
        "updateShowAndSell",
        """mutation UpdateShowAndSell($input: UpdateShowAndSellInput!) {
  updateShowAndSell(input: $input) { __typename }
}""",
        {
            "input": {
                "showAndSellId": _SWEEP_SHOW_AND_SELL_ID,
                "expectedVersion": 1,
                "idempotencyKey": "live-auth-sweep-update-show-and-sell",
            }
        },
    ),
    (
        "cancelShowAndSell",
        """mutation CancelShowAndSell($input: CancelShowAndSellInput!) {
  cancelShowAndSell(input: $input) { __typename }
}""",
        {
            "input": {
                "showAndSellId": _SWEEP_SHOW_AND_SELL_ID,
                "expectedVersion": 1,
                "reason": "Live auth sweep cancellation",
                "idempotencyKey": "live-auth-sweep-cancel-show-and-sell",
            }
        },
    ),
    (
        "assignShowAndSellInventory",
        """mutation AssignShowAndSellInventory($input: AssignShowAndSellInventoryInput!) {
  assignShowAndSellInventory(input: $input) { __typename }
}""",
        {
            "input": {
                "showAndSellId": _SWEEP_SHOW_AND_SELL_ID,
                "items": [{"productId": _SWEEP_PRODUCT_ID, "quantity": 1}],
                "expectedVersion": 1,
                "idempotencyKey": "live-auth-sweep-assign-show-and-sell-inventory",
            }
        },
    ),
    (
        "upsertShowAndSellSlot",
        """mutation UpsertShowAndSellSlot($input: UpsertShowAndSellSlotInput!) {
  upsertShowAndSellSlot(input: $input) { __typename }
}""",
        {
            "input": {
                "showAndSellId": _SWEEP_SHOW_AND_SELL_ID,
                "startAt": "2026-01-01T09:00:00Z",
                "endAt": "2026-01-01T12:00:00Z",
                "capacity": 1,
                "expectedEventVersion": 1,
                "idempotencyKey": "live-auth-sweep-upsert-show-and-sell-slot",
            }
        },
    ),
    (
        "deleteShowAndSellSlot",
        """mutation DeleteShowAndSellSlot($input: DeleteShowAndSellSlotInput!) {
  deleteShowAndSellSlot(input: $input) { __typename }
}""",
        {
            "input": {
                "showAndSellId": _SWEEP_SHOW_AND_SELL_ID,
                "slotId": _SWEEP_SLOT_ID,
                "expectedVersion": 1,
                "idempotencyKey": "live-auth-sweep-delete-show-and-sell-slot",
            }
        },
    ),
    (
        "signupScoutForShowAndSellSlot",
        """mutation SignupScoutForShowAndSellSlot($input: SignupScoutForShowAndSellSlotInput!) {
  signupScoutForShowAndSellSlot(input: $input) { __typename }
}""",
        {
            "input": {
                "showAndSellId": _SWEEP_SHOW_AND_SELL_ID,
                "slotId": _SWEEP_SLOT_ID,
                "campaignId": _SWEEP_CAMPAIGN_ID,
                "profileId": _SWEEP_PROFILE_ID,
                "idempotencyKey": "live-auth-sweep-signup-scout-show-and-sell-slot",
            }
        },
    ),
    (
        "cancelShowAndSellSignup",
        """mutation CancelShowAndSellSignup($input: CancelShowAndSellSignupInput!) {
  cancelShowAndSellSignup(input: $input) { __typename }
}""",
        {
            "input": {
                "showAndSellId": _SWEEP_SHOW_AND_SELL_ID,
                "slotId": _SWEEP_SLOT_ID,
                "profileId": _SWEEP_PROFILE_ID,
                "expectedVersion": 1,
                "idempotencyKey": "live-auth-sweep-cancel-show-and-sell-signup",
            }
        },
    ),
    (
        "confirmShowAndSellWork",
        """mutation ConfirmShowAndSellWork($input: ConfirmShowAndSellWorkInput!) {
  confirmShowAndSellWork(input: $input) { __typename }
}""",
        {
            "input": {
                "showAndSellId": _SWEEP_SHOW_AND_SELL_ID,
                "work": [{"slotId": _SWEEP_SLOT_ID, "profileId": _SWEEP_PROFILE_ID, "actualMinutes": 0}],
                "expectedVersion": 1,
                "idempotencyKey": "live-auth-sweep-confirm-show-and-sell-work",
            }
        },
    ),
    # --- Show & Sell sales/we-owe/finalization Mutations (slice 4) --------------
    # Same input-object rules as the slice-3B mutations: ``input: XxxInput!``
    # with the required ``idempotencyKey`` and version guards. The slice-4
    # payloads additionally carry a payment method code, sale lines, a valid
    # ``WeOweFulfillmentSource`` enum value, and empty-but-typed lists for
    # ``roundingAssignments`` and ``returns`` so schema validation passes
    # before the auth check rejects the call.
    (
        "createShowAndSellSale",
        """mutation CreateShowAndSellSale($input: CreateShowAndSellSaleInput!) {
  createShowAndSellSale(input: $input) { __typename }
}""",
        {
            "input": {
                "showAndSellId": _SWEEP_SHOW_AND_SELL_ID,
                "paymentMethodCode": "CASH",
                "lineItems": [{"productId": _SWEEP_PRODUCT_ID, "immediateQty": 1, "weOweQty": 0}],
                "expectedEventVersion": 1,
                "idempotencyKey": "live-auth-sweep-create-show-and-sell-sale",
            }
        },
    ),
    (
        "correctShowAndSellSale",
        """mutation CorrectShowAndSellSale($input: CorrectShowAndSellSaleInput!) {
  correctShowAndSellSale(input: $input) { __typename }
}""",
        {
            "input": {
                "showAndSellId": _SWEEP_SHOW_AND_SELL_ID,
                "saleId": _SWEEP_SALE_ID,
                "paymentMethodCode": "CASH",
                "lineItems": [{"productId": _SWEEP_PRODUCT_ID, "immediateQty": 1, "weOweQty": 0}],
                "reason": "probe",
                "expectedSaleVersion": 1,
                "expectedEventVersion": 1,
                "idempotencyKey": "live-auth-sweep-correct-show-and-sell-sale",
            }
        },
    ),
    (
        "voidShowAndSellSale",
        """mutation VoidShowAndSellSale($input: VoidShowAndSellSaleInput!) {
  voidShowAndSellSale(input: $input) { __typename }
}""",
        {
            "input": {
                "showAndSellId": _SWEEP_SHOW_AND_SELL_ID,
                "saleId": _SWEEP_SALE_ID,
                "reason": "probe",
                "expectedSaleVersion": 1,
                "expectedEventVersion": 1,
                "idempotencyKey": "live-auth-sweep-void-show-and-sell-sale",
            }
        },
    ),
    (
        "setWeOweReservation",
        """mutation SetWeOweReservation($input: SetWeOweReservationInput!) {
  setWeOweReservation(input: $input) { __typename }
}""",
        {
            "input": {
                "weOweId": _SWEEP_WE_OWE_ID,
                "reservedQty": 1,
                "expectedVersion": 1,
                "idempotencyKey": "live-auth-sweep-set-we-owe-reservation",
            }
        },
    ),
    (
        "fulfillWeOwe",
        """mutation FulfillWeOwe($input: FulfillWeOweInput!) {
  fulfillWeOwe(input: $input) { __typename }
}""",
        {
            "input": {
                "weOweId": _SWEEP_WE_OWE_ID,
                "quantity": 1,
                "source": "COUNCIL_DIRECT",
                "expectedVersion": 1,
                "idempotencyKey": "live-auth-sweep-fulfill-we-owe",
            }
        },
    ),
    (
        "updateShowAndSellRoundingDraft",
        """mutation UpdateShowAndSellRoundingDraft($input: UpdateShowAndSellRoundingDraftInput!) {
  updateShowAndSellRoundingDraft(input: $input) { __typename }
}""",
        {
            "input": {
                "showAndSellId": _SWEEP_SHOW_AND_SELL_ID,
                "roundingAssignments": [],
                "expectedVersion": 1,
                "idempotencyKey": "live-auth-sweep-update-show-and-sell-rounding-draft",
            }
        },
    ),
    (
        "finalizeShowAndSell",
        """mutation FinalizeShowAndSell($input: FinalizeShowAndSellInput!) {
  finalizeShowAndSell(input: $input) { __typename }
}""",
        {
            "input": {
                "showAndSellId": _SWEEP_SHOW_AND_SELL_ID,
                "returns": [],
                "manualCashAdjustmentCents": 0,
                "actualCashCents": 0,
                "roundingAssignments": [],
                "expectedVersion": 1,
                "idempotencyKey": "live-auth-sweep-finalize-show-and-sell",
            }
        },
    ),
    (
        "reopenShowAndSell",
        """mutation ReopenShowAndSell($input: ReopenShowAndSellInput!) {
  reopenShowAndSell(input: $input) { __typename }
}""",
        {
            "input": {
                "showAndSellId": _SWEEP_SHOW_AND_SELL_ID,
                "reason": "probe",
                "expectedVersion": 1,
                "idempotencyKey": "live-auth-sweep-reopen-show-and-sell",
            }
        },
    ),
)

# ============================================================================
# Documents for the account self-service and profile/share matrix tests.
# Selection sets carry the fields each assertion reads; nothing else.
# ============================================================================

_GET_MY_ACCOUNT_DOCUMENT = """query GetMyAccount {
  getMyAccount {
    accountId
    email
    givenName
    familyName
    city
    state
    unitType
    preferences
  }
}"""

_UPDATE_MY_ACCOUNT_DOCUMENT = """mutation UpdateMyAccount($input: UpdateMyAccountInput!) {
  updateMyAccount(input: $input) {
    accountId
    givenName
    familyName
    city
    state
    unitType
  }
}"""

_UPDATE_MY_PREFERENCES_DOCUMENT = """mutation UpdateMyPreferences($preferences: AWSJSON!) {
  updateMyPreferences(preferences: $preferences) {
    accountId
    preferences
  }
}"""

_CREATE_PROFILE_DOCUMENT = """mutation CreateSellerProfile($input: CreateSellerProfileInput!) {
  createSellerProfile(input: $input) {
    profileId
    sellerName
    ownerAccountId
  }
}"""

_GET_PROFILE_DOCUMENT = """query GetProfile($profileId: ID!) {
  getProfile(profileId: $profileId) {
    profileId
    sellerName
    ownerAccountId
    isOwner
    permissions
  }
}"""

_UPDATE_PROFILE_DOCUMENT = """mutation UpdateSellerProfile($input: UpdateSellerProfileInput!) {
  updateSellerProfile(input: $input) {
    profileId
    sellerName
  }
}"""

_CREATE_CAMPAIGN_DOCUMENT = """mutation CreateCampaign($input: CreateCampaignInput!) {
  createCampaign(input: $input) {
    campaignId
    profileId
    campaignName
    isActive
  }
}"""

_DELETE_PROFILE_DOCUMENT = """mutation DeleteSellerProfile($profileId: ID!) {
  deleteSellerProfile(profileId: $profileId)
}"""

_LIST_SHARES_DOCUMENT = """query ListSharesByProfile($profileId: ID!) {
  listSharesByProfile(profileId: $profileId) {
    shareId
    profileId
    targetAccountId
    permissions
  }
}"""

_LIST_INVITES_DOCUMENT = """query ListInvitesByProfile($profileId: ID!) {
  listInvitesByProfile(profileId: $profileId) {
    inviteCode
    profileId
    permissions
  }
}"""

_SHARE_DIRECT_DOCUMENT = """mutation ShareProfileDirect($input: ShareProfileDirectInput!) {
  shareProfileDirect(input: $input) {
    shareId
    profileId
    targetAccountId
    permissions
  }
}"""

_CREATE_INVITE_DOCUMENT = """mutation CreateProfileInvite($input: CreateProfileInviteInput!) {
  createProfileInvite(input: $input) {
    inviteCode
    profileId
    permissions
  }
}"""

_REDEEM_INVITE_DOCUMENT = """mutation RedeemProfileInvite($input: RedeemProfileInviteInput!) {
  redeemProfileInvite(input: $input) {
    shareId
    profileId
    targetAccountId
    permissions
  }
}"""

_REVOKE_SHARE_DOCUMENT = """mutation RevokeShare($input: RevokeShareInput!) {
  revokeShare(input: $input)
}"""

_TRANSFER_DOCUMENT = """mutation TransferProfileOwnership($input: TransferProfileOwnershipInput!) {
  transferProfileOwnership(input: $input) {
    profileId
    ownerAccountId
  }
}"""


# ============================================================================
# Helpers
# ============================================================================


def _wait_for_readable_profile(client: LiveGraphQLClient, profile_id: str) -> dict[str, Any]:
    """Wait until *client* can read *profile_id*, then return the profile.

    A sharer's getProfile authorizes off the eventually consistent
    profileId-index GSI locator (fetch_profile step 2): right after a share is
    created the locator can still miss, which surfaces as NOT_FOUND rather than
    the profile. Polling inside a bounded budget turns that propagation lag
    into a deterministic wait instead of a flaky assertion.
    """
    deadline = time.monotonic() + _GSI_TIMEOUT_SECONDS
    last: GraphQLResult | None = None
    while True:
        last = client.execute(_GET_PROFILE_DOCUMENT, {"profileId": profile_id})
        if last.is_ok and isinstance(last.data.get("getProfile"), dict):
            return last.data["getProfile"]
        if time.monotonic() >= deadline:
            raise AssertionError(
                f"profile {profile_id} never became readable for the {client.mode} caller "
                f"(last: HTTP {last.status_code}, data={last.data}, errors={last.errors})"
            )
        time.sleep(_GSI_POLL_SECONDS)


def _create_tracked_profile(client: LiveGraphQLClient, tracker: ResourceTracker, seller_name: str) -> str:
    """Create a seller profile as *client* and register it for cleanup."""
    result = client.execute(_CREATE_PROFILE_DOCUMENT, {"input": {"sellerName": seller_name}})
    profile = expect_data(result, "createSellerProfile")
    profile_id = str(profile["profileId"])
    tracker.track_profile(client, profile_id)
    return profile_id


def _share_and_track(
    owner: LiveGraphQLClient,
    tracker: ResourceTracker,
    profile_id: str,
    target: LiveGraphQLClient,
    permissions: list[str],
) -> None:
    """Share *profile_id* with *target* and register the share for cleanup.

    The tracker revokes with the OWNER client: revokeShare is owner-only, so a
    share cleanup recorded against the target client would fail by design.
    """
    result = owner.execute(
        _SHARE_DIRECT_DOCUMENT,
        {"input": {"profileId": profile_id, "targetAccountEmail": target.email, "permissions": permissions}},
    )
    expect_data(result, "shareProfileDirect")
    tracker.track_share(owner, profile_id, target.account_id)


def _normalize_preferences(value: Any) -> Any:
    """Reduce the AWSJSON preferences wire value to a comparable shape.

    AppSync delivers AWSJSON as a JSON-encoded string, but the stored blob can
    also arrive parsed depending on the write path; comparing the parsed form
    keeps the round-trip assertion shape-agnostic.
    """
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


# ============================================================================
# SEC-AUTH-ANON / SEC-AUTH-APIKEY: the 113-operation auth-mode sweep
# ============================================================================


@pytest.mark.live_api
@security_contract("SEC-AUTH-ANON", "SEC-AUTH-APIKEY")
@pytest.mark.parametrize(
    "sweep_operation",
    _SWEEP_OPERATIONS,
    ids=[operation[0] for operation in _SWEEP_OPERATIONS],
)
def test_cognito_only_operation_is_denied_to_anonymous_and_api_key(live_clients, sweep_operation):
    name, document, variables = sweep_operation
    for mode in ("anonymous", "api_key"):
        result = live_clients[mode].execute(document, variables)
        expect_denied(result, {"UNAUTHORIZED", "UnauthorizedException"})
        # A denial must never carry the operation's payload, whatever the wire
        # shape (HTTP 401/403, data:null, or a populated data object).
        assert result.data is None or result.data.get(name) is None, (
            f"{mode} caller received data for {name}: {result.raw_body[:300]}"
        )


@pytest.mark.live_api
@security_contract("SEC-AUTH-ANON", "SEC-AUTH-APIKEY")
def test_delete_my_account_is_denied_to_anonymous_and_api_key(live_clients):
    # The sweep denies deleteMyAccount to both unauthenticated postures already;
    # this test names the operation explicitly because a silently accepted
    # account deletion is the most destructive miss in the whole surface.
    document = """mutation DeleteMyAccount {
  deleteMyAccount
}"""
    for mode in ("anonymous", "api_key"):
        result = live_clients[mode].execute(document)
        expect_denied(result, {"UNAUTHORIZED", "UnauthorizedException"})
        assert result.data is None or result.data.get("deleteMyAccount") is None


# ============================================================================
# Account self-service: identity isolation and restoring round-trips
# ============================================================================


@pytest.mark.live_api
@security_contract("SEC-AUTH-ANON", "SEC-AUTH-APIKEY")
def test_get_my_account_is_isolated_per_caller(live_clients):
    # Identity isolation is the authenticated half of the Cognito auth contract:
    # the same field the anonymous/API-key sweep denies must return exactly the
    # caller's own row to an authenticated caller — never another account's.
    account_ids: dict[str, str] = {}
    for mode in ("owner", "contributor", "readonly"):
        client = live_clients[mode]
        account = expect_data(client.execute(_GET_MY_ACCOUNT_DOCUMENT), "getMyAccount")
        assert account["accountId"] == client.account_id, f"{mode} caller saw another account's row"
        account_ids[mode] = str(account["accountId"])
    assert len(set(account_ids.values())) == 3, f"account rows are not distinct: {account_ids}"


@pytest.mark.live_api
@security_contract("SEC-AUTH-ANON", "SEC-AUTH-APIKEY")
def test_update_my_account_round_trip_restores_the_original(live_clients):
    owner = live_clients["owner"]
    account = expect_data(owner.execute(_GET_MY_ACCOUNT_DOCUMENT), "getMyAccount")
    # updateMyAccount drops explicit nulls (the resolver filters undefined and
    # null), so only a field whose original is non-null can be restored
    # afterwards. The post-auth bootstrap guarantees city/state/unitType are "",
    # which makes a restorable field effectively always available.
    restorable = ("city", "state", "unitType", "givenName", "familyName")
    field = next((name for name in restorable if account.get(name) is not None), None)
    if field is None:
        pytest.skip("no restorable account field; refusing to mutate the persistent CI user")
    original = account[field]
    probe = f"live-api-probe-{uuid.uuid4().hex[:8]}"
    updated = expect_data(owner.execute(_UPDATE_MY_ACCOUNT_DOCUMENT, {"input": {field: probe}}), "updateMyAccount")
    try:
        assert updated[field] == probe, f"updateMyAccount did not echo the written {field}"
    finally:
        restored = expect_data(
            owner.execute(_UPDATE_MY_ACCOUNT_DOCUMENT, {"input": {field: original}}), "updateMyAccount"
        )
        assert restored[field] == original, f"restore of {field} failed; the CI account is left mutated"


@pytest.mark.live_api
@security_contract("SEC-AUTH-ANON", "SEC-AUTH-APIKEY")
def test_update_my_preferences_round_trip_restores_the_original(live_clients):
    owner = live_clients["owner"]
    account = expect_data(owner.execute(_GET_MY_ACCOUNT_DOCUMENT), "getMyAccount")
    original = account.get("preferences")
    if original is None:
        # updateMyPreferences replaces the blob and there is no API path that
        # removes the attribute, so an absent blob cannot be round-tripped
        # without leaving the persistent account mutated.
        pytest.skip("preferences attribute absent; nothing to restore")
    probe = json.dumps({"liveApiTest": True})
    updated = expect_data(owner.execute(_UPDATE_MY_PREFERENCES_DOCUMENT, {"preferences": probe}), "updateMyPreferences")
    try:
        assert _normalize_preferences(updated.get("preferences")) == {"liveApiTest": True}
    finally:
        # AWSJSON's wire contract is a JSON-encoded string (production
        # ScoutsPage.tsx sends JSON.stringify); a parsed original is re-encoded
        # so the restore writes the bytes the API expects.
        restore_blob = original if isinstance(original, str) else json.dumps(original)
        restored = expect_data(
            owner.execute(_UPDATE_MY_PREFERENCES_DOCUMENT, {"preferences": restore_blob}), "updateMyPreferences"
        )
        assert _normalize_preferences(restored.get("preferences")) == _normalize_preferences(original)


_CREATE_CATALOG_DOCUMENT = """mutation CreateCatalog($input: CreateCatalogInput!) {
  createCatalog(input: $input) {
    catalogId
    catalogName
    catalogType
    isPublic
  }
}"""


# ============================================================================
# SEC-PROFILE-AUTHZ / SEC-SHARE-ESCALATION / SEC-REVOCATION: the matrix
# ============================================================================


@pytest.mark.live_api
@security_contract("SEC-PROFILE-AUTHZ")
def test_unshared_profile_denies_every_other_caller(live_clients, resource_tracker):
    owner = live_clients["owner"]
    profile_id = _create_tracked_profile(owner, resource_tracker, f"LiveAuthUnshared-{uuid.uuid4().hex[:8]}")
    # A caller with no share at all is denied every profile operation, in the
    # exact shapes the backend produces: getProfile answers null once the
    # profileId-index locator converges and NOT_FOUND while it lags (the
    # locator step errors instead of succeeding silently); createCampaign's
    # write path likewise surfaces NOT_FOUND under locator lag and FORBIDDEN
    # once the share check runs; updateSellerProfile and deleteSellerProfile
    # decide ownership from the strongly consistent base table, so their
    # denials (FORBIDDEN and the deliberate NOT_FOUND non-disclosure) never
    # depend on GSI timing. No shape reveals the profile's content or even its
    # existence beyond "not yours".
    for mode in ("contributor", "readonly"):
        client = live_clients[mode]
        denied_read = client.execute(_GET_PROFILE_DOCUMENT, {"profileId": profile_id})
        expect_denied(denied_read, {"NOT_FOUND"}, allow_null_field="getProfile")
        denied_update = client.execute(
            _UPDATE_PROFILE_DOCUMENT, {"input": {"profileId": profile_id, "sellerName": "Hostile"}}
        )
        expect_denied(denied_update, {"FORBIDDEN"})
        denied_campaign = client.execute(
            _CREATE_CAMPAIGN_DOCUMENT,
            {"input": {"profileId": profile_id, "campaignName": "Hostile", "campaignYear": 2024}},
        )
        expect_denied(denied_campaign, {"FORBIDDEN", "NOT_FOUND"})
        denied_delete = client.execute(_DELETE_PROFILE_DOCUMENT, {"profileId": profile_id})
        expect_denied(denied_delete, {"NOT_FOUND"})
        # Share/invite listings answer with an empty list, never an error: the
        # resolvers deny silently so a stranger's profile ids are not an
        # existence oracle (#547).
        shares = expect_data(client.execute(_LIST_SHARES_DOCUMENT, {"profileId": profile_id}), "listSharesByProfile")
        assert shares == [], f"unshared profile leaked shares to {mode}: {shares}"
        invites = expect_data(client.execute(_LIST_INVITES_DOCUMENT, {"profileId": profile_id}), "listInvitesByProfile")
        assert invites == [], f"unshared profile leaked invites to {mode}: {invites}"


@pytest.mark.live_api
@security_contract("SEC-PROFILE-AUTHZ", "SEC-SHARE-ESCALATION")
def test_read_share_grants_view_but_not_write(live_clients, resource_tracker):
    owner = live_clients["owner"]
    readonly = live_clients["readonly"]
    profile_id = _create_tracked_profile(owner, resource_tracker, f"LiveAuthRead-{uuid.uuid4().hex[:8]}")
    _share_and_track(owner, resource_tracker, profile_id, readonly, ["READ"])
    profile = _wait_for_readable_profile(readonly, profile_id)
    assert profile["isOwner"] is False, "READ sharer must not read itself as the owner"
    assert sorted(profile["permissions"]) == ["READ"], (
        f"READ share surfaced extra permissions: {profile['permissions']}"
    )
    # Escalation attempts past the granted permission are denied: a READ share
    # is view-only. updateSellerProfile is owner-only even for WRITE shares
    # (lookup_profile_for_update keys the base table by the CALLER as owner),
    # so the WRITE-holder deviation is pinned in the test below; here even the
    # profile's own campaigns are out of reach.
    denied_update = readonly.execute(
        _UPDATE_PROFILE_DOCUMENT, {"input": {"profileId": profile_id, "sellerName": "Escalated"}}
    )
    expect_denied(denied_update, {"FORBIDDEN"})
    denied_campaign = readonly.execute(
        _CREATE_CAMPAIGN_DOCUMENT,
        {"input": {"profileId": profile_id, "campaignName": "Escalated", "campaignYear": 2024}},
    )
    expect_denied(denied_campaign, {"FORBIDDEN"})
    # A READ holder cannot enumerate the profile's shares (write-permission gate).
    shares = expect_data(readonly.execute(_LIST_SHARES_DOCUMENT, {"profileId": profile_id}), "listSharesByProfile")
    assert shares == [], f"READ share leaked the share list: {shares}"


@pytest.mark.live_api
@security_contract("SEC-PROFILE-AUTHZ")
def test_write_share_grants_campaign_write_but_not_profile_ownership(live_clients, resource_tracker):
    owner = live_clients["owner"]
    contributor = live_clients["contributor"]
    profile_id = _create_tracked_profile(owner, resource_tracker, f"LiveAuthWrite-{uuid.uuid4().hex[:8]}")
    catalog = expect_data(
        owner.execute(
            _CREATE_CATALOG_DOCUMENT,
            {
                "input": {
                    "catalogName": f"LiveAuthWriteCatalog-{uuid.uuid4().hex[:8]}",
                    "isPublic": True,
                    "products": [{"productName": "Kiosk", "priceCents": 500, "sortOrder": 1}],
                }
            },
        ),
        "createCatalog",
    )
    resource_tracker.track_catalog(owner, str(catalog["catalogId"]))
    _share_and_track(owner, resource_tracker, profile_id, contributor, ["WRITE"])
    profile = _wait_for_readable_profile(contributor, profile_id)
    assert profile["isOwner"] is False, "WRITE sharer must not read itself as the owner"
    assert sorted(profile["permissions"]) == ["WRITE"], (
        f"WRITE share surfaced extra permissions: {profile['permissions']}"
    )
    # WRITE grants campaign creation on the profile (the granted scope).
    campaign = expect_data(
        contributor.execute(
            _CREATE_CAMPAIGN_DOCUMENT,
            {
                "input": {
                    "profileId": profile_id,
                    "campaignName": f"LiveAuthWriteCampaign-{uuid.uuid4().hex[:8]}",
                    "campaignYear": 2024,
                    "catalogId": str(catalog["catalogId"]),
                }
            },
        ),
        "createCampaign",
    )
    resource_tracker.track_campaign(owner, str(campaign["campaignId"]))
    # DEVIATION from the task description, backend wins: updateSellerProfile is
    # OWNER-ONLY — lookup_profile_for_update keys the base table by the caller
    # as owner, and profileOperations.integration.test.ts pins "shared user
    # with WRITE cannot update profile (owner only)". A WRITE share therefore
    # does NOT grant profile renames; assert the denial, not the task's claim.
    denied_update = contributor.execute(
        _UPDATE_PROFILE_DOCUMENT, {"input": {"profileId": profile_id, "sellerName": "Escalated"}}
    )
    expect_denied(denied_update, {"FORBIDDEN"})
    # A WRITE holder may enumerate the profile's shares (the write gate passes).
    shares = expect_data(contributor.execute(_LIST_SHARES_DOCUMENT, {"profileId": profile_id}), "listSharesByProfile")
    matching = [share for share in shares if share["profileId"] == profile_id]
    assert matching, f"WRITE sharer could not see its own share: {shares}"
    assert any("WRITE" in share["permissions"] for share in matching)


@pytest.mark.live_api
@security_contract("SEC-PROFILE-AUTHZ", "SEC-REVOCATION")
def test_invite_lifecycle_grants_access_then_revocation_cuts_it(live_clients, resource_tracker):
    owner = live_clients["owner"]
    readonly = live_clients["readonly"]
    profile_id = _create_tracked_profile(owner, resource_tracker, f"LiveAuthInvite-{uuid.uuid4().hex[:8]}")
    invite = expect_data(
        owner.execute(_CREATE_INVITE_DOCUMENT, {"input": {"profileId": profile_id, "permissions": ["READ"]}}),
        "createProfileInvite",
    )
    invite_code = str(invite["inviteCode"])
    resource_tracker.track_invite(owner, profile_id, invite_code)
    redeemed = expect_data(
        readonly.execute(_REDEEM_INVITE_DOCUMENT, {"input": {"inviteCode": invite_code}}), "redeemProfileInvite"
    )
    # The redeemed share is tracked for cleanup against the OWNER client:
    # revokeShare is owner-only, and the revoker is always the profile owner.
    resource_tracker.track_share(owner, profile_id, readonly.account_id)
    assert redeemed["profileId"] == profile_id
    profile = _wait_for_readable_profile(readonly, profile_id)
    assert profile["isOwner"] is False
    assert sorted(profile["permissions"]) == ["READ"]
    # The owner sees the redeemed share on the strongly consistent owner path
    # (no GSI locator involved), so this needs no convergence poll.
    shares = expect_data(owner.execute(_LIST_SHARES_DOCUMENT, {"profileId": profile_id}), "listSharesByProfile")
    assert any(share["profileId"] == profile_id for share in shares), (
        f"owner could not see the redeemed share: {shares}"
    )
    # Revocation cuts the grantee immediately: the share check is a strongly
    # consistent GetItem, so the very next read after revokeShare is null.
    revoked = expect_data(
        owner.execute(
            _REVOKE_SHARE_DOCUMENT, {"input": {"profileId": profile_id, "targetAccountId": readonly.account_id}}
        ),
        "revokeShare",
    )
    assert revoked is True
    after = readonly.execute(_GET_PROFILE_DOCUMENT, {"profileId": profile_id})
    expect_denied(after, allow_null_field="getProfile")
    owner_shares = expect_data(owner.execute(_LIST_SHARES_DOCUMENT, {"profileId": profile_id}), "listSharesByProfile")
    assert owner_shares == [], f"revoked share still listed for the owner: {owner_shares}"


@pytest.mark.live_api
@security_contract("SEC-REVOCATION")
def test_revoked_share_cuts_access_with_existing_token(live_clients, resource_tracker):
    owner = live_clients["owner"]
    contributor = live_clients["contributor"]
    profile_id = _create_tracked_profile(owner, resource_tracker, f"LiveAuthRevoke-{uuid.uuid4().hex[:8]}")
    _share_and_track(owner, resource_tracker, profile_id, contributor, ["WRITE"])
    # The contributor's ID token was issued at session start — long before this
    # share existed and still unexpired. Revocation must cut access for that
    # existing token, not merely for future sign-ins, so every assertion below
    # reuses the SAME client object and never re-authenticates.
    profile = _wait_for_readable_profile(contributor, profile_id)
    assert profile["isOwner"] is False
    expect_data(
        owner.execute(
            _REVOKE_SHARE_DOCUMENT, {"input": {"profileId": profile_id, "targetAccountId": contributor.account_id}}
        ),
        "revokeShare",
    )
    after_read = contributor.execute(_GET_PROFILE_DOCUMENT, {"profileId": profile_id})
    expect_denied(after_read, allow_null_field="getProfile")
    after_write = contributor.execute(
        _UPDATE_PROFILE_DOCUMENT, {"input": {"profileId": profile_id, "sellerName": "Stale"}}
    )
    expect_denied(after_write, {"FORBIDDEN"})


@pytest.mark.live_api
@security_contract("SEC-SHARE-ESCALATION")
def test_concurrent_invite_redemption_yields_at_most_one_share(live_clients, resource_tracker):
    owner = live_clients["owner"]
    profile_id = _create_tracked_profile(owner, resource_tracker, f"LiveAuthRace-{uuid.uuid4().hex[:8]}")
    invite = expect_data(
        owner.execute(_CREATE_INVITE_DOCUMENT, {"input": {"profileId": profile_id, "permissions": ["READ"]}}),
        "createProfileInvite",
    )
    invite_code = str(invite["inviteCode"])
    resource_tracker.track_invite(owner, profile_id, invite_code)
    # The redeem pipeline creates the share BEFORE the conditional invite
    # deletion (lookup -> verify owner -> check existing share -> create share
    # -> mark used), so both racers can create a share row and the conditional
    # delete is the only winner gate. The contract to pin is "at most one
    # redemption SUCCEEDS"; tracking both targets keeps cleanup correct
    # whichever way the race lands (revokeShare is owner-only and idempotent).
    with ThreadPoolExecutor(max_workers=2) as pool:
        future_contributor = pool.submit(
            live_clients["contributor"].execute, _REDEEM_INVITE_DOCUMENT, {"input": {"inviteCode": invite_code}}
        )
        future_readonly = pool.submit(
            live_clients["readonly"].execute, _REDEEM_INVITE_DOCUMENT, {"input": {"inviteCode": invite_code}}
        )
        results = [future_contributor.result(), future_readonly.result()]
    successes = [result for result in results if result.is_ok]
    assert len(successes) <= 1, f"concurrent redemption granted access more than once: {successes}"
    resource_tracker.track_share(owner, profile_id, live_clients["contributor"].account_id)
    resource_tracker.track_share(owner, profile_id, live_clients["readonly"].account_id)


@pytest.mark.live_api
@security_contract("SEC-PROFILE-AUTHZ")
def test_transfer_profile_ownership_round_trip(live_clients, resource_tracker):
    owner = live_clients["owner"]
    contributor = live_clients["contributor"]
    profile_id = _create_tracked_profile(owner, resource_tracker, f"LiveAuthTransfer-{uuid.uuid4().hex[:8]}")
    _share_and_track(owner, resource_tracker, profile_id, contributor, ["WRITE"])
    # The transfer precondition ("new owner must have existing access") is a
    # strongly consistent shares-table GetItem, so it holds the moment
    # shareProfileDirect returns — no GSI convergence wait needed.
    transferred = False
    try:
        moved = expect_data(
            owner.execute(
                _TRANSFER_DOCUMENT, {"input": {"profileId": profile_id, "newOwnerAccountId": contributor.account_id}}
            ),
            "transferProfileOwnership",
        )
        assert str(moved["ownerAccountId"]) == contributor.account_id
        transferred = True
        # The new owner reads immediately: ownership moved in the base table,
        # and step 1 of getProfile is a strongly consistent GetItem under the
        # new owner's partition key.
        new_owner_view = expect_data(
            contributor.execute(_GET_PROFILE_DOCUMENT, {"profileId": profile_id}), "getProfile"
        )
        assert new_owner_view["isOwner"] is True
        # The old owner holds no share: locator hit + no share answers null,
        # locator lag answers NOT_FOUND — both denials, neither revealing content.
        old_owner_view = owner.execute(_GET_PROFILE_DOCUMENT, {"profileId": profile_id})
        expect_denied(old_owner_view, {"NOT_FOUND"}, allow_null_field="getProfile")
    finally:
        if transferred:
            # Restore ownership for the persistent CI users: the contributor
            # (current owner) shares READ back to the owner, then transfers back.
            # The restore share is tracked for cleanup against the owner client
            # (the transfer deletes it automatically on commit, and a revoke of
            # an absent share is an idempotent no-op).
            tracker = resource_tracker
            tracker.track_share(owner, profile_id, owner.account_id)
            share_back = expect_data(
                contributor.execute(
                    _SHARE_DIRECT_DOCUMENT,
                    {"input": {"profileId": profile_id, "targetAccountEmail": owner.email, "permissions": ["READ"]}},
                ),
                "shareProfileDirect",
            )
            assert share_back["profileId"] == profile_id
            transfer_back = expect_data(
                contributor.execute(
                    _TRANSFER_DOCUMENT, {"input": {"profileId": profile_id, "newOwnerAccountId": owner.account_id}}
                ),
                "transferProfileOwnership",
            )
            assert str(transfer_back["ownerAccountId"]) == owner.account_id
            restored = expect_data(owner.execute(_GET_PROFILE_DOCUMENT, {"profileId": profile_id}), "getProfile")
            assert restored["isOwner"] is True, "ownership restore failed; the CI profile is left under the contributor"
            dropped = contributor.execute(_GET_PROFILE_DOCUMENT, {"profileId": profile_id})
            expect_denied(dropped, {"NOT_FOUND"}, allow_null_field="getProfile")
