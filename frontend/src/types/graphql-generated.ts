export type Maybe<T> = T | null | undefined;
export type InputMaybe<T> = T | null | undefined;
export type Exact<T extends { [key: string]: unknown }> = { [K in keyof T]: T[K] };
export type MakeOptional<T, K extends keyof T> = Omit<T, K> & { [SubKey in K]?: Maybe<T[SubKey]> };
export type MakeMaybe<T, K extends keyof T> = Omit<T, K> & { [SubKey in K]: Maybe<T[SubKey]> };
export type MakeEmpty<T extends { [key: string]: unknown }, K extends keyof T> = { [_ in K]?: never };
export type Incremental<T> = T | { [P in keyof T]?: P extends ' $fragmentName' | '__typename' ? T[P] : never };
/** All built-in and custom scalars, mapped to their actual values */
export type Scalars = {
  ID: { input: string; output: string };
  String: { input: string; output: string };
  Boolean: { input: boolean; output: boolean };
  Int: { input: number; output: number };
  Float: { input: number; output: number };
  /** A calendar date without a time component in ISO-8601 format (for example 2025-01-15). Used for campaign start and end windows. */
  AWSDate: { input: string; output: string };
  /** A timestamp with timezone in ISO-8601 format (for example 2025-01-15T12:30:00Z). Used for created/updated times and order/campaign event dates. */
  AWSDateTime: { input: string; output: string };
  /** An RFC-5322 email address. */
  AWSEmail: { input: string; output: string };
  /** An arbitrary JSON value (object, array, or scalar). Used for the Account preferences blob and S3 upload form fields. */
  AWSJSON: { input: Record<string, unknown>; output: Record<string, unknown> };
  /** A phone number. */
  AWSPhone: { input: string; output: string };
  /** An RFC-3986 URL. */
  AWSURL: { input: string; output: string };
};

/**
 * An authenticated user's account, stored in the Accounts table.
 *
 * `getMyAccount` creates the row automatically on first read if it does not yet exist. `preferences` is an opaque JSON blob managed with `updateMyPreferences`.
 */
export type GqlAccount = {
  __typename?: 'Account';
  /** The account's unique ID (the Cognito user sub, with the ACCOUNT# prefix). */
  accountId: Scalars['ID']['output'];
  /** City, used for unit identification when a scout unit is specified. */
  city?: Maybe<Scalars['String']['output']>;
  /** When the account was first created. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** The account's Cognito email address. */
  email: Scalars['AWSEmail']['output'];
  /** The account's last name. */
  familyName?: Maybe<Scalars['String']['output']>;
  /** The account's first name. */
  givenName?: Maybe<Scalars['String']['output']>;
  /** A free-form JSON blob of user preferences, managed via updateMyPreferences. */
  preferences?: Maybe<Scalars['AWSJSON']['output']>;
  /** State (postal code), used for unit identification when a scout unit is specified. */
  state?: Maybe<Scalars['String']['output']>;
  /** The scout unit number (a positive integer), set together with unitType. */
  unitNumber?: Maybe<Scalars['Int']['output']>;
  /** The scout unit type (for example Pack, Troop, Crew, Ship, Post). */
  unitType?: Maybe<Scalars['String']['output']>;
  /** When the account was last modified. */
  updatedAt: Scalars['AWSDateTime']['output'];
};

/** A physical mailing address. */
export type GqlAddress = {
  __typename?: 'Address';
  /** City. */
  city?: Maybe<Scalars['String']['output']>;
  /** State. */
  state?: Maybe<Scalars['String']['output']>;
  /** Street address. */
  street?: Maybe<Scalars['String']['output']>;
  /** ZIP/postal code. */
  zipCode?: Maybe<Scalars['String']['output']>;
};

/** Input for a physical mailing address. */
export type GqlAddressInput = {
  /** City. */
  city?: InputMaybe<Scalars['String']['input']>;
  /** State. */
  state?: InputMaybe<Scalars['String']['input']>;
  /** Street address. */
  street?: InputMaybe<Scalars['String']['input']>;
  /** ZIP/postal code. */
  zipCode?: InputMaybe<Scalars['String']['input']>;
};

/** Input for adjustCouncilOnOrder. Applies a signed correction to the council on-order quantity. */
export type GqlAdjustCouncilOnOrderInput = {
  /** The position version the caller read; the write is refused when it is stale. */
  expectedVersion?: InputMaybe<Scalars['Int']['input']>;
  /** A client-chosen key that makes the adjustment idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The product's ID. */
  productId: Scalars['ID']['input'];
  /** Signed change to the council on-order quantity (nonzero). */
  quantityDelta: Scalars['Int']['input'];
  /** Free-text reason recorded with the movement. */
  reason?: InputMaybe<Scalars['String']['input']>;
  /** The unit campaign the adjustment belongs to. */
  unitCampaignId: Scalars['ID']['input'];
};

/** Input for adjustInventory. Applies a signed correction to the kernel physical stock. */
export type GqlAdjustInventoryInput = {
  /** The position version the caller read; the write is refused when it is stale. */
  expectedVersion?: InputMaybe<Scalars['Int']['input']>;
  /** A client-chosen key that makes the adjustment idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The product's ID. */
  productId: Scalars['ID']['input'];
  /** Signed change to the kernel physical stock (nonzero). */
  quantityDelta: Scalars['Int']['input'];
  /** Free-text reason; required because a correction must be explainable. */
  reason: Scalars['String']['input'];
  /** The unit campaign the adjustment belongs to. */
  unitCampaignId: Scalars['ID']['input'];
};

/** An admin view of a Cognito user, merging Cognito identity data with the stored Account record. Admin-only. */
export type GqlAdminUser = {
  __typename?: 'AdminUser';
  /** The user's Cognito sub (account ID). */
  accountId: Scalars['ID']['output'];
  /** When the Cognito user was created. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** Display name built from the stored Account's givenName and familyName, if present. */
  displayName?: Maybe<Scalars['String']['output']>;
  /** The user's Cognito email address. */
  email: Scalars['AWSEmail']['output'];
  /** Whether the user's email is verified in Cognito. */
  emailVerified: Scalars['Boolean']['output'];
  /** Whether the Cognito user is enabled. */
  enabled: Scalars['Boolean']['output'];
  /** Whether the user belongs to the ADMIN Cognito group. */
  isAdmin: Scalars['Boolean']['output'];
  /** When the Cognito user was last modified, if known. */
  lastModifiedAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** Cognito user status (for example CONFIRMED, UNCONFIRMED, or FORCE_CHANGE_PASSWORD). */
  status: Scalars['String']['output'];
};

/** A page of AdminUser results from adminListUsers, with a token for fetching the next page. */
export type GqlAdminUserConnection = {
  __typename?: 'AdminUserConnection';
  /** Token to pass to adminListUsers to fetch the next page, or null if there are no more results. */
  nextToken?: Maybe<Scalars['String']['output']>;
  /** The users on this page. */
  users: Array<GqlAdminUser>;
};

/** One product target in an inventory assignment: which product, and how much stock to reserve for the event. */
export type GqlAllocationTargetInput = {
  /** The product to allocate. */
  productId: Scalars['ID']['input'];
  /** The quantity to reserve; must be positive. */
  quantity: Scalars['Int']['input'];
};

/** A warning surfaced when an inventory assignment over-allocates a product beyond its sellable kernel stock. Warnings are advisory: the assignment still lands. */
export type GqlAllocationWarning = {
  __typename?: 'AllocationWarning';
  /** A stable machine-readable code identifying the warning. */
  code: Scalars['String']['output'];
  /** A human-readable explanation of the overage. */
  message: Scalars['String']['output'];
  /** How far past the sellable stock the assignment reaches. */
  overageQty: Scalars['Int']['output'];
  /** The over-allocated product's ID. */
  productId: Scalars['ID']['output'];
  /** The product's display name. */
  productName: Scalars['String']['output'];
  /** The product's sellable kernel stock quantity. */
  sellableKernelQty: Scalars['Int']['output'];
  /** The total quantity being assigned across events. */
  totalAssignedQty: Scalars['Int']['output'];
};

/** Input for assignShowAndSellInventory. Assigns kernel stock to the event's products; over-assignment lands with warnings. */
export type GqlAssignShowAndSellInventoryInput = {
  /** The event version the caller read; the write is refused when it is stale. */
  expectedVersion: Scalars['Int']['input'];
  /** A client-chosen key that makes the assignment idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The products and quantities to assign. */
  items: Array<GqlAllocationTargetInput>;
  /** The event to allocate stock for. */
  showAndSellId: Scalars['ID']['input'];
};

/** The result of assigning inventory to a Show & Sell event: the updated event, its allocations, the touched positions, and any over-allocation warnings. */
export type GqlAssignShowAndSellInventoryResult = {
  __typename?: 'AssignShowAndSellInventoryResult';
  /** Every allocation now recorded for the event. */
  allocations: Array<GqlEventInventoryAllocation>;
  /** The event whose allocations were written. */
  event: GqlShowAndSell;
  /** The inventory positions the assignment touched. */
  positions: Array<GqlInventoryPosition>;
  /** Warnings raised by the assignment; empty when every product stayed within stock. */
  warnings: Array<GqlAllocationWarning>;
};

/** A fundraising campaign owned by a seller profile, tied to a catalog for a season. */
export type GqlCampaign = {
  __typename?: 'Campaign';
  /** The campaign's unique ID (with the CAMPAIGN# prefix). */
  campaignId: Scalars['ID']['output'];
  /** The campaign's display name (for example "Fall" or "Spring"). */
  campaignName: Scalars['String']['output'];
  /** The campaign's year (for example 2024). */
  campaignYear: Scalars['Int']['output'];
  /** The catalog this campaign sells from. Returns the stored catalog (including soft-deleted ones), or null if the catalog is missing. */
  catalog?: Maybe<GqlCatalog>;
  /** The ID of the catalog this campaign sells from. */
  catalogId: Scalars['ID']['output'];
  /** The city, used (with unitType, unitNumber, and state) to identify the unit. */
  city?: Maybe<Scalars['String']['output']>;
  /** When the campaign was created. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** The campaign's end date, if set. */
  endDate?: Maybe<Scalars['AWSDateTime']['output']>;
  /** Whether the campaign is active. New campaigns are active by default; deactivating hides it from latest-campaign lookups. */
  isActive: Scalars['Boolean']['output'];
  /** The ID of the profile that owns this campaign. */
  profileId: Scalars['ID']['output'];
  /** The campaign's start date, if set. */
  startDate?: Maybe<Scalars['AWSDateTime']['output']>;
  /** The state, used (with unitType, unitNumber, and city) to identify the unit. */
  state?: Maybe<Scalars['String']['output']>;
  /** The number of orders placed in this campaign. */
  totalOrders?: Maybe<Scalars['Int']['output']>;
  /** The sum of order totalAmountCents across this campaign's orders, in integer cents. */
  totalRevenueCents?: Maybe<Scalars['Int']['output']>;
  /** The scout unit number; set together with city and state when unitType is provided. */
  unitNumber?: Maybe<Scalars['Int']['output']>;
  /** The scout unit type, if the campaign is scoped to a unit. */
  unitType?: Maybe<Scalars['String']['output']>;
  /** When the campaign was last updated. */
  updatedAt: Scalars['AWSDateTime']['output'];
};

/** A page of Campaign results from listCampaignsByProfile, with a token for fetching the next page. */
export type GqlCampaignConnection = {
  __typename?: 'CampaignConnection';
  /** The campaigns on this page. */
  campaigns: Array<GqlCampaign>;
  /** Token to pass to listCampaignsByProfile to fetch the next page, or null if there are no more results. */
  nextToken?: Maybe<Scalars['String']['output']>;
};

/** A generated report for a campaign (Excel or CSV), stored in S3 with a time-limited pre-signed download URL. */
export type GqlCampaignReport = {
  __typename?: 'CampaignReport';
  /** The ID of the campaign the report covers. */
  campaignId: Scalars['ID']['output'];
  /** When the report was requested and generated. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** When the pre-signed download URL expires. */
  expiresAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** The ID of the profile that owns the campaign. */
  profileId: Scalars['ID']['output'];
  /** The report's unique ID (with the REPORT# prefix). */
  reportId: Scalars['ID']['output'];
  /** A pre-signed S3 URL to download the report (valid for a few hours). */
  reportUrl?: Maybe<Scalars['AWSURL']['output']>;
  /** The report's generation status (COMPLETED once it has been generated and uploaded). */
  status: Scalars['String']['output'];
};

/** The state of a campaign's public order surface. */
export type GqlCampaignState =
  /** Public orders are disabled or the campaign is inactive. */
  | 'INACTIVE'
  /** Public orders are enabled and the campaign is active. */
  | 'OK';

/** Input for cancelShowAndSell. Cancels a scheduled or active event and releases its allocations. */
export type GqlCancelShowAndSellInput = {
  /** The event version the caller read; the write is refused when it is stale. */
  expectedVersion: Scalars['Int']['input'];
  /** A client-chosen key that makes the cancellation idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** Free-text reason; required because a cancellation must be explainable. */
  reason: Scalars['String']['input'];
  /** The event to cancel. */
  showAndSellId: Scalars['ID']['input'];
};

/** Input for cancelShowAndSellSignup. Cancels a scout's signup, freeing slot capacity. */
export type GqlCancelShowAndSellSignupInput = {
  /** The signup version the caller read; the write is refused when it is stale. */
  expectedVersion: Scalars['Int']['input'];
  /** A client-chosen key that makes the cancellation idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The scout profile whose signup is cancelled. */
  profileId: Scalars['ID']['input'];
  /** The event the signup belongs to. */
  showAndSellId: Scalars['ID']['input'];
  /** The slot the signup holds. */
  slotId: Scalars['ID']['input'];
};

/**
 * A catalog of products that campaigns sell from.
 *
 * `getCatalog` returns a catalog by ID only when it is public, admin-managed, or owned by the caller. `listManagedCatalogs` returns only public ADMIN_MANAGED catalogs and `listMyCatalogs` returns the caller's own catalogs; both exclude soft-deleted catalogs, which remain retrievable by ID by an authorized caller.
 */
export type GqlCatalog = {
  __typename?: 'Catalog';
  /** The catalog's unique ID (with the CATALOG# prefix). */
  catalogId: Scalars['ID']['output'];
  /** The catalog's display name. */
  catalogName: Scalars['String']['output'];
  /** Whether the catalog is admin-managed (global) or user-created. */
  catalogType: GqlCatalogType;
  /** When the catalog was created. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** Soft-delete flag. Set by deleteCatalog instead of removing the row; soft-deleted catalogs are hidden from list queries. */
  isDeleted?: Maybe<Scalars['Boolean']['output']>;
  /** Whether the catalog is public. Public admin-managed catalogs appear in listManagedCatalogs. */
  isPublic: Scalars['Boolean']['output'];
  /** The products in this catalog. */
  products: Array<GqlProduct>;
  /** When the catalog was last updated. */
  updatedAt: Scalars['AWSDateTime']['output'];
};

/** How a catalog is provisioned. */
export type GqlCatalogType =
  /** A global catalog created by an admin (via createManagedCatalog) that is available to every user. */
  | 'ADMIN_MANAGED'
  /** A catalog created by a regular user for use in their own campaigns. */
  | 'USER_CREATED';

/** Input for confirmShowAndSellWork. A unit admin confirms the work scouts logged for the event, one entry per scout slot. */
export type GqlConfirmShowAndSellWorkInput = {
  /** The event version the caller read; the write is refused when it is stale. */
  expectedVersion: Scalars['Int']['input'];
  /** A client-chosen key that makes the confirmation idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The event whose work is being confirmed. */
  showAndSellId: Scalars['ID']['input'];
  /** The per-scout work entries to confirm. */
  work: Array<GqlConfirmWorkEntryInput>;
};

/** Input for confirmUnitPaymentMethodQrUpload. Confirms a QR code upload after the S3 upload completes. */
export type GqlConfirmUnitPaymentMethodQrUploadInput = {
  /** The uploaded file's SHA-256 hex digest; the confirm step re-checks it against the request. */
  expectedSha256Hex: Scalars['String']['input'];
  /** The unit record's version the caller read; the write is refused when it is stale. */
  expectedUnitVersion: Scalars['Int']['input'];
  /** A client-chosen key that makes the confirm idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The payment method's ID. */
  paymentMethodId: Scalars['ID']['input'];
  /** The ID of the unit (the caller must be its admin). */
  unitId: Scalars['ID']['input'];
  /** The S3 key returned by requestUnitPaymentMethodQrUpload. */
  uploadS3Key: Scalars['String']['input'];
};

/** One scout's work entry inside a Show & Sell work confirmation. */
export type GqlConfirmWorkEntryInput = {
  /** The work minutes logged for the entry; must be non-negative. */
  actualMinutes: Scalars['Int']['input'];
  /** The scout profile whose work is being confirmed. */
  profileId: Scalars['ID']['input'];
  /** The slot the work was done in. */
  slotId: Scalars['ID']['input'];
};

/** The basis a unit uses to determine its council need. */
export type GqlCouncilNeedBasis =
  /** From assignments made after the fact. */
  | 'AFTER_ASSIGNMENTS'
  /** From the physical stock on hand. */
  | 'PHYSICAL_STOCK';

/** Input for createCampaign. Creates a new active campaign on a profile. */
export type GqlCreateCampaignInput = {
  /** The campaign's display name (for example "Fall" or "Spring"). */
  campaignName?: InputMaybe<Scalars['String']['input']>;
  /** The campaign's year (for example 2024). */
  campaignYear?: InputMaybe<Scalars['Int']['input']>;
  /** The ID of the catalog the campaign sells from. */
  catalogId?: InputMaybe<Scalars['ID']['input']>;
  /** The city, with unitType, unitNumber, and state, to identify the unit. */
  city?: InputMaybe<Scalars['String']['input']>;
  /** The campaign's end date. */
  endDate?: InputMaybe<Scalars['AWSDateTime']['input']>;
  /** The ID of the profile to create the campaign on (the caller must have WRITE access). */
  profileId: Scalars['ID']['input'];
  /** The campaign's start date. */
  startDate?: InputMaybe<Scalars['AWSDateTime']['input']>;
  /** The state, with unitType, unitNumber, and city, to identify the unit. */
  state?: InputMaybe<Scalars['String']['input']>;
  /** The scout unit number (a positive integer), with city and state. */
  unitNumber?: InputMaybe<Scalars['Int']['input']>;
  /** The scout unit type, to scope the campaign to a unit. */
  unitType?: InputMaybe<Scalars['String']['input']>;
};

/** Input for createCatalog and createManagedCatalog. Defines a catalog and its products. */
export type GqlCreateCatalogInput = {
  /** The catalog's display name. */
  catalogName: Scalars['String']['input'];
  /** Whether the catalog is public. */
  isPublic: Scalars['Boolean']['input'];
  /** The products to include in the catalog. */
  products: Array<GqlProductInput>;
};

/** Input for createOrder. Places a new order in a campaign. */
export type GqlCreateOrderInput = {
  /** The ID of the campaign the order belongs to. */
  campaignId: Scalars['ID']['input'];
  /** The customer's address. */
  customerAddress?: InputMaybe<GqlAddressInput>;
  /** The customer's name. */
  customerName: Scalars['String']['input'];
  /** The customer's phone number. */
  customerPhone?: InputMaybe<Scalars['String']['input']>;
  /** How the order's line items are fulfilled against unit inventory; omitted means NONE (no fulfillment bookkeeping). */
  fulfillmentMode?: InputMaybe<GqlOrderFulfillmentMode>;
  /** A client-chosen key that makes the create idempotent across retries; a replay returns the original order instead of writing a duplicate. */
  idempotencyKey?: InputMaybe<Scalars['String']['input']>;
  /** The products and quantities to order; prices are looked up from the campaign's catalog. */
  lineItems: Array<GqlLineItemInput>;
  /** Free-text notes about the order. */
  notes?: InputMaybe<Scalars['String']['input']>;
  /** When the order was placed. */
  orderDate: Scalars['AWSDateTime']['input'];
  /** The name of the payment method used for this order. */
  paymentMethod: Scalars['String']['input'];
  /** The ID of the profile the order belongs to (the caller must have WRITE access). */
  profileId: Scalars['ID']['input'];
};

/** Input for createProfileInvite. Creates a redeemable invite to join a profile (owner only). */
export type GqlCreateProfileInviteInput = {
  /** How many days until the invite expires; defaults to 14 if omitted. Must be an integer between 1 and 14. */
  expiresInDays?: InputMaybe<Scalars['Int']['input']>;
  /** The permissions the invite grants once redeemed (READ and/or WRITE). */
  permissions: Array<GqlPermissionType>;
  /** The ID of the profile to invite to (the caller must own it). */
  profileId: Scalars['ID']['input'];
};

/** Input for createSellerProfile. */
export type GqlCreateSellerProfileInput = {
  /** The seller's display name (required, up to 100 characters). */
  sellerName: Scalars['String']['input'];
};

/** Input for createShowAndSell. Schedules a new Show & Sell event on a unit campaign. */
export type GqlCreateShowAndSellInput = {
  /** A street address for the location, or null. */
  address?: InputMaybe<Scalars['String']['input']>;
  /** The instant the event window closes. */
  endAt: Scalars['AWSDateTime']['input'];
  /** A client-chosen key that makes the creation idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** Where the event takes place (required). */
  locationName: Scalars['String']['input'];
  /** How the event's sales are divided; omitted means the unit campaign's splitDefault. */
  splitMethod?: InputMaybe<GqlSplitMethod>;
  /** The instant the event window opens. */
  startAt: Scalars['AWSDateTime']['input'];
  /** The unit campaign hosting the event. */
  unitCampaignId: Scalars['ID']['input'];
  /** Whether the event reserves stock for we-owe obligations; omitted means the unit campaign's default. */
  weOweEnabled?: InputMaybe<Scalars['Boolean']['input']>;
};

/** Input for createUnitCampaign. Creates a unit campaign selling from the given catalog. */
export type GqlCreateUnitCampaignInput = {
  /** The campaign's name (for example "Fall" or "Spring"). */
  campaignName: Scalars['String']['input'];
  /** The campaign's year (for example 2024). */
  campaignYear: Scalars['Int']['input'];
  /** The ID of the catalog the unit campaign sells from. */
  catalogId: Scalars['ID']['input'];
  /** A client-chosen key that makes the create idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The ID of the unit (the caller must be its admin). */
  unitId: Scalars['ID']['input'];
};

/** Input for createUnit. Defines a new scout unit the caller administers. */
export type GqlCreateUnitInput = {
  /** The city the unit is based in. */
  city: Scalars['String']['input'];
  /** The basis the unit uses to determine its council need; the server default applies when omitted. */
  councilNeedBasis?: InputMaybe<GqlCouncilNeedBasis>;
  /** An optional friendly display name for the unit. */
  displayName?: InputMaybe<Scalars['String']['input']>;
  /** A client-chosen key that makes the create idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The split method new unit campaigns use by default; the server default applies when omitted. */
  splitDefault?: InputMaybe<GqlSplitMethod>;
  /** The state the unit is based in. */
  state: Scalars['String']['input'];
  /** The timezone the unit's schedules are interpreted in. */
  timezone: Scalars['String']['input'];
  /** The scout unit number (a positive integer). */
  unitNumber: Scalars['Int']['input'];
  /** The scout unit type (for example Pack, Troop, Crew, Ship, Post). */
  unitType: Scalars['String']['input'];
};

/** Input for createUnitInvite. Creates a redeemable invite to join a unit (admin only). */
export type GqlCreateUnitInviteInput = {
  /** How many days until the invite expires; the server default applies when omitted. */
  expiresInDays?: InputMaybe<Scalars['Int']['input']>;
  /** A client-chosen key that makes the create idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The ID of the unit to invite to (the caller must be its admin). */
  unitId: Scalars['ID']['input'];
};

/** Input for deleteShowAndSellSlot. Removes a slot that has no active signups. */
export type GqlDeleteShowAndSellSlotInput = {
  /** The slot version the caller read; the write is refused when it is stale. */
  expectedVersion: Scalars['Int']['input'];
  /** A client-chosen key that makes the delete idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The event owning the slot. */
  showAndSellId: Scalars['ID']['input'];
  /** The slot to delete. */
  slotId: Scalars['ID']['input'];
};

/** Input for deleteUnitPaymentMethodQrCode. Deletes the stored QR code for one of the unit's payment methods. */
export type GqlDeleteUnitPaymentMethodQrCodeInput = {
  /** The unit record's version the caller read; the write is refused when it is stale. */
  expectedUnitVersion: Scalars['Int']['input'];
  /** A client-chosen key that makes the delete idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The payment method's ID. */
  paymentMethodId: Scalars['ID']['input'];
  /** The ID of the unit (the caller must be its admin). */
  unitId: Scalars['ID']['input'];
};

/** The state of a product allocation reserved for a Show & Sell event. */
export type GqlEventAllocationStatus =
  /** The allocation was cancelled with the event. */
  | 'CANCELLED'
  /** Stock is assigned to the event and sellable for it. */
  | 'OPEN'
  /** Stock was released back to unassigned stock. */
  | 'RELEASED';

/** One product's stock allocation reserved for a Show & Sell event. `remainingQty` is what is still sellable; a sale reduces it as `soldQty` grows. */
export type GqlEventInventoryAllocation = {
  __typename?: 'EventInventoryAllocation';
  /** The quantity assigned to the event. */
  allocatedQty: Scalars['Int']['output'];
  /** The event window end this allocation's sales fall within. */
  endAt: Scalars['AWSDateTime']['output'];
  /** The allocated product's ID. */
  productId: Scalars['ID']['output'];
  /** The product's display name. */
  productName: Scalars['String']['output'];
  /** The quantity released back to unassigned stock. */
  releasedQty: Scalars['Int']['output'];
  /** The quantity still sellable (allocated minus sold minus released). */
  remainingQty: Scalars['Int']['output'];
  /** The Show & Sell event the allocation is reserved for. */
  showAndSellId: Scalars['ID']['output'];
  /** The quantity sold through the event. */
  soldQty: Scalars['Int']['output'];
  /** The event window this allocation's sales fall within. */
  startAt: Scalars['AWSDateTime']['output'];
  /** The allocation's state. */
  status: GqlEventAllocationStatus;
  /** The unit campaign the allocation belongs to. */
  unitCampaignId: Scalars['ID']['output'];
  /** The instant the allocation was last modified, or null. */
  updatedAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** The allocation's version; concurrent writers cannot lose an update. */
  version: Scalars['Int']['output'];
};

