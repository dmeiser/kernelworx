"""The security-fidelity manifest: one fixed vocabulary for the security surface.

Why this module exists: the live HTTPS security suite (``tests/live_api/``),
the resolver-closure guards, and the schema-drift proof all have to agree on
exactly which security contracts exist and which schema operations they cover.
If every test re-derived that vocabulary from a different source, a drift in
one source would silently narrow the proof instead of failing it. Keeping the
vocabulary here — data only, no parsing, no I/O — makes ``test_security_fidelity_proof.py``
able to compare the manifest against the real schema and the real live suite
with a single source of truth, and lets a reviewer audit the whole security
surface by reading one file.

The contract IDs are stable identifiers: they are the strings attached to live
tests through ``@security_contract(...)`` (``tests/live_api/client.py``), so
once a test references an ID it must never be renamed — retire it through a
new manifest revision instead.

Legacy provenance: every contract descends from a suite that already exists on
``main`` (the Vitest resolver suites under ``tests/integration/resolvers/``
plus the two pytest smoke suites ``tests/e2e/test_smoke_auth_boundary.py``
and ``tests/e2e/test_smoke_public_orders.py``). ``CONTRACT_DESCRIPTIONS``
records that mapping so the live suite is recognizable as the security-fidelity
replacement for those suites rather than a brand-new invention.
"""

from __future__ import annotations

# The fourteen contracts the live suite must cover. Order is documentation only;
# membership is what the completeness gates assert.
REQUIRED_CONTRACT_IDS: tuple[str, ...] = (
    "SEC-AUTH-ANON",
    "SEC-AUTH-APIKEY",
    "SEC-PROFILE-AUTHZ",
    "SEC-SHARE-ESCALATION",
    "SEC-REVOCATION",
    "SEC-CATALOG-ADMIN-MFA",
    "SEC-CAMPAIGN-ORDER-AUTHZ",
    "SEC-PAYMENT-QR-S3-OCC",
    "SEC-PUBLIC-ORDERS",
    "SEC-UNIT-TENANT-ISOLATION",
    "SEC-UNIT-INVITE-THROTTLE",
    "SEC-UNIT-QR-S3-IMMUTABILITY",
    "SEC-PARTICIPANT-PROJECTION",
    "SEC-INVENTORY-CUSTODY-OCC",
)

# The only root operations reachable in the API's API-key auth mode. Every
# other operation is Cognito-only; a caller presenting only the API key must
# be rejected on all of them (the schema carries @aws_api_key on exactly these
# three fields, and the multi-auth rule puts @aws_api_key on exactly the six
# Public* object types they can return).
PUBLIC_API_KEY_OPERATIONS: frozenset[str] = frozenset(
    {"publicGetOrderOffer", "publicGetOrderReceipt", "publicCreateOrder"}
)

# The 40 root Query fields with no @aws_api_key directive.
COGNITO_ONLY_QUERIES: frozenset[str] = frozenset(
    {
        "getMyAccount",
        "getProfile",
        "listMyProfiles",
        "listMyShares",
        "getCampaignPublicOrderSettings",
        "getCampaign",
        "listCampaignsByProfile",
        "getCatalog",
        "listManagedCatalogs",
        "listMyCatalogs",
        "listCatalogsInUse",
        "getOrder",
        "listOrdersByCampaign",
        "listSharesByProfile",
        "listInvitesByProfile",
        "myPaymentMethods",
        "paymentMethodsForProfile",
        "adminListUsers",
        "adminSearchUser",
        "adminGetUserProfiles",
        "adminGetUserCatalogs",
        "adminGetUserCampaigns",
        "adminGetProfileShares",
        # Show & Sell unit surface (rebuild slice 2).
        "myUnits",
        "unit",
        "unitPaymentMethodQrDownloadUrl",
        "participantPaymentMethodQrDownloadUrl",
        "unitCampaignJoinInfo",
        # Inventory & fulfillment (rebuild slice 3).
        "unitCampaignInventory",
        "inventoryMovements",
        "unitScoutCampaignOrders",
        # Show & Sell scheduling (rebuild slice 3B).
        "unitCampaignShowAndSells",
        "showAndSellSchedule",
        "scoutCampaignOpportunities",
        # Show & Sell sales, we-owe, and finalization (rebuild slice 4).
        "showAndSellDataset",
        "unitCampaignWeOweObligations",
        "unitCampaignCreditSummaries",
        # Unit & scout campaign reporting datasets (rebuild slice 6A).
        "unitCampaignDataset",
        "unitCampaignOrderLines",
        "scoutCampaignDataset",
    }
)

