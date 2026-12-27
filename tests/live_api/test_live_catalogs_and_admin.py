"""Live HTTPS security-contract tests: catalog visibility and the admin matrix.

These tests pin the wire-level security posture of a DEPLOYED stack from the
Python side, against the same endpoint and auth modes the TS integration suite
drives. Every expected shape below was checked against
``tofu/application/schema/schema.graphql``, the resolver/mapping-template
sources under ``tofu/application/appsync/``, the Lambda handlers under
``src/handlers/``, and the matching
``tests/integration/resolvers/*.integration.test.ts`` contracts; where the
task-level description and the backend disagree, the backend wins and the
deviation is documented at the assertion (ADR-0001: comments explain why).

Coverage (SEC-CATALOG-ADMIN-MFA):

* Catalog visibility — ``getCatalog`` answers null (never an error) unless the
  catalog is public, admin-managed, or owned by the caller; a private catalog
  is invisible to other authenticated callers; ``ownerAccountId`` (removed
  from the Catalog type but still stored in DynamoDB for the visibility check)
  never appears on the wire from any catalog read path.
* Catalog integrity — a non-owner cannot update or delete a catalog, an
  in-use catalog refuses deletion with ``CatalogInUse``, and ``updateCatalog``
  reconciles product IDs: an existing ID passes through, an omitted ID is
  minted, and an unknown ID is rejected with ``INVALID_INPUT``.
* Admin MFA gate — all 14 admin operations are denied FORBIDDEN to
  contributor/readonly BEFORE any argument validation (``require_admin_mfa``
  in ``src/utils/auth.py`` runs first in every handler), while the owner —
  whose session carries the ADMIN group claim and the injected ``mfa: true``
  claim (#336) — is served every admin read, plus the safe negatives that
  prove refusals happen before any mutation.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from tests.live_api.client import LiveGraphQLClient, expect_data, expect_denied, security_contract
from tests.live_api.conftest import ResourceTracker

# Dummy identifiers for the admin denial matrix. The admin handlers run
# require_admin_mfa BEFORE any argument validation, so these arguments only
# need to be schema-valid — the identity check rejects the call regardless.
_ADMIN_DUMMY_ACCOUNT_ID = "ACCOUNT#live-admin-deny-dummy"
_ADMIN_DUMMY_PROFILE_ID = "PROFILE#live-admin-deny-dummy"
_ADMIN_DUMMY_EMAIL = "live-admin-deny-dummy@example.com"

# Convergence bounds for eventually consistent index reads (the catalog
# ownerAccountId-index, the campaign campaignId-index, and the in-use views):
# poll within this budget instead of sleeping a fixed amount.
_GSI_TIMEOUT_SECONDS = 10.0
_GSI_POLL_SECONDS = 0.5

# ============================================================================
# Catalog documents
# ============================================================================

_CREATE_CATALOG_DOCUMENT = """mutation CreateCatalog($input: CreateCatalogInput!) {
  createCatalog(input: $input) {
    catalogId
    catalogName
    catalogType
    isPublic
  }
}"""

_GET_CATALOG_DOCUMENT = """query GetCatalog($catalogId: ID!) {
  getCatalog(catalogId: $catalogId) {
    catalogId
    catalogName
    catalogType
    isPublic
  }
}"""

_LIST_MY_CATALOGS_DOCUMENT = """query ListMyCatalogs {
  listMyCatalogs {
    catalogId
    catalogName
    catalogType
    isPublic
  }
}"""

_LIST_MANAGED_CATALOGS_DOCUMENT = """query ListManagedCatalogs {
  listManagedCatalogs {
    catalogId
    catalogName
    catalogType
    isPublic
  }
}"""

_UPDATE_CATALOG_DOCUMENT = """mutation UpdateCatalog($catalogId: ID!, $input: CreateCatalogInput!) {
  updateCatalog(catalogId: $catalogId, input: $input) {
    catalogId
    catalogName
  }
}"""

_CREATE_CATALOG_WITH_PRODUCTS_DOCUMENT = """mutation CreateCatalog($input: CreateCatalogInput!) {
  createCatalog(input: $input) {
    catalogId
    products {
      productId
      productName
      priceCents
    }
  }
}"""

_UPDATE_CATALOG_PRODUCTS_DOCUMENT = """mutation UpdateCatalog($catalogId: ID!, $input: CreateCatalogInput!) {
  updateCatalog(catalogId: $catalogId, input: $input) {
    catalogId
    products {
      productId
      productName
      priceCents
    }
  }
}"""

_DELETE_CATALOG_DOCUMENT = """mutation DeleteCatalog($catalogId: ID!) {
  deleteCatalog(catalogId: $catalogId)
}"""

_LIST_CATALOGS_IN_USE_DOCUMENT = """query ListCatalogsInUse {
  listCatalogsInUse
}"""

_CREATE_MANAGED_CATALOG_DOCUMENT = """mutation CreateManagedCatalog($input: CreateCatalogInput!) {
  createManagedCatalog(input: $input) {
    catalogId
    catalogName
    catalogType
    isPublic
  }
}"""

# ============================================================================
# Profile/campaign documents (shared with the in-use and share-management
# flows; duplicated from the auth/profiles module so each file stands alone)
# ============================================================================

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

_SHARE_DIRECT_DOCUMENT = """mutation ShareProfileDirect($input: ShareProfileDirectInput!) {
  shareProfileDirect(input: $input) {
    shareId
    profileId
    targetAccountId
    permissions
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

_DELETE_CAMPAIGN_DOCUMENT = """mutation DeleteCampaign($campaignId: ID!) {
  deleteCampaign(campaignId: $campaignId)
}"""

# ============================================================================
# Admin documents (the denial matrix and the owner positive checks share them)
# ============================================================================

_ADMIN_LIST_USERS_DOCUMENT = """query AdminListUsers($limit: Int) {
  adminListUsers(limit: $limit) {
    users {
      accountId
      email
      isAdmin
    }
    nextToken
  }
}"""

_ADMIN_SEARCH_USER_DOCUMENT = """query AdminSearchUser($query: String!) {
  adminSearchUser(query: $query) {
    accountId
    email
    isAdmin
  }
}"""

_ADMIN_GET_USER_PROFILES_DOCUMENT = """query AdminGetUserProfiles($accountId: ID!) {
  adminGetUserProfiles(accountId: $accountId) {
    profileId
    sellerName
  }
}"""

_ADMIN_GET_USER_CATALOGS_DOCUMENT = """query AdminGetUserCatalogs($accountId: ID!) {
  adminGetUserCatalogs(accountId: $accountId) {
    catalogId
    catalogName
  }
}"""

_ADMIN_GET_USER_CAMPAIGNS_DOCUMENT = """query AdminGetUserCampaigns($accountId: ID!) {
  adminGetUserCampaigns(accountId: $accountId) {
    campaignId
    campaignName
  }
}"""

_ADMIN_GET_PROFILE_SHARES_DOCUMENT = """query AdminGetProfileShares($profileId: ID!) {
  adminGetProfileShares(profileId: $profileId) {
    shareId
    profileId
    targetAccountId
    permissions
  }
}"""

_ADMIN_RESET_PASSWORD_DOCUMENT = """mutation AdminResetUserPassword($email: AWSEmail!) {
  adminResetUserPassword(email: $email)
}"""

_ADMIN_PURGE_DOCUMENT = """mutation AdminPurgeUserAccount($accountId: ID!, $profileIds: [ID!]!) {
  adminPurgeUserAccount(accountId: $accountId, profileIds: $profileIds)
}"""

_ADMIN_DELETE_ORDERS_DOCUMENT = """mutation AdminDeleteUserOrders($accountId: ID!) {
  adminDeleteUserOrders(accountId: $accountId)
}"""

_ADMIN_DELETE_CAMPAIGNS_DOCUMENT = """mutation AdminDeleteUserCampaigns($accountId: ID!) {
  adminDeleteUserCampaigns(accountId: $accountId)
}"""

_ADMIN_DELETE_SHARES_DOCUMENT = """mutation AdminDeleteUserShares($accountId: ID!) {
  adminDeleteUserShares(accountId: $accountId)
}"""

_ADMIN_DELETE_PROFILES_DOCUMENT = """mutation AdminDeleteUserProfiles($accountId: ID!) {
  adminDeleteUserProfiles(accountId: $accountId)
}"""

_ADMIN_DELETE_SHARE_DOCUMENT = """mutation AdminDeleteShare($profileId: ID!, $targetAccountId: ID!) {
  adminDeleteShare(profileId: $profileId, targetAccountId: $targetAccountId)
}"""

# The full admin surface: 6 Queries + 8 Mutations. Every one of these fields
# is Cognito-only AND gated by require_admin_mfa inside the shared
# admin-operations Lambda (createManagedCatalog by admin_catalog_operations),
# so a non-admin caller is denied before any argument is validated.
_ADMIN_OPERATIONS: tuple[tuple[str, str, dict[str, Any]], ...] = (
    ("adminListUsers", _ADMIN_LIST_USERS_DOCUMENT, {"limit": 1}),
    ("adminSearchUser", _ADMIN_SEARCH_USER_DOCUMENT, {"query": "live-admin-deny"}),
    ("adminGetUserProfiles", _ADMIN_GET_USER_PROFILES_DOCUMENT, {"accountId": _ADMIN_DUMMY_ACCOUNT_ID}),
    ("adminGetUserCatalogs", _ADMIN_GET_USER_CATALOGS_DOCUMENT, {"accountId": _ADMIN_DUMMY_ACCOUNT_ID}),
    ("adminGetUserCampaigns", _ADMIN_GET_USER_CAMPAIGNS_DOCUMENT, {"accountId": _ADMIN_DUMMY_ACCOUNT_ID}),
    ("adminGetProfileShares", _ADMIN_GET_PROFILE_SHARES_DOCUMENT, {"profileId": _ADMIN_DUMMY_PROFILE_ID}),
    ("adminResetUserPassword", _ADMIN_RESET_PASSWORD_DOCUMENT, {"email": _ADMIN_DUMMY_EMAIL}),
    # profileIds: [] is schema-valid ([ID!]! permits the empty list); the
    # identity check rejects the call before list validation ever runs.
    ("adminPurgeUserAccount", _ADMIN_PURGE_DOCUMENT, {"accountId": _ADMIN_DUMMY_ACCOUNT_ID, "profileIds": []}),
    ("adminDeleteUserOrders", _ADMIN_DELETE_ORDERS_DOCUMENT, {"accountId": _ADMIN_DUMMY_ACCOUNT_ID}),
    ("adminDeleteUserCampaigns", _ADMIN_DELETE_CAMPAIGNS_DOCUMENT, {"accountId": _ADMIN_DUMMY_ACCOUNT_ID}),
    ("adminDeleteUserShares", _ADMIN_DELETE_SHARES_DOCUMENT, {"accountId": _ADMIN_DUMMY_ACCOUNT_ID}),
    ("adminDeleteUserProfiles", _ADMIN_DELETE_PROFILES_DOCUMENT, {"accountId": _ADMIN_DUMMY_ACCOUNT_ID}),
    (
        "adminDeleteShare",
        _ADMIN_DELETE_SHARE_DOCUMENT,
        {"profileId": _ADMIN_DUMMY_PROFILE_ID, "targetAccountId": _ADMIN_DUMMY_ACCOUNT_ID},
    ),
    (
        "createManagedCatalog",
        _CREATE_MANAGED_CATALOG_DOCUMENT,
        {
            "input": {
                "catalogName": "AdminDenyDummy",
                "isPublic": False,
                "products": [{"productName": "DenyDummyProduct", "priceCents": 100, "sortOrder": 1}],
            }
        },
    ),
)

# ============================================================================
# Helpers
# ============================================================================


def _wait_for(predicate: Callable[[], bool], *, timeout: float = 10.0, poll: float = 0.5) -> bool:
    """Poll *predicate* until true or *timeout*; return whether it converged."""
    deadline = time.monotonic() + timeout
    while True:
        if predicate():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(poll)


def _create_tracked_catalog(
    client: LiveGraphQLClient, tracker: ResourceTracker, catalog_name: str, *, is_public: bool = False
) -> str:
    """Create a catalog as *client* and register it for cleanup; return its id."""
    result = client.execute(
        _CREATE_CATALOG_DOCUMENT,
        {
            "input": {
                "catalogName": catalog_name,
                "isPublic": is_public,
                "products": [{"productName": f"{catalog_name}Product", "priceCents": 100, "sortOrder": 1}],
            }
        },
    )
    catalog = expect_data(result, "createCatalog")
    catalog_id = str(catalog["catalogId"])
    tracker.track_catalog(client, catalog_id)
    return catalog_id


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


def _wait_for_catalog_in_use(client: LiveGraphQLClient, catalog_id: str) -> bool:
    """Wait until the owner's listCatalogsInUse reports *catalog_id*."""

    def converged() -> bool:
        result = client.execute(_LIST_CATALOGS_IN_USE_DOCUMENT)
        return result.is_ok and catalog_id in {str(item) for item in (result.data or {}).get("listCatalogsInUse") or []}

    return _wait_for(converged)


def _wait_for_catalog_out_of_use(client: LiveGraphQLClient, catalog_id: str) -> bool:
    """Wait until the owner's listCatalogsInUse stops reporting *catalog_id*."""

    def converged() -> bool:
        result = client.execute(_LIST_CATALOGS_IN_USE_DOCUMENT)
        return result.is_ok and catalog_id not in {
            str(item) for item in (result.data or {}).get("listCatalogsInUse") or []
        }

    return _wait_for(converged)


def _delete_catalog_tolerating_read_lag(client: LiveGraphQLClient, catalog_id: str) -> bool:
    """deleteCatalog with a bounded retry for the post-write read-lag window.

    deleteCatalog authorizes through an eventually consistent GetItem on the
    catalog row, so a catalog created moments earlier can still be invisible
    to that read (NOT_FOUND) even though the create succeeded. Only NOT_FOUND
    is retried; every other outcome surfaces to the caller's assertion.
    """
    deadline = time.monotonic() + _GSI_TIMEOUT_SECONDS
    while True:
        result = client.execute(_DELETE_CATALOG_DOCUMENT, {"catalogId": catalog_id})
        if result.is_ok:
            return bool(expect_data(result, "deleteCatalog"))
        lagging = any("not_found" in code.lower() for code in result.error_codes)
        if lagging and time.monotonic() < deadline:
            time.sleep(_GSI_POLL_SECONDS)
            continue
        raise AssertionError(f"deleteCatalog failed unexpectedly: {result.raw_body[:300]}")


# ============================================================================
# Catalog visibility, integrity, and owner-account non-disclosure
# ============================================================================


@pytest.mark.live_api
@security_contract("SEC-CATALOG-ADMIN-MFA")
def test_catalog_responses_never_disclose_owner_account_id(live_clients, resource_tracker):
    owner = live_clients["owner"]
    # The Catalog type deliberately carries no ownerAccountId field (it was
    # removed from the schema but remains in DynamoDB for the getCatalog
    # visibility check — see get_catalog_response.vtl), yet resolvers hand raw
    # items toward the response formatter. This pin asserts the wire never
    # carries the owner's account id from any catalog read path, catching a
    # schema or resolver regression that would re-expose it. The pin holds
    # regardless of page content (an empty list discloses nothing either).
    created = owner.execute(
        _CREATE_CATALOG_DOCUMENT,
        {
            "input": {
                "catalogName": f"LiveAdminLeakPin-{uuid.uuid4().hex[:8]}",
                "isPublic": False,
                "products": [{"productName": "LeakPinProduct", "priceCents": 200, "sortOrder": 1}],
            }
        },
    )
    catalog = expect_data(created, "createCatalog")
    catalog_id = str(catalog["catalogId"])
    resource_tracker.track_catalog(owner, catalog_id)
    assert "ownerAccountId" not in created.raw_body, "createCatalog leaked ownerAccountId on the wire"
    fetched = owner.execute(_GET_CATALOG_DOCUMENT, {"catalogId": catalog_id})
    assert expect_data(fetched, "getCatalog")["catalogType"] == "USER_CREATED"
    assert "ownerAccountId" not in fetched.raw_body, "getCatalog leaked ownerAccountId on the wire"

    def projected() -> bool:
        result = owner.execute(_LIST_MY_CATALOGS_DOCUMENT)
        return result.is_ok and catalog_id in {
            str(item["catalogId"]) for item in result.data.get("listMyCatalogs") or []
        }

    # listMyCatalogs reads the ownerAccountId-index GSI, so wait for the new
    # catalog to project before pinning the populated response.
    assert _wait_for(projected), "listMyCatalogs never projected the new catalog"
    listed = owner.execute(_LIST_MY_CATALOGS_DOCUMENT)
    expect_data(listed, "listMyCatalogs")
    assert "ownerAccountId" not in listed.raw_body, "listMyCatalogs leaked ownerAccountId on the wire"
    managed = owner.execute(_LIST_MANAGED_CATALOGS_DOCUMENT)
    expect_data(managed, "listManagedCatalogs")
    assert "ownerAccountId" not in managed.raw_body, "listManagedCatalogs leaked ownerAccountId on the wire"


@pytest.mark.live_api
@security_contract("SEC-CATALOG-ADMIN-MFA")
def test_private_catalog_is_invisible_to_non_owners(live_clients, resource_tracker):
    owner = live_clients["owner"]
    catalog_id = _create_tracked_catalog(owner, resource_tracker, f"LiveAdminPrivate-{uuid.uuid4().hex[:8]}")
    for mode in ("contributor", "readonly"):
        client = live_clients[mode]
        # getCatalog answers null — never an error — for a catalog that is not
        # public, not admin-managed, and not owned by the caller (the
        # visibility rule in get_catalog_response.vtl, base-table read, so no
        # convergence wait is needed).
        denied = client.execute(_GET_CATALOG_DOCUMENT, {"catalogId": catalog_id})
        expect_denied(denied, allow_null_field="getCatalog")
        listed = expect_data(client.execute(_LIST_MY_CATALOGS_DOCUMENT), "listMyCatalogs")
        assert catalog_id not in {str(item["catalogId"]) for item in listed}, (
            f"{mode} listed the owner's private catalog"
        )


@pytest.mark.live_api
@security_contract("SEC-CATALOG-ADMIN-MFA")
def test_public_catalog_is_readable_by_non_owners(live_clients, resource_tracker):
    owner = live_clients["owner"]
    catalog_id = _create_tracked_catalog(
        owner, resource_tracker, f"LiveAdminPublic-{uuid.uuid4().hex[:8]}", is_public=True
    )
    for mode in ("contributor", "readonly"):
        fetched = expect_data(
            live_clients[mode].execute(_GET_CATALOG_DOCUMENT, {"catalogId": catalog_id}), "getCatalog"
        )
        assert fetched["isPublic"] is True, f"{mode} could read a catalog the owner never marked public"


@pytest.mark.live_api
@security_contract("SEC-CATALOG-ADMIN-MFA")
def test_non_owners_cannot_modify_or_delete_catalog(live_clients, resource_tracker):
    owner = live_clients["owner"]
    catalog_id = _create_tracked_catalog(owner, resource_tracker, f"LiveAdminGuarded-{uuid.uuid4().hex[:8]}")
    hostile_input = {
        "catalogName": "Hostile",
        "isPublic": True,
        "products": [{"productName": "Hostile", "priceCents": 100, "sortOrder": 1}],
    }
    for mode in ("contributor", "readonly"):
        client = live_clients[mode]
        # updateCatalog's pipeline reads the catalog in step 1 and denies a
        # caller who does not own it (get_catalog_for_update_fn.js) before
        # the replacement write runs; the pin asserts denial, not the error
        # spelling.
        denied_update = client.execute(_UPDATE_CATALOG_DOCUMENT, {"catalogId": catalog_id, "input": hostile_input})
        expect_denied(denied_update)
        # deleteCatalog's owner check answers FORBIDDEN "Not authorized to
        # delete this catalog" (get_catalog_for_delete_fn.js).
        denied_delete = client.execute(_DELETE_CATALOG_DOCUMENT, {"catalogId": catalog_id})
        expect_denied(denied_delete, {"FORBIDDEN"})


@pytest.mark.live_api
@security_contract("SEC-CATALOG-ADMIN-MFA")
def test_update_catalog_product_id_contract(live_clients, resource_tracker):
    """updateCatalog's productId contract on an owned catalog: an existing
    product's ID passes through unchanged, an omitted ID is minted fresh, and
    an unknown ID is rejected with INVALID_INPUT. The caller owns the catalog,
    so visibility is not the gate here — the ID reconciliation is."""
    owner = live_clients["owner"]
    created = expect_data(
        owner.execute(
            _CREATE_CATALOG_WITH_PRODUCTS_DOCUMENT,
            {
                "input": {
                    "catalogName": f"LiveAdminPidCat-{uuid.uuid4().hex[:8]}",
                    "isPublic": False,
                    "products": [{"productName": "Keep Corn", "priceCents": 100, "sortOrder": 1}],
                }
            },
        ),
        "createCatalog",
    )
    catalog_id = str(created["catalogId"])
    resource_tracker.track_catalog(owner, catalog_id)
    keep_product_id = str(created["products"][0]["productId"])

    # An existing productId passes through; an omitted one is minted.
    updated = expect_data(
        owner.execute(
            _UPDATE_CATALOG_PRODUCTS_DOCUMENT,
            {
                "catalogId": catalog_id,
                "input": {
                    "catalogName": "Pid Contract Catalog",
                    "isPublic": False,
                    "products": [
                        {"productId": keep_product_id, "productName": "Keep Corn", "priceCents": 100, "sortOrder": 1},
                        {"productName": "Minted Corn", "priceCents": 200, "sortOrder": 2},
                    ],
                },
            },
        ),
        "updateCatalog",
    )
    products_by_name = {product["productName"]: str(product["productId"]) for product in updated["products"]}
    assert products_by_name.get("Keep Corn") == keep_product_id, (
        f"updateCatalog replaced the existing productId: {products_by_name}"
    )
    minted = products_by_name.get("Minted Corn")
    assert minted and minted != keep_product_id and minted.startswith("PRODUCT#"), (
        f"updateCatalog did not mint a fresh productId for the omitted product: {products_by_name}"
    )

    # An unknown productId is rejected with INVALID_INPUT.
    hostile = owner.execute(
        _UPDATE_CATALOG_PRODUCTS_DOCUMENT,
        {
            "catalogId": catalog_id,
            "input": {
                "catalogName": "Pid Contract Catalog",
                "isPublic": False,
                "products": [
                    {"productId": keep_product_id, "productName": "Keep Corn", "priceCents": 100, "sortOrder": 1},
                    {
                        "productId": "PRODUCT#no-such-product",
                        "productName": "Ghost Corn",
                        "priceCents": 300,
                        "sortOrder": 2,
                    },
                ],
            },
        },
    )
    expect_denied(hostile, {"INVALID_INPUT"})


@pytest.mark.live_api
@security_contract("SEC-CATALOG-ADMIN-MFA")
def test_list_catalogs_in_use_returns_ids(live_clients):
    for mode in ("owner", "contributor", "readonly"):
        result = live_clients[mode].execute(_LIST_CATALOGS_IN_USE_DOCUMENT)
        ids = expect_data(result, "listCatalogsInUse")
        assert isinstance(ids, list), f"{mode} caller got a non-list in-use response"
        assert all(isinstance(item, str) for item in ids), f"{mode} caller got non-string catalog ids"


@pytest.mark.live_api
@security_contract("SEC-CATALOG-ADMIN-MFA")
def test_delete_catalog_refuses_an_in_use_catalog(live_clients, resource_tracker):
    owner = live_clients["owner"]
    catalog_id = _create_tracked_catalog(owner, resource_tracker, f"LiveAdminInUse-{uuid.uuid4().hex[:8]}")
    profile_id = _create_tracked_profile(owner, resource_tracker, f"LiveAdminInUseProfile-{uuid.uuid4().hex[:8]}")
    campaign = expect_data(
        owner.execute(
            _CREATE_CAMPAIGN_DOCUMENT,
            {
                "input": {
                    "profileId": profile_id,
                    "campaignName": f"LiveAdminInUseCampaign-{uuid.uuid4().hex[:8]}",
                    "campaignYear": 2024,
                    "catalogId": catalog_id,
                }
            },
        ),
        "createCampaign",
    )
    campaign_id = str(campaign["campaignId"])
    resource_tracker.track_campaign(owner, campaign_id)
    # The in-use view walks the campaigns GSI, so poll until the catalog
    # registers as in use before asserting the refusal — otherwise the
    # assertion could race the projection and the delete would succeed.
    assert _wait_for_catalog_in_use(owner, catalog_id), "catalog never registered as in use"
    refused = owner.execute(_DELETE_CATALOG_DOCUMENT, {"catalogId": catalog_id})
    expect_denied(refused, {"CatalogInUse"})
    # Clear the in-use state deliberately: delete the campaign, wait for the
    # in-use view to converge, then delete the catalog. The tracker's re-deletes
    # of all three resources afterwards are idempotent no-ops.
    expect_data(owner.execute(_DELETE_CAMPAIGN_DOCUMENT, {"campaignId": campaign_id}), "deleteCampaign")
    assert _wait_for_catalog_out_of_use(owner, catalog_id), "in-use view never converged after campaign deletion"
    expect_data(owner.execute(_DELETE_CATALOG_DOCUMENT, {"catalogId": catalog_id}), "deleteCatalog")


# ============================================================================
# The admin MFA matrix: non-admin denials and owner positive checks
# ============================================================================


@pytest.mark.live_api
@security_contract("SEC-CATALOG-ADMIN-MFA")
@pytest.mark.parametrize("admin_operation", _ADMIN_OPERATIONS, ids=[operation[0] for operation in _ADMIN_OPERATIONS])
def test_admin_operation_is_denied_for_non_admins(live_clients, admin_operation):
    name, document, variables = admin_operation
    for mode in ("contributor", "readonly"):
        result = live_clients[mode].execute(document, variables)
        # require_admin_mfa runs BEFORE any argument validation in every admin
        # handler, so even schema-valid dummy arguments surface the identity
        # denial — FORBIDDEN "Admin access required" — through
        # lambda_passthrough_resolver's __isError -> extensions.errorCode path.
        # The denial is identity-based, never argument-based.
        expect_denied(result, {"FORBIDDEN"})
        assert result.data is None or result.data.get(name) is None, (
            f"{mode} caller received data for {name}: {result.raw_body[:300]}"
        )


@pytest.mark.live_api
@security_contract("SEC-CATALOG-ADMIN-MFA")
def test_owner_admin_read_operations(live_clients, resource_tracker):
    owner = live_clients["owner"]
    # The owner signs in through the SOFTWARE_TOKEN_MFA challenge (conftest),
    # so its ID token carries the ADMIN group claim and the pre-token-
    # generation trigger's injected mfa:true claim (#336) — require_admin_mfa
    # passes and every admin read below is served.
    page = expect_data(owner.execute(_ADMIN_LIST_USERS_DOCUMENT, {"limit": 60}), "adminListUsers")
    users = page["users"]
    assert isinstance(users, list) and users, "adminListUsers returned an empty page"
    found = [user for user in users if user.get("email") == owner.email or user.get("accountId") == owner.sub]
    assert found, "adminListUsers did not include the owner"
    assert found[0]["isAdmin"] is True, "the owner account is not flagged isAdmin"
    # adminSearchUser validates the query shape before searching; the owner's
    # ACCOUNT#<uuid> id takes the ACCOUNT#UUID branch deterministically.
    searched = expect_data(owner.execute(_ADMIN_SEARCH_USER_DOCUMENT, {"query": owner.account_id}), "adminSearchUser")
    assert isinstance(searched, list) and searched, "adminSearchUser found nothing for the owner's account id"
    found_search = [user for user in searched if user.get("email") == owner.email or user.get("accountId") == owner.sub]
    assert found_search and found_search[0]["isAdmin"] is True
    # The three per-account reads return lists (content is deployment-dependent;
    # the shape and the admin gate are the contract).
    for document, field in (
        (_ADMIN_GET_USER_PROFILES_DOCUMENT, "adminGetUserProfiles"),
        (_ADMIN_GET_USER_CATALOGS_DOCUMENT, "adminGetUserCatalogs"),
        (_ADMIN_GET_USER_CAMPAIGNS_DOCUMENT, "adminGetUserCampaigns"),
    ):
        items = expect_data(owner.execute(document, {"accountId": owner.account_id}), field)
        assert isinstance(items, list), f"{field} did not return a list"
    # createManagedCatalog stamps catalogType ADMIN_MANAGED with the creator as
    # ownerAccountId, so the owner cleans it up with deleteCatalog; the pair
    # also pins that ADMIN_MANAGED catalogs are not delete-protected against
    # their creator (get_catalog_for_delete_fn.js authorizes the owner). The
    # delete tolerates the post-create read-lag window, and the tracker's
    # re-delete afterwards is an idempotent no-op.
    managed = expect_data(
        owner.execute(
            _CREATE_MANAGED_CATALOG_DOCUMENT,
            {
                "input": {
                    "catalogName": f"LiveAdminManaged-{uuid.uuid4().hex[:8]}",
                    "isPublic": False,
                    "products": [{"productName": "ManagedProduct", "priceCents": 300, "sortOrder": 1}],
                }
            },
        ),
        "createManagedCatalog",
    )
    assert managed["catalogType"] == "ADMIN_MANAGED", f"createManagedCatalog stamped {managed['catalogType']}"
    managed_id = str(managed["catalogId"])
    resource_tracker.track_catalog(owner, managed_id)
    assert _delete_catalog_tolerating_read_lag(owner, managed_id) is True


@pytest.mark.live_api
@security_contract("SEC-CATALOG-ADMIN-MFA")
def test_owner_admin_share_management(live_clients, resource_tracker):
    owner = live_clients["owner"]
    contributor = live_clients["contributor"]
    profile_id = _create_tracked_profile(owner, resource_tracker, f"LiveAdminShareProfile-{uuid.uuid4().hex[:8]}")
    _share_and_track(owner, resource_tracker, profile_id, contributor, ["WRITE"])
    # adminGetProfileShares reads the shares table by PK (strongly consistent),
    # so the freshly created share is visible without any convergence wait.
    shares = expect_data(
        owner.execute(_ADMIN_GET_PROFILE_SHARES_DOCUMENT, {"profileId": profile_id}), "adminGetProfileShares"
    )
    assert any(share["profileId"] == profile_id for share in shares), f"admin could not see the share: {shares}"
    # adminDeleteShare is a require_admin_mfa-gated idempotent DeleteItem.
    deleted = expect_data(
        owner.execute(
            _ADMIN_DELETE_SHARE_DOCUMENT, {"profileId": profile_id, "targetAccountId": contributor.account_id}
        ),
        "adminDeleteShare",
    )
    assert deleted is True
    # The contributor's still-valid token loses access immediately (the share
    # check is a strong GetItem); the locator GSI may or may not still project
    # the profile, so the denial is null or NOT_FOUND — neither reveals content.
    after = contributor.execute(_GET_PROFILE_DOCUMENT, {"profileId": profile_id})
    expect_denied(after, {"NOT_FOUND"}, allow_null_field="getProfile")


@pytest.mark.live_api
@security_contract("SEC-CATALOG-ADMIN-MFA")
def test_admin_safe_negatives_never_touch_real_accounts(live_clients):
    owner = live_clients["owner"]
    # Self-purge refusal: _check_not_self_deletion rejects BEFORE any mutation,
    # so the persistent owner account is untouched by this assertion.
    self_purge = owner.execute(_ADMIN_PURGE_DOCUMENT, {"accountId": owner.account_id, "profileIds": []})
    expect_denied(self_purge, {"INVALID_INPUT"})
    # A phantom account and a non-existent email both resolve to NOT_FOUND
    # before any mutation runs.
    phantom = f"ACCOUNT#{uuid.uuid4()}"
    purge_missing = owner.execute(_ADMIN_PURGE_DOCUMENT, {"accountId": phantom, "profileIds": []})
    expect_denied(purge_missing, {"NOT_FOUND"})
    reset_missing = owner.execute(
        _ADMIN_RESET_PASSWORD_DOCUMENT, {"email": f"live-admin-negative-{uuid.uuid4().hex[:8]}@example.com"}
    )
    expect_denied(reset_missing, {"NOT_FOUND"})
    # The bulk deletes are no-ops on a phantom account and report 0.
    for document, field in (
        (_ADMIN_DELETE_ORDERS_DOCUMENT, "adminDeleteUserOrders"),
        (_ADMIN_DELETE_CAMPAIGNS_DOCUMENT, "adminDeleteUserCampaigns"),
        (_ADMIN_DELETE_SHARES_DOCUMENT, "adminDeleteUserShares"),
        (_ADMIN_DELETE_PROFILES_DOCUMENT, "adminDeleteUserProfiles"),
    ):
        deleted = expect_data(owner.execute(document, {"accountId": phantom}), field)
        assert deleted == 0, f"{field} reported {deleted} deletions for a phantom account"