/** Input for fulfillIndividualOrderLine. Consumes stock for one line of one order. */
export type GqlFulfillIndividualOrderLineInput = {
  /** The order's fulfillment version the caller read; the write is refused when it is stale. */
  expectedFulfillmentVersion: Scalars['Int']['input'];
  /** A client-chosen key that makes the fulfillment idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The line item to fulfill. */
  lineItemId: Scalars['ID']['input'];
  /** The order's ID. */
  orderId: Scalars['ID']['input'];
  /** How many units to fulfill (at least 1, at most the line's remaining quantity). */
  quantity: Scalars['Int']['input'];
  /** Where the fulfilled stock comes from. */
  source: GqlOrderFulfillmentSource;
  /** The unit campaign the order belongs to. */
  unitCampaignId: Scalars['ID']['input'];
};

/** One inventory movement recorded on a unit campaign's ledger. Movements are append-only: the ledger's positions are the sum of their deltas. */
export type GqlInventoryMovement = {
  __typename?: 'InventoryMovement';
  /** The account that recorded the movement. */
  actorAccountId: Scalars['ID']['output'];
  /** Change to the council on-order quantity (signed). */
  councilOnOrderDelta: Scalars['Int']['output'];
  /** Change to scout custody stock (signed). */
  custodyDelta: Scalars['Int']['output'];
  /** The fulfillment the movement concerns, when fulfillment-keyed. */
  fulfillmentId?: Maybe<Scalars['ID']['output']>;
  /** The client-chosen key that made the write idempotent. */
  idempotencyKey: Scalars['String']['output'];
  /** The movement's ID. */
  movementId: Scalars['ID']['output'];
  /** What kind of movement this was. */
  movementType: GqlInventoryMovementType;
  /** When the movement was recorded. */
  occurredAt: Scalars['AWSDateTime']['output'];
  /** The order the movement concerns, when order-keyed. */
  orderId?: Maybe<Scalars['ID']['output']>;
  /** Change to the kernel physical stock (signed). */
  physicalDelta: Scalars['Int']['output'];
  /** The product the movement concerns. */
  productId: Scalars['ID']['output'];
  /** The scout profile the movement concerns, when scout-keyed. */
  profileId?: Maybe<Scalars['ID']['output']>;
  /** Free-text reason recorded with the movement. */
  reason?: Maybe<Scalars['String']['output']>;
  /** The show-and-sell event the movement concerns, when event-keyed. */
  showAndSellId?: Maybe<Scalars['ID']['output']>;
  /** Change to sold-in-possession stock (signed). */
  soldInPossessionDelta: Scalars['Int']['output'];
  /** The unit campaign the movement belongs to. */
  unitCampaignId: Scalars['ID']['output'];
};

/** A page of InventoryMovement results, with a token for fetching the next page. */
export type GqlInventoryMovementConnection = {
  __typename?: 'InventoryMovementConnection';
  /** The movements on this page. */
  items: Array<GqlInventoryMovement>;
  /** Token to pass to inventoryMovements to fetch the next page, or null if there are no more results. */
  nextToken?: Maybe<Scalars['String']['output']>;
};

/** Every kind of inventory movement recorded on a unit campaign's ledger. */
export type GqlInventoryMovementType =
  /** A manual correction of the kernel physical stock. */
  | 'ADJUSTMENT'
  /** A correction of the council on-order quantity. */
  | 'COUNCIL_ON_ORDER_ADJUSTMENT'
  /** Stock assigned to a seller's campaign. */
  | 'EVENT_ASSIGN'
  /** An assignment auto-reduced by the council-need rules. */
  | 'EVENT_AUTO_REDUCE'
  /** An assignment released back to unassigned stock. */
  | 'EVENT_RELEASE'
  /** A return's stock variance recorded against the sale. */
  | 'EVENT_RETURN_VARIANCE'
  /** A sale recorded against assigned stock. */
  | 'EVENT_SALE'
  /** A correction of a recorded sale. */
  | 'EVENT_SALE_CORRECTION'
  /** A sale voided entirely. */
  | 'EVENT_SALE_VOID'
  /** An order fulfillment that consumed council on-order stock. */
  | 'ORDER_COUNCIL_FULFILLMENT'
  /** An order fulfillment that consumed stock from a scout's custody. */
  | 'ORDER_CUSTODY_FULFILLMENT'
  /** A reversal of an order fulfillment, returning its stock. */
  | 'ORDER_FULFILLMENT_REVERSAL'
  /** An order fulfillment that consumed kernel physical stock. */
  | 'ORDER_KERNEL_FULFILLMENT'
  /** Stock received into the unit campaign's ledger. */
  | 'RECEIPT'
  /** Stock issued from the kernel stock into a scout's custody. */
  | 'SCOUT_ISSUE'
  /** Stock returned from a scout's custody back to the ledger. */
  | 'SCOUT_RETURN'
  /** A we-owe obligation fulfilled from its reserve. */
  | 'WE_OWE_FULFILL'
  /** A we-owe reserve released back to stock. */
  | 'WE_OWE_RELEASE'
  /** Stock reserved for the unit's outstanding we-owe obligations. */
  | 'WE_OWE_RESERVE';

/** One product's inventory position on a unit campaign's ledger. Every quantity is an integer; the position is a derived snapshot, versioned so concurrent writers cannot lose an update. */
export type GqlInventoryPosition = {
  __typename?: 'InventoryPosition';
  /** The council demand the position actually implies. */
  actualCouncilDemandQty: Scalars['Int']['output'];
  /** Council stock needed under the AFTER_ASSIGNMENTS basis. */
  afterAssignmentsCouncilNeed: Scalars['Int']['output'];
  /** Stock assigned to seller campaigns and not yet sold. */
  assignedOpenQty: Scalars['Int']['output'];
  /** Assigned stock exceeding what the kernel holds (an overage the ledger tracks). */
  assignmentOverageQty: Scalars['Int']['output'];
  /** Council on-order quantity (stock the council is expected to supply). */
  councilOnOrderQty: Scalars['Int']['output'];
  /** Physical stock the unit has on hand (kernel stock). */
  kernelPhysicalQty: Scalars['Int']['output'];
  /** Council stock needed under the PHYSICAL_STOCK basis. */
  physicalStockCouncilNeed: Scalars['Int']['output'];
  /** The product's ID. */
  productId: Scalars['ID']['output'];
  /** The product's display name. */
  productName: Scalars['String']['output'];
  /** Kernel physical stock that is sellable (not reserved by assignments). */
  sellableKernelQty: Scalars['Int']['output'];
  /** Stock issued to scouts and not yet sold or returned (sold in possession). */
  soldInPossessionQty: Scalars['Int']['output'];
  /** Total unit-owned stock not yet delivered to buyers. */
  totalUnitOwnedUndeliveredQty: Scalars['Int']['output'];
  /** Kernel physical stock not covered by any assignment. */
  unassignedKernelQty: Scalars['Int']['output'];
  /** We-owe obligations not yet covered by reserved stock. */
  uncoveredWeOweQty: Scalars['Int']['output'];
  /** Individual (non-council) demand not yet fulfilled. */
  unfulfilledIndividualQty: Scalars['Int']['output'];
  /** When the position was last modified. */
  updatedAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** The position record's optimistic-locking version. */
  version: Scalars['Int']['output'];
  /** Stock held in scouts' custody (issued, not yet sold or returned). */
  withScoutQty: Scalars['Int']['output'];
};

/** Input for issueStockToScout. Moves stock from the kernel stock into a scout's custody. */
export type GqlIssueStockToScoutInput = {
  /** The seller campaign the stock is issued for. */
  campaignId: Scalars['ID']['input'];
  /** A client-chosen key that makes the issue idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The product's ID. */
  productId: Scalars['ID']['input'];
  /** The seller profile receiving the stock. */
  profileId: Scalars['ID']['input'];
  /** How many units are issued (at least 1). */
  quantity: Scalars['Int']['input'];
  /** Free-text reason recorded with the movement. */
  reason?: InputMaybe<Scalars['String']['input']>;
  /** The unit campaign the issue belongs to. */
  unitCampaignId: Scalars['ID']['input'];
};

/** Input for joinUnitCampaign. Joins a unit campaign with its join code, linking one of the caller's profiles. */
export type GqlJoinUnitCampaignInput = {
  /** The ID of the seller's campaign to link. */
  campaignId: Scalars['ID']['input'];
  /** A client-chosen key that makes the join idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The unit campaign's join code. */
  joinCode: Scalars['String']['input'];
  /** The ID of the seller profile to link to the unit campaign. */
  profileId: Scalars['ID']['input'];
};

/** A single product line within an order. */
export type GqlLineItem = {
  __typename?: 'LineItem';
  /** How much of the line's quantity has been fulfilled from stock. */
  fulfilledQuantity?: Maybe<Scalars['Int']['output']>;
  /** The line item's ID, stable across updates so fulfillments can address it. */
  lineItemId?: Maybe<Scalars['ID']['output']>;
  /** The product's unit price captured from the catalog at order time, in integer cents. */
  pricePerUnitCents: Scalars['Int']['output'];
  /** The ID of the product. */
  productId: Scalars['ID']['output'];
  /** The product's display name. */
  productName: Scalars['String']['output'];
  /** The quantity ordered. */
  quantity: Scalars['Int']['output'];
  /** quantity times pricePerUnitCents. */
  subtotalCents: Scalars['Int']['output'];
};