# The 77 root Mutation fields with no @aws_api_key directive.
COGNITO_ONLY_MUTATIONS: frozenset[str] = frozenset(
    {
        "updateMyAccount",
        "updateMyPreferences",
        "deleteMyAccount",
        "createSellerProfile",
        "updateSellerProfile",
        "deleteSellerProfile",
        "createCampaign",
        "updateCampaign",
        "deleteCampaign",
        "updateCampaignPublicOrderSettings",
        "createCatalog",
        "updateCatalog",
        "deleteCatalog",
        "createOrder",
        "updateOrder",
        "deleteOrder",
        "createProfileInvite",
        "deleteProfileInvite",
        "redeemProfileInvite",
        "shareProfileDirect",
        "revokeShare",
        "transferProfileOwnership",
        "createPaymentMethod",
        "updatePaymentMethod",
        "deletePaymentMethod",
        "requestPaymentMethodQRCodeUpload",
        "confirmPaymentMethodQRCodeUpload",
        "deletePaymentMethodQRCode",
        "adminResetUserPassword",
        "adminPurgeUserAccount",
        "adminDeleteUserOrders",
        "adminDeleteUserCampaigns",
        "adminDeleteUserShares",
        "adminDeleteUserProfiles",
        "adminDeleteShare",
        "createManagedCatalog",
        # Show & Sell unit surface (rebuild slice 2).
        "createUnit",
        "updateUnit",
        "createUnitInvite",
        "revokeUnitInvite",
        "redeemUnitInvite",
        "revokeUnitAccessGrant",
        "upsertUnitPaymentMethod",
        "requestUnitPaymentMethodQrUpload",
        "confirmUnitPaymentMethodQrUpload",
        "deleteUnitPaymentMethodQrCode",
        "createUnitCampaign",
        "updateUnitCampaign",
        "joinUnitCampaign",
        "removeUnitCampaignMembership",
        # Inventory & fulfillment (rebuild slice 3).
        "recordInventoryReceipt",
        "recordInventoryReceipts",
        "adjustInventory",
        "adjustCouncilOnOrder",
        "issueStockToScout",
        "issueStockBatchToScout",
        "returnStockFromScout",
        "fulfillIndividualOrderLine",
        "reverseIndividualOrderFulfillment",
        # Show & Sell scheduling (rebuild slice 3B).
        "createShowAndSell",
        "updateShowAndSell",
        "cancelShowAndSell",
        "assignShowAndSellInventory",
        "createShowAndSellSlots",
        "upsertShowAndSellSlot",
        "deleteShowAndSellSlot",
        "signupScoutForShowAndSellSlot",
        "cancelShowAndSellSignup",
        "confirmShowAndSellWork",
        # Show & Sell sales, we-owe, and finalization (rebuild slice 4).
        "createShowAndSellSale",
        "correctShowAndSellSale",
        "voidShowAndSellSale",
        "setWeOweReservation",
        "fulfillWeOwe",
        "updateShowAndSellRoundingDraft",
        "finalizeShowAndSell",
        "reopenShowAndSell",
    }
)

# Derived, never hand-listed: the three subsets above partition the root
# surface, so a typo in any subset makes the schema-drift proof fail instead
# of passing quietly against a stale hand-maintained total.
ALL_SCHEMA_OPERATIONS: frozenset[str] = COGNITO_ONLY_QUERIES | COGNITO_ONLY_MUTATIONS | PUBLIC_API_KEY_OPERATIONS