/** Input for a product line within an order; the price is looked up from the catalog. */
export type GqlLineItemInput = {
  /** The line item's ID. Omit it to have one generated; pass the existing ID back on updateOrder to preserve it so fulfillments keep addressing the same line. */
  lineItemId?: InputMaybe<Scalars['ID']['input']>;
  /** The ID of the product to order. */
  productId: Scalars['ID']['input'];
  /** The quantity to order (at least 1). */
  quantity: Scalars['Int']['input'];
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation = {
  __typename?: 'Mutation';
  /** Apply a signed correction to the council on-order quantity. Returns the updated position. */
  adjustCouncilOnOrder: GqlInventoryPosition;
  /** Apply a signed correction to the kernel physical stock. Returns the updated position. */
  adjustInventory: GqlInventoryPosition;
  /** Delete a specific share, revoking that account's access to a profile (admin only). Returns true on success. */
  adminDeleteShare: Scalars['Boolean']['output'];
  /** Delete all campaigns across all profiles owned by the given account (admin only). Returns the number of campaigns deleted. */
  adminDeleteUserCampaigns: Scalars['Int']['output'];
  /** Delete all orders across all campaigns of all profiles owned by the given account (admin only). Returns the number of orders deleted. */
  adminDeleteUserOrders: Scalars['Int']['output'];
  /** Delete all profiles owned by the given account (admin only). Returns the number of profiles deleted. */
  adminDeleteUserProfiles: Scalars['Int']['output'];
  /** Delete all shares across all profiles owned by the given account (admin only). Returns the number of shares deleted. */
  adminDeleteUserShares: Scalars['Int']['output'];
  /** Delete the account record and the Cognito user for an account whose per-entity data the caller has already deleted (admin only). The caller cannot purge their own account. Catalogs are never deleted. Returns true on success. */
  adminPurgeUserAccount: Scalars['Boolean']['output'];
  /** Send a password-reset email to a user by email (admin only). Returns true once the reset is initiated. */
  adminResetUserPassword: Scalars['Boolean']['output'];
  /** Assign kernel stock to the event's products; over-assignment lands with warnings. Returns the updated event with its allocations, positions, and warnings. */
  assignShowAndSellInventory: GqlAssignShowAndSellInventoryResult;
  /** Cancel a scheduled or active Show & Sell event and release its allocations. Returns the updated event. */
  cancelShowAndSell: GqlShowAndSell;
  /** Cancel a scout's signup, freeing slot capacity. Returns the participant-safe signup. */
  cancelShowAndSellSignup: GqlParticipantSignup;
  /** Confirm a QR code upload for a payment method after the S3 upload completes. Returns the updated payment method. */
  confirmPaymentMethodQRCodeUpload: GqlPaymentMethod;
  /** A unit admin confirms the work scouts logged for the event. Returns the updated signups. */
  confirmShowAndSellWork: Array<GqlShowAndSellSignup>;
  /** Confirm a QR code upload for a unit payment method after the S3 upload completes. Returns the updated payment method. */
  confirmUnitPaymentMethodQrUpload: GqlUnitPaymentMethod;
  /** Create a new active campaign on a profile the caller has write access to. Returns the created campaign. */
  createCampaign: GqlCampaign;
  /** Create a catalog owned by the caller. Returns the created catalog. */
  createCatalog: GqlCatalog;
  /** Create an admin-managed global catalog available to all users (admin only). Returns the created catalog. */
  createManagedCatalog: GqlCatalog;
  /** Place a new order in a campaign on a profile the caller has write access to. Returns the created order. */
  createOrder: GqlOrder;
  /** Create a new payment method for the caller. The name must be unique and not a reserved name (Cash or Check). Returns the created payment method. */
  createPaymentMethod: GqlPaymentMethod;
  /** Create a redeemable invite to join a profile the caller owns. Returns the created invite. */
  createProfileInvite: GqlProfileInvite;
  /** Create a new seller profile owned by the caller. Returns the created profile. */
  createSellerProfile: GqlSellerProfile;
  /** Schedule a new Show & Sell event on a unit campaign. Returns the created event. */
  createShowAndSell: GqlShowAndSell;
  /** Create a scout unit the caller administers. Returns the created unit. */
  createUnit: GqlUnit;
  /** Create a unit campaign the caller administers, selling from the given catalog. Returns the created unit campaign. */
  createUnitCampaign: GqlUnitCampaign;
  /** Create a redeemable invite to join a unit the caller administers. Returns the created invite. */
  createUnitInvite: GqlUnitInvite;
  /** Delete a campaign and all of its orders, on a profile the caller has write access to. Returns true on success. */
  deleteCampaign: Scalars['Boolean']['output'];
  /** Soft-delete a catalog the caller owns (it is hidden from list queries but kept for reference). Returns true on success. */
  deleteCatalog: Scalars['Boolean']['output'];
  /** Delete the caller's account and all associated data (profiles, campaigns, orders, shares, and invites; catalogs are preserved) and remove the user from Cognito. Returns true on success. */
  deleteMyAccount: Scalars['Boolean']['output'];
  /** Delete an order on a profile the caller has write access to. Returns true on success. */
  deleteOrder: Scalars['Boolean']['output'];
  /** Delete one of the caller's payment methods and its stored QR code. Returns true on success. */
  deletePaymentMethod: Scalars['Boolean']['output'];
  /** Delete the stored QR code for a payment method. Returns true on success. */
  deletePaymentMethodQRCode: Scalars['Boolean']['output'];
  /** Delete (revoke) an invite on a profile the caller owns. Returns true on success. */
  deleteProfileInvite: Scalars['Boolean']['output'];
  /** Delete a seller profile the caller owns, along with all of its campaigns, orders, shares, and invites. Returns true on success. */
  deleteSellerProfile: Scalars['Boolean']['output'];
  /** Delete a slot with no active signups. Returns the updated event. */
  deleteShowAndSellSlot: GqlShowAndSell;
  /** Delete the stored QR code for one of the unit's payment methods. Returns the updated payment method. */
  deleteUnitPaymentMethodQrCode: GqlUnitPaymentMethod;
  /** Consume stock for one line of one order and record the fulfillment. Returns the updated order. */
  fulfillIndividualOrderLine: GqlUnitOrder;
  /** Move stock from the kernel stock into a scout's custody. Returns the updated custody balance. */
  issueStockToScout: GqlScoutCustodyBalance;
  /** Join a unit campaign with its join code, linking one of the caller's profiles. Returns the created membership. */
  joinUnitCampaign: GqlUnitCampaignMembership;
  /** Place a public order on a campaign whose share token is in the request. Returns the buyer's receipt. A never-enabled campaign, a disabled campaign, and a bad token all return NOT_FOUND so probing cannot distinguish them; a campaign at its order cap returns PUBLIC_ORDER_LIMIT_EXCEEDED. */
  publicCreateOrder: GqlPublicOrderReceipt;
  /** Record stock received into a unit campaign's ledger. Returns the updated position. */
  recordInventoryReceipt: GqlInventoryPosition;
  /** Redeem an invite code to grant the caller access to a profile. Returns the created share. */
  redeemProfileInvite: GqlShare;
  /** Redeem a unit invite code to gain UNIT_ADMIN access to the unit. Returns the created access grant. */
  redeemUnitInvite: GqlUnitAccessGrant;
  /** Remove a seller's membership from a unit campaign the caller administers. Returns the updated membership. */
  removeUnitCampaignMembership: GqlUnitCampaignMembership;
  /** Get pre-signed S3 credentials to upload a QR code for one of the caller's payment methods. */
  requestPaymentMethodQRCodeUpload: GqlS3UploadInfo;
  /** Get pre-signed S3 POST credentials to upload a QR code for one of the unit's payment methods. */
  requestUnitPaymentMethodQrUpload: GqlUnitQrUploadResponse;
  /** Return stock from a scout's custody back to the ledger. Returns the positions and custody balances the return rewrote. */
  returnStockFromScout: GqlReturnStockFromScoutResult;
  /** Reverse one order fulfillment, returning its stock. Returns the updated order. */
  reverseIndividualOrderFulfillment: GqlUnitOrder;
  /** Remove a share's access to a profile the caller owns. Returns true on success. */
  revokeShare: Scalars['Boolean']['output'];
  /** Revoke an account's access grant to a unit the caller administers. Returns true on success. */
  revokeUnitAccessGrant: Scalars['Boolean']['output'];
  /** Revoke a pending invite on a unit the caller administers. Returns true on success. */
  revokeUnitInvite: Scalars['Boolean']['output'];
  /** Share a profile the caller owns directly with another account by email. Returns the created share. */
  shareProfileDirect: GqlShare;
  /** Sign one of the caller's profiles up for an event slot. Returns the participant-safe signup. */
  signupScoutForShowAndSellSlot: GqlParticipantSignup;
  /** Transfer a profile's ownership to an account that already has a share (the caller must be the owner or an admin). Returns the updated profile. */
  transferProfileOwnership: GqlSellerProfile;
  /** Update a campaign on a profile the caller has write access to. Only provided fields change. Returns the updated campaign. */
  updateCampaign: GqlCampaign;
  /** Enable, configure, or disable one campaign's public order surface. Owner only (share collaborators are FORBIDDEN). Enabling requires the campaign to be active, its catalog to exist and not be soft-deleted, and a non-empty method list, and re-requires the acknowledgements when the stored version is behind. Disabling keeps the share token so the URL stays stable; rotateToken mints a replacement. */
  updateCampaignPublicOrderSettings: GqlPublicOrderSettings;
  /** Update a catalog the caller owns, replacing its name, visibility, and products. Returns the updated catalog. */
  updateCatalog: GqlCatalog;
  /** Update profile fields on the caller's own account. At least one field must be provided. Returns the updated account. */
  updateMyAccount: GqlAccount;
  /** Replace the caller's account preferences blob. Returns the updated account. */
  updateMyPreferences: GqlAccount;
  /** Update an order on a profile the caller has write access to. Only provided fields change. Returns the updated order. */
  updateOrder: GqlOrder;
  /** Rename one of the caller's payment methods. Returns the updated payment method. */
  updatePaymentMethod: GqlPaymentMethod;
  /** Update a seller profile the caller owns. Returns the updated profile. */
  updateSellerProfile: GqlSellerProfile;
  /** Edit a scheduled or active Show & Sell event's location, split method, or we-owe flag. Returns the updated event. */
  updateShowAndSell: GqlShowAndSell;
  /** Update a unit the caller administers. Only provided fields change; expectedVersion guards against concurrent writes. Returns the updated unit. */
  updateUnit: GqlUnit;
  /** Update a unit campaign the caller administers. Only provided fields change; expectedVersion guards against concurrent writes. Returns the updated unit campaign. */
  updateUnitCampaign: GqlUnitCampaign;
  /** Create or edit one time slot within the event. Returns the updated event. */
  upsertShowAndSellSlot: GqlShowAndSell;
  /** Create or update one of the unit's payment methods; expectedUnitVersion guards against concurrent writes. Returns the created or updated payment method. */
  upsertUnitPaymentMethod: GqlUnitPaymentMethod;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_AdjustCouncilOnOrderArgs = {
  input: GqlAdjustCouncilOnOrderInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_AdjustInventoryArgs = {
  input: GqlAdjustInventoryInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_AdminDeleteShareArgs = {
  profileId: Scalars['ID']['input'];
  targetAccountId: Scalars['ID']['input'];
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_AdminDeleteUserCampaignsArgs = {
  accountId: Scalars['ID']['input'];
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_AdminDeleteUserOrdersArgs = {
  accountId: Scalars['ID']['input'];
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_AdminDeleteUserProfilesArgs = {
  accountId: Scalars['ID']['input'];
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_AdminDeleteUserSharesArgs = {
  accountId: Scalars['ID']['input'];
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_AdminPurgeUserAccountArgs = {
  accountId: Scalars['ID']['input'];
  profileIds: Array<Scalars['ID']['input']>;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_AdminResetUserPasswordArgs = {
  email: Scalars['AWSEmail']['input'];
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_AssignShowAndSellInventoryArgs = {
  input: GqlAssignShowAndSellInventoryInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_CancelShowAndSellArgs = {
  input: GqlCancelShowAndSellInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_CancelShowAndSellSignupArgs = {
  input: GqlCancelShowAndSellSignupInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_ConfirmPaymentMethodQrCodeUploadArgs = {
  paymentMethodName: Scalars['String']['input'];
  s3Key: Scalars['String']['input'];
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_ConfirmShowAndSellWorkArgs = {
  input: GqlConfirmShowAndSellWorkInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_ConfirmUnitPaymentMethodQrUploadArgs = {
  input: GqlConfirmUnitPaymentMethodQrUploadInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_CreateCampaignArgs = {
  input: GqlCreateCampaignInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_CreateCatalogArgs = {
  input: GqlCreateCatalogInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_CreateManagedCatalogArgs = {
  input: GqlCreateCatalogInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_CreateOrderArgs = {
  input: GqlCreateOrderInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_CreatePaymentMethodArgs = {
  name: Scalars['String']['input'];
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_CreateProfileInviteArgs = {
  input: GqlCreateProfileInviteInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_CreateSellerProfileArgs = {
  input: GqlCreateSellerProfileInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_CreateShowAndSellArgs = {
  input: GqlCreateShowAndSellInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_CreateUnitArgs = {
  input: GqlCreateUnitInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_CreateUnitCampaignArgs = {
  input: GqlCreateUnitCampaignInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_CreateUnitInviteArgs = {
  input: GqlCreateUnitInviteInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_DeleteCampaignArgs = {
  campaignId: Scalars['ID']['input'];
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_DeleteCatalogArgs = {
  catalogId: Scalars['ID']['input'];
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_DeleteOrderArgs = {
  orderId: Scalars['ID']['input'];
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_DeletePaymentMethodArgs = {
  name: Scalars['String']['input'];
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_DeletePaymentMethodQrCodeArgs = {
  paymentMethodName: Scalars['String']['input'];
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_DeleteProfileInviteArgs = {
  inviteCode: Scalars['ID']['input'];
  profileId: Scalars['ID']['input'];
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_DeleteSellerProfileArgs = {
  profileId: Scalars['ID']['input'];
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_DeleteShowAndSellSlotArgs = {
  input: GqlDeleteShowAndSellSlotInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_DeleteUnitPaymentMethodQrCodeArgs = {
  input: GqlDeleteUnitPaymentMethodQrCodeInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_FulfillIndividualOrderLineArgs = {
  input: GqlFulfillIndividualOrderLineInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_IssueStockToScoutArgs = {
  input: GqlIssueStockToScoutInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_JoinUnitCampaignArgs = {
  input: GqlJoinUnitCampaignInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_PublicCreateOrderArgs = {
  input: GqlPublicCreateOrderInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_RecordInventoryReceiptArgs = {
  input: GqlRecordInventoryReceiptInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_RedeemProfileInviteArgs = {
  input: GqlRedeemProfileInviteInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_RedeemUnitInviteArgs = {
  input: GqlRedeemUnitInviteInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_RemoveUnitCampaignMembershipArgs = {
  input: GqlRemoveUnitCampaignMembershipInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_RequestPaymentMethodQrCodeUploadArgs = {
  paymentMethodName: Scalars['String']['input'];
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_RequestUnitPaymentMethodQrUploadArgs = {
  input: GqlRequestUnitPaymentMethodQrUploadInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_ReturnStockFromScoutArgs = {
  input: GqlReturnStockFromScoutInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_ReverseIndividualOrderFulfillmentArgs = {
  input: GqlReverseIndividualOrderFulfillmentInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_RevokeShareArgs = {
  input: GqlRevokeShareInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_RevokeUnitAccessGrantArgs = {
  input: GqlRevokeUnitAccessGrantInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_RevokeUnitInviteArgs = {
  input: GqlRevokeUnitInviteInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_ShareProfileDirectArgs = {
  input: GqlShareProfileDirectInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_SignupScoutForShowAndSellSlotArgs = {
  input: GqlSignupScoutForShowAndSellSlotInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_TransferProfileOwnershipArgs = {
  input: GqlTransferProfileOwnershipInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_UpdateCampaignArgs = {
  input: GqlUpdateCampaignInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_UpdateCampaignPublicOrderSettingsArgs = {
  input: GqlUpdateCampaignPublicOrderSettingsInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_UpdateCatalogArgs = {
  catalogId: Scalars['ID']['input'];
  input: GqlCreateCatalogInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_UpdateMyAccountArgs = {
  input: GqlUpdateMyAccountInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_UpdateMyPreferencesArgs = {
  preferences: Scalars['AWSJSON']['input'];
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_UpdateOrderArgs = {
  input: GqlUpdateOrderInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_UpdatePaymentMethodArgs = {
  currentName: Scalars['String']['input'];
  newName: Scalars['String']['input'];
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_UpdateSellerProfileArgs = {
  input: GqlUpdateSellerProfileInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_UpdateShowAndSellArgs = {
  input: GqlUpdateShowAndSellInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_UpdateUnitArgs = {
  input: GqlUpdateUnitInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_UpdateUnitCampaignArgs = {
  input: GqlUpdateUnitCampaignInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_UpsertShowAndSellSlotArgs = {
  input: GqlUpsertShowAndSellSlotInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_UpsertUnitPaymentMethodArgs = {
  input: GqlUpsertUnitPaymentMethodInput;
};

/** A customer order placed in a campaign. */
export type GqlOrder = {
  __typename?: 'Order';
  /** The ID of the campaign the order belongs to. */
  campaignId: Scalars['ID']['output'];
  /** When the order was confirmed by the seller (for CONFIRMED orders). */
  confirmedAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** The account ID of the user who confirmed the order (for CONFIRMED orders). */
  confirmedBy?: Maybe<Scalars['ID']['output']>;
  /** When the order was created. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** The customer's address, if provided. */
  customerAddress?: Maybe<GqlAddress>;
  /** The customer's name. */
  customerName: Scalars['String']['output'];
  /** The customer's phone number, if provided. */
  customerPhone?: Maybe<Scalars['String']['output']>;
  /** The order's fulfillment version; writes that change fulfillments bump it. */
  fulfillmentVersion?: Maybe<Scalars['Int']['output']>;
  /** The order's fulfillment records (consumed stock and reversals). */
  fulfillments?: Maybe<Array<GqlOrderFulfillment>>;
  /** The ordered products and quantities, with prices captured from the catalog at order time. */
  lineItems: Array<GqlLineItem>;
  /** Free-text notes about the order. */
  notes?: Maybe<Scalars['String']['output']>;
  /** When the order was placed. */
  orderDate: Scalars['AWSDateTime']['output'];
  /** The order's unique ID (with the ORDER# prefix). */
  orderId: Scalars['ID']['output'];
  /** The name of the payment method used for this order. */
  paymentMethod: Scalars['String']['output'];
  /** The ID of the profile the order belongs to. */
  profileId: Scalars['ID']['output'];
  /** The order's payment-verification state. Absent on pre-feature rows; the public path always writes NEW. */
  status?: Maybe<GqlOrderStatus>;
  /** The order's total amount in integer cents (the sum of the line-item subtotalCents). */
  totalAmountCents: Scalars['Int']['output'];
  /** The unit campaign the order belongs to, when the campaign is a unit campaign. */
  unitCampaignId?: Maybe<Scalars['ID']['output']>;
  /** The scout unit the order's campaign belongs to, when the campaign is unit-scoped. */
  unitId?: Maybe<Scalars['ID']['output']>;
  /** When the order was last updated. */
  updatedAt: Scalars['AWSDateTime']['output'];
};

/** A page of Order results from listOrdersByCampaign, with a token for fetching the next page. */
export type GqlOrderConnection = {
  __typename?: 'OrderConnection';
  /** Token to pass to listOrdersByCampaign to fetch the next page, or null if there are no more results. */
  nextToken?: Maybe<Scalars['String']['output']>;
  /** The orders on this page. */
  orders: Array<GqlOrder>;
};

/** One stock-consumption record against an order line (or its reversal). */
export type GqlOrderFulfillment = {
  __typename?: 'OrderFulfillment';
  /** The account that wrote the record. */
  actorAccountId: Scalars['ID']['output'];
  /** The fulfillment record's ID. */
  fulfillmentId: Scalars['ID']['output'];
  /** The order line the fulfillment consumed (or reversed). */
  lineItemId: Scalars['ID']['output'];
  /** The inventory movement ID this record wrote, when one was recorded. */
  movementId?: Maybe<Scalars['ID']['output']>;
  /** When the record was written. */
  occurredAt: Scalars['AWSDateTime']['output'];
  /** The product the fulfillment consumed. */
  productId: Scalars['ID']['output'];
  /** How many units the record consumed (positive) or returned (negative on REVERSAL). */
  quantity: Scalars['Int']['output'];
  /** Whether the record consumed stock (FULFILLMENT) or returned it (REVERSAL). */
  recordType: GqlOrderFulfillmentRecordType;
  /** The fulfillment ID this reversal reverses; null on FULFILLMENT records. */
  reversalOfFulfillmentId?: Maybe<Scalars['ID']['output']>;
  /** Where the fulfilled stock came from. */
  source: GqlOrderFulfillmentSource;
};

/** How an order's line items are fulfilled against a unit campaign's inventory. */
export type GqlOrderFulfillmentMode =
  /** Fulfillment consumes stock already issued to scouts (their custody). */
  | 'CONSUME_SCOUT_CUSTODY'
  /** No fulfillment bookkeeping; the order is recorded but stock is not consumed. */
  | 'NONE';

/** The kind of an order fulfillment record. */
export type GqlOrderFulfillmentRecordType =
  /** A fulfillment record that consumed stock. */
  | 'FULFILLMENT'
  /** A reversal record that returned stock a fulfillment consumed. */
  | 'REVERSAL';

/** Where an order fulfillment's stock came from. */
export type GqlOrderFulfillmentSource =
  /** Stock sourced directly from the council on order. */
  | 'COUNCIL_DIRECT'
  /** Stock drawn from the unit's kernel physical stock. */
  | 'KERNEL_STOCK'
  /** Stock issued to a scout and held in that scout's custody. */
  | 'SCOUT_CUSTODY';

/** The payment-verification state of an order. Authenticated orders leave this absent; the public path always writes NEW. */
export type GqlOrderStatus =
  /** The seller confirmed the buyer paid. */
  | 'CONFIRMED'
  /** Created, awaiting the seller's off-platform payment verification. */
  | 'NEW';

/** A scout signup as seen by participants: participant-safe, with no confirmation actor and no stock, sales, or cash fields. */
export type GqlParticipantSignup = {
  __typename?: 'ParticipantSignup';
  /** The work minutes logged against the signup. */
  actualMinutes: Scalars['Int']['output'];
  /** The scout's seller campaign the signup is tied to. */
  campaignId: Scalars['ID']['output'];
  /** The scout profile that signed up. */
  profileId: Scalars['ID']['output'];
  /** The event the signup belongs to. */
  showAndSellId: Scalars['ID']['output'];
  /** The slot the scout signed up for. */
  slotId: Scalars['ID']['output'];
  /** Whether the signup stands. */
  status: GqlShowAndSellSignupStatus;
  /** The unit campaign hosting the event. */
  unitCampaignId: Scalars['ID']['output'];
  /** The signup's version. */
  version: Scalars['Int']['output'];
};

/**
 * A named payment method a seller can assign to orders.
 *
 * In addition to the caller's stored methods, two built-in methods, "Cash" and "Check", are always returned by the payment-method queries. `qrCodeUrl` is a short-lived pre-signed S3 GET URL when a QR code has been uploaded for the method, or null otherwise.
 */
export type GqlPaymentMethod = {
  __typename?: 'PaymentMethod';
  /** The display name of the payment method. */
  name: Scalars['String']['output'];
  /** A pre-signed S3 GET URL for the method's uploaded QR code, or null when no QR code is stored or the caller may not view it. */
  qrCodeUrl?: Maybe<Scalars['String']['output']>;
};

/** The level of access a seller profile is granted to another account through a share. WRITE implies READ: a WRITE holder can view and modify, a READ holder can only view. */
export type GqlPermissionType =
  /** View the profile and its campaigns, orders, and generated reports. */
  | 'READ'
  /** View and modify the profile's campaigns and orders (place and update orders). */
  | 'WRITE';

/** A product in a catalog, with a price and an ordering position within the catalog. */
export type GqlProduct = {
  __typename?: 'Product';
  /** A free-text description of the product. */
  description?: Maybe<Scalars['String']['output']>;
  /** The product's unit price in integer cents. */
  priceCents: Scalars['Int']['output'];
  /** The product's unique ID. */
  productId: Scalars['ID']['output'];
  /** The product's display name. */
  productName: Scalars['String']['output'];
  /** The display order of the product within the catalog. */
  sortOrder: Scalars['Int']['output'];
};

/** Input for a product within a catalog. */
export type GqlProductInput = {
  /** A free-text description of the product. */
  description?: InputMaybe<Scalars['String']['input']>;
  /** The product's unit price in integer cents. */
  priceCents: Scalars['Int']['input'];
  /** The product's ID. Omit it to have one generated; pass the existing ID back on updateCatalog to preserve it. */
  productId?: InputMaybe<Scalars['ID']['input']>;
  /** The product's display name. */
  productName: Scalars['String']['input'];
  /** The display order of the product within the catalog. */
  sortOrder: Scalars['Int']['input'];
};

/** An invitation for another account to join a seller profile, redeemable by its invite code. */
export type GqlProfileInvite = {
  __typename?: 'ProfileInvite';
  /** When the invite was created. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** The ID of the account that created the invite. */
  createdByAccountId: Scalars['ID']['output'];
  /** When the invite expires; it can no longer be redeemed after this time. */
  expiresAt: Scalars['AWSDateTime']['output'];
  /** The invite's code, the credential the recipient redeems to gain access. */
  inviteCode: Scalars['ID']['output'];
  /** The permissions the invite grants once redeemed. */
  permissions: Array<GqlPermissionType>;
  /** The ID of the profile the invite grants access to. */
  profileId: Scalars['ID']['output'];
};

/** Input for publicCreateOrder, submitted anonymously from the public order page. Input types carry no auth directive: AppSync field-level authorization does not govern inputs. */
export type GqlPublicCreateOrderInput = {
  acknowledgementsAccepted: Scalars['Boolean']['input'];
  address?: InputMaybe<GqlAddressInput>;
  campaignId: Scalars['ID']['input'];
  email?: InputMaybe<Scalars['AWSEmail']['input']>;
  firstName: Scalars['String']['input'];
  lastName: Scalars['String']['input'];
  lineItems: Array<GqlLineItemInput>;
  notes?: InputMaybe<Scalars['String']['input']>;
  paymentMethod: Scalars['String']['input'];
  phone?: InputMaybe<Scalars['String']['input']>;
  token: Scalars['String']['input'];
};

/** A line item on the buyer's receipt: the product and price captured at order time. */
export type GqlPublicLineItem = {
  __typename?: 'PublicLineItem';
  /** The product's unit price captured from the catalog at order time, in integer cents. */
  pricePerUnitCents: Scalars['Int']['output'];
  /** The ID of the product. */
  productId: Scalars['ID']['output'];
  /** The product's display name as captured at order time. */
  productName: Scalars['String']['output'];
  /** The quantity ordered. */
  quantity: Scalars['Int']['output'];
  /** quantity times pricePerUnitCents. */
  subtotalCents: Scalars['Int']['output'];
};

/** What the public order page shows a buyer. Served to an API-key caller; the share token in the page URL is the authorization. */
export type GqlPublicOrderOffer = {
  __typename?: 'PublicOrderOffer';
  /** The campaign's ID in bare (unprefixed) form. Echo it back on publicCreateOrder. */
  campaignId: Scalars['ID']['output'];
  /** The campaign's display name. */
  campaignName: Scalars['String']['output'];
  /** True when the campaign has reached its public order cap (500). */
  isSoldOut?: Maybe<Scalars['Boolean']['output']>;
  /** The allowlisted payment methods that still exist on the account, each with a short-lived pre-signed QR image URL when a QR was uploaded. */
  paymentMethods: Array<GqlPublicPaymentMethod>;
  /** The campaign's catalog's products in catalog order (v1: the full active catalog, unpaginated). */
  products: Array<GqlPublicProduct>;
  /** Remaining order slots before the campaign reaches its public order cap (500). Null if the campaign has no cap. */
  remainingOrders?: Maybe<Scalars['Int']['output']>;
  /** The seller profile's display name. */
  sellerName: Scalars['String']['output'];
};

/** The receipt returned when publicCreateOrder succeeds. */
export type GqlPublicOrderReceipt = {
  __typename?: 'PublicOrderReceipt';
  /** Whether the buyer supplied an email address. */
  buyerEmailProvided: Scalars['Boolean']['output'];
  /** Whether the confirmation email was sent. false also honestly covers \"not configured\" and \"send failed\"; email failure never fails the order. */
  confirmationEmailSent: Scalars['Boolean']['output'];
  /** The order's full ID (ORDER#...#... form), for display and support. */
  orderId: Scalars['ID']['output'];
  /** The buyer's receipt link as a site-relative path (/r/<campaignId>/<orderSuffix>/<receiptToken>): a resolver has no site origin, so the success screen resolves it against its own origin. The emailed copy is composed absolutely in the email slice. */
  receiptUrl?: Maybe<Scalars['String']['output']>;
  /** The order's total amount in integer cents. */
  totalAmountCents: Scalars['Int']['output'];
};

/** The buyer's receipt for a public order, served to the receipt link's API-key caller. The receipt token in the URL is the authorization. */
export type GqlPublicOrderReceiptLookup = {
  __typename?: 'PublicOrderReceiptLookup';
  /** The buyer's first name as submitted. */
  buyerFirstName: Scalars['String']['output'];
  /** The buyer's last name as submitted. */
  buyerLastName: Scalars['String']['output'];
  /** The ordered products and quantities. */
  lineItems: Array<GqlPublicLineItem>;
  /** When the order was placed. */
  orderDate: Scalars['AWSDateTime']['output'];
  /** The order's full ID (ORDER#...#... form). */
  orderId: Scalars['ID']['output'];
  /** The name of the payment method the buyer selected. */
  paymentMethodName: Scalars['String']['output'];
  /** The seller profile's display name. */
  sellerName: Scalars['String']['output'];
  /** The order's payment-verification state (NEW until the seller confirms payment). */
  status: GqlOrderStatus;
  /** The order's total amount in integer cents. */
  totalAmountCents: Scalars['Int']['output'];
};

/** Owner-facing settings for one campaign's public order surface. Owner-only on read and write. */
export type GqlPublicOrderSettings = {
  __typename?: 'PublicOrderSettings';
  ackVersion?: Maybe<Scalars['Int']['output']>;
  acknowledgedAt?: Maybe<Scalars['AWSDateTime']['output']>;
  allowedPaymentMethods: Array<Scalars['String']['output']>;
  campaignId: Scalars['ID']['output'];
  campaignName: Scalars['String']['output'];
  campaignState: GqlCampaignState;
  enabled: Scalars['Boolean']['output'];
  publicOrderCount?: Maybe<Scalars['Int']['output']>;
  shareToken?: Maybe<Scalars['String']['output']>;
};

/** A payment method a buyer may select on the public order page. */
export type GqlPublicPaymentMethod = {
  __typename?: 'PublicPaymentMethod';
  /** The method's display name. */
  name: Scalars['String']['output'];
  /** Pre-signed S3 GET URL for the seller's uploaded QR image (valid for 15 minutes), or null when the method has no QR. */
  qrCodeUrl?: Maybe<Scalars['String']['output']>;
};

/** A catalog product as the public order page sees it. Mirrors Product's field names verbatim: Product itself carries @aws_cognito_user_pools and cannot be returned to an API-key caller. */
export type GqlPublicProduct = {
  __typename?: 'PublicProduct';
  /** The product's description. */
  description?: Maybe<Scalars['String']['output']>;
  /** The product's unit price in integer cents. */
  priceCents: Scalars['Int']['output'];
  /** The product's ID within its catalog. */
  productId: Scalars['ID']['output'];
  /** The product's display name. */
  productName: Scalars['String']['output'];
  /** The product's position in the catalog; the offer is ordered by it. */
  sortOrder?: Maybe<Scalars['Int']['output']>;
};

/** The root query object for the KernelWorx API. */
export type GqlQuery = {
  __typename?: 'Query';
  /** List all shares (access grants) on a profile (admin only). */
  adminGetProfileShares: Array<GqlShare>;
  /** List all campaigns owned by the given account (admin only). */
  adminGetUserCampaigns: Array<GqlCampaign>;
  /** List all catalogs owned by the given account (admin only). */
  adminGetUserCatalogs: Array<GqlCatalog>;
  /** List all seller profiles owned by the given account (admin only). */
  adminGetUserProfiles: Array<GqlSellerProfile>;
  /** List all Cognito users, merged with their stored Account data, with pagination (admin only). */
  adminListUsers: GqlAdminUserConnection;
  /** Search users by email, name, or accountId (admin only). */
  adminSearchUser: Array<GqlAdminUser>;
  /** Fetch a single campaign by ID. Returns the campaign if the caller has read access to its profile, otherwise null. */
  getCampaign?: Maybe<GqlCampaign>;
  /** Owner-facing settings for one campaign's public order surface. Owner-only on read and write. */
  getCampaignPublicOrderSettings?: Maybe<GqlPublicOrderSettings>;
  /** Fetch a single catalog by ID. Returns the catalog only when it is public, admin-managed (ADMIN_MANAGED), or owned by the caller; returns null otherwise. */
  getCatalog?: Maybe<GqlCatalog>;
  /** The authenticated caller's account. The row is created automatically on first read if it does not yet exist. */
  getMyAccount: GqlAccount;
  /** Fetch a single order by ID. Returns the order if the caller has read access to its profile, otherwise null. */
  getOrder?: Maybe<GqlOrder>;
  /** Fetch a single seller profile by ID. Returns the profile if the caller owns it or has read access via a share, otherwise null. */
  getProfile?: Maybe<GqlSellerProfile>;
  /** Generate a unit-level sales report for a unit and season, covering only the sellers (profiles) the caller can read. catalogId is required so the report reflects a single catalog. */
  getUnitReport?: Maybe<GqlUnitReport>;
  /** The inventory movements recorded on a unit campaign's ledger, newest first, with optional filters and pagination. */
  inventoryMovements: GqlInventoryMovementConnection;
  /** List the campaigns on a profile, with pagination. The caller must have read access to the profile. */
  listCampaignsByProfile: GqlCampaignConnection;
  /** Return the IDs of every catalog used by a campaign the caller owns or has access to via a share. */
  listCatalogsInUse: Array<Scalars['ID']['output']>;
  /** List the pending invites on a profile. Owner only: a caller whose write access comes from a share is not authorized to list invites and receives an empty list. */
  listInvitesByProfile: Array<GqlProfileInvite>;
  /** List the public, admin-managed catalogs available to all users (soft-deleted catalogs excluded). */
  listManagedCatalogs: Array<GqlCatalog>;
  /** List the catalogs the caller has created (soft-deleted catalogs excluded). */
  listMyCatalogs: Array<GqlCatalog>;
  /** List the seller profiles the caller owns, with pagination. */
  listMyProfiles: GqlSellerProfileConnection;
  /** List seller profiles that have been shared to the caller, each annotated with the caller's permissions. */
  listMyShares: Array<GqlSharedProfile>;
  /** List the orders in a campaign, with pagination. The caller must have read access to the campaign's profile. */
  listOrdersByCampaign: GqlOrderConnection;
  /** List the shares (access grants) on a profile. The caller must have write access to the profile. */
  listSharesByProfile: Array<GqlShare>;
  /** The payment methods available to the caller: the caller's stored custom methods plus the built-in "Cash" and "Check" methods, sorted by name. */
  myPaymentMethods: Array<GqlPaymentMethod>;
  /** List the scout units the caller belongs to (holds an access grant to). */
  myUnits: Array<GqlUnit>;
  /** The payment methods stored for a profile's owner. The caller must have access to the profile; READ-only callers see the method names but not their QR codes (qrCodeUrl is null). */
  paymentMethodsForProfile: Array<GqlPaymentMethod>;
  /** Fetch the public order page's offer: seller, campaign, catalog products, and allowed payment methods. A campaign that never enabled public orders, is disabled, or carries a token mismatch all return the same NOT_FOUND, so probing cannot distinguish them. */
  publicGetOrderOffer: GqlPublicOrderOffer;
  /** Fetch the buyer's receipt for a public order. Served to an API-key caller; the receipt token in the URL is the authorization. An unknown campaign/suffix, an absent or mismatched token, and a token that does not match the order all return the same NOT_FOUND. */
  publicGetOrderReceipt: GqlPublicOrderReceiptLookup;
  /** The Show & Sell events the caller's campaign can sign up for, as participant-safe opportunities. By default only events with a live signup window; includePast also returns events whose window has closed. */
  scoutCampaignOpportunities: Array<GqlShowAndSellOpportunity>;
  /** The unit admin's schedule view for one Show & Sell event: the event, its inventory allocations, and every signup. */
  showAndSellSchedule: GqlShowAndSellScheduleDetail;
  /** Fetch a single unit by ID. Returns the unit when the caller holds an access grant to it, otherwise null. */
  unit?: Maybe<GqlUnit>;
  /** A unit campaign's full inventory snapshot: every product position plus every scout custody balance. */
  unitCampaignInventory: GqlUnitCampaignInventorySnapshot;
  /** Resolve a unit campaign's join page data from its join code. */
  unitCampaignJoinInfo?: Maybe<GqlUnitCampaignJoinInfo>;
  /** The Show & Sell events scheduled on a unit campaign, ordered by start time. */
  unitCampaignShowAndSells: Array<GqlShowAndSell>;
  /** A pre-signed S3 GET URL for one of the unit's payment method QR codes. The caller must hold an access grant to the unit. */
  unitPaymentMethodQrDownloadUrl?: Maybe<Scalars['AWSURL']['output']>;
  /** The PII-redacted orders of one seller campaign within a unit campaign, for the unit admin's order list. */
  unitScoutCampaignOrders: GqlUnitOrderConnection;
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_AdminGetProfileSharesArgs = {
  profileId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_AdminGetUserCampaignsArgs = {
  accountId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_AdminGetUserCatalogsArgs = {
  accountId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_AdminGetUserProfilesArgs = {
  accountId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_AdminListUsersArgs = {
  limit?: InputMaybe<Scalars['Int']['input']>;
  nextToken?: InputMaybe<Scalars['String']['input']>;
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_AdminSearchUserArgs = {
  query: Scalars['String']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_GetCampaignArgs = {
  campaignId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_GetCampaignPublicOrderSettingsArgs = {
  campaignId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_GetCatalogArgs = {
  catalogId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_GetOrderArgs = {
  orderId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_GetProfileArgs = {
  profileId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_GetUnitReportArgs = {
  campaignName: Scalars['String']['input'];
  campaignYear: Scalars['Int']['input'];
  catalogId: Scalars['ID']['input'];
  city?: InputMaybe<Scalars['String']['input']>;
  state?: InputMaybe<Scalars['String']['input']>;
  unitNumber: Scalars['Int']['input'];
  unitType: Scalars['String']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_InventoryMovementsArgs = {
  endAt?: InputMaybe<Scalars['AWSDateTime']['input']>;
  limit?: InputMaybe<Scalars['Int']['input']>;
  movementType?: InputMaybe<GqlInventoryMovementType>;
  nextToken?: InputMaybe<Scalars['String']['input']>;
  productId?: InputMaybe<Scalars['ID']['input']>;
  profileId?: InputMaybe<Scalars['ID']['input']>;
  startAt?: InputMaybe<Scalars['AWSDateTime']['input']>;
  unitCampaignId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ListCampaignsByProfileArgs = {
  limit?: InputMaybe<Scalars['Int']['input']>;
  nextToken?: InputMaybe<Scalars['String']['input']>;
  profileId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ListInvitesByProfileArgs = {
  profileId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ListMyProfilesArgs = {
  limit?: InputMaybe<Scalars['Int']['input']>;
  nextToken?: InputMaybe<Scalars['String']['input']>;
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ListOrdersByCampaignArgs = {
  campaignId: Scalars['ID']['input'];
  limit?: InputMaybe<Scalars['Int']['input']>;
  nextToken?: InputMaybe<Scalars['String']['input']>;
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ListSharesByProfileArgs = {
  profileId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_PaymentMethodsForProfileArgs = {
  profileId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_PublicGetOrderOfferArgs = {
  campaignId: Scalars['ID']['input'];
  token: Scalars['String']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_PublicGetOrderReceiptArgs = {
  campaignId: Scalars['ID']['input'];
  orderSuffix: Scalars['String']['input'];
  receiptToken: Scalars['String']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ScoutCampaignOpportunitiesArgs = {
  campaignId: Scalars['ID']['input'];
  includePast?: InputMaybe<Scalars['Boolean']['input']>;
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ShowAndSellScheduleArgs = {
  showAndSellId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitArgs = {
  unitId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitCampaignInventoryArgs = {
  unitCampaignId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitCampaignJoinInfoArgs = {
  joinCode: Scalars['String']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitCampaignShowAndSellsArgs = {
  unitCampaignId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitPaymentMethodQrDownloadUrlArgs = {
  paymentMethodId: Scalars['ID']['input'];
  unitId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitScoutCampaignOrdersArgs = {
  campaignId?: InputMaybe<Scalars['ID']['input']>;
  limit?: InputMaybe<Scalars['Int']['input']>;
  nextToken?: InputMaybe<Scalars['String']['input']>;
  unitCampaignId: Scalars['ID']['input'];
};

/** Input for recordInventoryReceipt. Adds received stock to a unit campaign's ledger. */
export type GqlRecordInventoryReceiptInput = {
  /** A client-chosen key that makes the receipt idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The product's ID. */
  productId: Scalars['ID']['input'];
  /** How many units were received (at least 1). */
  quantity: Scalars['Int']['input'];
  /** Free-text reason recorded with the movement. */
  reason?: InputMaybe<Scalars['String']['input']>;
  /** The unit campaign the receipt belongs to. */
  unitCampaignId: Scalars['ID']['input'];
};

/** Input for redeemProfileInvite. Redeems an invite code to gain access to a profile. */
export type GqlRedeemProfileInviteInput = {
  /** The invite code to redeem. */
  inviteCode: Scalars['ID']['input'];
};

/** Input for redeemUnitInvite. Redeems an invite code to gain UNIT_ADMIN access to a unit. */
export type GqlRedeemUnitInviteInput = {
  /** A client-chosen key that makes the redeem idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The invite code to redeem. */
  inviteCode: Scalars['String']['input'];
};

/** Input for removeUnitCampaignMembership. Removes a seller's membership from a unit campaign (admin only); expectedVersion guards against concurrent writes. */
export type GqlRemoveUnitCampaignMembershipInput = {
  /** The membership record's version the caller read; the write is refused when it is stale. */
  expectedVersion: Scalars['Int']['input'];
  /** A client-chosen key that makes the remove idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The ID of the seller profile whose membership should be removed. */
  profileId: Scalars['ID']['input'];
  /** The ID of the unit campaign. */
  unitCampaignId: Scalars['ID']['input'];
};

/** Input for requestUnitPaymentMethodQrUpload. Requests pre-signed S3 POST credentials for a unit payment method's QR code. */
export type GqlRequestUnitPaymentMethodQrUploadInput = {
  /** The uploaded file's MIME type. */
  contentType: Scalars['String']['input'];
  /** The uploaded file's size in bytes. */
  fileSizeBytes: Scalars['Int']['input'];
  /** A client-chosen key that makes the request idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The payment method's ID. */
  paymentMethodId: Scalars['ID']['input'];
  /** The uploaded file's SHA-256 hex digest; the confirm step re-checks it. */
  sha256Hex: Scalars['String']['input'];
  /** The ID of the unit (the caller must be its admin). */
  unitId: Scalars['ID']['input'];
};

/** Input for returnStockFromScout. Returns stock from a scout's custody back to the ledger, one call per return batch. */
export type GqlReturnStockFromScoutInput = {
  /** The seller campaign the stock was issued for. */
  campaignId: Scalars['ID']['input'];
  /** A client-chosen key that makes the return idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The product lines being returned. */
  items: Array<GqlReturnStockItemInput>;
  /** The seller profile returning the stock. */
  profileId: Scalars['ID']['input'];
  /** Free-text reason recorded with the movements. */
  reason?: InputMaybe<Scalars['String']['input']>;
  /** The unit campaign the return belongs to. */
  unitCampaignId: Scalars['ID']['input'];
};

/** The result of returnStockFromScout: the positions and custody balances the return rewrote. */
export type GqlReturnStockFromScoutResult = {
  __typename?: 'ReturnStockFromScoutResult';
  /** The custody balances the return touched. */
  custodyBalances: Array<GqlScoutCustodyBalance>;
  /** The product positions the return touched. */
  positions: Array<GqlInventoryPosition>;
};

/** One product line of a returnStockFromScout request. */
export type GqlReturnStockItemInput = {
  /** The custody balance version the caller read; the write is refused when it is stale. */
  expectedCustodyVersion?: InputMaybe<Scalars['Int']['input']>;
  /** The product's ID. */
  productId: Scalars['ID']['input'];
  /** How many units are returned from the scout's custody (at least 1). */
  quantity: Scalars['Int']['input'];
};

/** Input for reverseIndividualOrderFulfillment. Returns the stock one fulfillment consumed. */
export type GqlReverseIndividualOrderFulfillmentInput = {
  /** The order's fulfillment version the caller read; the write is refused when it is stale. */
  expectedFulfillmentVersion: Scalars['Int']['input'];
  /** The fulfillment record to reverse. */
  fulfillmentId: Scalars['ID']['input'];
  /** A client-chosen key that makes the reversal idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The order's ID. */
  orderId: Scalars['ID']['input'];
  /** Free-text reason; required because a reversal must be explainable. */
  reason: Scalars['String']['input'];
  /** The unit campaign the order belongs to. */
  unitCampaignId: Scalars['ID']['input'];
};

/** Input for revokeShare. Removes a share's access to a profile (owner only). */
export type GqlRevokeShareInput = {
  /** The ID of the profile the share is on. */
  profileId: Scalars['ID']['input'];
  /** The ID of the account whose access should be revoked. */
  targetAccountId: Scalars['ID']['input'];
};

/** Input for revokeUnitAccessGrant. Removes an account's access grant to a unit (admin only). */
export type GqlRevokeUnitAccessGrantInput = {
  /** A client-chosen key that makes the revoke idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The ID of the account whose access should be revoked. */
  targetAccountId: Scalars['ID']['input'];
  /** The ID of the unit the grant is on. */
  unitId: Scalars['ID']['input'];
};

/** Input for revokeUnitInvite. Removes a pending invite from a unit (admin only). */
export type GqlRevokeUnitInviteInput = {
  /** A client-chosen key that makes the revoke idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The invite's code. */
  inviteCode: Scalars['String']['input'];
  /** The ID of the unit the invite is on. */
  unitId: Scalars['ID']['input'];
};

/** Credentials for uploading a file directly to S3 via a pre-signed POST request. */
export type GqlS3UploadInfo = {
  __typename?: 'S3UploadInfo';
  /** The form fields to include in the POST body (for example key, policy, and signature). */
  fields: Scalars['AWSJSON']['output'];
  /** The S3 object key where the file will be stored; pass this back to confirmPaymentMethodQRCodeUpload. */
  s3Key: Scalars['String']['output'];
  /** The pre-signed S3 URL to POST the file to. */
  uploadUrl: Scalars['String']['output'];
};

/** One scout's custody balance for a product on a unit campaign. */
export type GqlScoutCustodyBalance = {
  __typename?: 'ScoutCustodyBalance';
  /** The seller campaign the custody is tied to. */
  campaignId: Scalars['ID']['output'];
  /** The product's ID. */
  productId: Scalars['ID']['output'];
  /** The product's display name. */
  productName: Scalars['String']['output'];
  /** The seller profile holding the custody. */
  profileId: Scalars['ID']['output'];
  /** The seller's display name, when known. */
  sellerName?: Maybe<Scalars['String']['output']>;
  /** The unit campaign the custody belongs to. */
  unitCampaignId: Scalars['ID']['output'];
  /** When the custody record was last modified. */
  updatedAt: Scalars['AWSDateTime']['output'];
  /** The custody record's optimistic-locking version. */
  version: Scalars['Int']['output'];
  /** Stock the scout holds in custody (issued, not yet sold or returned). */
  withScoutQty: Scalars['Int']['output'];
};

/** A seller (scout unit) profile that owns campaigns. Returned for the caller's own profiles and for profiles shared to them. */
export type GqlSellerProfile = {
  __typename?: 'SellerProfile';
  /** When the profile was created. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** True if the requesting account is the profile's owner. */
  isOwner: Scalars['Boolean']['output'];
  /** The profile's most recent active campaign (by creation time), or null if it has no active campaigns. */
  latestCampaign?: Maybe<GqlCampaign>;
  /** The ID of the account that owns this profile (with the ACCOUNT# prefix). */
  ownerAccountId: Scalars['ID']['output'];
  /** The caller's permissions on this profile: [READ, WRITE] for the owner, the granted share permissions for a shared profile, or null if the caller has no share. */
  permissions?: Maybe<Array<GqlPermissionType>>;
  /** The profile's unique ID (with the PROFILE# prefix). */
  profileId: Scalars['ID']['output'];
  /** The seller's display name. */
  sellerName: Scalars['String']['output'];
  /** The scout unit number, set together with unitType. */
  unitNumber?: Maybe<Scalars['Int']['output']>;
  /** The scout unit type, if the profile is scoped to a unit. */
  unitType?: Maybe<Scalars['String']['output']>;
  /** When the profile was last updated. */
  updatedAt: Scalars['AWSDateTime']['output'];
};

/** A page of the caller's own seller profiles from listMyProfiles, with a token for fetching the next page. */
export type GqlSellerProfileConnection = {
  __typename?: 'SellerProfileConnection';
  /** Token to pass to listMyProfiles to fetch the next page, or null if there are no more results. */
  nextToken?: Maybe<Scalars['String']['output']>;
  /** The seller profiles owned by the caller on this page. */
  profiles: Array<GqlSellerProfile>;
};

/** A grant of access to a seller profile, letting another account (the target) view and/or modify it. */
export type GqlShare = {
  __typename?: 'Share';
  /** When the share was created. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** The ID of the account that created the share. */
  createdByAccountId: Scalars['ID']['output'];
  /** The permissions this share grants (READ and/or WRITE). */
  permissions: Array<GqlPermissionType>;
  /** The ID of the profile this share grants access to. */
  profileId: Scalars['ID']['output'];
  /** The share's unique ID (with the SHARE# prefix). */
  shareId: Scalars['ID']['output'];
  /** The account that was granted access; null if that account no longer exists. */
  targetAccount?: Maybe<GqlAccount>;
  /** The ID of the account that was granted access (the share's target). */
  targetAccountId: Scalars['ID']['output'];
};

/** A lightweight share reference. Deprecated: use the SharedProfile returned by listMyShares instead. */
export type GqlShareInfo = {
  __typename?: 'ShareInfo';
  /** The permissions the share grants. */
  permissions: Array<GqlPermissionType>;
  /** The ID of the profile the share is for. */
  profileId: Scalars['ID']['output'];
};

/** Input for shareProfileDirect. Shares a profile directly with another account by email (owner only). */
export type GqlShareProfileDirectInput = {
  /** The permissions to grant (READ and/or WRITE). */
  permissions: Array<GqlPermissionType>;
  /** The ID of the profile to share (the caller must own it). */
  profileId: Scalars['ID']['input'];
  /** The email address of the account to grant access to; the account must already exist in Cognito. */
  targetAccountEmail: Scalars['AWSEmail']['input'];
};

/** A seller profile shared to the caller, combining the profile's data with the share's permissions. Returned by listMyShares. */
export type GqlSharedProfile = {
  __typename?: 'SharedProfile';
  /** When the profile was created. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** True if the caller is the profile's owner (false for a profile merely shared to them). */
  isOwner: Scalars['Boolean']['output'];
  /** The profile's most recent active campaign, or null if it has none. */
  latestCampaign?: Maybe<GqlCampaign>;
  /** The ID of the account that owns the profile. */
  ownerAccountId: Scalars['ID']['output'];
  /** The permissions the caller holds on this profile via the share. */
  permissions: Array<GqlPermissionType>;
  /** The profile's unique ID. */
  profileId: Scalars['ID']['output'];
  /** The seller's display name. */
  sellerName: Scalars['String']['output'];
  /** The scout unit number, set together with unitType. */
  unitNumber?: Maybe<Scalars['Int']['output']>;
  /** The scout unit type, if the profile is scoped to a unit. */
  unitType?: Maybe<Scalars['String']['output']>;
  /** When the profile was last updated. */
  updatedAt: Scalars['AWSDateTime']['output'];
};

/** A Show & Sell event hosted by a unit campaign: a scheduled selling window with inventory allocations, slots, and scout signups. `effectiveStatus` derives the stored `status` from the event's time window; `splitMethod` and `weOweEnabled` mirror the unit campaign's settings. */
export type GqlShowAndSell = {
  __typename?: 'ShowAndSell';
  /** A street address for the location, or null. */
  address?: Maybe<Scalars['String']['output']>;
  /** The ID of the approved finalization record, or null while no finalization is approved. */
  approvedFinalizationId?: Maybe<Scalars['ID']['output']>;
  /** Free-text reason recorded when the event was cancelled, or null. */
  cancellationReason?: Maybe<Scalars['String']['output']>;
  /** The instant the event was created. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** The stored status resolved against the event's time window (SCHEDULED/ACTIVE/ENDED) while the event is not finalized or cancelled. */
  effectiveStatus: GqlShowAndSellStatus;
  /** The instant the event window closes. */
  endAt: Scalars['AWSDateTime']['output'];
  /** The ID of the most recent finalization attempt, or null. */
  latestFinalizationId?: Maybe<Scalars['ID']['output']>;
  /** Where the event takes place (for example "Community center"). */
  locationName: Scalars['String']['output'];
  /** The IDs of the products allocated to the event. */
  productIds: Array<Scalars['ID']['output']>;
  /** The event's ID. */
  showAndSellId: Scalars['ID']['output'];
  /** The event's time slots. */
  slots: Array<GqlShowAndSellSlot>;
  /** How the event's sales are divided among the scouts who signed up. */
  splitMethod: GqlSplitMethod;
  /** The instant the event window opens. */
  startAt: Scalars['AWSDateTime']['output'];
  /** The event's stored lifecycle state. */
  status: GqlShowAndSellStatus;
  /** The unit campaign hosting the event. */
  unitCampaignId: Scalars['ID']['output'];
  /** The hosting unit's ID. */
  unitId: Scalars['ID']['output'];
  /** The instant the event was last modified. */
  updatedAt: Scalars['AWSDateTime']['output'];
  /** The event's version; concurrent writers cannot lose an update. */
  version: Scalars['Int']['output'];
  /** Whether the event reserves stock for outstanding we-owe obligations. */
  weOweEnabled: Scalars['Boolean']['output'];
};

/** A Show & Sell event a scout can sign up for, as seen by that scout: participant-safe, with no stock, sales, buyer PII, cash, or actor IDs. `mySignups` lists the caller's own signups for the event. */
export type GqlShowAndSellOpportunity = {
  __typename?: 'ShowAndSellOpportunity';
  /** A street address for the location, or null. */
  address?: Maybe<Scalars['String']['output']>;
  /** The hosting unit campaign's name. */
  campaignName: Scalars['String']['output'];
  /** The event's status resolved against its time window. */
  effectiveStatus: GqlShowAndSellStatus;
  /** The instant the event window closes. */
  endAt: Scalars['AWSDateTime']['output'];
  /** Where the event takes place. */
  locationName: Scalars['String']['output'];
  /** The caller's own signups for the event. */
  mySignups: Array<GqlParticipantSignup>;
  /** The event's ID. */
  showAndSellId: Scalars['ID']['output'];
  /** The event's time slots. */
  slots: Array<GqlShowAndSellSlot>;
  /** The instant the event window opens. */
  startAt: Scalars['AWSDateTime']['output'];
  /** The unit campaign hosting the event. */
  unitCampaignId: Scalars['ID']['output'];
  /** The hosting unit's display name. */
  unitDisplayName: Scalars['String']['output'];
  /** The hosting unit's ID. */
  unitId: Scalars['ID']['output'];
  /** The hosting unit's timezone, used to render slot times locally. */
  unitTimezone: Scalars['String']['output'];
};

/** The unit admin's schedule view for one Show & Sell event: the event itself, its inventory allocations, and every scout signup (admin-visible, not participant-safe). */
export type GqlShowAndSellScheduleDetail = {
  __typename?: 'ShowAndSellScheduleDetail';
  /** The event's inventory allocations. */
  allocations: Array<GqlEventInventoryAllocation>;
  /** The event. */
  event: GqlShowAndSell;
  /** Every signup for the event, including cancelled ones. */
  signups: Array<GqlShowAndSellSignup>;
  /** The hosting unit's timezone, used to render slot times locally. */
  unitTimezone: Scalars['String']['output'];
};

/** A scout's signup for a time slot within a Show & Sell event. `actualMinutes` accumulates the work the scout logged while signed up; `confirmedByAccountId` records the unit admin who last confirmed the signup's work entry. */
export type GqlShowAndSellSignup = {
  __typename?: 'ShowAndSellSignup';
  /** The work minutes logged against the signup. */
  actualMinutes: Scalars['Int']['output'];
  /** The scout's seller campaign the signup is tied to. */
  campaignId: Scalars['ID']['output'];
  /** The instant the work entry was confirmed, or null. */
  confirmedAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** The account that confirmed the signup's work entry, or null while unconfirmed. */
  confirmedByAccountId?: Maybe<Scalars['ID']['output']>;
  /** The instant the signup was created. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** The scout profile that signed up. */
  profileId: Scalars['ID']['output'];
  /** The scout's display name at signup time. */
  sellerName?: Maybe<Scalars['String']['output']>;
  /** The event the signup belongs to. */
  showAndSellId: Scalars['ID']['output'];
  /** The slot the scout signed up for. */
  slotId: Scalars['ID']['output'];
  /** Whether the signup stands. */
  status: GqlShowAndSellSignupStatus;
  /** The unit campaign hosting the event. */
  unitCampaignId: Scalars['ID']['output'];
  /** The instant the signup was last modified. */
  updatedAt: Scalars['AWSDateTime']['output'];
  /** The signup's version; concurrent writers cannot lose an update. */
  version: Scalars['Int']['output'];
};

/** Whether a scout's signup for a Show & Sell slot stands. */
export type GqlShowAndSellSignupStatus =
  /** The scout is signed up for the slot. */
  | 'ACTIVE'
  /** The signup was cancelled. */
  | 'CANCELLED';

/** One time slot within a Show & Sell event. Slots let a unit divide the event into shifts scouts can sign up for; capacity caps how many scouts may hold the slot. */
export type GqlShowAndSellSlot = {
  __typename?: 'ShowAndSellSlot';
  /** The number of currently ACTIVE signups for the slot. */
  activeCount: Scalars['Int']['output'];
  /** The maximum number of active signups the slot accepts. */
  capacity: Scalars['Int']['output'];
  /** The instant the slot ends. */
  endAt: Scalars['AWSDateTime']['output'];
  /** A human-friendly label for the slot (for example "Morning shift"). */
  label?: Maybe<Scalars['String']['output']>;
  /** The slot's ID. */
  slotId: Scalars['ID']['output'];
  /** The instant the slot starts. */
  startAt: Scalars['AWSDateTime']['output'];
  /** The slot's version; concurrent writers cannot lose an update. */
  version: Scalars['Int']['output'];
};

/** The lifecycle state of a Show & Sell event. */
export type GqlShowAndSellStatus =
  /** The event's time window is open and accepting sales and signups. */
  | 'ACTIVE'
  /** The event was cancelled and will not occur. */
  | 'CANCELLED'
  /** The event's time window has passed; sales are closed. */
  | 'ENDED'
  /** The event was finalized: sales are recorded and stock assignments settled. */
  | 'FINALIZED'
  /** A finalized event was reopened for corrections. */
  | 'REOPENED'
  /** Scheduled in the future; not yet active. */
  | 'SCHEDULED';

/** Input for signupScoutForShowAndSellSlot. Signs one of the caller's profiles up for an event slot. */
export type GqlSignupScoutForShowAndSellSlotInput = {
  /** The scout's seller campaign the signup is tied to. */
  campaignId: Scalars['ID']['input'];
  /** A client-chosen key that makes the signup idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The scout's profile that signs up; must belong to one of the caller's profiles in the event's unit campaign. */
  profileId: Scalars['ID']['input'];
  /** The event the scout signs up for. */
  showAndSellId: Scalars['ID']['input'];
  /** The slot the scout takes. */
  slotId: Scalars['ID']['input'];
};

/** How a unit campaign divides its sales among the members who joined it. */
export type GqlSplitMethod =
  /** Divided equally among the members. */
  | 'EQUAL'
  /** Divided by the work each member actually did. */
  | 'TIME_WORKED';

/** Input for transferProfileOwnership. Transfers a profile's ownership to an account that already has a share. */
export type GqlTransferProfileOwnershipInput = {
  /** The ID of the account to become the new owner; it must already hold a share on the profile. */
  newOwnerAccountId: Scalars['ID']['input'];
  /** The ID of the profile to transfer (the caller must be the owner or an admin). */
  profileId: Scalars['ID']['input'];
};

/** A scout unit: the Show & Sell collaboration group whose members sell from the unit's campaigns. */
export type GqlUnit = {
  __typename?: 'Unit';
  /** How many invites are pending redemption for this unit. */
  activeInviteCount: Scalars['Int']['output'];
  /** How many accounts hold the UNIT_ADMIN role in this unit. */
  adminCount: Scalars['Int']['output'];
  /** The unit's campaigns. */
  campaigns: Array<GqlUnitCampaign>;
  /** The city the unit is based in. */
  city: Scalars['String']['output'];
  /** The basis the unit uses to determine its council need. */
  councilNeedBasis: GqlCouncilNeedBasis;
  /** When the unit was created. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** An optional friendly display name for the unit. */
  displayName?: Maybe<Scalars['String']['output']>;
  /** Whether the unit's stored metadata carries a duplicate warning. */
  duplicateMetadataWarning: Scalars['Boolean']['output'];
  /** The unit's access grants (the accounts that may act on it). */
  grants: Array<GqlUnitAccessGrant>;
  /** The unit's pending invites. */
  invites: Array<GqlUnitInvite>;
  /** The unit's payment methods. */
  paymentMethods: Array<GqlUnitPaymentMethod>;
  /** The split method new unit campaigns use by default. */
  splitDefault: GqlSplitMethod;
  /** The state the unit is based in. */
  state: Scalars['String']['output'];
  /** The timezone the unit's schedules are interpreted in. */
  timezone: Scalars['String']['output'];
  /** The unit's ID. */
  unitId: Scalars['ID']['output'];
  /** The scout unit number (a positive integer). */
  unitNumber: Scalars['Int']['output'];
  /** The scout unit type (for example Pack, Troop, Crew, Ship, Post). */
  unitType: Scalars['String']['output'];
  /** When the unit was last modified. */
  updatedAt: Scalars['AWSDateTime']['output'];
  /** The unit record's optimistic-locking version; writes carry expectedVersion. */
  version: Scalars['Int']['output'];
};

/** One account's access grant to a unit. */
export type GqlUnitAccessGrant = {
  __typename?: 'UnitAccessGrant';
  /** The account the grant belongs to. */
  accountId: Scalars['ID']['output'];
  /** When the grant was created. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** The account that created the grant. */
  createdByAccountId: Scalars['ID']['output'];
  /** The account's display name, when known. */
  displayName?: Maybe<Scalars['String']['output']>;
  /** The account's email, when known. */
  email?: Maybe<Scalars['String']['output']>;
  /** The role the account holds in the unit. */
  role: GqlUnitRole;
  /** The unit the grant belongs to. */
  unitId: Scalars['ID']['output'];
};

/** A campaign run by a scout unit: sellers join it with a join code and sell from the unit's catalog. */
export type GqlUnitCampaign = {
  __typename?: 'UnitCampaign';
  /** The campaign's name (for example "Fall" or "Spring"). */
  campaignName: Scalars['String']['output'];
  /** The campaign's year (for example 2024). */
  campaignYear: Scalars['Int']['output'];
  /** The ID of the catalog the unit campaign sells from. */
  catalogId: Scalars['ID']['output'];
  /** The catalog's display name. */
  catalogName?: Maybe<Scalars['String']['output']>;
  /** When the unit campaign was created. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** Whether the unit campaign is active. */
  isActive: Scalars['Boolean']['output'];
  /** The code sellers redeem to join the unit campaign. */
  joinCode: Scalars['String']['output'];
  /** The sellers who joined the unit campaign. */
  memberships: Array<GqlUnitCampaignMembership>;
  /** The unit campaign's ID. */
  unitCampaignId: Scalars['ID']['output'];
  /** The unit the campaign belongs to. */
  unitId: Scalars['ID']['output'];
  /** When the unit campaign was last modified. */
  updatedAt: Scalars['AWSDateTime']['output'];
  /** The unit campaign record's optimistic-locking version. */
  version: Scalars['Int']['output'];
};

/** A unit campaign's full inventory snapshot: every position plus every scout custody balance. */
export type GqlUnitCampaignInventorySnapshot = {
  __typename?: 'UnitCampaignInventorySnapshot';
  /** The basis the unit uses to determine its council need. */
  councilNeedBasis: GqlCouncilNeedBasis;
  /** Every product position on the campaign's ledger. */
  positions: Array<GqlInventoryPosition>;
  /** Every scout custody balance on the campaign. */
  scoutCustody: Array<GqlScoutCustodyBalance>;
  /** The unit campaign the snapshot belongs to. */
  unitCampaignId: Scalars['ID']['output'];
  /** The unit the campaign belongs to. */
  unitId: Scalars['ID']['output'];
};

/** The join page's data for a unit campaign, resolved from its join code. */
export type GqlUnitCampaignJoinInfo = {
  __typename?: 'UnitCampaignJoinInfo';
  /** The campaign's name. */
  campaignName: Scalars['String']['output'];
  /** The campaign's year. */
  campaignYear: Scalars['Int']['output'];
  /** The ID of the catalog the unit campaign sells from. */
  catalogId: Scalars['ID']['output'];
  /** The catalog's display name. */
  catalogName?: Maybe<Scalars['String']['output']>;
  /** The city the unit is based in. */
  city: Scalars['String']['output'];
  /** Whether the unit campaign is active. */
  isActive: Scalars['Boolean']['output'];
  /** The state the unit is based in. */
  state: Scalars['String']['output'];
  /** The unit campaign's ID. */
  unitCampaignId: Scalars['ID']['output'];
  /** The unit's display name. */
  unitDisplayName: Scalars['String']['output'];
  /** The unit's ID. */
  unitId: Scalars['ID']['output'];
  /** The scout unit number. */
  unitNumber: Scalars['Int']['output'];
  /** The scout unit type. */
  unitType: Scalars['String']['output'];
};

/** One seller's membership in a unit campaign. */
export type GqlUnitCampaignMembership = {
  __typename?: 'UnitCampaignMembership';
  /** The seller's campaign the membership links to. */
  campaignId: Scalars['ID']['output'];
  /** The seller campaign's name, when known. */
  campaignName?: Maybe<Scalars['String']['output']>;
  /** When the seller joined. */
  joinedAt: Scalars['AWSDateTime']['output'];
  /** The account that joined the seller to the unit campaign. */
  joinedByAccountId: Scalars['ID']['output'];
  /** The seller profile that joined. */
  profileId: Scalars['ID']['output'];
  /** When the membership was removed, when removed. */
  removedAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** The account that removed the membership, when removed. */
  removedByAccountId?: Maybe<Scalars['ID']['output']>;
  /** The seller's display name, when known. */
  sellerName?: Maybe<Scalars['String']['output']>;
  /** Whether the membership is active or was removed. */
  status: GqlUnitCampaignMembershipStatus;
  /** The unit campaign the membership belongs to. */
  unitCampaignId: Scalars['ID']['output'];
  /** The unit the membership belongs to. */
  unitId: Scalars['ID']['output'];
  /** The membership record's optimistic-locking version. */
  version: Scalars['Int']['output'];
};

/** Whether a seller's membership in a unit campaign is current. */
export type GqlUnitCampaignMembershipStatus =
  /** The seller currently participates in the unit campaign. */
  | 'ACTIVE'
  /** The seller's membership was removed. */
  | 'REMOVED';

/** A pending invite to join a unit. */
export type GqlUnitInvite = {
  __typename?: 'UnitInvite';
  /** When the invite was created. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** The account that created the invite. */
  createdByAccountId: Scalars['ID']['output'];
  /** When the invite expires. */
  expiresAt: Scalars['AWSDateTime']['output'];
  /** The invite's code, redeemed to join the unit. */
  inviteCode: Scalars['String']['output'];
  /** The unit the invite belongs to. */
  unitId: Scalars['ID']['output'];
};

/** An order as shown on the unit's order list, strictly PII-redacted: no buyer name, phone, address, or email, no payment method, notes, or total. Unit admins see WHAT was ordered and its fulfillment state, never WHO bought it or HOW it was paid for. */
export type GqlUnitOrder = {
  __typename?: 'UnitOrder';
  /** The seller campaign the order belongs to. */
  campaignId: Scalars['ID']['output'];
  /** The order's fulfillment version. */
  fulfillmentVersion: Scalars['Int']['output'];
  /** The order's fulfillment records. */
  fulfillments: Array<GqlOrderFulfillment>;
  /** The order's lines, with fulfillment state. */
  lineItems: Array<GqlUnitOrderLine>;
  /** When the order was placed. */
  orderDate: Scalars['AWSDateTime']['output'];
  /** The order's ID. */
  orderId: Scalars['ID']['output'];
  /** The seller profile the order belongs to. */
  profileId: Scalars['ID']['output'];
  /** The seller's display name, when known. */
  sellerName?: Maybe<Scalars['String']['output']>;
  /** The unit campaign the order belongs to. */
  unitCampaignId: Scalars['ID']['output'];
  /** The scout unit the order's campaign belongs to, when unit-scoped. */
  unitId?: Maybe<Scalars['ID']['output']>;
};

/** A page of UnitOrder results, with a token for fetching the next page. */
export type GqlUnitOrderConnection = {
  __typename?: 'UnitOrderConnection';
  /** The orders on this page. */
  items: Array<GqlUnitOrder>;
  /** Token to pass to unitScoutCampaignOrders to fetch the next page, or null if there are no more results. */
  nextToken?: Maybe<Scalars['String']['output']>;
};

/** An individual order within a unit report. */
export type GqlUnitOrderDetail = {
  __typename?: 'UnitOrderDetail';
  /** The buyer's email address, present only on orders that carry one (public order-page orders); null on authenticated and pre-feature orders. Unit reports carry it so the enable-time disclosure about buyer contact details appearing in reports and exports is true of the report itself. */
  customerEmail?: Maybe<Scalars['String']['output']>;
  /** The order's customer name. */
  customerName: Scalars['String']['output'];
  /** The order's product lines. */
  lineItems: Array<GqlLineItem>;
  /** When the order was placed. */
  orderDate: Scalars['AWSDateTime']['output'];
  /** The order's unique ID. */
  orderId: Scalars['ID']['output'];
  /** The order's total amount. */
  totalAmount: Scalars['Float']['output'];
};

/** One order line as shown on the unit's order list (PII-redacted). */
export type GqlUnitOrderLine = {
  __typename?: 'UnitOrderLine';
  /** How much of the line's quantity has been fulfilled. */
  fulfilledQuantity: Scalars['Int']['output'];
  /** The line item's ID. */
  lineItemId: Scalars['ID']['output'];
  /** The product's ID. */
  productId: Scalars['ID']['output'];
  /** The product's display name. */
  productName: Scalars['String']['output'];
  /** The quantity ordered. */
  quantity: Scalars['Int']['output'];
};

/** A payment method a unit sells with. */
export type GqlUnitPaymentMethod = {
  __typename?: 'UnitPaymentMethod';
  /** When the payment method was created. */
  createdAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** The method's display name. */
  displayName: Scalars['String']['output'];
  /** Whether a QR code has been uploaded for the method. */
  hasQrCode: Scalars['Boolean']['output'];
  /** Whether the method is active for the unit. */
  isActive: Scalars['Boolean']['output'];
  /** Whether the method is built in (for example Cash or Check). */
  isBuiltIn: Scalars['Boolean']['output'];
  /** The payment method's ID. */
  paymentMethodId: Scalars['ID']['output'];
  /** A pre-signed S3 GET URL for the method's QR code, or null when the method has no QR code or the caller may not view it. */
  qrCodeUrl?: Maybe<Scalars['AWSURL']['output']>;
  /** When the payment method was last modified. */
  updatedAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** The payment method record's optimistic-locking version. */
  version: Scalars['Int']['output'];
};

/** Pre-signed S3 POST credentials for uploading a unit payment method's QR code. */
export type GqlUnitQrUploadResponse = {
  __typename?: 'UnitQrUploadResponse';
  /** The form fields to include in the POST body (for example key, policy, and signature). */
  fields: Scalars['AWSJSON']['output'];
  /** The payment method the upload belongs to. */
  paymentMethodId: Scalars['ID']['output'];
  /** The S3 object key where the file will be stored; pass this back to confirmUnitPaymentMethodQrUpload. */
  s3Key: Scalars['String']['output'];
  /** The pre-signed S3 URL to POST the file to. */
  uploadUrl: Scalars['String']['output'];
};

/** A unit-level sales report aggregating sellers (profiles) and their orders for a unit and season. */
export type GqlUnitReport = {
  __typename?: 'UnitReport';
  /** The campaign name the report covers (for example "Fall" or "Spring"). */
  campaignName: Scalars['String']['output'];
  /** The campaign year the report covers. */
  campaignYear: Scalars['Int']['output'];
  /** One summary per seller (profile) in the unit, limited to profiles the caller can read. */
  sellers: Array<GqlUnitSellerSummary>;
  /** Total orders across all sellers in the report. */
  totalOrders: Scalars['Int']['output'];
  /** Total sales across all sellers in the report. */
  totalSales: Scalars['Float']['output'];
  /** The scout unit number the report covers. */
  unitNumber: Scalars['Int']['output'];
  /** The scout unit type the report covers. */
  unitType: Scalars['String']['output'];
};

/** The role an account holds within a scout unit (Show & Sell). */
export type GqlUnitRole =
  /** The unit's administrator: manages membership, payment methods, and campaigns. */
  'UNIT_ADMIN';

/** A per-seller (profile) summary within a unit report. */
export type GqlUnitSellerSummary = {
  __typename?: 'UnitSellerSummary';
  /** The number of orders the seller has in the report. */
  orderCount: Scalars['Int']['output'];
  /** The seller's individual orders in the report. */
  orders: Array<GqlUnitOrderDetail>;
  /** The seller's profile ID. */
  profileId: Scalars['ID']['output'];
  /** The seller's display name. */
  sellerName: Scalars['String']['output'];
  /** The seller's total sales in the report. */
  totalSales: Scalars['Float']['output'];
};

/** Input for updateCampaign. Only the provided fields are changed. An explicit null is rejected with INVALID_INPUT for campaignName, campaignYear, isActive, and catalogId, which the Campaign type declares non-null. */
export type GqlUpdateCampaignInput = {
  /** The ID of the campaign to update. */
  campaignId: Scalars['ID']['input'];
  /** New display name for the campaign. */
  campaignName?: InputMaybe<Scalars['String']['input']>;
  /** New year for the campaign. */
  campaignYear?: InputMaybe<Scalars['Int']['input']>;
  /** New catalog ID. */
  catalogId?: InputMaybe<Scalars['ID']['input']>;
  /** New city. */
  city?: InputMaybe<Scalars['String']['input']>;
  /** New end date. */
  endDate?: InputMaybe<Scalars['AWSDateTime']['input']>;
  /** Set to true or false to activate or deactivate the campaign. */
  isActive?: InputMaybe<Scalars['Boolean']['input']>;
  /** New start date. */
  startDate?: InputMaybe<Scalars['AWSDateTime']['input']>;
  /** New state. */
  state?: InputMaybe<Scalars['String']['input']>;
  /** New scout unit number. */
  unitNumber?: InputMaybe<Scalars['Int']['input']>;
  /** New scout unit type. */
  unitType?: InputMaybe<Scalars['String']['input']>;
};

/** Input for updateCampaignPublicOrderSettings. Owner-only; the campaign is identified by its canonical (CAMPAIGN# prefixed) ID. */
export type GqlUpdateCampaignPublicOrderSettingsInput = {
  /** Must be true when enabling and the stored acknowledgement version is behind the current one. */
  acknowledgementsAccepted?: InputMaybe<Scalars['Boolean']['input']>;
  /** Payment method names buyers may select. Omit to keep the stored value; an explicit null is rejected. */
  allowedPaymentMethods?: InputMaybe<Array<Scalars['String']['input']>>;
  /** Canonical ID of the campaign whose public-order settings are being written. */
  campaignId: Scalars['ID']['input'];
  /** Whether public orders should be enabled for this campaign. */
  enabled: Scalars['Boolean']['input'];
  /** Mint a replacement share token (the only revocation path). Allowed while disabled. */
  rotateToken?: InputMaybe<Scalars['Boolean']['input']>;
};

/** Input for updateMyAccount. Updates profile fields on the caller's own account; at least one field must be provided. */
export type GqlUpdateMyAccountInput = {
  /** New city. */
  city?: InputMaybe<Scalars['String']['input']>;
  /** New last name. */
  familyName?: InputMaybe<Scalars['String']['input']>;
  /** New first name. */
  givenName?: InputMaybe<Scalars['String']['input']>;
  /** New state. */
  state?: InputMaybe<Scalars['String']['input']>;
  /** New scout unit number (a positive integer). */
  unitNumber?: InputMaybe<Scalars['Int']['input']>;
  /** New scout unit type. */
  unitType?: InputMaybe<Scalars['String']['input']>;
};

/** Input for updateOrder. Only the provided fields are changed; providing lineItems replaces all existing line items. */
export type GqlUpdateOrderInput = {
  /** New customer address. */
  customerAddress?: InputMaybe<GqlAddressInput>;
  /** New customer name. */
  customerName?: InputMaybe<Scalars['String']['input']>;
  /** New customer phone number. */
  customerPhone?: InputMaybe<Scalars['String']['input']>;
  /** New line items; replaces the existing ones and recomputes the total. */
  lineItems?: InputMaybe<Array<GqlLineItemInput>>;
  /** New notes. */
  notes?: InputMaybe<Scalars['String']['input']>;
  /** New order date. */
  orderDate?: InputMaybe<Scalars['AWSDateTime']['input']>;
  /** The ID of the order to update. */
  orderId: Scalars['ID']['input'];
  /** New payment method name. Omit to keep the current value; an explicit null is rejected with INVALID_INPUT. */
  paymentMethod?: InputMaybe<Scalars['String']['input']>;
  /** Seller-side payment confirmation. Only `CONFIRMED` is accepted in v1, only on an order placed through the public order page (the public create path stamps the row's `orderSource` attribute), and only by the profile owner or a WRITE-share collaborator. The transition is one-way: an order already `CONFIRMED` rejects it, and there is no path back. Omit the field to leave the status untouched - an explicit null is rejected with INVALID_INPUT. */
  status?: InputMaybe<GqlOrderStatus>;
};

/** Input for updateSellerProfile. */
export type GqlUpdateSellerProfileInput = {
  /** The ID of the profile to update. */
  profileId: Scalars['ID']['input'];
  /** The seller's new display name (required, up to 100 characters; trimmed before storage). */
  sellerName: Scalars['String']['input'];
};

/** Input for updateShowAndSell. Edits a scheduled or active event; the event's time window is immutable once created. */
export type GqlUpdateShowAndSellInput = {
  /** The event's new street address, when changing it. */
  address?: InputMaybe<Scalars['String']['input']>;
  /** The event version the caller read; the write is refused when it is stale. */
  expectedVersion: Scalars['Int']['input'];
  /** A client-chosen key that makes the update idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** The event's new location name, when changing it. */
  locationName?: InputMaybe<Scalars['String']['input']>;
  /** The event to update. */
  showAndSellId: Scalars['ID']['input'];
  /** The event's new split method, when changing it. */
  splitMethod?: InputMaybe<GqlSplitMethod>;
  /** Whether the event now reserves stock for we-owe obligations, when changing it. */
  weOweEnabled?: InputMaybe<Scalars['Boolean']['input']>;
};

/** Input for updateUnitCampaign. Only the provided fields are changed; expectedVersion guards against concurrent writes. */
export type GqlUpdateUnitCampaignInput = {
  /** New campaign name. */
  campaignName?: InputMaybe<Scalars['String']['input']>;
  /** New campaign year. */
  campaignYear?: InputMaybe<Scalars['Int']['input']>;
  /** The unit campaign record's version the caller read; the write is refused when it is stale. */
  expectedVersion: Scalars['Int']['input'];
  /** A client-chosen key that makes the update idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** Set to true or false to activate or deactivate the unit campaign. */
  isActive?: InputMaybe<Scalars['Boolean']['input']>;
  /** The ID of the unit campaign to update. */
  unitCampaignId: Scalars['ID']['input'];
};

/** Input for updateUnit. Only the provided fields are changed; expectedVersion guards against concurrent writes. */
export type GqlUpdateUnitInput = {
  /** New city. */
  city?: InputMaybe<Scalars['String']['input']>;
  /** New council-need basis. */
  councilNeedBasis?: InputMaybe<GqlCouncilNeedBasis>;
  /** New display name. */
  displayName?: InputMaybe<Scalars['String']['input']>;
  /** The unit record's version the caller read; the write is refused when it is stale. */
  expectedVersion: Scalars['Int']['input'];
  /** A client-chosen key that makes the update idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** New default split method for the unit's campaigns. */
  splitDefault?: InputMaybe<GqlSplitMethod>;
  /** New state. */
  state?: InputMaybe<Scalars['String']['input']>;
  /** New timezone. */
  timezone?: InputMaybe<Scalars['String']['input']>;
  /** The ID of the unit to update. */
  unitId: Scalars['ID']['input'];
  /** New scout unit number. */
  unitNumber?: InputMaybe<Scalars['Int']['input']>;
  /** New scout unit type. */
  unitType?: InputMaybe<Scalars['String']['input']>;
};

/** Input for upsertShowAndSellSlot. Creates a new slot or edits an existing one; an omitted slotId creates a new slot. */
export type GqlUpsertShowAndSellSlotInput = {
  /** The maximum number of active signups the slot accepts. */
  capacity: Scalars['Int']['input'];
  /** The instant the slot ends. */
  endAt: Scalars['AWSDateTime']['input'];
  /** The event version the caller read; the write is refused when it is stale. */
  expectedEventVersion: Scalars['Int']['input'];
  /** The slot version the caller read when editing; omitted when creating. */
  expectedSlotVersion?: InputMaybe<Scalars['Int']['input']>;
  /** A client-chosen key that makes the upsert idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** A human-friendly label for the slot. */
  label?: InputMaybe<Scalars['String']['input']>;
  /** The event owning the slot. */
  showAndSellId: Scalars['ID']['input'];
  /** The slot's ID when editing an existing slot; omitted to create a new one. */
  slotId?: InputMaybe<Scalars['ID']['input']>;
  /** The instant the slot starts. */
  startAt: Scalars['AWSDateTime']['input'];
};

/** Input for upsertUnitPaymentMethod. Creates or updates one of the unit's payment methods; expectedUnitVersion guards against concurrent writes. */
export type GqlUpsertUnitPaymentMethodInput = {
  /** The method's display name. */
  displayName?: InputMaybe<Scalars['String']['input']>;
  /** The unit record's version the caller read; the write is refused when it is stale. */
  expectedUnitVersion: Scalars['Int']['input'];
  /** A client-chosen key that makes the upsert idempotent across retries. */
  idempotencyKey: Scalars['String']['input'];
  /** Whether the method is active for the unit. */
  isActive?: InputMaybe<Scalars['Boolean']['input']>;
  /** The payment method's ID; omit to create a new method, pass the existing ID back to update it. */
  paymentMethodId?: InputMaybe<Scalars['ID']['input']>;
  /** The ID of the unit (the caller must be its admin). */
  unitId: Scalars['ID']['input'];
};

export type GqlSellerProfileFieldsFragment = {
  __typename?: 'SellerProfile';
  profileId: string;
  ownerAccountId: string;
  sellerName: string;
  createdAt: string;
  updatedAt: string;
  isOwner: boolean;
  permissions?: Array<GqlPermissionType> | null | undefined;
};

export type GqlSellerProfileWithLatestCampaignFieldsFragment = {
  __typename?: 'SellerProfile';
  profileId: string;
  ownerAccountId: string;
  sellerName: string;
  createdAt: string;
  updatedAt: string;
  isOwner: boolean;
  permissions?: Array<GqlPermissionType> | null | undefined;
  latestCampaign?:
    | { __typename?: 'Campaign'; campaignId: string; campaignName: string; campaignYear: number; isActive: boolean }
    | null
    | undefined;
};

export type GqlCampaignFieldsFragment = {
  __typename?: 'Campaign';
  campaignId: string;
  profileId: string;
  campaignName: string;
  campaignYear: number;
  startDate?: string | null | undefined;
  endDate?: string | null | undefined;
  catalogId: string;
  unitType?: string | null | undefined;
  unitNumber?: number | null | undefined;
  city?: string | null | undefined;
  state?: string | null | undefined;
  isActive: boolean;
  createdAt: string;
  updatedAt: string;
  totalOrders?: number | null | undefined;
  totalRevenueCents?: number | null | undefined;
};

export type GqlOrderFieldsFragment = {
  __typename?: 'Order';
  orderId: string;
  profileId: string;
  campaignId: string;
  customerName: string;
  customerPhone?: string | null | undefined;
  orderDate: string;
  paymentMethod: string;
  totalAmountCents: number;
  notes?: string | null | undefined;
  createdAt: string;
  updatedAt: string;
  status?: GqlOrderStatus | null | undefined;
  unitId?: string | null | undefined;
  unitCampaignId?: string | null | undefined;
  fulfillmentVersion?: number | null | undefined;
  customerAddress?:
    | {
        __typename?: 'Address';
        street?: string | null | undefined;
        city?: string | null | undefined;
        state?: string | null | undefined;
        zipCode?: string | null | undefined;
      }
    | null
    | undefined;
  lineItems: Array<{
    __typename?: 'LineItem';
    lineItemId?: string | null | undefined;
    productId: string;
    productName: string;
    quantity: number;
    fulfilledQuantity?: number | null | undefined;
    pricePerUnitCents: number;
    subtotalCents: number;
  }>;
  fulfillments?:
    | Array<{
        __typename?: 'OrderFulfillment';
        fulfillmentId: string;
        lineItemId: string;
        productId: string;
        quantity: number;
        source: GqlOrderFulfillmentSource;
        recordType: GqlOrderFulfillmentRecordType;
        reversalOfFulfillmentId?: string | null | undefined;
        occurredAt: string;
        actorAccountId: string;
        movementId?: string | null | undefined;
      }>
    | null
    | undefined;
};

export type GqlCatalogFieldsFragment = {
  __typename?: 'Catalog';
  catalogId: string;
  catalogName: string;
  catalogType: GqlCatalogType;
  isPublic: boolean;
  createdAt: string;
  updatedAt: string;
  products: Array<{
    __typename?: 'Product';
    productId: string;
    productName: string;
    description?: string | null | undefined;
    priceCents: number;
    sortOrder: number;
  }>;
};

export type GqlGetMyAccountQueryVariables = Exact<{ [key: string]: never }>;

export type GqlGetMyAccountQuery = {
  __typename?: 'Query';
  getMyAccount: {
    __typename?: 'Account';
    accountId: string;
    email: string;
    givenName?: string | null | undefined;
    familyName?: string | null | undefined;
    city?: string | null | undefined;
    state?: string | null | undefined;
    unitType?: string | null | undefined;
    unitNumber?: number | null | undefined;
    preferences?: Record<string, unknown> | null | undefined;
    createdAt: string;
    updatedAt: string;
  };
};

export type GqlUpdateMyAccountMutationVariables = Exact<{
  input: GqlUpdateMyAccountInput;
}>;

export type GqlUpdateMyAccountMutation = {
  __typename?: 'Mutation';
  updateMyAccount: {
    __typename?: 'Account';
    accountId: string;
    email: string;
    givenName?: string | null | undefined;
    familyName?: string | null | undefined;
    city?: string | null | undefined;
    state?: string | null | undefined;
    unitType?: string | null | undefined;
    unitNumber?: number | null | undefined;
    createdAt: string;
    updatedAt: string;
  };
};

export type GqlDeleteMyAccountMutationVariables = Exact<{ [key: string]: never }>;

export type GqlDeleteMyAccountMutation = { __typename?: 'Mutation'; deleteMyAccount: boolean };

export type GqlUpdateMyPreferencesMutationVariables = Exact<{
  preferences: Scalars['AWSJSON']['input'];
}>;

export type GqlUpdateMyPreferencesMutation = {
  __typename?: 'Mutation';
  updateMyPreferences: {
    __typename?: 'Account';
    accountId: string;
    preferences?: Record<string, unknown> | null | undefined;
  };
};

export type GqlListMyProfilesQueryVariables = Exact<{
  limit?: InputMaybe<Scalars['Int']['input']>;
  nextToken?: InputMaybe<Scalars['String']['input']>;
}>;

export type GqlListMyProfilesQuery = {
  __typename?: 'Query';
  listMyProfiles: {
    __typename?: 'SellerProfileConnection';
    nextToken?: string | null | undefined;
    profiles: Array<{
      __typename?: 'SellerProfile';
      profileId: string;
      ownerAccountId: string;
      sellerName: string;
      createdAt: string;
      updatedAt: string;
      isOwner: boolean;
      permissions?: Array<GqlPermissionType> | null | undefined;
      latestCampaign?:
        | { __typename?: 'Campaign'; campaignId: string; campaignName: string; campaignYear: number; isActive: boolean }
        | null
        | undefined;
    }>;
  };
};

export type GqlListMySharesQueryVariables = Exact<{ [key: string]: never }>;

export type GqlListMySharesQuery = {
  __typename?: 'Query';
  listMyShares: Array<{
    __typename?: 'SharedProfile';
    profileId: string;
    ownerAccountId: string;
    sellerName: string;
    unitType?: string | null | undefined;
    unitNumber?: number | null | undefined;
    createdAt: string;
    updatedAt: string;
    isOwner: boolean;
    permissions: Array<GqlPermissionType>;
    latestCampaign?:
      | { __typename?: 'Campaign'; campaignId: string; campaignName: string; campaignYear: number; isActive: boolean }
      | null
      | undefined;
  }>;
};

export type GqlGetProfileQueryVariables = Exact<{
  profileId: Scalars['ID']['input'];
}>;

export type GqlGetProfileQuery = {
  __typename?: 'Query';
  getProfile?:
    | {
        __typename?: 'SellerProfile';
        profileId: string;
        ownerAccountId: string;
        sellerName: string;
        createdAt: string;
        updatedAt: string;
        isOwner: boolean;
        permissions?: Array<GqlPermissionType> | null | undefined;
      }
    | null
    | undefined;
};

export type GqlListCampaignsByProfileQueryVariables = Exact<{
  profileId: Scalars['ID']['input'];
  limit?: InputMaybe<Scalars['Int']['input']>;
  nextToken?: InputMaybe<Scalars['String']['input']>;
}>;

export type GqlListCampaignsByProfileQuery = {
  __typename?: 'Query';
  listCampaignsByProfile: {
    __typename?: 'CampaignConnection';
    nextToken?: string | null | undefined;
    campaigns: Array<{
      __typename?: 'Campaign';
      campaignId: string;
      profileId: string;
      campaignName: string;
      campaignYear: number;
      startDate?: string | null | undefined;
      endDate?: string | null | undefined;
      catalogId: string;
      unitType?: string | null | undefined;
      unitNumber?: number | null | undefined;
      city?: string | null | undefined;
      state?: string | null | undefined;
      isActive: boolean;
      createdAt: string;
      updatedAt: string;
      totalOrders?: number | null | undefined;
      totalRevenueCents?: number | null | undefined;
    }>;
  };
};

export type GqlGetCampaignQueryVariables = Exact<{
  campaignId: Scalars['ID']['input'];
}>;

export type GqlGetCampaignQuery = {
  __typename?: 'Query';
  getCampaign?:
    | {
        __typename?: 'Campaign';
        campaignId: string;
        profileId: string;
        campaignName: string;
        campaignYear: number;
        startDate?: string | null | undefined;
        endDate?: string | null | undefined;
        catalogId: string;
        unitType?: string | null | undefined;
        unitNumber?: number | null | undefined;
        city?: string | null | undefined;
        state?: string | null | undefined;
        isActive: boolean;
        createdAt: string;
        updatedAt: string;
        totalOrders?: number | null | undefined;
        totalRevenueCents?: number | null | undefined;
        catalog?:
          | {
              __typename?: 'Catalog';
              catalogId: string;
              catalogName: string;
              products: Array<{
                __typename?: 'Product';
                productId: string;
                productName: string;
                description?: string | null | undefined;
                priceCents: number;
                sortOrder: number;
              }>;
            }
          | null
          | undefined;
      }
    | null
    | undefined;
};

export type GqlListOrdersByCampaignQueryVariables = Exact<{
  campaignId: Scalars['ID']['input'];
  limit?: InputMaybe<Scalars['Int']['input']>;
  nextToken?: InputMaybe<Scalars['String']['input']>;
}>;

export type GqlListOrdersByCampaignQuery = {
  __typename?: 'Query';
  listOrdersByCampaign: {
    __typename?: 'OrderConnection';
    nextToken?: string | null | undefined;
    orders: Array<{
      __typename?: 'Order';
      orderId: string;
      profileId: string;
      campaignId: string;
      customerName: string;
      customerPhone?: string | null | undefined;
      orderDate: string;
      paymentMethod: string;
      totalAmountCents: number;
      notes?: string | null | undefined;
      createdAt: string;
      updatedAt: string;
      status?: GqlOrderStatus | null | undefined;
      unitId?: string | null | undefined;
      unitCampaignId?: string | null | undefined;
      fulfillmentVersion?: number | null | undefined;
      customerAddress?:
        | {
            __typename?: 'Address';
            street?: string | null | undefined;
            city?: string | null | undefined;
            state?: string | null | undefined;
            zipCode?: string | null | undefined;
          }
        | null
        | undefined;
      lineItems: Array<{
        __typename?: 'LineItem';
        lineItemId?: string | null | undefined;
        productId: string;
        productName: string;
        quantity: number;
        fulfilledQuantity?: number | null | undefined;
        pricePerUnitCents: number;
        subtotalCents: number;
      }>;
      fulfillments?:
        | Array<{
            __typename?: 'OrderFulfillment';
            fulfillmentId: string;
            lineItemId: string;
            productId: string;
            quantity: number;
            source: GqlOrderFulfillmentSource;
            recordType: GqlOrderFulfillmentRecordType;
            reversalOfFulfillmentId?: string | null | undefined;
            occurredAt: string;
            actorAccountId: string;
            movementId?: string | null | undefined;
          }>
        | null
        | undefined;
    }>;
  };
};

export type GqlGetOrderQueryVariables = Exact<{
  orderId: Scalars['ID']['input'];
}>;

export type GqlGetOrderQuery = {
  __typename?: 'Query';
  getOrder?:
    | {
        __typename?: 'Order';
        orderId: string;
        profileId: string;
        campaignId: string;
        customerName: string;
        customerPhone?: string | null | undefined;
        orderDate: string;
        paymentMethod: string;
        totalAmountCents: number;
        notes?: string | null | undefined;
        createdAt: string;
        updatedAt: string;
        status?: GqlOrderStatus | null | undefined;
        unitId?: string | null | undefined;
        unitCampaignId?: string | null | undefined;
        fulfillmentVersion?: number | null | undefined;
        customerAddress?:
          | {
              __typename?: 'Address';
              street?: string | null | undefined;
              city?: string | null | undefined;
              state?: string | null | undefined;
              zipCode?: string | null | undefined;
            }
          | null
          | undefined;
        lineItems: Array<{
          __typename?: 'LineItem';
          lineItemId?: string | null | undefined;
          productId: string;
          productName: string;
          quantity: number;
          fulfilledQuantity?: number | null | undefined;
          pricePerUnitCents: number;
          subtotalCents: number;
        }>;
        fulfillments?:
          | Array<{
              __typename?: 'OrderFulfillment';
              fulfillmentId: string;
              lineItemId: string;
              productId: string;
              quantity: number;
              source: GqlOrderFulfillmentSource;
              recordType: GqlOrderFulfillmentRecordType;
              reversalOfFulfillmentId?: string | null | undefined;
              occurredAt: string;
              actorAccountId: string;
              movementId?: string | null | undefined;
            }>
          | null
          | undefined;
      }
    | null
    | undefined;
};

export type GqlListManagedCatalogsQueryVariables = Exact<{ [key: string]: never }>;

export type GqlListManagedCatalogsQuery = {
  __typename?: 'Query';
  listManagedCatalogs: Array<{
    __typename?: 'Catalog';
    catalogId: string;
    catalogName: string;
    catalogType: GqlCatalogType;
    isPublic: boolean;
    createdAt: string;
    updatedAt: string;
    products: Array<{
      __typename?: 'Product';
      productId: string;
      productName: string;
      description?: string | null | undefined;
      priceCents: number;
      sortOrder: number;
    }>;
  }>;
};

export type GqlListMyCatalogsQueryVariables = Exact<{ [key: string]: never }>;

export type GqlListMyCatalogsQuery = {
  __typename?: 'Query';
  listMyCatalogs: Array<{
    __typename?: 'Catalog';
    catalogId: string;
    catalogName: string;
    catalogType: GqlCatalogType;
    isPublic: boolean;
    createdAt: string;
    updatedAt: string;
    products: Array<{
      __typename?: 'Product';
      productId: string;
      productName: string;
      description?: string | null | undefined;
      priceCents: number;
      sortOrder: number;
    }>;
  }>;
};

export type GqlListCatalogsInUseQueryVariables = Exact<{ [key: string]: never }>;

export type GqlListCatalogsInUseQuery = { __typename?: 'Query'; listCatalogsInUse: Array<string> };

export type GqlGetCatalogQueryVariables = Exact<{
  catalogId: Scalars['ID']['input'];
}>;

export type GqlGetCatalogQuery = {
  __typename?: 'Query';
  getCatalog?:
    | {
        __typename?: 'Catalog';
        catalogId: string;
        catalogName: string;
        catalogType: GqlCatalogType;
        isPublic: boolean;
        createdAt: string;
        updatedAt: string;
        products: Array<{
          __typename?: 'Product';
          productId: string;
          productName: string;
          description?: string | null | undefined;
          priceCents: number;
          sortOrder: number;
        }>;
      }
    | null
    | undefined;
};

export type GqlListInvitesByProfileQueryVariables = Exact<{
  profileId: Scalars['ID']['input'];
}>;

export type GqlListInvitesByProfileQuery = {
  __typename?: 'Query';
  listInvitesByProfile: Array<{
    __typename?: 'ProfileInvite';
    inviteCode: string;
    profileId: string;
    permissions: Array<GqlPermissionType>;
    expiresAt: string;
    createdAt: string;
    createdByAccountId: string;
  }>;
};

export type GqlListSharesByProfileQueryVariables = Exact<{
  profileId: Scalars['ID']['input'];
}>;

export type GqlListSharesByProfileQuery = {
  __typename?: 'Query';
  listSharesByProfile: Array<{
    __typename?: 'Share';
    shareId: string;
    profileId: string;
    targetAccountId: string;
    permissions: Array<GqlPermissionType>;
    createdAt: string;
    createdByAccountId: string;
    targetAccount?:
      | {
          __typename?: 'Account';
          email: string;
          givenName?: string | null | undefined;
          familyName?: string | null | undefined;
        }
      | null
      | undefined;
  }>;
};

export type GqlCreateSellerProfileMutationVariables = Exact<{
  sellerName: Scalars['String']['input'];
}>;

export type GqlCreateSellerProfileMutation = {
  __typename?: 'Mutation';
  createSellerProfile: {
    __typename?: 'SellerProfile';
    profileId: string;
    ownerAccountId: string;
    sellerName: string;
    createdAt: string;
    updatedAt: string;
    isOwner: boolean;
    permissions?: Array<GqlPermissionType> | null | undefined;
  };
};

export type GqlUpdateSellerProfileMutationVariables = Exact<{
  profileId: Scalars['ID']['input'];
  sellerName: Scalars['String']['input'];
}>;

export type GqlUpdateSellerProfileMutation = {
  __typename?: 'Mutation';
  updateSellerProfile: {
    __typename?: 'SellerProfile';
    profileId: string;
    ownerAccountId: string;
    sellerName: string;
    createdAt: string;
    updatedAt: string;
    isOwner: boolean;
    permissions?: Array<GqlPermissionType> | null | undefined;
  };
};

export type GqlDeleteSellerProfileMutationVariables = Exact<{
  profileId: Scalars['ID']['input'];
}>;

export type GqlDeleteSellerProfileMutation = { __typename?: 'Mutation'; deleteSellerProfile: boolean };

export type GqlCreateCampaignMutationVariables = Exact<{
  input: GqlCreateCampaignInput;
}>;

export type GqlCreateCampaignMutation = {
  __typename?: 'Mutation';
  createCampaign: {
    __typename?: 'Campaign';
    campaignId: string;
    profileId: string;
    campaignName: string;
    campaignYear: number;
    startDate?: string | null | undefined;
    endDate?: string | null | undefined;
    catalogId: string;
    unitType?: string | null | undefined;
    unitNumber?: number | null | undefined;
    city?: string | null | undefined;
    state?: string | null | undefined;
    isActive: boolean;
    createdAt: string;
    updatedAt: string;
    totalOrders?: number | null | undefined;
    totalRevenueCents?: number | null | undefined;
  };
};

export type GqlUpdateCampaignMutationVariables = Exact<{
  input: GqlUpdateCampaignInput;
}>;

export type GqlUpdateCampaignMutation = {
  __typename?: 'Mutation';
  updateCampaign: {
    __typename?: 'Campaign';
    campaignId: string;
    profileId: string;
    campaignName: string;
    campaignYear: number;
    startDate?: string | null | undefined;
    endDate?: string | null | undefined;
    catalogId: string;
    unitType?: string | null | undefined;
    unitNumber?: number | null | undefined;
    city?: string | null | undefined;
    state?: string | null | undefined;
    isActive: boolean;
    createdAt: string;
    updatedAt: string;
    totalOrders?: number | null | undefined;
    totalRevenueCents?: number | null | undefined;
  };
};

export type GqlDeleteCampaignMutationVariables = Exact<{
  campaignId: Scalars['ID']['input'];
}>;

export type GqlDeleteCampaignMutation = { __typename?: 'Mutation'; deleteCampaign: boolean };

export type GqlCreateOrderMutationVariables = Exact<{
  input: GqlCreateOrderInput;
}>;

export type GqlCreateOrderMutation = {
  __typename?: 'Mutation';
  createOrder: {
    __typename?: 'Order';
    orderId: string;
    profileId: string;
    campaignId: string;
    customerName: string;
    customerPhone?: string | null | undefined;
    orderDate: string;
    paymentMethod: string;
    totalAmountCents: number;
    notes?: string | null | undefined;
    createdAt: string;
    updatedAt: string;
    status?: GqlOrderStatus | null | undefined;
    unitId?: string | null | undefined;
    unitCampaignId?: string | null | undefined;
    fulfillmentVersion?: number | null | undefined;
    customerAddress?:
      | {
          __typename?: 'Address';
          street?: string | null | undefined;
          city?: string | null | undefined;
          state?: string | null | undefined;
          zipCode?: string | null | undefined;
        }
      | null
      | undefined;
    lineItems: Array<{
      __typename?: 'LineItem';
      lineItemId?: string | null | undefined;
      productId: string;
      productName: string;
      quantity: number;
      fulfilledQuantity?: number | null | undefined;
      pricePerUnitCents: number;
      subtotalCents: number;
    }>;
    fulfillments?:
      | Array<{
          __typename?: 'OrderFulfillment';
          fulfillmentId: string;
          lineItemId: string;
          productId: string;
          quantity: number;
          source: GqlOrderFulfillmentSource;
          recordType: GqlOrderFulfillmentRecordType;
          reversalOfFulfillmentId?: string | null | undefined;
          occurredAt: string;
          actorAccountId: string;
          movementId?: string | null | undefined;
        }>
      | null
      | undefined;
  };
};

export type GqlUpdateOrderMutationVariables = Exact<{
  input: GqlUpdateOrderInput;
}>;

export type GqlUpdateOrderMutation = {
  __typename?: 'Mutation';
  updateOrder: {
    __typename?: 'Order';
    orderId: string;
    profileId: string;
    campaignId: string;
    customerName: string;
    customerPhone?: string | null | undefined;
    orderDate: string;
    paymentMethod: string;
    totalAmountCents: number;
    notes?: string | null | undefined;
    createdAt: string;
    updatedAt: string;
    status?: GqlOrderStatus | null | undefined;
    unitId?: string | null | undefined;
    unitCampaignId?: string | null | undefined;
    fulfillmentVersion?: number | null | undefined;
    customerAddress?:
      | {
          __typename?: 'Address';
          street?: string | null | undefined;
          city?: string | null | undefined;
          state?: string | null | undefined;
          zipCode?: string | null | undefined;
        }
      | null
      | undefined;
    lineItems: Array<{
      __typename?: 'LineItem';
      lineItemId?: string | null | undefined;
      productId: string;
      productName: string;
      quantity: number;
      fulfilledQuantity?: number | null | undefined;
      pricePerUnitCents: number;
      subtotalCents: number;
    }>;
    fulfillments?:
      | Array<{
          __typename?: 'OrderFulfillment';
          fulfillmentId: string;
          lineItemId: string;
          productId: string;
          quantity: number;
          source: GqlOrderFulfillmentSource;
          recordType: GqlOrderFulfillmentRecordType;
          reversalOfFulfillmentId?: string | null | undefined;
          occurredAt: string;
          actorAccountId: string;
          movementId?: string | null | undefined;
        }>
      | null
      | undefined;
  };
};

export type GqlDeleteOrderMutationVariables = Exact<{
  orderId: Scalars['ID']['input'];
}>;

export type GqlDeleteOrderMutation = { __typename?: 'Mutation'; deleteOrder: boolean };

export type GqlCreateProfileInviteMutationVariables = Exact<{
  input: GqlCreateProfileInviteInput;
}>;

export type GqlCreateProfileInviteMutation = {
  __typename?: 'Mutation';
  createProfileInvite: {
    __typename?: 'ProfileInvite';
    inviteCode: string;
    profileId: string;
    permissions: Array<GqlPermissionType>;
    expiresAt: string;
    createdAt: string;
    createdByAccountId: string;
  };
};

export type GqlRedeemProfileInviteMutationVariables = Exact<{
  input: GqlRedeemProfileInviteInput;
}>;

export type GqlRedeemProfileInviteMutation = {
  __typename?: 'Mutation';
  redeemProfileInvite: {
    __typename?: 'Share';
    shareId: string;
    profileId: string;
    targetAccountId: string;
    permissions: Array<GqlPermissionType>;
    createdAt: string;
    createdByAccountId: string;
  };
};

export type GqlRevokeShareMutationVariables = Exact<{
  input: GqlRevokeShareInput;
}>;

export type GqlRevokeShareMutation = { __typename?: 'Mutation'; revokeShare: boolean };

export type GqlTransferProfileOwnershipMutationVariables = Exact<{
  input: GqlTransferProfileOwnershipInput;
}>;

export type GqlTransferProfileOwnershipMutation = {
  __typename?: 'Mutation';
  transferProfileOwnership: {
    __typename?: 'SellerProfile';
    profileId: string;
    ownerAccountId: string;
    sellerName: string;
    createdAt: string;
    updatedAt: string;
    isOwner: boolean;
    permissions?: Array<GqlPermissionType> | null | undefined;
  };
};

export type GqlCreateCatalogMutationVariables = Exact<{
  input: GqlCreateCatalogInput;
}>;

export type GqlCreateCatalogMutation = {
  __typename?: 'Mutation';
  createCatalog: {
    __typename?: 'Catalog';
    catalogId: string;
    catalogName: string;
    catalogType: GqlCatalogType;
    isPublic: boolean;
    createdAt: string;
    updatedAt: string;
    products: Array<{
      __typename?: 'Product';
      productId: string;
      productName: string;
      description?: string | null | undefined;
      priceCents: number;
      sortOrder: number;
    }>;
  };
};

export type GqlUpdateCatalogMutationVariables = Exact<{
  catalogId: Scalars['ID']['input'];
  input: GqlCreateCatalogInput;
}>;

export type GqlUpdateCatalogMutation = {
  __typename?: 'Mutation';
  updateCatalog: {
    __typename?: 'Catalog';
    catalogId: string;
    catalogName: string;
    catalogType: GqlCatalogType;
    isPublic: boolean;
    createdAt: string;
    updatedAt: string;
    products: Array<{
      __typename?: 'Product';
      productId: string;
      productName: string;
      description?: string | null | undefined;
      priceCents: number;
      sortOrder: number;
    }>;
  };
};

export type GqlDeleteCatalogMutationVariables = Exact<{
  catalogId: Scalars['ID']['input'];
}>;

export type GqlDeleteCatalogMutation = { __typename?: 'Mutation'; deleteCatalog: boolean };

export type GqlDeleteProfileInviteMutationVariables = Exact<{
  profileId: Scalars['ID']['input'];
  inviteCode: Scalars['ID']['input'];
}>;

export type GqlDeleteProfileInviteMutation = { __typename?: 'Mutation'; deleteProfileInvite: boolean };

export type GqlGetUnitReportQueryVariables = Exact<{
  unitType: Scalars['String']['input'];
  unitNumber: Scalars['Int']['input'];
  city?: InputMaybe<Scalars['String']['input']>;
  state?: InputMaybe<Scalars['String']['input']>;
  campaignName: Scalars['String']['input'];
  campaignYear: Scalars['Int']['input'];
  catalogId: Scalars['ID']['input'];
}>;

export type GqlGetUnitReportQuery = {
  __typename?: 'Query';
  getUnitReport?:
    | {
        __typename?: 'UnitReport';
        unitType: string;
        unitNumber: number;
        campaignName: string;
        campaignYear: number;
        totalSales: number;
        totalOrders: number;
        sellers: Array<{
          __typename?: 'UnitSellerSummary';
          profileId: string;
          sellerName: string;
          totalSales: number;
          orderCount: number;
          orders: Array<{
            __typename?: 'UnitOrderDetail';
            orderId: string;
            customerName: string;
            orderDate: string;
            totalAmount: number;
            lineItems: Array<{
              __typename?: 'LineItem';
              productId: string;
              productName: string;
              quantity: number;
              pricePerUnitCents: number;
              subtotalCents: number;
            }>;
          }>;
        }>;
      }
    | null
    | undefined;
};

export type GqlPaymentMethodFieldsFragment = {
  __typename?: 'PaymentMethod';
  name: string;
  qrCodeUrl?: string | null | undefined;
};

export type GqlGetMyPaymentMethodsQueryVariables = Exact<{ [key: string]: never }>;

export type GqlGetMyPaymentMethodsQuery = {
  __typename?: 'Query';
  myPaymentMethods: Array<{ __typename?: 'PaymentMethod'; name: string; qrCodeUrl?: string | null | undefined }>;
};

export type GqlGetPaymentMethodsForProfileQueryVariables = Exact<{
  profileId: Scalars['ID']['input'];
}>;

export type GqlGetPaymentMethodsForProfileQuery = {
  __typename?: 'Query';
  paymentMethodsForProfile: Array<{
    __typename?: 'PaymentMethod';
    name: string;
    qrCodeUrl?: string | null | undefined;
  }>;
};

export type GqlCreatePaymentMethodMutationVariables = Exact<{
  name: Scalars['String']['input'];
}>;

export type GqlCreatePaymentMethodMutation = {
  __typename?: 'Mutation';
  createPaymentMethod: { __typename?: 'PaymentMethod'; name: string; qrCodeUrl?: string | null | undefined };
};

export type GqlUpdatePaymentMethodMutationVariables = Exact<{
  currentName: Scalars['String']['input'];
  newName: Scalars['String']['input'];
}>;

export type GqlUpdatePaymentMethodMutation = {
  __typename?: 'Mutation';
  updatePaymentMethod: { __typename?: 'PaymentMethod'; name: string; qrCodeUrl?: string | null | undefined };
};

export type GqlDeletePaymentMethodMutationVariables = Exact<{
  name: Scalars['String']['input'];
}>;

export type GqlDeletePaymentMethodMutation = { __typename?: 'Mutation'; deletePaymentMethod: boolean };

export type GqlRequestPaymentMethodQrUploadMutationVariables = Exact<{
  paymentMethodName: Scalars['String']['input'];
}>;

export type GqlRequestPaymentMethodQrUploadMutation = {
  __typename?: 'Mutation';
  requestPaymentMethodQRCodeUpload: {
    __typename?: 'S3UploadInfo';
    uploadUrl: string;
    fields: Record<string, unknown>;
    s3Key: string;
  };
};

export type GqlConfirmPaymentMethodQrUploadMutationVariables = Exact<{
  paymentMethodName: Scalars['String']['input'];
  s3Key: Scalars['String']['input'];
}>;

export type GqlConfirmPaymentMethodQrUploadMutation = {
  __typename?: 'Mutation';
  confirmPaymentMethodQRCodeUpload: {
    __typename?: 'PaymentMethod';
    name: string;
    qrCodeUrl?: string | null | undefined;
  };
};

export type GqlDeletePaymentMethodQrCodeMutationVariables = Exact<{
  paymentMethodName: Scalars['String']['input'];
}>;

export type GqlDeletePaymentMethodQrCodeMutation = { __typename?: 'Mutation'; deletePaymentMethodQRCode: boolean };

export type GqlAdminUserFieldsFragment = {
  __typename?: 'AdminUser';
  accountId: string;
  email: string;
  displayName?: string | null | undefined;
  status: string;
  enabled: boolean;
  emailVerified: boolean;
  isAdmin: boolean;
  createdAt: string;
  lastModifiedAt?: string | null | undefined;
};

export type GqlAdminListUsersQueryVariables = Exact<{
  limit?: InputMaybe<Scalars['Int']['input']>;
  nextToken?: InputMaybe<Scalars['String']['input']>;
}>;

export type GqlAdminListUsersQuery = {
  __typename?: 'Query';
  adminListUsers: {
    __typename?: 'AdminUserConnection';
    nextToken?: string | null | undefined;
    users: Array<{
      __typename?: 'AdminUser';
      accountId: string;
      email: string;
      displayName?: string | null | undefined;
      status: string;
      enabled: boolean;
      emailVerified: boolean;
      isAdmin: boolean;
      createdAt: string;
      lastModifiedAt?: string | null | undefined;
    }>;
  };
};

export type GqlAdminSearchUserQueryVariables = Exact<{
  query: Scalars['String']['input'];
}>;

export type GqlAdminSearchUserQuery = {
  __typename?: 'Query';
  adminSearchUser: Array<{
    __typename?: 'AdminUser';
    accountId: string;
    email: string;
    displayName?: string | null | undefined;
    status: string;
    enabled: boolean;
    emailVerified: boolean;
    isAdmin: boolean;
    createdAt: string;
    lastModifiedAt?: string | null | undefined;
  }>;
};

export type GqlAdminGetUserProfilesQueryVariables = Exact<{
  accountId: Scalars['ID']['input'];
}>;

export type GqlAdminGetUserProfilesQuery = {
  __typename?: 'Query';
  adminGetUserProfiles: Array<{
    __typename?: 'SellerProfile';
    profileId: string;
    ownerAccountId: string;
    sellerName: string;
    createdAt: string;
    updatedAt: string;
    isOwner: boolean;
    permissions?: Array<GqlPermissionType> | null | undefined;
  }>;
};

export type GqlAdminGetUserCatalogsQueryVariables = Exact<{
  accountId: Scalars['ID']['input'];
}>;

export type GqlAdminGetUserCatalogsQuery = {
  __typename?: 'Query';
  adminGetUserCatalogs: Array<{
    __typename?: 'Catalog';
    catalogId: string;
    catalogName: string;
    catalogType: GqlCatalogType;
    isPublic: boolean;
    createdAt: string;
    updatedAt: string;
    products: Array<{
      __typename?: 'Product';
      productId: string;
      productName: string;
      description?: string | null | undefined;
      priceCents: number;
      sortOrder: number;
    }>;
  }>;
};

export type GqlAdminGetUserCampaignsQueryVariables = Exact<{
  accountId: Scalars['ID']['input'];
}>;

export type GqlAdminGetUserCampaignsQuery = {
  __typename?: 'Query';
  adminGetUserCampaigns: Array<{
    __typename?: 'Campaign';
    campaignId: string;
    profileId: string;
    campaignName: string;
    campaignYear: number;
    catalogId: string;
    startDate?: string | null | undefined;
    endDate?: string | null | undefined;
    createdAt: string;
    updatedAt: string;
  }>;
};

export type GqlAdminGetProfileSharesQueryVariables = Exact<{
  profileId: Scalars['ID']['input'];
}>;

export type GqlAdminGetProfileSharesQuery = {
  __typename?: 'Query';
  adminGetProfileShares: Array<{
    __typename?: 'Share';
    shareId: string;
    profileId: string;
    targetAccountId: string;
    permissions: Array<GqlPermissionType>;
    createdAt: string;
    targetAccount?:
      | {
          __typename?: 'Account';
          accountId: string;
          email: string;
          givenName?: string | null | undefined;
          familyName?: string | null | undefined;
        }
      | null
      | undefined;
  }>;
};

export type GqlAdminResetUserPasswordMutationVariables = Exact<{
  email: Scalars['AWSEmail']['input'];
}>;

export type GqlAdminResetUserPasswordMutation = { __typename?: 'Mutation'; adminResetUserPassword: boolean };

export type GqlAdminPurgeUserAccountMutationVariables = Exact<{
  accountId: Scalars['ID']['input'];
  profileIds: Array<Scalars['ID']['input']> | Scalars['ID']['input'];
}>;

export type GqlAdminPurgeUserAccountMutation = { __typename?: 'Mutation'; adminPurgeUserAccount: boolean };

export type GqlAdminDeleteUserOrdersMutationVariables = Exact<{
  accountId: Scalars['ID']['input'];
}>;

export type GqlAdminDeleteUserOrdersMutation = { __typename?: 'Mutation'; adminDeleteUserOrders: number };

export type GqlAdminDeleteUserCampaignsMutationVariables = Exact<{
  accountId: Scalars['ID']['input'];
}>;

export type GqlAdminDeleteUserCampaignsMutation = { __typename?: 'Mutation'; adminDeleteUserCampaigns: number };

export type GqlAdminDeleteUserSharesMutationVariables = Exact<{
  accountId: Scalars['ID']['input'];
}>;

export type GqlAdminDeleteUserSharesMutation = { __typename?: 'Mutation'; adminDeleteUserShares: number };

export type GqlAdminDeleteUserProfilesMutationVariables = Exact<{
  accountId: Scalars['ID']['input'];
}>;

export type GqlAdminDeleteUserProfilesMutation = { __typename?: 'Mutation'; adminDeleteUserProfiles: number };

export type GqlAdminDeleteShareMutationVariables = Exact<{
  profileId: Scalars['ID']['input'];
  targetAccountId: Scalars['ID']['input'];
}>;

export type GqlAdminDeleteShareMutation = { __typename?: 'Mutation'; adminDeleteShare: boolean };

export type GqlCreateManagedCatalogMutationVariables = Exact<{
  input: GqlCreateCatalogInput;
}>;

export type GqlCreateManagedCatalogMutation = {
  __typename?: 'Mutation';
  createManagedCatalog: {
    __typename?: 'Catalog';
    catalogId: string;
    catalogName: string;
    catalogType: GqlCatalogType;
    isPublic: boolean;
    createdAt: string;
    updatedAt: string;
    products: Array<{
      __typename?: 'Product';
      productId: string;
      productName: string;
      description?: string | null | undefined;
      priceCents: number;
      sortOrder: number;
    }>;
  };
};

export type GqlGetCampaignPublicOrderSettingsQueryVariables = Exact<{
  campaignId: Scalars['ID']['input'];
}>;

export type GqlGetCampaignPublicOrderSettingsQuery = {
  __typename?: 'Query';
  getCampaignPublicOrderSettings?:
    | {
        __typename?: 'PublicOrderSettings';
        enabled: boolean;
        shareToken?: string | null | undefined;
        allowedPaymentMethods: Array<string>;
        acknowledgedAt?: string | null | undefined;
        ackVersion?: number | null | undefined;
        publicOrderCount?: number | null | undefined;
        campaignId: string;
        campaignName: string;
        campaignState: GqlCampaignState;
      }
    | null
    | undefined;
};

export type GqlUpdateCampaignPublicOrderSettingsMutationVariables = Exact<{
  input: GqlUpdateCampaignPublicOrderSettingsInput;
}>;

export type GqlUpdateCampaignPublicOrderSettingsMutation = {
  __typename?: 'Mutation';
  updateCampaignPublicOrderSettings: {
    __typename?: 'PublicOrderSettings';
    enabled: boolean;
    shareToken?: string | null | undefined;
    allowedPaymentMethods: Array<string>;
    acknowledgedAt?: string | null | undefined;
    ackVersion?: number | null | undefined;
    publicOrderCount?: number | null | undefined;
    campaignId: string;
    campaignName: string;
    campaignState: GqlCampaignState;
  };
};

export type GqlInventoryPositionFieldsFragment = {
  __typename?: 'InventoryPosition';
  productId: string;
  productName: string;
  kernelPhysicalQty: number;
  soldInPossessionQty: number;
  sellableKernelQty: number;
  assignedOpenQty: number;
  unassignedKernelQty: number;
  assignmentOverageQty: number;
  withScoutQty: number;
  totalUnitOwnedUndeliveredQty: number;
  councilOnOrderQty: number;
  unfulfilledIndividualQty: number;
  uncoveredWeOweQty: number;
  actualCouncilDemandQty: number;
  physicalStockCouncilNeed: number;
  afterAssignmentsCouncilNeed: number;
  version: number;
  updatedAt?: string | null | undefined;
};

export type GqlScoutCustodyBalanceFieldsFragment = {
  __typename?: 'ScoutCustodyBalance';
  unitCampaignId: string;
  profileId: string;
  sellerName?: string | null | undefined;
  campaignId: string;
  productId: string;
  productName: string;
  withScoutQty: number;
  version: number;
  updatedAt: string;
};

export type GqlInventoryMovementFieldsFragment = {
  __typename?: 'InventoryMovement';
  movementId: string;
  unitCampaignId: string;
  productId: string;
  movementType: GqlInventoryMovementType;
  physicalDelta: number;
  soldInPossessionDelta: number;
  councilOnOrderDelta: number;
  custodyDelta: number;
  profileId?: string | null | undefined;
  orderId?: string | null | undefined;
  fulfillmentId?: string | null | undefined;
  showAndSellId?: string | null | undefined;
  reason?: string | null | undefined;
  occurredAt: string;
  actorAccountId: string;
  idempotencyKey: string;
};

export type GqlOrderFulfillmentFieldsFragment = {
  __typename?: 'OrderFulfillment';
  fulfillmentId: string;
  lineItemId: string;
  productId: string;
  quantity: number;
  source: GqlOrderFulfillmentSource;
  recordType: GqlOrderFulfillmentRecordType;
  reversalOfFulfillmentId?: string | null | undefined;
  occurredAt: string;
  actorAccountId: string;
  movementId?: string | null | undefined;
};

export type GqlUnitOrderFieldsFragment = {
  __typename?: 'UnitOrder';
  orderId: string;
  profileId: string;
  campaignId: string;
  sellerName?: string | null | undefined;
  unitId?: string | null | undefined;
  unitCampaignId: string;
  orderDate: string;
  fulfillmentVersion: number;
  lineItems: Array<{
    __typename?: 'UnitOrderLine';
    lineItemId: string;
    productId: string;
    productName: string;
    quantity: number;
    fulfilledQuantity: number;
  }>;
  fulfillments: Array<{
    __typename?: 'OrderFulfillment';
    fulfillmentId: string;
    lineItemId: string;
    productId: string;
    quantity: number;
    source: GqlOrderFulfillmentSource;
    recordType: GqlOrderFulfillmentRecordType;
    reversalOfFulfillmentId?: string | null | undefined;
    occurredAt: string;
    actorAccountId: string;
    movementId?: string | null | undefined;
  }>;
};

export type GqlUnitCampaignInventoryQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
}>;

export type GqlUnitCampaignInventoryQuery = {
  __typename?: 'Query';
  unitCampaignInventory: {
    __typename?: 'UnitCampaignInventorySnapshot';
    unitCampaignId: string;
    unitId: string;
    councilNeedBasis: GqlCouncilNeedBasis;
    positions: Array<{
      __typename?: 'InventoryPosition';
      productId: string;
      productName: string;
      kernelPhysicalQty: number;
      soldInPossessionQty: number;
      sellableKernelQty: number;
      assignedOpenQty: number;
      unassignedKernelQty: number;
      assignmentOverageQty: number;
      withScoutQty: number;
      totalUnitOwnedUndeliveredQty: number;
      councilOnOrderQty: number;
      unfulfilledIndividualQty: number;
      uncoveredWeOweQty: number;
      actualCouncilDemandQty: number;
      physicalStockCouncilNeed: number;
      afterAssignmentsCouncilNeed: number;
      version: number;
      updatedAt?: string | null | undefined;
    }>;
    scoutCustody: Array<{
      __typename?: 'ScoutCustodyBalance';
      unitCampaignId: string;
      profileId: string;
      sellerName?: string | null | undefined;
      campaignId: string;
      productId: string;
      productName: string;
      withScoutQty: number;
      version: number;
      updatedAt: string;
    }>;
  };
};

export type GqlInventoryMovementsQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  productId?: InputMaybe<Scalars['ID']['input']>;
  movementType?: InputMaybe<GqlInventoryMovementType>;
  profileId?: InputMaybe<Scalars['ID']['input']>;
  startAt?: InputMaybe<Scalars['AWSDateTime']['input']>;
  endAt?: InputMaybe<Scalars['AWSDateTime']['input']>;
  limit?: InputMaybe<Scalars['Int']['input']>;
  nextToken?: InputMaybe<Scalars['String']['input']>;
}>;

export type GqlInventoryMovementsQuery = {
  __typename?: 'Query';
  inventoryMovements: {
    __typename?: 'InventoryMovementConnection';
    nextToken?: string | null | undefined;
    items: Array<{
      __typename?: 'InventoryMovement';
      movementId: string;
      unitCampaignId: string;
      productId: string;
      movementType: GqlInventoryMovementType;
      physicalDelta: number;
      soldInPossessionDelta: number;
      councilOnOrderDelta: number;
      custodyDelta: number;
      profileId?: string | null | undefined;
      orderId?: string | null | undefined;
      fulfillmentId?: string | null | undefined;
      showAndSellId?: string | null | undefined;
      reason?: string | null | undefined;
      occurredAt: string;
      actorAccountId: string;
      idempotencyKey: string;
    }>;
  };
};

export type GqlUnitScoutCampaignOrdersQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  campaignId?: InputMaybe<Scalars['ID']['input']>;
  limit?: InputMaybe<Scalars['Int']['input']>;
  nextToken?: InputMaybe<Scalars['String']['input']>;
}>;

export type GqlUnitScoutCampaignOrdersQuery = {
  __typename?: 'Query';
  unitScoutCampaignOrders: {
    __typename?: 'UnitOrderConnection';
    nextToken?: string | null | undefined;
    items: Array<{
      __typename?: 'UnitOrder';
      orderId: string;
      profileId: string;
      campaignId: string;
      sellerName?: string | null | undefined;
      unitId?: string | null | undefined;
      unitCampaignId: string;
      orderDate: string;
      fulfillmentVersion: number;
      lineItems: Array<{
        __typename?: 'UnitOrderLine';
        lineItemId: string;
        productId: string;
        productName: string;
        quantity: number;
        fulfilledQuantity: number;
      }>;
      fulfillments: Array<{
        __typename?: 'OrderFulfillment';
        fulfillmentId: string;
        lineItemId: string;
        productId: string;
        quantity: number;
        source: GqlOrderFulfillmentSource;
        recordType: GqlOrderFulfillmentRecordType;
        reversalOfFulfillmentId?: string | null | undefined;
        occurredAt: string;
        actorAccountId: string;
        movementId?: string | null | undefined;
      }>;
    }>;
  };
};

export type GqlRecordInventoryReceiptMutationVariables = Exact<{
  input: GqlRecordInventoryReceiptInput;
}>;

export type GqlRecordInventoryReceiptMutation = {
  __typename?: 'Mutation';
  recordInventoryReceipt: {
    __typename?: 'InventoryPosition';
    productId: string;
    productName: string;
    kernelPhysicalQty: number;
    soldInPossessionQty: number;
    sellableKernelQty: number;
    assignedOpenQty: number;
    unassignedKernelQty: number;
    assignmentOverageQty: number;
    withScoutQty: number;
    totalUnitOwnedUndeliveredQty: number;
    councilOnOrderQty: number;
    unfulfilledIndividualQty: number;
    uncoveredWeOweQty: number;
    actualCouncilDemandQty: number;
    physicalStockCouncilNeed: number;
    afterAssignmentsCouncilNeed: number;
    version: number;
    updatedAt?: string | null | undefined;
  };
};

export type GqlAdjustInventoryMutationVariables = Exact<{
  input: GqlAdjustInventoryInput;
}>;

export type GqlAdjustInventoryMutation = {
  __typename?: 'Mutation';
  adjustInventory: {
    __typename?: 'InventoryPosition';
    productId: string;
    productName: string;
    kernelPhysicalQty: number;
    soldInPossessionQty: number;
    sellableKernelQty: number;
    assignedOpenQty: number;
    unassignedKernelQty: number;
    assignmentOverageQty: number;
    withScoutQty: number;
    totalUnitOwnedUndeliveredQty: number;
    councilOnOrderQty: number;
    unfulfilledIndividualQty: number;
    uncoveredWeOweQty: number;
    actualCouncilDemandQty: number;
    physicalStockCouncilNeed: number;
    afterAssignmentsCouncilNeed: number;
    version: number;
    updatedAt?: string | null | undefined;
  };
};

export type GqlAdjustCouncilOnOrderMutationVariables = Exact<{
  input: GqlAdjustCouncilOnOrderInput;
}>;

export type GqlAdjustCouncilOnOrderMutation = {
  __typename?: 'Mutation';
  adjustCouncilOnOrder: {
    __typename?: 'InventoryPosition';
    productId: string;
    productName: string;
    kernelPhysicalQty: number;
    soldInPossessionQty: number;
    sellableKernelQty: number;
    assignedOpenQty: number;
    unassignedKernelQty: number;
    assignmentOverageQty: number;
    withScoutQty: number;
    totalUnitOwnedUndeliveredQty: number;
    councilOnOrderQty: number;
    unfulfilledIndividualQty: number;
    uncoveredWeOweQty: number;
    actualCouncilDemandQty: number;
    physicalStockCouncilNeed: number;
    afterAssignmentsCouncilNeed: number;
    version: number;
    updatedAt?: string | null | undefined;
  };
};

export type GqlIssueStockToScoutMutationVariables = Exact<{
  input: GqlIssueStockToScoutInput;
}>;

export type GqlIssueStockToScoutMutation = {
  __typename?: 'Mutation';
  issueStockToScout: {
    __typename?: 'ScoutCustodyBalance';
    unitCampaignId: string;
    profileId: string;
    sellerName?: string | null | undefined;
    campaignId: string;
    productId: string;
    productName: string;
    withScoutQty: number;
    version: number;
    updatedAt: string;
  };
};

export type GqlReturnStockFromScoutMutationVariables = Exact<{
  input: GqlReturnStockFromScoutInput;
}>;

export type GqlReturnStockFromScoutMutation = {
  __typename?: 'Mutation';
  returnStockFromScout: {
    __typename?: 'ReturnStockFromScoutResult';
    positions: Array<{
      __typename?: 'InventoryPosition';
      productId: string;
      productName: string;
      kernelPhysicalQty: number;
      soldInPossessionQty: number;
      sellableKernelQty: number;
      assignedOpenQty: number;
      unassignedKernelQty: number;
      assignmentOverageQty: number;
      withScoutQty: number;
      totalUnitOwnedUndeliveredQty: number;
      councilOnOrderQty: number;
      unfulfilledIndividualQty: number;
      uncoveredWeOweQty: number;
      actualCouncilDemandQty: number;
      physicalStockCouncilNeed: number;
      afterAssignmentsCouncilNeed: number;
      version: number;
      updatedAt?: string | null | undefined;
    }>;
    custodyBalances: Array<{
      __typename?: 'ScoutCustodyBalance';
      unitCampaignId: string;
      profileId: string;
      sellerName?: string | null | undefined;
      campaignId: string;
      productId: string;
      productName: string;
      withScoutQty: number;
      version: number;
      updatedAt: string;
    }>;
  };
};

export type GqlFulfillIndividualOrderLineMutationVariables = Exact<{
  input: GqlFulfillIndividualOrderLineInput;
}>;

export type GqlFulfillIndividualOrderLineMutation = {
  __typename?: 'Mutation';
  fulfillIndividualOrderLine: {
    __typename?: 'UnitOrder';
    orderId: string;
    profileId: string;
    campaignId: string;
    sellerName?: string | null | undefined;
    unitId?: string | null | undefined;
    unitCampaignId: string;
    orderDate: string;
    fulfillmentVersion: number;
    lineItems: Array<{
      __typename?: 'UnitOrderLine';
      lineItemId: string;
      productId: string;
      productName: string;
      quantity: number;
      fulfilledQuantity: number;
    }>;
    fulfillments: Array<{
      __typename?: 'OrderFulfillment';
      fulfillmentId: string;
      lineItemId: string;
      productId: string;
      quantity: number;
      source: GqlOrderFulfillmentSource;
      recordType: GqlOrderFulfillmentRecordType;
      reversalOfFulfillmentId?: string | null | undefined;
      occurredAt: string;
      actorAccountId: string;
      movementId?: string | null | undefined;
    }>;
  };
};

export type GqlReverseIndividualOrderFulfillmentMutationVariables = Exact<{
  input: GqlReverseIndividualOrderFulfillmentInput;
}>;

export type GqlReverseIndividualOrderFulfillmentMutation = {
  __typename?: 'Mutation';
  reverseIndividualOrderFulfillment: {
    __typename?: 'UnitOrder';
    orderId: string;
    profileId: string;
    campaignId: string;
    sellerName?: string | null | undefined;
    unitId?: string | null | undefined;
    unitCampaignId: string;
    orderDate: string;
    fulfillmentVersion: number;
    lineItems: Array<{
      __typename?: 'UnitOrderLine';
      lineItemId: string;
      productId: string;
      productName: string;
      quantity: number;
      fulfilledQuantity: number;
    }>;
    fulfillments: Array<{
      __typename?: 'OrderFulfillment';
      fulfillmentId: string;
      lineItemId: string;
      productId: string;
      quantity: number;
      source: GqlOrderFulfillmentSource;
      recordType: GqlOrderFulfillmentRecordType;
      reversalOfFulfillmentId?: string | null | undefined;
      occurredAt: string;
      actorAccountId: string;
      movementId?: string | null | undefined;
    }>;
  };
};

export type GqlPublicGetOrderOfferQueryVariables = Exact<{
  campaignId: Scalars['ID']['input'];
  token: Scalars['String']['input'];
}>;

export type GqlPublicGetOrderOfferQuery = {
  __typename?: 'Query';
  publicGetOrderOffer: {
    __typename?: 'PublicOrderOffer';
    sellerName: string;
    campaignId: string;
    campaignName: string;
    products: Array<{
      __typename?: 'PublicProduct';
      productId: string;
      productName: string;
      priceCents: number;
      description?: string | null | undefined;
      sortOrder?: number | null | undefined;
    }>;
    paymentMethods: Array<{ __typename?: 'PublicPaymentMethod'; name: string; qrCodeUrl?: string | null | undefined }>;
  };
};

export type GqlPublicCreateOrderMutationVariables = Exact<{
  input: GqlPublicCreateOrderInput;
}>;

export type GqlPublicCreateOrderMutation = {
  __typename?: 'Mutation';
  publicCreateOrder: {
    __typename?: 'PublicOrderReceipt';
    orderId: string;
    receiptUrl?: string | null | undefined;
    totalAmountCents: number;
    buyerEmailProvided: boolean;
    confirmationEmailSent: boolean;
  };
};

export type GqlPublicGetOrderReceiptQueryVariables = Exact<{
  campaignId: Scalars['ID']['input'];
  orderSuffix: Scalars['String']['input'];
  receiptToken: Scalars['String']['input'];
}>;

export type GqlPublicGetOrderReceiptQuery = {
  __typename?: 'Query';
  publicGetOrderReceipt: {
    __typename?: 'PublicOrderReceiptLookup';
    sellerName: string;
    orderId: string;
    orderDate: string;
    totalAmountCents: number;
    paymentMethodName: string;
    status: GqlOrderStatus;
    buyerFirstName: string;
    buyerLastName: string;
    lineItems: Array<{
      __typename?: 'PublicLineItem';
      productId: string;
      productName: string;
      quantity: number;
      pricePerUnitCents: number;
      subtotalCents: number;
    }>;
  };
};

export type GqlShowAndSellSlotFieldsFragment = {
  __typename?: 'ShowAndSellSlot';
  slotId: string;
  label?: string | null | undefined;
  startAt: string;
  endAt: string;
  capacity: number;
  activeCount: number;
  version: number;
};

export type GqlShowAndSellFieldsFragment = {
  __typename?: 'ShowAndSell';
  showAndSellId: string;
  unitId: string;
  unitCampaignId: string;
  locationName: string;
  address?: string | null | undefined;
  startAt: string;
  endAt: string;
  status: GqlShowAndSellStatus;
  effectiveStatus: GqlShowAndSellStatus;
  splitMethod: GqlSplitMethod;
  weOweEnabled: boolean;
  productIds: Array<string>;
  approvedFinalizationId?: string | null | undefined;
  latestFinalizationId?: string | null | undefined;
  cancellationReason?: string | null | undefined;
  version: number;
  createdAt: string;
  updatedAt: string;
  slots: Array<{
    __typename?: 'ShowAndSellSlot';
    slotId: string;
    label?: string | null | undefined;
    startAt: string;
    endAt: string;
    capacity: number;
    activeCount: number;
    version: number;
  }>;
};

export type GqlEventInventoryAllocationFieldsFragment = {
  __typename?: 'EventInventoryAllocation';
  unitCampaignId: string;
  showAndSellId: string;
  productId: string;
  productName: string;
  startAt: string;
  endAt: string;
  status: GqlEventAllocationStatus;
  allocatedQty: number;
  soldQty: number;
  releasedQty: number;
  remainingQty: number;
  version: number;
  updatedAt?: string | null | undefined;
};

export type GqlAllocationWarningFieldsFragment = {
  __typename?: 'AllocationWarning';
  code: string;
  productId: string;
  productName: string;
  sellableKernelQty: number;
  totalAssignedQty: number;
  overageQty: number;
  message: string;
};

export type GqlShowAndSellSignupFieldsFragment = {
  __typename?: 'ShowAndSellSignup';
  showAndSellId: string;
  slotId: string;
  unitCampaignId: string;
  profileId: string;
  sellerName?: string | null | undefined;
  campaignId: string;
  status: GqlShowAndSellSignupStatus;
  actualMinutes: number;
  confirmedByAccountId?: string | null | undefined;
  confirmedAt?: string | null | undefined;
  version: number;
  createdAt: string;
  updatedAt: string;
};

export type GqlParticipantSignupFieldsFragment = {
  __typename?: 'ParticipantSignup';
  showAndSellId: string;
  slotId: string;
  unitCampaignId: string;
  profileId: string;
  campaignId: string;
  status: GqlShowAndSellSignupStatus;
  actualMinutes: number;
  version: number;
};

export type GqlShowAndSellOpportunityFieldsFragment = {
  __typename?: 'ShowAndSellOpportunity';
  showAndSellId: string;
  unitId: string;
  unitDisplayName: string;
  unitTimezone: string;
  unitCampaignId: string;
  campaignName: string;
  locationName: string;
  address?: string | null | undefined;
  startAt: string;
  endAt: string;
  effectiveStatus: GqlShowAndSellStatus;
  slots: Array<{
    __typename?: 'ShowAndSellSlot';
    slotId: string;
    label?: string | null | undefined;
    startAt: string;
    endAt: string;
    capacity: number;
    activeCount: number;
    version: number;
  }>;
  mySignups: Array<{
    __typename?: 'ParticipantSignup';
    showAndSellId: string;
    slotId: string;
    unitCampaignId: string;
    profileId: string;
    campaignId: string;
    status: GqlShowAndSellSignupStatus;
    actualMinutes: number;
    version: number;
  }>;
};

export type GqlUnitCampaignShowAndSellsQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
}>;

export type GqlUnitCampaignShowAndSellsQuery = {
  __typename?: 'Query';
  unitCampaignShowAndSells: Array<{
    __typename?: 'ShowAndSell';
    showAndSellId: string;
    unitId: string;
    unitCampaignId: string;
    locationName: string;
    address?: string | null | undefined;
    startAt: string;
    endAt: string;
    status: GqlShowAndSellStatus;
    effectiveStatus: GqlShowAndSellStatus;
    splitMethod: GqlSplitMethod;
    weOweEnabled: boolean;
    productIds: Array<string>;
    approvedFinalizationId?: string | null | undefined;
    latestFinalizationId?: string | null | undefined;
    cancellationReason?: string | null | undefined;
    version: number;
    createdAt: string;
    updatedAt: string;
    slots: Array<{
      __typename?: 'ShowAndSellSlot';
      slotId: string;
      label?: string | null | undefined;
      startAt: string;
      endAt: string;
      capacity: number;
      activeCount: number;
      version: number;
    }>;
  }>;
};

export type GqlShowAndSellScheduleQueryVariables = Exact<{
  showAndSellId: Scalars['ID']['input'];
}>;

export type GqlShowAndSellScheduleQuery = {
  __typename?: 'Query';
  showAndSellSchedule: {
    __typename?: 'ShowAndSellScheduleDetail';
    unitTimezone: string;
    event: {
      __typename?: 'ShowAndSell';
      showAndSellId: string;
      unitId: string;
      unitCampaignId: string;
      locationName: string;
      address?: string | null | undefined;
      startAt: string;
      endAt: string;
      status: GqlShowAndSellStatus;
      effectiveStatus: GqlShowAndSellStatus;
      splitMethod: GqlSplitMethod;
      weOweEnabled: boolean;
      productIds: Array<string>;
      approvedFinalizationId?: string | null | undefined;
      latestFinalizationId?: string | null | undefined;
      cancellationReason?: string | null | undefined;
      version: number;
      createdAt: string;
      updatedAt: string;
      slots: Array<{
        __typename?: 'ShowAndSellSlot';
        slotId: string;
        label?: string | null | undefined;
        startAt: string;
        endAt: string;
        capacity: number;
        activeCount: number;
        version: number;
      }>;
    };
    allocations: Array<{
      __typename?: 'EventInventoryAllocation';
      unitCampaignId: string;
      showAndSellId: string;
      productId: string;
      productName: string;
      startAt: string;
      endAt: string;
      status: GqlEventAllocationStatus;
      allocatedQty: number;
      soldQty: number;
      releasedQty: number;
      remainingQty: number;
      version: number;
      updatedAt?: string | null | undefined;
    }>;
    signups: Array<{
      __typename?: 'ShowAndSellSignup';
      showAndSellId: string;
      slotId: string;
      unitCampaignId: string;
      profileId: string;
      sellerName?: string | null | undefined;
      campaignId: string;
      status: GqlShowAndSellSignupStatus;
      actualMinutes: number;
      confirmedByAccountId?: string | null | undefined;
      confirmedAt?: string | null | undefined;
      version: number;
      createdAt: string;
      updatedAt: string;
    }>;
  };
};

export type GqlScoutCampaignOpportunitiesQueryVariables = Exact<{
  campaignId: Scalars['ID']['input'];
  includePast?: InputMaybe<Scalars['Boolean']['input']>;
}>;

export type GqlScoutCampaignOpportunitiesQuery = {
  __typename?: 'Query';
  scoutCampaignOpportunities: Array<{
    __typename?: 'ShowAndSellOpportunity';
    showAndSellId: string;
    unitId: string;
    unitDisplayName: string;
    unitTimezone: string;
    unitCampaignId: string;
    campaignName: string;
    locationName: string;
    address?: string | null | undefined;
    startAt: string;
    endAt: string;
    effectiveStatus: GqlShowAndSellStatus;
    slots: Array<{
      __typename?: 'ShowAndSellSlot';
      slotId: string;
      label?: string | null | undefined;
      startAt: string;
      endAt: string;
      capacity: number;
      activeCount: number;
      version: number;
    }>;
    mySignups: Array<{
      __typename?: 'ParticipantSignup';
      showAndSellId: string;
      slotId: string;
      unitCampaignId: string;
      profileId: string;
      campaignId: string;
      status: GqlShowAndSellSignupStatus;
      actualMinutes: number;
      version: number;
    }>;
  }>;
};

export type GqlCreateShowAndSellMutationVariables = Exact<{
  input: GqlCreateShowAndSellInput;
}>;

export type GqlCreateShowAndSellMutation = {
  __typename?: 'Mutation';
  createShowAndSell: {
    __typename?: 'ShowAndSell';
    showAndSellId: string;
    unitId: string;
    unitCampaignId: string;
    locationName: string;
    address?: string | null | undefined;
    startAt: string;
    endAt: string;
    status: GqlShowAndSellStatus;
    effectiveStatus: GqlShowAndSellStatus;
    splitMethod: GqlSplitMethod;
    weOweEnabled: boolean;
    productIds: Array<string>;
    approvedFinalizationId?: string | null | undefined;
    latestFinalizationId?: string | null | undefined;
    cancellationReason?: string | null | undefined;
    version: number;
    createdAt: string;
    updatedAt: string;
    slots: Array<{
      __typename?: 'ShowAndSellSlot';
      slotId: string;
      label?: string | null | undefined;
      startAt: string;
      endAt: string;
      capacity: number;
      activeCount: number;
      version: number;
    }>;
  };
};

export type GqlUpdateShowAndSellMutationVariables = Exact<{
  input: GqlUpdateShowAndSellInput;
}>;

export type GqlUpdateShowAndSellMutation = {
  __typename?: 'Mutation';
  updateShowAndSell: {
    __typename?: 'ShowAndSell';
    showAndSellId: string;
    unitId: string;
    unitCampaignId: string;
    locationName: string;
    address?: string | null | undefined;
    startAt: string;
    endAt: string;
    status: GqlShowAndSellStatus;
    effectiveStatus: GqlShowAndSellStatus;
    splitMethod: GqlSplitMethod;
    weOweEnabled: boolean;
    productIds: Array<string>;
    approvedFinalizationId?: string | null | undefined;
    latestFinalizationId?: string | null | undefined;
    cancellationReason?: string | null | undefined;
    version: number;
    createdAt: string;
    updatedAt: string;
    slots: Array<{
      __typename?: 'ShowAndSellSlot';
      slotId: string;
      label?: string | null | undefined;
      startAt: string;
      endAt: string;
      capacity: number;
      activeCount: number;
      version: number;
    }>;
  };
};

export type GqlCancelShowAndSellMutationVariables = Exact<{
  input: GqlCancelShowAndSellInput;
}>;

export type GqlCancelShowAndSellMutation = {
  __typename?: 'Mutation';
  cancelShowAndSell: {
    __typename?: 'ShowAndSell';
    showAndSellId: string;
    unitId: string;
    unitCampaignId: string;
    locationName: string;
    address?: string | null | undefined;
    startAt: string;
    endAt: string;
    status: GqlShowAndSellStatus;
    effectiveStatus: GqlShowAndSellStatus;
    splitMethod: GqlSplitMethod;
    weOweEnabled: boolean;
    productIds: Array<string>;
    approvedFinalizationId?: string | null | undefined;
    latestFinalizationId?: string | null | undefined;
    cancellationReason?: string | null | undefined;
    version: number;
    createdAt: string;
    updatedAt: string;
    slots: Array<{
      __typename?: 'ShowAndSellSlot';
      slotId: string;
      label?: string | null | undefined;
      startAt: string;
      endAt: string;
      capacity: number;
      activeCount: number;
      version: number;
    }>;
  };
};

export type GqlAssignShowAndSellInventoryMutationVariables = Exact<{
  input: GqlAssignShowAndSellInventoryInput;
}>;

export type GqlAssignShowAndSellInventoryMutation = {
  __typename?: 'Mutation';
  assignShowAndSellInventory: {
    __typename?: 'AssignShowAndSellInventoryResult';
    event: {
      __typename?: 'ShowAndSell';
      showAndSellId: string;
      unitId: string;
      unitCampaignId: string;
      locationName: string;
      address?: string | null | undefined;
      startAt: string;
      endAt: string;
      status: GqlShowAndSellStatus;
      effectiveStatus: GqlShowAndSellStatus;
      splitMethod: GqlSplitMethod;
      weOweEnabled: boolean;
      productIds: Array<string>;
      approvedFinalizationId?: string | null | undefined;
      latestFinalizationId?: string | null | undefined;
      cancellationReason?: string | null | undefined;
      version: number;
      createdAt: string;
      updatedAt: string;
      slots: Array<{
        __typename?: 'ShowAndSellSlot';
        slotId: string;
        label?: string | null | undefined;
        startAt: string;
        endAt: string;
        capacity: number;
        activeCount: number;
        version: number;
      }>;
    };
    allocations: Array<{
      __typename?: 'EventInventoryAllocation';
      unitCampaignId: string;
      showAndSellId: string;
      productId: string;
      productName: string;
      startAt: string;
      endAt: string;
      status: GqlEventAllocationStatus;
      allocatedQty: number;
      soldQty: number;
      releasedQty: number;
      remainingQty: number;
      version: number;
      updatedAt?: string | null | undefined;
    }>;
    positions: Array<{
      __typename?: 'InventoryPosition';
      productId: string;
      productName: string;
      kernelPhysicalQty: number;
      soldInPossessionQty: number;
      sellableKernelQty: number;
      assignedOpenQty: number;
      unassignedKernelQty: number;
      assignmentOverageQty: number;
      withScoutQty: number;
      totalUnitOwnedUndeliveredQty: number;
      councilOnOrderQty: number;
      unfulfilledIndividualQty: number;
      uncoveredWeOweQty: number;
      actualCouncilDemandQty: number;
      physicalStockCouncilNeed: number;
      afterAssignmentsCouncilNeed: number;
      version: number;
      updatedAt?: string | null | undefined;
    }>;
    warnings: Array<{
      __typename?: 'AllocationWarning';
      code: string;
      productId: string;
      productName: string;
      sellableKernelQty: number;
      totalAssignedQty: number;
      overageQty: number;
      message: string;
    }>;
  };
};

export type GqlUpsertShowAndSellSlotMutationVariables = Exact<{
  input: GqlUpsertShowAndSellSlotInput;
}>;

export type GqlUpsertShowAndSellSlotMutation = {
  __typename?: 'Mutation';
  upsertShowAndSellSlot: {
    __typename?: 'ShowAndSell';
    showAndSellId: string;
    unitId: string;
    unitCampaignId: string;
    locationName: string;
    address?: string | null | undefined;
    startAt: string;
    endAt: string;
    status: GqlShowAndSellStatus;
    effectiveStatus: GqlShowAndSellStatus;
    splitMethod: GqlSplitMethod;
    weOweEnabled: boolean;
    productIds: Array<string>;
    approvedFinalizationId?: string | null | undefined;
    latestFinalizationId?: string | null | undefined;
    cancellationReason?: string | null | undefined;
    version: number;
    createdAt: string;
    updatedAt: string;
    slots: Array<{
      __typename?: 'ShowAndSellSlot';
      slotId: string;
      label?: string | null | undefined;
      startAt: string;
      endAt: string;
      capacity: number;
      activeCount: number;
      version: number;
    }>;
  };
};

export type GqlDeleteShowAndSellSlotMutationVariables = Exact<{
  input: GqlDeleteShowAndSellSlotInput;
}>;

export type GqlDeleteShowAndSellSlotMutation = {
  __typename?: 'Mutation';
  deleteShowAndSellSlot: {
    __typename?: 'ShowAndSell';
    showAndSellId: string;
    unitId: string;
    unitCampaignId: string;
    locationName: string;
    address?: string | null | undefined;
    startAt: string;
    endAt: string;
    status: GqlShowAndSellStatus;
    effectiveStatus: GqlShowAndSellStatus;
    splitMethod: GqlSplitMethod;
    weOweEnabled: boolean;
    productIds: Array<string>;
    approvedFinalizationId?: string | null | undefined;
    latestFinalizationId?: string | null | undefined;
    cancellationReason?: string | null | undefined;
    version: number;
    createdAt: string;
    updatedAt: string;
    slots: Array<{
      __typename?: 'ShowAndSellSlot';
      slotId: string;
      label?: string | null | undefined;
      startAt: string;
      endAt: string;
      capacity: number;
      activeCount: number;
      version: number;
    }>;
  };
};

export type GqlSignupScoutForShowAndSellSlotMutationVariables = Exact<{
  input: GqlSignupScoutForShowAndSellSlotInput;
}>;

export type GqlSignupScoutForShowAndSellSlotMutation = {
  __typename?: 'Mutation';
  signupScoutForShowAndSellSlot: {
    __typename?: 'ParticipantSignup';
    showAndSellId: string;
    slotId: string;
    unitCampaignId: string;
    profileId: string;
    campaignId: string;
    status: GqlShowAndSellSignupStatus;
    actualMinutes: number;
    version: number;
  };
};

export type GqlCancelShowAndSellSignupMutationVariables = Exact<{
  input: GqlCancelShowAndSellSignupInput;
}>;

export type GqlCancelShowAndSellSignupMutation = {
  __typename?: 'Mutation';
  cancelShowAndSellSignup: {
    __typename?: 'ParticipantSignup';
    showAndSellId: string;
    slotId: string;
    unitCampaignId: string;
    profileId: string;
    campaignId: string;
    status: GqlShowAndSellSignupStatus;
    actualMinutes: number;
    version: number;
  };
};

export type GqlConfirmShowAndSellWorkMutationVariables = Exact<{
  input: GqlConfirmShowAndSellWorkInput;
}>;

export type GqlConfirmShowAndSellWorkMutation = {
  __typename?: 'Mutation';
  confirmShowAndSellWork: Array<{
    __typename?: 'ShowAndSellSignup';
    showAndSellId: string;
    slotId: string;
    unitCampaignId: string;
    profileId: string;
    sellerName?: string | null | undefined;
    campaignId: string;
    status: GqlShowAndSellSignupStatus;
    actualMinutes: number;
    confirmedByAccountId?: string | null | undefined;
    confirmedAt?: string | null | undefined;
    version: number;
    createdAt: string;
    updatedAt: string;
  }>;
};

export type GqlUnitPaymentMethodFieldsFragment = {
  __typename?: 'UnitPaymentMethod';
  paymentMethodId: string;
  displayName: string;
  isBuiltIn: boolean;
  isActive: boolean;
  hasQrCode: boolean;
  qrCodeUrl?: string | null | undefined;
  version: number;
  createdAt?: string | null | undefined;
  updatedAt?: string | null | undefined;
};

export type GqlUnitAccessGrantFieldsFragment = {
  __typename?: 'UnitAccessGrant';
  unitId: string;
  accountId: string;
  role: GqlUnitRole;
  email?: string | null | undefined;
  displayName?: string | null | undefined;
  createdByAccountId: string;
  createdAt: string;
};

export type GqlUnitInviteFieldsFragment = {
  __typename?: 'UnitInvite';
  inviteCode: string;
  unitId: string;
  createdByAccountId: string;
  createdAt: string;
  expiresAt: string;
};

export type GqlUnitCampaignMembershipFieldsFragment = {
  __typename?: 'UnitCampaignMembership';
  unitCampaignId: string;
  unitId: string;
  profileId: string;
  campaignId: string;
  sellerName?: string | null | undefined;
  campaignName?: string | null | undefined;
  status: GqlUnitCampaignMembershipStatus;
  joinedByAccountId: string;
  joinedAt: string;
  removedByAccountId?: string | null | undefined;
  removedAt?: string | null | undefined;
  version: number;
};

export type GqlUnitCampaignFieldsFragment = {
  __typename?: 'UnitCampaign';
  unitCampaignId: string;
  unitId: string;
  campaignName: string;
  campaignYear: number;
  catalogId: string;
  catalogName?: string | null | undefined;
  joinCode: string;
  isActive: boolean;
  version: number;
  createdAt: string;
  updatedAt: string;
  memberships: Array<{
    __typename?: 'UnitCampaignMembership';
    unitCampaignId: string;
    unitId: string;
    profileId: string;
    campaignId: string;
    sellerName?: string | null | undefined;
    campaignName?: string | null | undefined;
    status: GqlUnitCampaignMembershipStatus;
    joinedByAccountId: string;
    joinedAt: string;
    removedByAccountId?: string | null | undefined;
    removedAt?: string | null | undefined;
    version: number;
  }>;
};

export type GqlUnitFieldsFragment = {
  __typename?: 'Unit';
  unitId: string;
  unitType: string;
  unitNumber: number;
  city: string;
  state: string;
  displayName?: string | null | undefined;
  timezone: string;
  splitDefault: GqlSplitMethod;
  councilNeedBasis: GqlCouncilNeedBasis;
  adminCount: number;
  activeInviteCount: number;
  version: number;
  createdAt: string;
  updatedAt: string;
  duplicateMetadataWarning: boolean;
  grants: Array<{
    __typename?: 'UnitAccessGrant';
    unitId: string;
    accountId: string;
    role: GqlUnitRole;
    email?: string | null | undefined;
    displayName?: string | null | undefined;
    createdByAccountId: string;
    createdAt: string;
  }>;
  invites: Array<{
    __typename?: 'UnitInvite';
    inviteCode: string;
    unitId: string;
    createdByAccountId: string;
    createdAt: string;
    expiresAt: string;
  }>;
  paymentMethods: Array<{
    __typename?: 'UnitPaymentMethod';
    paymentMethodId: string;
    displayName: string;
    isBuiltIn: boolean;
    isActive: boolean;
    hasQrCode: boolean;
    qrCodeUrl?: string | null | undefined;
    version: number;
    createdAt?: string | null | undefined;
    updatedAt?: string | null | undefined;
  }>;
  campaigns: Array<{
    __typename?: 'UnitCampaign';
    unitCampaignId: string;
    unitId: string;
    campaignName: string;
    campaignYear: number;
    catalogId: string;
    catalogName?: string | null | undefined;
    joinCode: string;
    isActive: boolean;
    version: number;
    createdAt: string;
    updatedAt: string;
    memberships: Array<{
      __typename?: 'UnitCampaignMembership';
      unitCampaignId: string;
      unitId: string;
      profileId: string;
      campaignId: string;
      sellerName?: string | null | undefined;
      campaignName?: string | null | undefined;
      status: GqlUnitCampaignMembershipStatus;
      joinedByAccountId: string;
      joinedAt: string;
      removedByAccountId?: string | null | undefined;
      removedAt?: string | null | undefined;
      version: number;
    }>;
  }>;
};

export type GqlMyUnitsQueryVariables = Exact<{ [key: string]: never }>;

export type GqlMyUnitsQuery = {
  __typename?: 'Query';
  myUnits: Array<{
    __typename?: 'Unit';
    unitId: string;
    unitType: string;
    unitNumber: number;
    city: string;
    state: string;
    displayName?: string | null | undefined;
    timezone: string;
    splitDefault: GqlSplitMethod;
    councilNeedBasis: GqlCouncilNeedBasis;
    adminCount: number;
    activeInviteCount: number;
    version: number;
    createdAt: string;
    updatedAt: string;
    duplicateMetadataWarning: boolean;
    grants: Array<{
      __typename?: 'UnitAccessGrant';
      unitId: string;
      accountId: string;
      role: GqlUnitRole;
      email?: string | null | undefined;
      displayName?: string | null | undefined;
      createdByAccountId: string;
      createdAt: string;
    }>;
    invites: Array<{
      __typename?: 'UnitInvite';
      inviteCode: string;
      unitId: string;
      createdByAccountId: string;
      createdAt: string;
      expiresAt: string;
    }>;
    paymentMethods: Array<{
      __typename?: 'UnitPaymentMethod';
      paymentMethodId: string;
      displayName: string;
      isBuiltIn: boolean;
      isActive: boolean;
      hasQrCode: boolean;
      qrCodeUrl?: string | null | undefined;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
    }>;
    campaigns: Array<{
      __typename?: 'UnitCampaign';
      unitCampaignId: string;
      unitId: string;
      campaignName: string;
      campaignYear: number;
      catalogId: string;
      catalogName?: string | null | undefined;
      joinCode: string;
      isActive: boolean;
      version: number;
      createdAt: string;
      updatedAt: string;
      memberships: Array<{
        __typename?: 'UnitCampaignMembership';
        unitCampaignId: string;
        unitId: string;
        profileId: string;
        campaignId: string;
        sellerName?: string | null | undefined;
        campaignName?: string | null | undefined;
        status: GqlUnitCampaignMembershipStatus;
        joinedByAccountId: string;
        joinedAt: string;
        removedByAccountId?: string | null | undefined;
        removedAt?: string | null | undefined;
        version: number;
      }>;
    }>;
  }>;
};

export type GqlGetUnitQueryVariables = Exact<{
  unitId: Scalars['ID']['input'];
}>;

export type GqlGetUnitQuery = {
  __typename?: 'Query';
  unit?:
    | {
        __typename?: 'Unit';
        unitId: string;
        unitType: string;
        unitNumber: number;
        city: string;
        state: string;
        displayName?: string | null | undefined;
        timezone: string;
        splitDefault: GqlSplitMethod;
        councilNeedBasis: GqlCouncilNeedBasis;
        adminCount: number;
        activeInviteCount: number;
        version: number;
        createdAt: string;
        updatedAt: string;
        duplicateMetadataWarning: boolean;
        grants: Array<{
          __typename?: 'UnitAccessGrant';
          unitId: string;
          accountId: string;
          role: GqlUnitRole;
          email?: string | null | undefined;
          displayName?: string | null | undefined;
          createdByAccountId: string;
          createdAt: string;
        }>;
        invites: Array<{
          __typename?: 'UnitInvite';
          inviteCode: string;
          unitId: string;
          createdByAccountId: string;
          createdAt: string;
          expiresAt: string;
        }>;
        paymentMethods: Array<{
          __typename?: 'UnitPaymentMethod';
          paymentMethodId: string;
          displayName: string;
          isBuiltIn: boolean;
          isActive: boolean;
          hasQrCode: boolean;
          qrCodeUrl?: string | null | undefined;
          version: number;
          createdAt?: string | null | undefined;
          updatedAt?: string | null | undefined;
        }>;
        campaigns: Array<{
          __typename?: 'UnitCampaign';
          unitCampaignId: string;
          unitId: string;
          campaignName: string;
          campaignYear: number;
          catalogId: string;
          catalogName?: string | null | undefined;
          joinCode: string;
          isActive: boolean;
          version: number;
          createdAt: string;
          updatedAt: string;
          memberships: Array<{
            __typename?: 'UnitCampaignMembership';
            unitCampaignId: string;
            unitId: string;
            profileId: string;
            campaignId: string;
            sellerName?: string | null | undefined;
            campaignName?: string | null | undefined;
            status: GqlUnitCampaignMembershipStatus;
            joinedByAccountId: string;
            joinedAt: string;
            removedByAccountId?: string | null | undefined;
            removedAt?: string | null | undefined;
            version: number;
          }>;
        }>;
      }
    | null
    | undefined;
};

export type GqlUnitPaymentMethodQrDownloadUrlQueryVariables = Exact<{
  unitId: Scalars['ID']['input'];
  paymentMethodId: Scalars['ID']['input'];
}>;

export type GqlUnitPaymentMethodQrDownloadUrlQuery = {
  __typename?: 'Query';
  unitPaymentMethodQrDownloadUrl?: string | null | undefined;
};

export type GqlUnitCampaignJoinInfoQueryVariables = Exact<{
  joinCode: Scalars['String']['input'];
}>;

export type GqlUnitCampaignJoinInfoQuery = {
  __typename?: 'Query';
  unitCampaignJoinInfo?:
    | {
        __typename?: 'UnitCampaignJoinInfo';
        unitCampaignId: string;
        unitId: string;
        unitDisplayName: string;
        unitType: string;
        unitNumber: number;
        city: string;
        state: string;
        campaignName: string;
        campaignYear: number;
        catalogId: string;
        catalogName?: string | null | undefined;
        isActive: boolean;
      }
    | null
    | undefined;
};

export type GqlCreateUnitMutationVariables = Exact<{
  input: GqlCreateUnitInput;
}>;

export type GqlCreateUnitMutation = {
  __typename?: 'Mutation';
  createUnit: {
    __typename?: 'Unit';
    unitId: string;
    unitType: string;
    unitNumber: number;
    city: string;
    state: string;
    displayName?: string | null | undefined;
    timezone: string;
    splitDefault: GqlSplitMethod;
    councilNeedBasis: GqlCouncilNeedBasis;
    adminCount: number;
    activeInviteCount: number;
    version: number;
    createdAt: string;
    updatedAt: string;
    duplicateMetadataWarning: boolean;
    grants: Array<{
      __typename?: 'UnitAccessGrant';
      unitId: string;
      accountId: string;
      role: GqlUnitRole;
      email?: string | null | undefined;
      displayName?: string | null | undefined;
      createdByAccountId: string;
      createdAt: string;
    }>;
    invites: Array<{
      __typename?: 'UnitInvite';
      inviteCode: string;
      unitId: string;
      createdByAccountId: string;
      createdAt: string;
      expiresAt: string;
    }>;
    paymentMethods: Array<{
      __typename?: 'UnitPaymentMethod';
      paymentMethodId: string;
      displayName: string;
      isBuiltIn: boolean;
      isActive: boolean;
      hasQrCode: boolean;
      qrCodeUrl?: string | null | undefined;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
    }>;
    campaigns: Array<{
      __typename?: 'UnitCampaign';
      unitCampaignId: string;
      unitId: string;
      campaignName: string;
      campaignYear: number;
      catalogId: string;
      catalogName?: string | null | undefined;
      joinCode: string;
      isActive: boolean;
      version: number;
      createdAt: string;
      updatedAt: string;
      memberships: Array<{
        __typename?: 'UnitCampaignMembership';
        unitCampaignId: string;
        unitId: string;
        profileId: string;
        campaignId: string;
        sellerName?: string | null | undefined;
        campaignName?: string | null | undefined;
        status: GqlUnitCampaignMembershipStatus;
        joinedByAccountId: string;
        joinedAt: string;
        removedByAccountId?: string | null | undefined;
        removedAt?: string | null | undefined;
        version: number;
      }>;
    }>;
  };
};

export type GqlUpdateUnitMutationVariables = Exact<{
  input: GqlUpdateUnitInput;
}>;

export type GqlUpdateUnitMutation = {
  __typename?: 'Mutation';
  updateUnit: {
    __typename?: 'Unit';
    unitId: string;
    unitType: string;
    unitNumber: number;
    city: string;
    state: string;
    displayName?: string | null | undefined;
    timezone: string;
    splitDefault: GqlSplitMethod;
    councilNeedBasis: GqlCouncilNeedBasis;
    adminCount: number;
    activeInviteCount: number;
    version: number;
    createdAt: string;
    updatedAt: string;
    duplicateMetadataWarning: boolean;
    grants: Array<{
      __typename?: 'UnitAccessGrant';
      unitId: string;
      accountId: string;
      role: GqlUnitRole;
      email?: string | null | undefined;
      displayName?: string | null | undefined;
      createdByAccountId: string;
      createdAt: string;
    }>;
    invites: Array<{
      __typename?: 'UnitInvite';
      inviteCode: string;
      unitId: string;
      createdByAccountId: string;
      createdAt: string;
      expiresAt: string;
    }>;
    paymentMethods: Array<{
      __typename?: 'UnitPaymentMethod';
      paymentMethodId: string;
      displayName: string;
      isBuiltIn: boolean;
      isActive: boolean;
      hasQrCode: boolean;
      qrCodeUrl?: string | null | undefined;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
    }>;
    campaigns: Array<{
      __typename?: 'UnitCampaign';
      unitCampaignId: string;
      unitId: string;
      campaignName: string;
      campaignYear: number;
      catalogId: string;
      catalogName?: string | null | undefined;
      joinCode: string;
      isActive: boolean;
      version: number;
      createdAt: string;
      updatedAt: string;
      memberships: Array<{
        __typename?: 'UnitCampaignMembership';
        unitCampaignId: string;
        unitId: string;
        profileId: string;
        campaignId: string;
        sellerName?: string | null | undefined;
        campaignName?: string | null | undefined;
        status: GqlUnitCampaignMembershipStatus;
        joinedByAccountId: string;
        joinedAt: string;
        removedByAccountId?: string | null | undefined;
        removedAt?: string | null | undefined;
        version: number;
      }>;
    }>;
  };
};

export type GqlCreateUnitInviteMutationVariables = Exact<{
  input: GqlCreateUnitInviteInput;
}>;

export type GqlCreateUnitInviteMutation = {
  __typename?: 'Mutation';
  createUnitInvite: {
    __typename?: 'UnitInvite';
    inviteCode: string;
    unitId: string;
    createdByAccountId: string;
    createdAt: string;
    expiresAt: string;
  };
};

export type GqlRevokeUnitInviteMutationVariables = Exact<{
  input: GqlRevokeUnitInviteInput;
}>;

export type GqlRevokeUnitInviteMutation = { __typename?: 'Mutation'; revokeUnitInvite: boolean };

export type GqlRedeemUnitInviteMutationVariables = Exact<{
  input: GqlRedeemUnitInviteInput;
}>;

export type GqlRedeemUnitInviteMutation = {
  __typename?: 'Mutation';
  redeemUnitInvite: {
    __typename?: 'UnitAccessGrant';
    unitId: string;
    accountId: string;
    role: GqlUnitRole;
    email?: string | null | undefined;
    displayName?: string | null | undefined;
    createdByAccountId: string;
    createdAt: string;
  };
};

export type GqlRevokeUnitAccessGrantMutationVariables = Exact<{
  input: GqlRevokeUnitAccessGrantInput;
}>;

export type GqlRevokeUnitAccessGrantMutation = { __typename?: 'Mutation'; revokeUnitAccessGrant: boolean };

export type GqlUpsertUnitPaymentMethodMutationVariables = Exact<{
  input: GqlUpsertUnitPaymentMethodInput;
}>;

export type GqlUpsertUnitPaymentMethodMutation = {
  __typename?: 'Mutation';
  upsertUnitPaymentMethod: {
    __typename?: 'UnitPaymentMethod';
    paymentMethodId: string;
    displayName: string;
    isBuiltIn: boolean;
    isActive: boolean;
    hasQrCode: boolean;
    qrCodeUrl?: string | null | undefined;
    version: number;
    createdAt?: string | null | undefined;
    updatedAt?: string | null | undefined;
  };
};

export type GqlRequestUnitPaymentMethodQrUploadMutationVariables = Exact<{
  input: GqlRequestUnitPaymentMethodQrUploadInput;
}>;

export type GqlRequestUnitPaymentMethodQrUploadMutation = {
  __typename?: 'Mutation';
  requestUnitPaymentMethodQrUpload: {
    __typename?: 'UnitQrUploadResponse';
    uploadUrl: string;
    fields: Record<string, unknown>;
    s3Key: string;
    paymentMethodId: string;
  };
};

export type GqlConfirmUnitPaymentMethodQrUploadMutationVariables = Exact<{
  input: GqlConfirmUnitPaymentMethodQrUploadInput;
}>;

export type GqlConfirmUnitPaymentMethodQrUploadMutation = {
  __typename?: 'Mutation';
  confirmUnitPaymentMethodQrUpload: {
    __typename?: 'UnitPaymentMethod';
    paymentMethodId: string;
    displayName: string;
    isBuiltIn: boolean;
    isActive: boolean;
    hasQrCode: boolean;
    qrCodeUrl?: string | null | undefined;
    version: number;
    createdAt?: string | null | undefined;
    updatedAt?: string | null | undefined;
  };
};

export type GqlDeleteUnitPaymentMethodQrCodeMutationVariables = Exact<{
  input: GqlDeleteUnitPaymentMethodQrCodeInput;
}>;

export type GqlDeleteUnitPaymentMethodQrCodeMutation = {
  __typename?: 'Mutation';
  deleteUnitPaymentMethodQrCode: {
    __typename?: 'UnitPaymentMethod';
    paymentMethodId: string;
    displayName: string;
    isBuiltIn: boolean;
    isActive: boolean;
    hasQrCode: boolean;
    qrCodeUrl?: string | null | undefined;
    version: number;
    createdAt?: string | null | undefined;
    updatedAt?: string | null | undefined;
  };
};

export type GqlCreateUnitCampaignMutationVariables = Exact<{
  input: GqlCreateUnitCampaignInput;
}>;

export type GqlCreateUnitCampaignMutation = {
  __typename?: 'Mutation';
  createUnitCampaign: {
    __typename?: 'UnitCampaign';
    unitCampaignId: string;
    unitId: string;
    campaignName: string;
    campaignYear: number;
    catalogId: string;
    catalogName?: string | null | undefined;
    joinCode: string;
    isActive: boolean;
    version: number;
    createdAt: string;
    updatedAt: string;
    memberships: Array<{
      __typename?: 'UnitCampaignMembership';
      unitCampaignId: string;
      unitId: string;
      profileId: string;
      campaignId: string;
      sellerName?: string | null | undefined;
      campaignName?: string | null | undefined;
      status: GqlUnitCampaignMembershipStatus;
      joinedByAccountId: string;
      joinedAt: string;
      removedByAccountId?: string | null | undefined;
      removedAt?: string | null | undefined;
      version: number;
    }>;
  };
};

export type GqlUpdateUnitCampaignMutationVariables = Exact<{
  input: GqlUpdateUnitCampaignInput;
}>;

export type GqlUpdateUnitCampaignMutation = {
  __typename?: 'Mutation';
  updateUnitCampaign: {
    __typename?: 'UnitCampaign';
    unitCampaignId: string;
    unitId: string;
    campaignName: string;
    campaignYear: number;
    catalogId: string;
    catalogName?: string | null | undefined;
    joinCode: string;
    isActive: boolean;
    version: number;
    createdAt: string;
    updatedAt: string;
    memberships: Array<{
      __typename?: 'UnitCampaignMembership';
      unitCampaignId: string;
      unitId: string;
      profileId: string;
      campaignId: string;
      sellerName?: string | null | undefined;
      campaignName?: string | null | undefined;
      status: GqlUnitCampaignMembershipStatus;
      joinedByAccountId: string;
      joinedAt: string;
      removedByAccountId?: string | null | undefined;
      removedAt?: string | null | undefined;
      version: number;
    }>;
  };
};

export type GqlJoinUnitCampaignMutationVariables = Exact<{
  input: GqlJoinUnitCampaignInput;
}>;

export type GqlJoinUnitCampaignMutation = {
  __typename?: 'Mutation';
  joinUnitCampaign: {
    __typename?: 'UnitCampaignMembership';
    unitCampaignId: string;
    unitId: string;
    profileId: string;
    campaignId: string;
    sellerName?: string | null | undefined;
    campaignName?: string | null | undefined;
    status: GqlUnitCampaignMembershipStatus;
    joinedByAccountId: string;
    joinedAt: string;
    removedByAccountId?: string | null | undefined;
    removedAt?: string | null | undefined;
    version: number;
  };
};

export type GqlRemoveUnitCampaignMembershipMutationVariables = Exact<{
  input: GqlRemoveUnitCampaignMembershipInput;
}>;

export type GqlRemoveUnitCampaignMembershipMutation = {
  __typename?: 'Mutation';
  removeUnitCampaignMembership: {
    __typename?: 'UnitCampaignMembership';
    unitCampaignId: string;
    unitId: string;
    profileId: string;
    campaignId: string;
    sellerName?: string | null | undefined;
    campaignName?: string | null | undefined;
    status: GqlUnitCampaignMembershipStatus;
    joinedByAccountId: string;
    joinedAt: string;
    removedByAccountId?: string | null | undefined;
    removedAt?: string | null | undefined;
    version: number;
  };
};