# What each contract pins, and the legacy suite(s) it replaces. Written for a
# reviewer who has never seen the live suite: the contract name alone does not
# say which operations or which failure modes it covers.
CONTRACT_DESCRIPTIONS: dict[str, str] = {
    "SEC-AUTH-ANON": (
        "Anonymous boundary: a caller with no session and no API key is rejected "
        "on every Cognito-only operation, and the caller's own-account surface "
        "(getMyAccount/updateMyAccount/updateMyPreferences/deleteMyAccount) only "
        "exists for an authenticated caller. Legacy coverage: "
        "tests/e2e/test_smoke_auth_boundary.py (unauthenticated visitors are "
        "redirected to /login on every protected route) plus "
        "tests/integration/resolvers/getMyAccount.integration.test.ts."
    ),
    "SEC-AUTH-APIKEY": (
        "API-key surface exclusivity: exactly publicGetOrderOffer, "
        "publicGetOrderReceipt, and publicCreateOrder are reachable with the "
        "AppSync API key; every Cognito-only operation rejects an API-key caller "
        "and a Cognito session cannot substitute for the public surface's token "
        "authorization. Legacy coverage: "
        "tests/e2e/test_smoke_auth_boundary.py (the public API key cannot reach "
        "the Cognito-only getProfile/listMyProfiles fields) plus "
        "tests/integration/resolvers/publicOrders.integration.test.ts (the "
        "apiKeyClient happy paths)."
    ),
    "SEC-PROFILE-AUTHZ": (
        "Profile authorization: a seller profile is visible or modifiable only "
        "to its owner or to a share holder whose permission matches the operation "
        "(READ views, WRITE modifies); an unshared profile is invisible to every "
        "other account, and ownership transfer re-validates both sides with a "
        "strongly consistent read. Legacy coverage: "
        "tests/integration/resolvers/profileQueries.integration.test.ts and "
        "profileOperations.integration.test.ts, plus the contributor-cannot-access-"
        "unshared-profile case in tests/e2e/test_smoke_auth_boundary.py."
    ),
    "SEC-SHARE-ESCALATION": (
        "Share/invite escalation prevention: a READ share holder cannot write, a "
        "redeemed invite grants exactly the invited permission and no more, "
        "share/invite listing is owner-only (a WRITE-by-share collaborator cannot "
        "list invites), and a share holder cannot reach resources outside the "
        "shared profile. Legacy coverage: "
        "tests/integration/resolvers/profileSharing.integration.test.ts and "
        "shareQueries.integration.test.ts."
    ),
    "SEC-REVOCATION": (
        "Revocation immediacy: after revokeShare, deleteProfileInvite, or "
        "adminDeleteShare the revoked account loses access at once — including "
        "the eventually-consistent profileId-index GSI trap (#545), where a "
        "transfer or revocation must never keep projecting the previous holder "
        "through the share check. Legacy coverage: the revoke/invite-delete paths "
        "of tests/integration/resolvers/profileSharing.integration.test.ts plus "
        "adminDeleteShare in adminOperations.integration.test.ts."
    ),
    "SEC-CATALOG-ADMIN-MFA": (
        "Admin-gated catalog and account operations: every admin* resolver and "
        "createManagedCatalog requires the ADMIN Cognito group (admin accounts "
        "additionally satisfy the MFA precondition), user catalog CRUD honors the "
        "visibility rules (public, ADMIN_MANAGED, or owned), and the admin "
        "deletion cascade refuses a premature purge. Legacy coverage: "
        "tests/integration/resolvers/adminOperations.integration.test.ts, "
        "catalogCrud.integration.test.ts, catalogQueries.integration.test.ts, "
        "and listCatalogsInUse.integration.test.ts."
    ),
    "SEC-CAMPAIGN-ORDER-AUTHZ": (
        "Campaign/order authorization: campaign and order operations require "
        "read access to the campaign's profile (write access for every mutation "
        "and for order placement); a share holder cannot order on a campaign "
        "their profile access does not allow, and shared campaigns stay scoped "
        "to their creator except for the bearer-code find surface. Legacy "
        "coverage: createCampaign.integration.test.ts (Authorization block), "
        "campaignOperations/campaignQueries/orderOperations/orderQueries."
        "integration.test.ts, run_payload_as_users.integration.test.ts, and "
        "sharedCampaignCrud.integration.test.ts."
    ),
    "SEC-PAYMENT-QR-S3-OCC": (
        "Payment-method QR code S3 object containment: QR objects live only "
        "under the scoped payment-qr-codes/* prefix served by the payment "
        "Lambda's role, a READ share holder sees method names but never "
        "qrCodeUrl, and every payment-method preferences write carries the "
        "optimistic-locking read snapshot (#433) so concurrent mutations fail "
        "loudly instead of silently dropping methods. Legacy coverage: "
        "tests/integration/resolvers/paymentMethods.integration.test.ts plus "
        "the pre-signed-URL cases of performance.integration.test.ts."
    ),
    "SEC-PUBLIC-ORDERS": (
        "Public order surface: the offer, the receipt, and anonymous order "
        "placement are authorized solely by the per-campaign share token — a "
        "never-enabled campaign, a disabled campaign, and a bad token all "
        "return the same NOT_FOUND so probing cannot distinguish them — while "
        "the public-order settings stay owner-only and the buyer page never "
        "carries a session. Legacy coverage: "
        "tests/integration/resolvers/publicOrders.integration.test.ts plus "
        "tests/e2e/test_smoke_public_orders.py."
    ),
    "SEC-UNIT-TENANT-ISOLATION": (
        "Unit tenancy: every Unit operation re-reads the caller's current "
        "UnitAccessGrant, so an ID outside the caller's authorized Unit "
        "answers NOT_FOUND without disclosing existence, a global application "
        "ADMIN with no Unit grant gets no implicit access, a revoked grant "
        "cuts access immediately for the revoked account's still-valid "
        "session, the last grant of a Unit cannot be revoked (CONFLICT), a "
        "READ-only profile share cannot join its Scout Campaign (FORBIDDEN), "
        "and a Scout Campaign admits at most one active membership (the "
        "second active join is CONFLICT). No legacy suite: the Show & Sell "
        "design package (docs/specs/show_sell, commit 111bb574) is the "
        "provenance and tests/live_api/test_live_units_and_campaigns.py is "
        "the original coverage."
    ),
    "SEC-UNIT-INVITE-THROTTLE": (
        "Unit-invite abuse limits: a single-use UnitInvite admits exactly one "
        "redemption under a concurrent race (adminCount advances by exactly "
        "one, never two), the eleventh failed redemption by one account "
        "within one UTC hour answers RATE_LIMIT_EXCEEDED, and an idempotent "
        "replay of a succeeded redemption returns the original grant without "
        "consuming the account's failed-attempt budget. No legacy suite: the "
        "Show & Sell design package is the provenance and the live suite is "
        "the original coverage."
    ),
    "SEC-UNIT-QR-S3-IMMUTABILITY": (
        "Unit payment-method QR containment and immutability: the upload "
        "pre-sign targets the Unit's uploads/ prefix and the presigned POST "
        "enforces content type and size at the S3 edge, the confirm step "
        "re-validates the stored object (SHA-256 digest and image magic "
        "bytes) and refuses another Unit's uploadS3Key, a confirmed QR lands "
        "under the immutable attachments/ key, and the download URL is "
        "signed only for a Unit Admin — a non-member gets NOT_FOUND. No "
        "legacy suite: the Show & Sell design package is the provenance and "
        "the live suite is the original coverage."
    ),
    "SEC-PARTICIPANT-PROJECTION": (
        "Participant-safe projections: the scout-facing Show & Sell surface "
        "(scoutCampaignOpportunities, signupScoutForShowAndSellSlot, "
        "cancelShowAndSellSignup) returns whitelisted opportunity and signup "
        "shapes only — a recursive scan of the raw participant response finds "
        "no stock quantities (allocatedQty, remainingQty, "
        "kernelPhysicalQty), buyer identity (customerName, customerPhone), "
        "confirmation actors (confirmedByAccountId, confirmedAt, "
        "actorAccountId, signedUpByAccountId), or other-scout data "
        "(otherScoutProfileId, otherDetails, approvedFinalizationId) at any "
        "depth; an unjoined scout is refused (NOT_FOUND/FORBIDDEN), a "
        "READ-only share cannot sign up (FORBIDDEN), and a participant "
        "cannot cancel another scout's signup or cancel the event itself — "
        "event cancellation is a unit-admin operation on any unlocked "
        "status, and a scout's own signup self-cancellation stays inside "
        "the same self-service window as signup (the slot still ahead). "
        "No legacy suite: the Show & Sell design package "
        "(docs/specs/show_sell, commit 111bb574) is the provenance and "
        "tests/live_api/test_live_show_and_sell.py is the original "
        "coverage."
    ),
    "SEC-INVENTORY-CUSTODY-OCC": (
        "Inventory custody and order-fulfillment integrity: the unit "
        "campaign ledger is the only stock authority, so every inventory "
        "operation re-reads the caller's UnitAccessGrant — a campaign id "
        "outside the caller's authorized Unit answers NOT_FOUND without "
        "disclosing existence, and a global application ADMIN with no Unit "
        "grant gets no implicit access. Stock moves only through bounded "
        "ledger rules: a receipt or adjustment that would drive physical "
        "stock below zero or below the sold-in-possession balance is a "
        "CONFLICT, a missing required reason is INVALID_INPUT, a council "
        "on-order balance may never go negative, a Scout issue may not "
        "exceed the unassigned kernel balance, a multi-product Scout "
        "return batch is all-or-nothing, and a custody-consuming order "
        "draws min(quantity, custody) — never negative, never deducting "
        "kernel stock twice. The unit order view is strictly PII-redacted "
        "(no buyer name, phone, address, email, payment method, notes, or "
        "totals), fulfilled lines keep their identity under updates, "
        "unit-linked or fulfilled orders refuse deletion, a fulfillment "
        "admits at most one reversal with kernel stock restored only for "
        "KERNEL_STOCK sources, and a concurrent fulfillment race yields "
        "exactly one winner and one CONFLICT with no over-fulfillment. No "
        "legacy suite: the Show & Sell design package (docs/specs/show_sell, "
        "commit 111bb574) is the provenance and "
        "tests/live_api/test_live_inventory_and_fulfillment.py is the "
        "original coverage."
    ),
}

# Every one of the 119 root operations mapped to the contract(s) whose security
# property governs it. The two boundary contracts (SEC-AUTH-ANON,
# SEC-AUTH-APIKEY) map to the surfaces they define — the own-account operations
# and the API-key operations respectively — while every domain operation maps
# to the domain contract that owns its authorization rule. The live suite's
# boundary tests reference the operations directly; this map is the manifest's
# statement of ownership, not an exhaustive list of every test that touches an
# operation.
OPERATION_TO_CONTRACT: dict[str, tuple[str, ...]] = {
    # -- Cognito-only Queries -------------------------------------------------
    "getMyAccount": ("SEC-AUTH-ANON",),
    "getProfile": ("SEC-PROFILE-AUTHZ",),
    "listMyProfiles": ("SEC-PROFILE-AUTHZ",),
    "listMyShares": ("SEC-SHARE-ESCALATION",),
    "getCampaignPublicOrderSettings": ("SEC-PUBLIC-ORDERS", "SEC-CAMPAIGN-ORDER-AUTHZ"),
    "getCampaign": ("SEC-CAMPAIGN-ORDER-AUTHZ",),
    "listCampaignsByProfile": ("SEC-CAMPAIGN-ORDER-AUTHZ",),
    "getCatalog": ("SEC-CATALOG-ADMIN-MFA",),
    "listManagedCatalogs": ("SEC-CATALOG-ADMIN-MFA",),
    "listMyCatalogs": ("SEC-CATALOG-ADMIN-MFA",),
    "listCatalogsInUse": ("SEC-CATALOG-ADMIN-MFA",),
    "getOrder": ("SEC-CAMPAIGN-ORDER-AUTHZ",),
    "listOrdersByCampaign": ("SEC-CAMPAIGN-ORDER-AUTHZ",),
    "listSharesByProfile": ("SEC-SHARE-ESCALATION",),
    "listInvitesByProfile": ("SEC-SHARE-ESCALATION",),
    "myPaymentMethods": ("SEC-PAYMENT-QR-S3-OCC",),
    "paymentMethodsForProfile": ("SEC-PAYMENT-QR-S3-OCC", "SEC-PROFILE-AUTHZ"),
    "adminListUsers": ("SEC-CATALOG-ADMIN-MFA",),
    "adminSearchUser": ("SEC-CATALOG-ADMIN-MFA",),
    "adminGetUserProfiles": ("SEC-CATALOG-ADMIN-MFA",),
    "adminGetUserCatalogs": ("SEC-CATALOG-ADMIN-MFA",),
    "adminGetUserCampaigns": ("SEC-CATALOG-ADMIN-MFA",),
    "adminGetProfileShares": ("SEC-CATALOG-ADMIN-MFA", "SEC-SHARE-ESCALATION"),
    # -- API-key Queries -------------------------------------------------------
    "publicGetOrderOffer": ("SEC-PUBLIC-ORDERS", "SEC-AUTH-APIKEY"),
    "publicGetOrderReceipt": ("SEC-PUBLIC-ORDERS", "SEC-AUTH-APIKEY"),
    # -- Cognito-only Mutations ------------------------------------------------
    "updateMyAccount": ("SEC-AUTH-ANON",),
    "updateMyPreferences": ("SEC-AUTH-ANON",),
    "deleteMyAccount": ("SEC-AUTH-ANON",),
    "createSellerProfile": ("SEC-PROFILE-AUTHZ",),
    "updateSellerProfile": ("SEC-PROFILE-AUTHZ",),
    "deleteSellerProfile": ("SEC-PROFILE-AUTHZ",),
    "createCampaign": ("SEC-CAMPAIGN-ORDER-AUTHZ",),
    "updateCampaign": ("SEC-CAMPAIGN-ORDER-AUTHZ",),
    "deleteCampaign": ("SEC-CAMPAIGN-ORDER-AUTHZ",),
    "updateCampaignPublicOrderSettings": ("SEC-PUBLIC-ORDERS", "SEC-CAMPAIGN-ORDER-AUTHZ"),
    "createCatalog": ("SEC-CATALOG-ADMIN-MFA",),
    "updateCatalog": ("SEC-CATALOG-ADMIN-MFA",),
    "deleteCatalog": ("SEC-CATALOG-ADMIN-MFA",),
    "createOrder": ("SEC-CAMPAIGN-ORDER-AUTHZ",),
    "updateOrder": ("SEC-CAMPAIGN-ORDER-AUTHZ",),
    "deleteOrder": ("SEC-CAMPAIGN-ORDER-AUTHZ",),
    "createProfileInvite": ("SEC-SHARE-ESCALATION",),
    "deleteProfileInvite": ("SEC-REVOCATION",),
    "redeemProfileInvite": ("SEC-SHARE-ESCALATION",),
    "shareProfileDirect": ("SEC-SHARE-ESCALATION",),
    "revokeShare": ("SEC-REVOCATION",),
    "transferProfileOwnership": ("SEC-PROFILE-AUTHZ", "SEC-SHARE-ESCALATION"),
    "createPaymentMethod": ("SEC-PAYMENT-QR-S3-OCC",),
    "updatePaymentMethod": ("SEC-PAYMENT-QR-S3-OCC",),
    "deletePaymentMethod": ("SEC-PAYMENT-QR-S3-OCC",),
    "requestPaymentMethodQRCodeUpload": ("SEC-PAYMENT-QR-S3-OCC",),
    "confirmPaymentMethodQRCodeUpload": ("SEC-PAYMENT-QR-S3-OCC",),
    "deletePaymentMethodQRCode": ("SEC-PAYMENT-QR-S3-OCC",),
    "adminResetUserPassword": ("SEC-CATALOG-ADMIN-MFA",),
    "adminPurgeUserAccount": ("SEC-CATALOG-ADMIN-MFA",),
    "adminDeleteUserOrders": ("SEC-CATALOG-ADMIN-MFA",),
    "adminDeleteUserCampaigns": ("SEC-CATALOG-ADMIN-MFA",),
    "adminDeleteUserShares": ("SEC-CATALOG-ADMIN-MFA",),
    "adminDeleteUserProfiles": ("SEC-CATALOG-ADMIN-MFA",),
    "adminDeleteShare": ("SEC-CATALOG-ADMIN-MFA", "SEC-REVOCATION"),
    "createManagedCatalog": ("SEC-CATALOG-ADMIN-MFA",),
    # -- Show & Sell unit operations (rebuild slice 2) --------------------------
    "myUnits": ("SEC-UNIT-TENANT-ISOLATION",),
    "unit": ("SEC-UNIT-TENANT-ISOLATION",),
    "createUnit": ("SEC-UNIT-TENANT-ISOLATION",),
    "updateUnit": ("SEC-UNIT-TENANT-ISOLATION",),
    "createUnitCampaign": ("SEC-UNIT-TENANT-ISOLATION",),
    "updateUnitCampaign": ("SEC-UNIT-TENANT-ISOLATION",),
    "unitCampaignJoinInfo": ("SEC-UNIT-TENANT-ISOLATION",),
    "joinUnitCampaign": ("SEC-UNIT-TENANT-ISOLATION",),
    "removeUnitCampaignMembership": ("SEC-UNIT-TENANT-ISOLATION",),
    "revokeUnitAccessGrant": ("SEC-UNIT-TENANT-ISOLATION",),
    "createUnitInvite": ("SEC-UNIT-INVITE-THROTTLE", "SEC-UNIT-TENANT-ISOLATION"),
    "revokeUnitInvite": ("SEC-UNIT-INVITE-THROTTLE", "SEC-UNIT-TENANT-ISOLATION"),
    "redeemUnitInvite": ("SEC-UNIT-INVITE-THROTTLE", "SEC-UNIT-TENANT-ISOLATION"),
    "unitPaymentMethodQrDownloadUrl": ("SEC-UNIT-QR-S3-IMMUTABILITY", "SEC-UNIT-TENANT-ISOLATION"),
    "participantPaymentMethodQrDownloadUrl": ("SEC-UNIT-QR-S3-IMMUTABILITY", "SEC-UNIT-TENANT-ISOLATION"),
    "upsertUnitPaymentMethod": ("SEC-UNIT-QR-S3-IMMUTABILITY", "SEC-UNIT-TENANT-ISOLATION"),
    "requestUnitPaymentMethodQrUpload": ("SEC-UNIT-QR-S3-IMMUTABILITY", "SEC-UNIT-TENANT-ISOLATION"),
    "confirmUnitPaymentMethodQrUpload": ("SEC-UNIT-QR-S3-IMMUTABILITY", "SEC-UNIT-TENANT-ISOLATION"),
    "deleteUnitPaymentMethodQrCode": ("SEC-UNIT-QR-S3-IMMUTABILITY", "SEC-UNIT-TENANT-ISOLATION"),
    # -- Inventory & fulfillment (rebuild slice 3) ------------------------------
    "unitCampaignInventory": ("SEC-INVENTORY-CUSTODY-OCC",),
    "inventoryMovements": ("SEC-INVENTORY-CUSTODY-OCC",),
    "unitScoutCampaignOrders": ("SEC-INVENTORY-CUSTODY-OCC",),
    "recordInventoryReceipt": ("SEC-INVENTORY-CUSTODY-OCC",),
    "recordInventoryReceipts": ("SEC-INVENTORY-CUSTODY-OCC",),
    "adjustInventory": ("SEC-INVENTORY-CUSTODY-OCC",),
    "adjustCouncilOnOrder": ("SEC-INVENTORY-CUSTODY-OCC",),
    "issueStockToScout": ("SEC-INVENTORY-CUSTODY-OCC",),
    "issueStockBatchToScout": ("SEC-INVENTORY-CUSTODY-OCC",),
    "returnStockFromScout": ("SEC-INVENTORY-CUSTODY-OCC",),
    "fulfillIndividualOrderLine": ("SEC-INVENTORY-CUSTODY-OCC",),
    "reverseIndividualOrderFulfillment": ("SEC-INVENTORY-CUSTODY-OCC",),
    # -- Show & Sell scheduling (rebuild slice 3B) ------------------------------
    # Unit-admin ops are grant-bound (tenant isolation) and move ledger stock
    # (inventory custody); the three participant-facing ops are additionally
    # held to the participant-safe projection contract.
    "unitCampaignShowAndSells": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "showAndSellSchedule": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "createShowAndSell": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "updateShowAndSell": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "cancelShowAndSell": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "createShowAndSellSlots": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "upsertShowAndSellSlot": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "deleteShowAndSellSlot": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "confirmShowAndSellWork": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "assignShowAndSellInventory": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "scoutCampaignOpportunities": ("SEC-PARTICIPANT-PROJECTION", "SEC-UNIT-TENANT-ISOLATION"),
    "signupScoutForShowAndSellSlot": ("SEC-PARTICIPANT-PROJECTION", "SEC-UNIT-TENANT-ISOLATION"),
    "cancelShowAndSellSignup": ("SEC-PARTICIPANT-PROJECTION", "SEC-UNIT-TENANT-ISOLATION"),
    # -- Show & Sell sales, we-owe, and finalization (rebuild slice 4) -----------
    # The three queries read the event's dataset, obligations, and scout credit
    # summaries; the eight mutations record, correct, and void sales, reserve
    # and fulfill we-owe stock, and settle or reopen the event. All eleven are
    # grant-bound (tenant isolation) and move ledger stock or settle cash
    # (inventory custody OCC).
    "showAndSellDataset": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "unitCampaignWeOweObligations": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "unitCampaignCreditSummaries": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "createShowAndSellSale": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "correctShowAndSellSale": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "voidShowAndSellSale": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "setWeOweReservation": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "fulfillWeOwe": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "updateShowAndSellRoundingDraft": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "finalizeShowAndSell": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "reopenShowAndSell": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    # -- Unit & scout campaign reporting datasets (rebuild slice 6A) ------------
    # Unit-admin dataset reads are grant-bound (tenant isolation) and read the
    # campaign's ledger stock (inventory custody OCC); the scout-facing dataset
    # read is the participant-safe projection of a seller campaign, gated by
    # profile authorization.
    "unitCampaignDataset": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "unitCampaignOrderLines": ("SEC-UNIT-TENANT-ISOLATION", "SEC-INVENTORY-CUSTODY-OCC"),
    "scoutCampaignDataset": ("SEC-PARTICIPANT-PROJECTION", "SEC-PROFILE-AUTHZ"),
    # -- API-key Mutation ------------------------------------------------------
    "publicCreateOrder": ("SEC-PUBLIC-ORDERS", "SEC-AUTH-APIKEY"),
}
