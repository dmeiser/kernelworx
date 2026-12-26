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

/** Input for adjustCouncilOnOrder. Changes the separate on-order balance only, never Unit stock. */
export type GqlAdjustCouncilOnOrderInput = {
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** Business moment of the change; defaults to now. */
  occurredAt?: InputMaybe<Scalars['AWSDateTime']['input']>;
  /** The product the Council has on order. */
  productId: Scalars['ID']['input'];
  /** Signed change to councilOnOrderQty; the result cannot be negative. */
  quantityDelta: Scalars['Int']['input'];
  /** Why the on-order expectation changed; optional. */
  reason?: InputMaybe<Scalars['String']['input']>;
  /** The Unit Campaign whose on-order balance is changing. */
  unitCampaignId: Scalars['ID']['input'];
};

/** Input for adjustInventory. Signed, never zero, and always explained. */
export type GqlAdjustInventoryInput = {
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** Business moment of the change; defaults to now. */
  occurredAt?: InputMaybe<Scalars['AWSDateTime']['input']>;
  /** The product whose central Unit stock is changing. */
  productId: Scalars['ID']['input'];
  /** Signed change to central physical stock; the result must keep kernelPhysicalQty >= soldInPossessionQty >= 0. */
  quantityDelta: Scalars['Int']['input'];
  /** Why the stock changed: miscount, damage, gift, trade. Mandatory. */
  reason: Scalars['String']['input'];
  /** The Unit Campaign whose stock is changing. */
  unitCampaignId: Scalars['ID']['input'];
};

/** One Order line in the full administrative projection: everything the Unit Admin's Seller Report and Order Details screen shows about that line — Order and Campaign identity, the Scout who sold it, the customer contact the Scout recorded, the product as the Order captured it, both quantities, the money in whole cents, the payment the buyer used, the Order's business moment, and the immutable origin scope the sale was taken under. No per-seller or per-campaign total is here: the browser adds those up over every page. */
export type GqlAdminOrderLineFact = {
  __typename?: 'AdminOrderLineFact';
  /** The Scout Campaign the Order was placed under. */
  campaignId: Scalars['ID']['output'];
  /** The customer's address, when the Order carries one. */
  customerAddress?: Maybe<GqlAddress>;
  /** The customer name the Scout recorded. */
  customerName: Scalars['String']['output'];
  /** The customer's phone, when the Order carries one. */
  customerPhone?: Maybe<Scalars['String']['output']>;
  /** Units already fulfilled against this line. Defaults to 0 when unset. */
  fulfilledQuantity: Scalars['Int']['output'];
  /** Serialization version for fulfilling and reversing this Order's lines. Defaults to 0 when unset. */
  fulfillmentVersion: Scalars['Int']['output'];
  /** The stable line identity. Absent when no stable line identity is recorded. */
  lineItemId?: Maybe<Scalars['ID']['output']>;
  /** The Order's business moment. */
  orderDate: Scalars['AWSDateTime']['output'];
  /** The Order this line belongs to. */
  orderId: Scalars['ID']['output'];
  /** The whole Order's total in whole cents, repeated on each of its lines so a page of lines carries the Order total without a second read. */
  orderTotalCents: Scalars['Int']['output'];
  /** The payment method the buyer used, as the Order recorded it. */
  paymentMethod: Scalars['String']['output'];
  /** The unit price the Order captured, in whole cents. */
  pricePerUnitCents: Scalars['Int']['output'];
  /** The product as the Order captured it. */
  productId: Scalars['ID']['output'];
  /** The product's display name as the Order captured it. */
  productName: Scalars['String']['output'];
  /** The Scout who took the Order. */
  profileId: Scalars['ID']['output'];
  /** Units ordered on this line. */
  quantity: Scalars['Int']['output'];
  /** quantity times pricePerUnitCents, in whole cents. */
  subtotalCents: Scalars['Int']['output'];
  /** The Unit Campaign the sale was taken under, captured immutably at Order creation; null when no origin scope was captured. */
  unitCampaignId?: Maybe<Scalars['ID']['output']>;
  /** The Unit the sale was taken under, captured immutably at Order creation; null when no origin scope was captured. */
  unitId?: Maybe<Scalars['ID']['output']>;
};

/** A page of one Unit Campaign's Order lines, newest first. */
export type GqlAdminOrderLineFactConnection = {
  __typename?: 'AdminOrderLineFactConnection';
  /** The Order lines on this page. */
  items: Array<GqlAdminOrderLineFact>;
  /** Cursor state for this page. */
  pageInfo: GqlPageInfo;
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

/** Administrative state of a Scout's credit allocation row. */
export type GqlAllocationCreditStatus =
  /** Credit stands under the approved finalization version. */
  | 'APPROVED'
  /** Credit was replaced by a later approved finalization version. */
  | 'SUPERSEDED'
  /** Credit is suspended while the event is reopened. */
  | 'SUSPENDED';

/** One event's reservation of one product's stock. OPEN counts as assigned against the campaign balance; CANCELLED is an event cancellation and RELEASED is finalization, and both are terminal. */
export type GqlAllocationStatus =
  /** Released by a pre-start event cancellation. */
  | 'CANCELLED'
  /** Still holding a reservation. */
  | 'OPEN'
  /** Released by finalization. */
  | 'RELEASED';

/** One product's stock target for one event. A target, not a delta: the request says how many the event should hold, and the resolver works out what that changes. */
export type GqlAllocationTargetInput = {
  /** The catalog product being assigned; it must be a product of this campaign's catalog. */
  productId: Scalars['ID']['input'];
  /** How many the event should hold after this write (>= 0). Zero releases the remainder this event still holds. */
  quantity: Scalars['Int']['input'];
};

/** A save that was allowed and said: the campaign holds less than its open allocations promise. Reported, never clamped, and never a refusal — a campaign may hold a morning and an afternoon event against the same four units. */
export type GqlAllocationWarning = {
  __typename?: 'AllocationWarning';
  /** What every open allocation of this campaign holds for that product, this write included. */
  assignedQty: Scalars['Int']['output'];
  /** What the warning is: `SEQUENTIAL_OVER_ASSIGNMENT`. */
  code: Scalars['String']['output'];
  /** Sellable Unit stock for that product right now. */
  currentStockQty: Scalars['Int']['output'];
  /** The sentence for the tooltip, carrying the product, the stock, the assigned total, and the overage. */
  message: Scalars['String']['output'];
  /** assignedQty - currentStockQty. */
  overageQty: Scalars['Int']['output'];
  /** The product the warning is about. */
  productId: Scalars['ID']['output'];
};

/** Input for assignShowAndSellInventory. A batch is one atomic save: at most one target per product, no product-wide cap, and the batch is refused before any write when its computed plan could no longer be finalized. */
export type GqlAssignShowAndSellInventoryInput = {
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** Non-empty, at most one entry per product. A product left out keeps whatever it already holds. */
  items: Array<GqlAllocationTargetInput>;
  /** The event whose stock is being set. */
  showAndSellId: Scalars['ID']['input'];
  /** The event version the caller last read (optimistic concurrency). */
  version: GqlVersionedInput;
};

/** What one assignment save did: the event's allocations, each product's position, and any over-assignment it is warning about. */
export type GqlAssignShowAndSellInventoryPayload = {
  __typename?: 'AssignShowAndSellInventoryPayload';
  /** This event's allocation rows after the write, for the products the event lists. */
  allocations: Array<GqlShowAndSellAllocation>;
  /** The position for each of those products, with the assigned/unassigned/overage quantities the save moved. */
  inventoryPositions: Array<GqlInventoryPosition>;
  /** One warning per product whose open allocations now exceed sellable stock; empty when nothing is over-assigned. */
  warnings: Array<GqlAllocationWarning>;
};

/** The data one browser needs to generate a slot's calendar invite itself: stable identity for the Unit/Campaign/event/slot/signup, the location and address, the Unit's IANA timezone, and the slot's UTC interval. It contains no generated file, no download URL, and no notification. */
export type GqlCalendarInviteData = {
  __typename?: 'CalendarInviteData';
  /** Optional address. */
  address?: Maybe<Scalars['String']['output']>;
  /** Required short name of where the event is. */
  locationName: Scalars['String']['output'];
  /** The Scout holding the signup; part of the stable UID identity. */
  profileId: Scalars['ID']['output'];
  /** The event. */
  showAndSellId: Scalars['ID']['output'];
  /** Slot end, UTC; any duration — no hour or half-hour is assumed. */
  slotEndAt: Scalars['AWSDateTime']['output'];
  /** The slot; part of the stable UID identity. */
  slotId: Scalars['ID']['output'];
  /** Display label; absent when the Kernel never named the slot. */
  slotLabel?: Maybe<Scalars['String']['output']>;
  /** Slot start, UTC. */
  slotStartAt: Scalars['AWSDateTime']['output'];
  /** The Unit's IANA timezone, so the browser converts the UTC interval to local time. */
  timezone: Scalars['String']['output'];
  /** The Unit Campaign the event belongs to. */
  unitCampaignId: Scalars['ID']['output'];
  /** The Unit Campaign's name, for the description. */
  unitCampaignName: Scalars['String']['output'];
  /** The Unit's display name, for the description; absent when the Unit was never given one, in which case the caller composes its own label from the ids. */
  unitDisplayName?: Maybe<Scalars['String']['output']>;
  /** The owning Unit; identity for the invite description. */
  unitId: Scalars['ID']['output'];
};

/** A fundraising campaign owned by a seller profile, tied to a catalog for a season. */
export type GqlCampaign = {
  __typename?: 'Campaign';
  /** The Unit Campaign this Scout Campaign is actively joined to, read from its authoritative MembershipGuard (null when independent or after removal from the roster). */
  activeUnitCampaignId?: Maybe<Scalars['ID']['output']>;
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
  /** Whether the campaign is active. New campaigns are active by default; deactivating hides it from latest-campaign and shared lookups. */
  isActive: Scalars['Boolean']['output'];
  /** The ID of the profile that owns this campaign. */
  profileId: Scalars['ID']['output'];
  /** Set when this campaign was created from a shared campaign; holds the shared campaign's code. */
  sharedCampaignCode?: Maybe<Scalars['String']['output']>;
  /** The campaign's start date, if set. */
  startDate?: Maybe<Scalars['AWSDateTime']['output']>;
  /** The state, used (with unitType, unitNumber, and city) to identify the unit. */
  state?: Maybe<Scalars['String']['output']>;
  /** The number of orders placed in this campaign. */
  totalOrders?: Maybe<Scalars['Int']['output']>;
  /** The sum of totalAmount across this campaign's orders. */
  totalRevenue?: Maybe<Scalars['Float']['output']>;
  /** The Unit Campaign this campaign is joined to, or null for an independent campaign. Set atomically by joinUnitCampaign; removal does not clear it (history retention). */
  unitCampaignId?: Maybe<Scalars['ID']['output']>;
  /** The Unit this campaign is joined to, or null for an independent campaign. Set atomically by joinUnitCampaign; removal does not clear it (history retention). */
  unitId?: Maybe<Scalars['ID']['output']>;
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

/** The state of a campaign's public order surface. */
export type GqlCampaignState =
  /** Public orders are disabled or the campaign is inactive. */
  | 'INACTIVE'
  /** Public orders are enabled and the campaign is active. */
  | 'OK';

/** Input for cancelShowAndSell. Legal only before startAt, and the reason is required: a state change that releases stock and cancels Scouts has to say why. */
export type GqlCancelShowAndSellInput = {
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** Why the event is being cancelled (1-500 trimmed characters). */
  reason: Scalars['String']['input'];
  /** The event to cancel. */
  showAndSellId: Scalars['ID']['input'];
  /** The event version the caller last read (optimistic concurrency). */
  version: GqlVersionedInput;
};

/** What a cancellation did, in one coherent answer: the cancelled event, every allocation whose remainder went back on the shelf, and every signup it released. */
export type GqlCancelShowAndSellPayload = {
  __typename?: 'CancelShowAndSellPayload';
  /** Signups this cancellation cancelled; their commitment projections were cancelled with them. */
  cancelledSignups: Array<GqlShowAndSellSignup>;
  /** The event, now cancelled, with its stored reason and actor. */
  event: GqlShowAndSellAdmin;
  /** Allocations this cancellation cancelled, with the quantity released. */
  releasedAllocations: Array<GqlShowAndSellAllocation>;
};

/** Input for cancelShowAndSellSignup. The version is the signup's own, which the participant reads back as `signupVersion` on its own signup or commitment. */
export type GqlCancelShowAndSellSignupInput = {
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The Scout whose signup is being cancelled. */
  profileId: Scalars['ID']['input'];
  /** The event the signup belongs to. */
  showAndSellId: Scalars['ID']['input'];
  /** The slot the Scout holds (or held). */
  slotId: Scalars['ID']['input'];
  /** The signup version the caller last read (optimistic concurrency). */
  version: GqlVersionedInput;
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

/** Input for confirmShowAndSellWork. One batch is one atomic save: 1-100 rows, unique (slotId, profileId) pairs, and the event version every prior read was taken against. */
export type GqlConfirmShowAndSellWorkInput = {
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The event whose work is being confirmed. */
  showAndSellId: Scalars['ID']['input'];
  /** The event version the caller last read (optimistic concurrency). */
  version: GqlVersionedInput;
  /** The work rows: unique Scout/slot pairs with their confirmed minutes. */
  work: Array<GqlConfirmShowAndSellWorkLineInput>;
};

/** One Scout's confirmed work in one slot. `actualMinutes = 0` un-confirms; 1 through the slot's duration confirms. */
export type GqlConfirmShowAndSellWorkLineInput = {
  /** Minutes actually worked; 0 un-confirms the row. */
  actualMinutes: Scalars['Int']['input'];
  /** The Scout who worked. */
  profileId: Scalars['ID']['input'];
  /** The slot the work happened in. */
  slotId: Scalars['ID']['input'];
};

/** What a confirmation batch did: the administrative signup rows it wrote, and the recomputed pending preview. */
export type GqlConfirmShowAndSellWorkPayload = {
  __typename?: 'ConfirmShowAndSellWorkPayload';
  /** The pending work picture across the event after this batch — computed, not approved. */
  preview: GqlShowAndSellWorkPreview;
  /** The signup rows this batch confirmed or un-confirmed, with their full audit. */
  work: Array<GqlShowAndSellSignup>;
};

/** Input for confirmUnitPaymentMethodQrUpload. Validates the uploaded object before the reference is written. */
export type GqlConfirmUnitPaymentMethodQrUploadInput = {
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The method's stable paymentMethodId. */
  paymentMethodId: Scalars['ID']['input'];
  /** The s3Key returned by requestUnitPaymentMethodQrUpload; a key for another method is refused. */
  s3Key: Scalars['String']['input'];
  /** The owning Unit. */
  unitId: Scalars['ID']['input'];
  /** The version the caller last read (optimistic concurrency). */
  version: GqlVersionedInput;
};

/** Input for correctShowAndSellSale. The corrected lines are whole quantities, and the whole previous revision is archived before any of them is written. */
export type GqlCorrectShowAndSellSaleInput = {
  buyerEmail?: InputMaybe<Scalars['String']['input']>;
  /** Replaces the buyer name; omit to keep the one on file. Required whenever the corrected sale still owes something. */
  buyerName?: InputMaybe<Scalars['String']['input']>;
  buyerPhone?: InputMaybe<Scalars['String']['input']>;
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The corrected line set; a line left out is voided and its We Owe obligation is closed as cancelled. */
  lineItems: Array<GqlShowAndSellCorrectionLineInput>;
  otherDetails?: InputMaybe<Scalars['String']['input']>;
  /** Changes how the sale was paid; omit to keep the method already snapshotted, which may name a method the Unit has since retired. */
  paymentMethodCode?: InputMaybe<Scalars['String']['input']>;
  /** Why the sale is being corrected; stored on the archived revision. */
  reason: Scalars['String']['input'];
  /** The sale being corrected. */
  saleId: Scalars['ID']['input'];
  /** The sale's revision the caller last read (optimistic concurrency on the sale). */
  saleVersion: GqlVersionedInput;
  /** The event that owns the sale; a sale id from another event is not found here. */
  showAndSellId: Scalars['ID']['input'];
  /** The event version the caller last read (optimistic concurrency on the aggregate). */
  version: GqlVersionedInput;
};

/** Primary presentation basis for a unit's needs report. */
export type GqlCouncilNeedBasis =
  /** Present after applying assignments. */
  | 'AFTER_ASSIGNMENTS'
  /** Present on physical Unit stock. */
  | 'PHYSICAL_STOCK';

/**
 * Input for createCampaign. Creates a new active campaign on a profile.
 *
 * Either provide `catalogId` directly, or provide `sharedCampaignCode` to copy the name, year, catalog, and unit details from an existing shared campaign.
 */
export type GqlCreateCampaignInput = {
  /** The campaign's display name (for example "Fall" or "Spring"). Required unless a shared campaign supplies it. */
  campaignName?: InputMaybe<Scalars['String']['input']>;
  /** The campaign's year (for example 2024). Required unless a shared campaign supplies it. */
  campaignYear?: InputMaybe<Scalars['Int']['input']>;
  /** The ID of the catalog the campaign sells from. Required unless a shared campaign supplies it. */
  catalogId?: InputMaybe<Scalars['ID']['input']>;
  /** The city, with unitType, unitNumber, and state, to identify the unit. */
  city?: InputMaybe<Scalars['String']['input']>;
  /** The campaign's end date. */
  endDate?: InputMaybe<Scalars['AWSDateTime']['input']>;
  /** Optional key that makes creation replay-safe: retries and concurrent submissions for the same profile and key resolve to the original campaign instead of creating a duplicate. */
  idempotencyKey?: InputMaybe<Scalars['String']['input']>;
  /** The ID of the profile to create the campaign on (the caller must have WRITE access). */
  profileId: Scalars['ID']['input'];
  /** Used with sharedCampaignCode: also share the new campaign back to the shared campaign's creator. */
  shareWithCreator?: InputMaybe<Scalars['Boolean']['input']>;
  /** Create this campaign from the shared campaign with this code; name, year, catalog, and unit details are copied from it. */
  sharedCampaignCode?: InputMaybe<Scalars['String']['input']>;
  /** The campaign's start date. */
  startDate?: InputMaybe<Scalars['AWSDateTime']['input']>;
  /** The state, with unitType, unitNumber, and city, to identify the unit. */
  state?: InputMaybe<Scalars['String']['input']>;
  /** With unitCampaignJoinId: join code of the Unit Campaign whose catalog the new Scout Campaign will sell; authorizes attaching that catalog. */
  unitCampaignJoinCode?: InputMaybe<Scalars['String']['input']>;
  /** With unitCampaignJoinCode: the Unit Campaign's unitCampaignId from unitCampaignJoinContext, checked against its joinCode and catalogId. */
  unitCampaignJoinId?: InputMaybe<Scalars['ID']['input']>;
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
  /** How this order draws on Stock with Scouts. Absent means NONE: an ordinary order that consumes no Stock with Scouts balance and writes no fulfillment record. CONSUME_SCOUT_CUSTODY is a door-to-door sale, and insufficient Stock with Scouts balance never blocks it. */
  fulfillmentMode?: InputMaybe<GqlOrderFulfillmentMode>;
  /** 1-128 character key that makes a retried request one request. Required when fulfillmentMode is CONSUME_SCOUT_CUSTODY, because that is the only mode that moves stock; a NONE order accepts the field and records nothing for it, because it has no stock effect to replay. */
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

/** Input for createSharedCampaign. Publishes a campaign so other units can find and clone it. */
export type GqlCreateSharedCampaignInput = {
  /** The campaign's display name (for example "Fall" or "Spring"). */
  campaignName: Scalars['String']['input'];
  /** The campaign's year (for example 2024). */
  campaignYear: Scalars['Int']['input'];
  /** The ID of the catalog the shared campaign sells from. */
  catalogId: Scalars['ID']['input'];
  /** The city, part of the unit's identity. */
  city: Scalars['String']['input'];
  /** A message from the creator to whoever uses the shared campaign. */
  creatorMessage?: InputMaybe<Scalars['String']['input']>;
  /** A description of the campaign. */
  description?: InputMaybe<Scalars['String']['input']>;
  /** The campaign's end date. */
  endDate?: InputMaybe<Scalars['AWSDate']['input']>;
  /** The campaign's start date. */
  startDate?: InputMaybe<Scalars['AWSDate']['input']>;
  /** The state, part of the unit's identity. */
  state: Scalars['String']['input'];
  /** The scout unit number. */
  unitNumber: Scalars['Int']['input'];
  /** The scout unit type. */
  unitType: Scalars['String']['input'];
};

/** Input for createShowAndSell. The times are chosen here and never changed afterwards. */
export type GqlCreateShowAndSellInput = {
  /** Optional address (at most 500 characters). */
  address?: InputMaybe<Scalars['String']['input']>;
  /** Event end (ISO 8601 UTC); must be after startAt. No assumed hour or half-hour. */
  endAt: Scalars['AWSDateTime']['input'];
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** Required short location name (1-100 trimmed characters). */
  locationName: Scalars['String']['input'];
  /** Split override for this event; omit to inherit the Unit's split default. */
  splitMethod?: InputMaybe<GqlSplitMethod>;
  /** Event start (ISO 8601 UTC). */
  startAt: Scalars['AWSDateTime']['input'];
  /** The Unit Campaign the event belongs to; its admin creates the event. */
  unitCampaignId: Scalars['ID']['input'];
  /** Offer We Owe at this event; omitting it means off. */
  weOweEnabled?: InputMaybe<Scalars['Boolean']['input']>;
};

/** Input for createShowAndSellSale. */
export type GqlCreateShowAndSellSaleInput = {
  buyerEmail?: InputMaybe<Scalars['String']['input']>;
  buyerName?: InputMaybe<Scalars['String']['input']>;
  buyerPhone?: InputMaybe<Scalars['String']['input']>;
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** Non-empty; at most one line per product is not required, several lines of one product consume one allocation. */
  lineItems: Array<GqlShowAndSellSaleLineInput>;
  /** Required exactly for `OTHER`, at most 250 characters. */
  otherDetails?: InputMaybe<Scalars['String']['input']>;
  /** `CASH`, `CHECK`, `OTHER`, or `CUSTOM:<paymentMethodId>`. A custom method must be active and belong to this event's Unit. */
  paymentMethodCode: Scalars['String']['input'];
  /** When the sale actually happened, for a back-dated paper entry included; it must fall inside the event's immutable interval. */
  saleAt: Scalars['AWSDateTime']['input'];
  /** The event the sale belongs to; the sale id is not an input, the server mints it. */
  showAndSellId: Scalars['ID']['input'];
  /** The event version the caller last read (optimistic concurrency). */
  version: GqlVersionedInput;
};

/** Input for createUnitCampaign. The catalog must exist and be usable by the campaign. */
export type GqlCreateUnitCampaignInput = {
  /** The sales-season name. */
  campaignName: Scalars['String']['input'];
  /** The sales year. */
  campaignYear: Scalars['Int']['input'];
  /** The existing catalog used by this campaign. */
  catalogId: Scalars['ID']['input'];
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The parent Unit. */
  unitId: Scalars['ID']['input'];
};

/** Input for createUnit. The caller becomes the initial Unit Admin; an exact metadata match requires duplicateConfirmed. */
export type GqlCreateUnitInput = {
  /** Geographic discriminator: the city. */
  city: Scalars['String']['input'];
  /** Primary presentation basis for the unit's needs report. */
  councilNeedBasis?: InputMaybe<GqlCouncilNeedBasis>;
  /** Optional display name; generated from the metadata when omitted. */
  displayName?: InputMaybe<Scalars['String']['input']>;
  /** Set true to confirm an exact unitType/unitNumber/city/state duplicate. */
  duplicateConfirmed?: InputMaybe<Scalars['Boolean']['input']>;
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** Unit-wide default split method for new events. */
  splitDefault?: InputMaybe<GqlSplitMethod>;
  /** Geographic discriminator: the state. */
  state: Scalars['String']['input'];
  /** Timezone for display and calendar generation. */
  timezone: Scalars['String']['input'];
  /** The scout unit number. */
  unitNumber: Scalars['Int']['input'];
  /** The scout unit type, for example Pack or Troop. */
  unitType: Scalars['String']['input'];
};

/** Input for createUnitInvite. Generates a 16-character, 14-day, single-use invite. */
export type GqlCreateUnitInviteInput = {
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The Unit to generate an invite for. */
  unitId: Scalars['ID']['input'];
};

/** The result of createUnit: the new Unit and the creator's initial admin grant. */
export type GqlCreateUnitPayload = {
  __typename?: 'CreateUnitPayload';
  /** The creator's initial Unit Admin grant. */
  grant: GqlUnitAccessGrant;
  /** The newly created Unit. */
  unit: GqlUnit;
};

/** Input for createUnitPaymentMethod. Cash/Check/Other names are reserved case-insensitively; at most 50 active custom methods per Unit. */
export type GqlCreateUnitPaymentMethodInput = {
  /** The display name (1-100 trimmed characters); unique per Unit case-insensitively. */
  displayName: Scalars['String']['input'];
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The owning Unit. */
  unitId: Scalars['ID']['input'];
};

/** Inclusive instant window for a history read; at most 366 days wide. */
export type GqlDateRangeFilter = {
  /** Last instant to include; must be after startAt. */
  endAt?: InputMaybe<Scalars['AWSDateTime']['input']>;
  /** First instant to include. */
  startAt?: InputMaybe<Scalars['AWSDateTime']['input']>;
};

/** Input for deactivateUnitPaymentMethod. Soft deactivation only; historical sales remain readable. */
export type GqlDeactivateUnitPaymentMethodInput = {
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The method's stable paymentMethodId (built-in IDs cannot be deactivated). */
  paymentMethodId: Scalars['ID']['input'];
  /** The owning Unit. */
  unitId: Scalars['ID']['input'];
  /** The version the caller last read (optimistic concurrency). */
  version: GqlVersionedInput;
};

/** Input for deleteShowAndSellSlot. Allowed only while the slot holds nobody, so a deletion can never silently drop a participant. */
export type GqlDeleteShowAndSellSlotInput = {
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The event that owns the slot; a slot id from another event is not found here. */
  showAndSellId: Scalars['ID']['input'];
  /** The slot to delete. */
  slotId: Scalars['ID']['input'];
  /** The event version the caller last read (optimistic concurrency). */
  version: GqlVersionedInput;
};

/** Input for deleteUnitPaymentMethodQrCode. Removes the S3 object and the reference; sale history is untouched. */
export type GqlDeleteUnitPaymentMethodQrCodeInput = {
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The method's stable paymentMethodId. */
  paymentMethodId: Scalars['ID']['input'];
  /** The owning Unit. */
  unitId: Scalars['ID']['input'];
  /** The version the caller last read (optimistic concurrency). */
  version: GqlVersionedInput;
};

/** A page of raw allocation facts for one Unit Campaign. It carries rows and never a total: assigned, unassigned, and overage totals are the browser's arithmetic, over every page it fetched. */
export type GqlEventInventoryAllocationConnection = {
  __typename?: 'EventInventoryAllocationConnection';
  /** The allocation rows on this page, ordered by product then event. */
  items: Array<GqlShowAndSellAllocation>;
  /** Cursor state for this page. */
  pageInfo: GqlPageInfo;
};

/** One eligible participant's computed share of the whole-event pool: the confirmed minutes used for this calculation, the round-down base share, the Kernel's draft rounding cents, and their sum. Computed — never approved credit. */
export type GqlFinalizationBaseAllocation = {
  __typename?: 'FinalizationBaseAllocation';
  /** Confirmed minutes across every slot of this event, summed per Scout. */
  actualMinutes: Scalars['Int']['output'];
  /** Base plus draft rounding — the pending amount, approved only by finalization. */
  amountCents: Scalars['Int']['output'];
  /** The round-down base share of the whole-event pool. */
  baseAmountCents: Scalars['Int']['output'];
  /** The Scout Campaign this credit belongs to. */
  campaignId: Scalars['ID']['output'];
  /** The Scout holding this share. */
  profileId: Scalars['ID']['output'];
  /** Cents the Kernel's rounding draft has assigned to this participant; zero until a draft says otherwise. */
  roundingCreditCents: Scalars['Int']['output'];
};

/** The Kernel's counted cash and the explanations behind it. */
export type GqlFinalizationCashInput = {
  /** Cash physically counted. */
  actualCashCents: Scalars['Int']['input'];
  /** Required exactly when actual differs from adjusted expected. */
  discrepancyExplanation?: InputMaybe<Scalars['String']['input']>;
  /** Signed adjustment to calculated expected cash. */
  manualAdjustmentCents?: InputMaybe<Scalars['Int']['input']>;
  /** Required exactly when the adjustment is nonzero. */
  manualAdjustmentReason?: InputMaybe<Scalars['String']['input']>;
};

/** Expected cash from the payment snapshots alone: only a snapshot whose methodCode is CASH counts, and no display name or Other note is parsed for cash content. The manual adjustment and the counted amount belong to approval. */
export type GqlFinalizationCashPreview = {
  __typename?: 'FinalizationCashPreview';
  /** Sum of active sales whose snapshotted payment method is Cash. */
  calculatedExpectedCents: Scalars['Int']['output'];
};

/** The whole pending finalization picture for one event — pool, computed shares, unassigned cents, expected returns, expected cash, and the blockers to approval — computed on read and approved by nothing. Pending credit is never stored anywhere; approved answers live in the finalization, credit, and scoped-total records. */
export type GqlFinalizationPreview = {
  __typename?: 'FinalizationPreview';
  /** One row per eligible confirmed participant, ordered by profileId. */
  baseAllocations: Array<GqlFinalizationBaseAllocation>;
  /** Expected cash from the payment snapshots alone. */
  cashPreview: GqlFinalizationCashPreview;
  /** The event version this picture was computed against; what an approval will condition on. */
  eventVersion: Scalars['Int']['output'];
  /** Why approval would currently be refused, empty when it would not. */
  issues: Array<GqlValidationIssue>;
  /** Expected return per product this version will settle a count for. A reopened product whose sales outgrew the target the Kernel saved is named in `issues` instead, until the target or the sale is corrected. */
  returnLines: Array<GqlFinalizationReturnPreviewLine>;
  /** The cents the round-down left unassigned — before any draft, and the ceiling a rounding draft is bounded by. */
  unassignedCents: Scalars['Int']['output'];
  /** One whole-event sales pool from active sales, We Owe totals included. */
  wholePoolCents: Scalars['Int']['output'];
};

/** One approved finalization and everything it changed, read back from the committed rows. The warnings carry earlier-event-priority reductions, including products a later event lost entirely. */
export type GqlFinalizationResult = {
  __typename?: 'FinalizationResult';
  /** The event as it now stands: FINALIZED with approved and latest pointers. */
  event: GqlShowAndSellAdmin;
  /** The approved finalization version. */
  finalization: GqlShowAndSellFinalization;
  /** Positions for the products this finalization touched. */
  inventoryPositions: Array<GqlInventoryPosition>;
  /** The approved Scout allocations of this version. */
  scoutAllocations: Array<GqlScoutSalesAllocation>;
  /** Automatic reductions applied to later events, in start-time order. */
  warnings: Array<GqlAllocationWarning>;
};

/** One product's expected return before approval: what the event holds, what it sold, and what should come back. The Kernel confirms or corrects the actual count at approval; a variance never touches sales, cash, or credit on its own. */
export type GqlFinalizationReturnPreviewLine = {
  __typename?: 'FinalizationReturnPreviewLine';
  /** Quantity the event holds assigned. */
  allocatedQty: Scalars['Int']['output'];
  /** allocatedQty minus soldQty: the count expected back. */
  expectedQty: Scalars['Int']['output'];
  /** The product being returned. */
  productId: Scalars['ID']['output'];
  /** Recorded immediate-handoff sales against this allocation. */
  soldQty: Scalars['Int']['output'];
};

/** One sale frozen as a finalization recorded it: the immutable sale, payment and buyer facts the approval saw, reproduced by later reports even after corrections and voids moved the live sale. */
export type GqlFinalizationSaleSnapshot = {
  __typename?: 'FinalizationSaleSnapshot';
  /** Buyer email as recorded. */
  buyerEmail?: Maybe<Scalars['String']['output']>;
  /** Buyer name as recorded. */
  buyerName?: Maybe<Scalars['String']['output']>;
  /** Buyer phone as recorded. */
  buyerPhone?: Maybe<Scalars['String']['output']>;
  /** The account that entered the sale. */
  enteredByAccountId: Scalars['ID']['output'];
  /** The finalization version holding this snapshot. */
  finalizationId: Scalars['ID']['output'];
  /** The line items with their price and product snapshots. */
  lineItems: Array<GqlShowAndSellSaleLine>;
  /** The payment snapshot as snapshotted. */
  paymentMethodSnapshot: GqlSalePaymentSnapshot;
  /** The sale revision copied. */
  revision: Scalars['Int']['output'];
  /** When the sale happened. */
  saleAt: Scalars['AWSDateTime']['output'];
  /** The sale's id — the live sale it was copied from, as it stood at approval. */
  saleId: Scalars['ID']['output'];
  /** The sale total in the pool. */
  totalCents: Scalars['Int']['output'];
};

/** Paginated FinalizationSaleSnapshot collection. */
export type GqlFinalizationSaleSnapshotConnection = {
  __typename?: 'FinalizationSaleSnapshotConnection';
  items: Array<GqlFinalizationSaleSnapshot>;
  pageInfo: GqlPageInfo;
};

/** State of a Show & Sell finalization version. */
export type GqlFinalizationStatus =
  /** Currently approved finalization version. */
  | 'APPROVED'
  /** Replaced by a later approved finalization version. */
  | 'SUPERSEDED'
  /** Suspended because the event was reopened. */
  | 'SUSPENDED';

/** One participant's confirmed work for one slot, frozen at approval — minutes as the version saw them, immune to later corrections. */
export type GqlFinalizationWorkSnapshot = {
  __typename?: 'FinalizationWorkSnapshot';
  /** Confirmed minutes copied at approval. */
  actualMinutes: Scalars['Int']['output'];
  /** The Scout Campaign credited for the work. */
  campaignId: Scalars['ID']['output'];
  /** The finalization version holding this snapshot. */
  finalizationId: Scalars['ID']['output'];
  /** The Scout who worked it. */
  profileId: Scalars['ID']['output'];
  /** The slot worked. */
  slotId: Scalars['ID']['output'];
  /** The signup row's version when it was copied. */
  sourceSignupVersion: Scalars['Int']['output'];
};

/** Paginated FinalizationWorkSnapshot collection. */
export type GqlFinalizationWorkSnapshotConnection = {
  __typename?: 'FinalizationWorkSnapshotConnection';
  items: Array<GqlFinalizationWorkSnapshot>;
  pageInfo: GqlPageInfo;
};

/** Input for finalizeShowAndSell. One complete approval: every return, every leftover cent, the counted cash, and the event version they were read against. */
export type GqlFinalizeShowAndSellInput = {
  /** The counted cash and its required explanations. */
  cash: GqlFinalizationCashInput;
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** One actual count for every product of the version being approved: allocated for a first approval, listed for a re-approval of a reopened event. */
  returns: Array<GqlProductReturnInput>;
  /** The complete assignment of every unassigned cent; unique eligible participants only. */
  roundingAssignments: Array<GqlRoundingDraftAssignmentInput>;
  /** The ended event taking its first approval, or the reopened event taking the next one. */
  showAndSellId: Scalars['ID']['input'];
  /** The event version the caller last read (optimistic concurrency). */
  version: GqlVersionedInput;
};

/** Input for fulfillIndividualOrderLine. Fills part or all of one individual Order line from a Kernel-chosen source. */
export type GqlFulfillIndividualOrderLineInput = {
  /** The Order.fulfillmentVersion this caller read. A stale value conflicts instead of double-fulfilling one line. */
  fulfillmentVersion: GqlVersionedInput;
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The stable line identity. A line without a recorded stable identity cannot be named by id. */
  lineItemId: Scalars['ID']['input'];
  /** The Order whose line is fulfilled. Its own immutable Unit scope decides whose admin may act. */
  orderId: Scalars['ID']['input'];
  /** Units fulfilled on this line; cannot exceed the line's still-unfulfilled quantity. */
  quantity: Scalars['Int']['input'];
  /** KERNEL_STOCK consumes unassigned Unit stock; EXTERNAL_COUNCIL consumes no Unit stock at all. SCOUT_CUSTODY is consumed by the sale itself, so it is not a choice here. */
  source: GqlOrderFulfillmentSource;
};

/** What one fulfillment produced. `inventoryPosition` is absent exactly when the source moved no Unit stock. */
export type GqlFulfillIndividualOrderLinePayload = {
  __typename?: 'FulfillIndividualOrderLinePayload';
  /** The append-only FULFILL record this request wrote. */
  fulfillment: GqlOrderFulfillment;
  /** The product's stock position, present only for a KERNEL_STOCK fulfillment. */
  inventoryPosition?: Maybe<GqlInventoryPosition>;
  /** The Order after the fulfillment as the allowlisted `UnitOrder` projection, with the line's fulfilledQuantity and fulfillmentVersion moved. Carries no customer contact, payment, total, status, or note fields. */
  order: GqlUnitOrder;
};

/** Input for fulfillWeOwe. */
export type GqlFulfillWeOweInput = {
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** Items fulfilled on this record; partial fulfillment is allowed. */
  quantity: Scalars['Int']['input'];
  /** Which stock source the fulfillment draws on; KERNEL_STOCK moves reserved Unit stock, EXTERNAL_COUNCIL closes an uncovered quantity and changes no stock. */
  source: GqlWeOweFulfillmentSource;
  /** The obligation's version this caller read. */
  version: GqlVersionedInput;
  /** The obligation to fulfill. */
  weOweId: Scalars['ID']['input'];
};

/** What one fulfillment wrote: the obligation after the write, the append-only record, and the product's position (present only when KERNEL_STOCK moved stock). */
export type GqlFulfillWeOwePayload = {
  __typename?: 'FulfillWeOwePayload';
  /** The append-only record this fulfillment wrote. */
  fulfillment: GqlWeOweFulfillment;
  /** The product's position after a KERNEL_STOCK fulfillment, absent for EXTERNAL_COUNCIL. */
  inventoryPosition?: Maybe<GqlInventoryPosition>;
  /** The obligation after the write, with fulfilled/remaining/reserved quantities moved. */
  obligation: GqlWeOweObligation;
};

/** Idempotency for a mutation: a client key scoped to the caller, operation, and resource. */
export type GqlIdempotencyInput = {
  /** Client-supplied idempotency key (1-128 trimmed characters). */
  idempotencyKey: Scalars['String']['input'];
};

/** Append-only audit record of one inventory change. Never edited: a correction is a new movement linked to the original. */
export type GqlInventoryMovement = {
  __typename?: 'InventoryMovement';
  /** The account that performed the action. */
  actorAccountId: Scalars['ID']['output'];
  /** The acting account's display name (or email fallback), read at read time; null when unreadable. */
  actorDisplayName?: Maybe<Scalars['String']['output']>;
  /** Explanation of an allocation change; allocations stay authoritative; 0 when not applicable. */
  assignedDelta: Scalars['Int']['output'];
  /** Signed change to the separate Council-on-order balance; 0 when not applicable. */
  councilOnOrderDelta: Scalars['Int']['output'];
  /** The finalization this movement belongs to, when applicable. */
  finalizationId?: Maybe<Scalars['ID']['output']>;
  /** The fulfillment this movement belongs to, when applicable. */
  fulfillmentId?: Maybe<Scalars['ID']['output']>;
  /** The idempotency key of the request that wrote this movement. */
  idempotencyKey: Scalars['String']['output'];
  /** The InventoryBalance version this movement produced, or null for a movement that changed no balance. */
  inventoryVersion?: Maybe<Scalars['Int']['output']>;
  /** Signed change to central physical Unit stock; 0 when not applicable. */
  kernelPhysicalDelta: Scalars['Int']['output'];
  /** The movement's own ID. */
  movementId: Scalars['ID']['output'];
  /** What kind of change this was. */
  movementType: GqlInventoryMovementType;
  /** Business moment of the change. */
  occurredAt: Scalars['AWSDateTime']['output'];
  /** The individual Order this movement belongs to, when applicable. */
  orderId?: Maybe<Scalars['ID']['output']>;
  /** The product whose balance moved. */
  productId: Scalars['ID']['output'];
  /** The Scout whose custody or individual fulfillment this is, when applicable. */
  profileId?: Maybe<Scalars['ID']['output']>;
  /** Why the change was made; mandatory for manual adjustments and reconciliation. */
  reason?: Maybe<Scalars['String']['output']>;
  /** The sale this movement belongs to, when applicable. */
  saleId?: Maybe<Scalars['ID']['output']>;
  /** The Show & Sell event this movement belongs to, when applicable. */
  showAndSellId?: Maybe<Scalars['ID']['output']>;
  /** Signed change to We Owe-reserved central stock; 0 when not applicable. */
  soldPossessionDelta: Scalars['Int']['output'];
  /** The Unit Campaign whose balance moved. */
  unitCampaignId: Scalars['ID']['output'];
  /** The We Owe obligation this movement belongs to, when applicable. */
  weOweId?: Maybe<Scalars['ID']['output']>;
  /** Signed change to Stock with Scouts for one Scout; 0 when not applicable. */
  withScoutDelta: Scalars['Int']['output'];
};

/** A page of inventory movements, newest first. */
export type GqlInventoryMovementConnection = {
  __typename?: 'InventoryMovementConnection';
  /** The movements on this page. */
  items: Array<GqlInventoryMovement>;
  /** Cursor state for this page. */
  pageInfo: GqlPageInfo;
};

/** How one product's stock or custody moved. Closed set; a movement row is append-only and corrections are new linked movements. */
export type GqlInventoryMovementType =
  /** Manual signed change to the separate Council-on-order balance. */
  | 'COUNCIL_ON_ORDER_ADJUST'
  /** Stock reserved to a Show & Sell event. */
  | 'EVENT_ASSIGN'
  /** Event reservation reduced automatically at a limit. */
  | 'EVENT_AUTO_REDUCE'
  /** Stock sold and handed over during the event itself. */
  | 'EVENT_IMMEDIATE_SALE'
  /** Event reservation reduced by an admin. */
  | 'EVENT_MANUAL_REDUCE'
  /** Unsold event reservation released back to the campaign. */
  | 'EVENT_RELEASE'
  /** Event stock returned after the event and reconciled to the balance. */
  | 'EVENT_RETURN_RECONCILE'
  /** Balance correction made when a finalized event is re-opened. */
  | 'EVENT_RE_FINALIZE_ADJUST'
  /** Stock consumed by an individual Order fulfillment. */
  | 'INDIVIDUAL_FULFILL'
  /** Stock received into the campaign's central Unit stock balance. */
  | 'RECEIPT'
  /** Reversal of an earlier movement; mirrors the deltas of what it reverses. */
  | 'REVERSAL'
  /** Unit stock issued into Stock with Scouts for one Scout. */
  | 'SCOUT_ISSUE'
  /** Custody returned by the Scout to central stock. */
  | 'SCOUT_RETURN'
  /** Custody consumed by the Scout's own sale. */
  | 'SCOUT_SALE_CONSUME'
  /** Manual signed change to central Unit stock; always carries a reason. */
  | 'STOCK_ADJUSTMENT'
  /** Stock consumed by fulfilling a We Owe obligation. */
  | 'WE_OWE_FULFILL'
  /** A We Owe reservation released back to sellable stock. */
  | 'WE_OWE_RELEASE'
  /** Stock reserved for a We Owe obligation. */
  | 'WE_OWE_RESERVE';

/** One product's stock position: the stored balance plus the quantities derived from open event allocations and custody. A product with no balance row yet answers as zeros at version 0. */
export type GqlInventoryPosition = {
  __typename?: 'InventoryPosition';
  /** Units still owed by open event allocations. */
  assignedOpenQty: Scalars['Int']['output'];
  /** Open allocations exceeding sellable stock: max(0, assignedOpen - sellable). A shortage, never a negative unassigned value. */
  assignmentOverageQty: Scalars['Int']['output'];
  /** Expected Council supply on order for this product; never subtracted automatically. */
  councilOnOrderQty: Scalars['Int']['output'];
  /** When the balance row was created, or null before the first receipt. */
  createdAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** Central physical Unit stock, including assigned and We Owe-reserved units. */
  kernelPhysicalQty: Scalars['Int']['output'];
  /** The catalog product this balance is for. */
  productId: Scalars['ID']['output'];
  /** Sellable now: kernelPhysicalQty - soldInPossessionQty. */
  sellableKernelQty: Scalars['Int']['output'];
  /** Portion of physical stock reserved for We Owe obligations. */
  soldInPossessionQty: Scalars['Int']['output'];
  /** Everything the campaign owns for this product and has not delivered: kernelPhysicalQty + withScoutQty. */
  totalUnitOwnedUndeliveredQty: Scalars['Int']['output'];
  /** Sellable units not claimed by any open allocation: max(0, sellable - assignedOpen). */
  unassignedKernelQty: Scalars['Int']['output'];
  /** The Unit Campaign the balance belongs to. */
  unitCampaignId: Scalars['ID']['output'];
  /** When the balance row was last written, or null before the first receipt. */
  updatedAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** Balance version, incremented by every stock write; 0 when no balance row exists yet. */
  version: Scalars['Int']['output'];
  /** Units physically in Stock with Scouts for this product. */
  withScoutQty: Scalars['Int']['output'];
};

/** A page of inventory positions. */
export type GqlInventoryPositionConnection = {
  __typename?: 'InventoryPositionConnection';
  /** The positions on this page. */
  items: Array<GqlInventoryPosition>;
  /** Cursor state for this page. */
  pageInfo: GqlPageInfo;
};

/** Input for issueStockToScout. Moves unassigned Unit stock into Stock with Scouts for one Scout; never sells anything. */
export type GqlIssueStockToScoutInput = {
  /** The Scout Campaign of the roster identity being issued to; must match the roster row. */
  campaignId: Scalars['ID']['input'];
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** Business moment of the issue; defaults to now. */
  occurredAt?: InputMaybe<Scalars['AWSDateTime']['input']>;
  /** The product being issued. */
  productId: Scalars['ID']['input'];
  /** The Scout's profile; must be an ACTIVE member of this campaign's roster. */
  profileId: Scalars['ID']['input'];
  /** Positive number of units to issue; cannot exceed the unassigned stock. */
  quantity: Scalars['Int']['input'];
  /** The Unit Campaign issuing the stock. */
  unitCampaignId: Scalars['ID']['input'];
};

/** What one issue produced: the product's stock position and the Scout's Stock with Scouts balance. */
export type GqlIssueStockToScoutPayload = {
  __typename?: 'IssueStockToScoutPayload';
  /** The Scout's Stock with Scouts row after the issue. */
  custodyBalance: GqlScoutCustodyBalance;
  /** The product's position after the issue: Unit stock down, Stock with Scouts up. */
  inventoryPosition: GqlInventoryPosition;
};

/** Input for joinUnitCampaign. The caller must have Owner or WRITE on the campaign's Scout. */
export type GqlJoinUnitCampaignInput = {
  /** The caller's Scout Campaign (must match the roster identity). */
  campaignId: Scalars['ID']['input'];
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The campaign join code. */
  joinCode: Scalars['String']['input'];
};

/** A single product line within an order. */
export type GqlLineItem = {
  __typename?: 'LineItem';
  /** How much of this line has been fulfilled, from Unit stock, Stock with Scouts, or an external Council. It never exceeds quantity; null when no fulfillment quantity was recorded. */
  fulfilledQuantity?: Maybe<Scalars['Int']['output']>;
  /** Stable identity of this line inside its Order. Assigned when the Order is written and never rewritten, so a fulfillment can name the line it belongs to even after a later edit re-orders the list. Absent when the line has no recorded stable identity. */
  lineItemId?: Maybe<Scalars['ID']['output']>;
  /** The product's unit price captured from the catalog at order time. */
  pricePerUnit: Scalars['Float']['output'];
  /** The ID of the product. */
  productId: Scalars['ID']['output'];
  /** The product's display name. */
  productName: Scalars['String']['output'];
  /** The quantity ordered. */
  quantity: Scalars['Int']['output'];
  /** quantity times pricePerUnit. */
  subtotal: Scalars['Float']['output'];
};

/** Input for a product line within an order; the price is looked up from the catalog. */
export type GqlLineItemInput = {
  /** On an update, the `lineItemId` of the stored line this row stands for, so the edit changes that line without re-minting its identity. A value that names no stored line is refused. Omitted, the row is matched by product - only sound when at most one line carries that product on both sides; otherwise the row must name its `lineItemId`. A line whose `fulfilledQuantity` is greater than zero may not be omitted, may not change product, and may not be reduced below what it has already fulfilled. Lines with no fulfillment history follow the previous rules unchanged. */
  lineItemId?: InputMaybe<Scalars['ID']['input']>;
  /** The ID of the product to order. */
  productId: Scalars['ID']['input'];
  /** The quantity to order (at least 1). */
  quantity: Scalars['Int']['input'];
};

/** Membership status on a Unit Campaign roster. */
export type GqlMembershipStatus =
  /** Active roster member; may sign up for events. */
  | 'ACTIVE'
  /** Removed from the roster; blocks new signups, preserves history. */
  | 'REMOVED';

/** The root mutation object for the KernelWorx API. */
export type GqlMutation = {
  __typename?: 'Mutation';
  /** Adjust the separate Council-on-order balance by a signed amount. Unit Admin for the parent Unit; never changes Unit stock. */
  adjustCouncilOnOrder: GqlInventoryPosition;
  /** Adjust a product's central Unit stock by a signed amount, with a mandatory reason. Unit Admin for the parent Unit. */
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
  /** Set or clear a campaign's sharedCampaignCode, associating it with a shared campaign (admin only). Returns the updated campaign. */
  adminUpdateCampaignSharedCode: GqlCampaign;
  /** Set how many units a live event holds, per product, as one atomic save: the allocation rows, one movement each, the balance versions, the event's cumulative productIds, and the event version — while the event is reopened, only the admin's draft inputs, because a reopened event's stock answer belongs to re-finalization. A product left out keeps what it holds; a target of zero releases that product's remainder; what the event already sold is never taken back. Assigning more than the campaign holds at a shared instant is refused and writes nothing, and assigning more than it holds across events that never overlap saves with a warning naming the product, the stock, the assigned total, and the overage. Physical stock never moves. Unit Admin for the event's Unit. */
  assignShowAndSellInventory: GqlAssignShowAndSellInventoryPayload;
  /** Cancel an event before it starts, in one atomic workflow: the event goes CANCELLED with its reason and actor, every open allocation is cancelled with its remainder released, signups and their commitment projections are cancelled, slot counters go to zero, and each Scout's commitment guard moves. An event that has started is finished by finalizing it, not by cancelling it. Unit Admin for the event's Unit. */
  cancelShowAndSell: GqlCancelShowAndSellPayload;
  /** Release a Scout's place: the signup and its commitment projection go CANCELLED, the slot's counter decrements, and the guard and event version move, all in one transaction. Owner/WRITE for the Scout may cancel while the event is scheduled; a Unit Admin may also correct records while the event is active, ended, or reopened, including after the Scout's membership was removed — historical cleanup deliberately does not require an ACTIVE roster row. A finalized event must be reopened first. */
  cancelShowAndSellSignup: GqlParticipantSignup;
  /** Confirm a QR code upload for a payment method after the S3 upload completes. Returns the updated payment method. */
  confirmPaymentMethodQRCodeUpload: GqlPaymentMethod;
  /** Confirm (or un-confirm) the work Kernel actually saw, one atomic batch of unique Scout/slot rows: `actualMinutes = 0` clears the confirmation and frees the finalization write set, 1 through the slot's duration confirms it. Allowed while the event is active, ended, or reopened; the batch preflights the event's minimum finalization write set so a confirmed board can never grow past what one transaction can finalize. Returns the administrative rows it wrote and the recomputed pending preview — computed, never approved credit. */
  confirmShowAndSellWork: GqlConfirmShowAndSellWorkPayload;
  /** Attach an uploaded QR image to a Unit payment method. Unit Admin; validates the object exists and is the image its key claims. */
  confirmUnitPaymentMethodQrUpload: GqlUnitPaymentMethod;
  /** Correct a sale without editing away what happened: the whole previous revision is archived as an immutable child, then the corrected lines are written. Lines are addressed by their stable `lineItemId`, a line that names no id is supplemental, and a line the correction leaves out is voided — its We Owe obligation closes as cancelled and any reservation above the corrected remainder is released, all in one transaction. Quantity a buyer already received is never taken back, and an increase never rewrites an original obligation upward: it is a new line and a new obligation. Only the immediate difference between the corrected and original quantities touches stock, so an unaffected line spends no movement and no balance version. Allowed while the event is active or ended; while it is reopened only the draft is written. A sale whose payment method the Unit has since retired may keep naming it. Unit Admin for the event's Unit. */
  correctShowAndSellSale: GqlShowAndSellSalePayload;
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
  /** Create a shared campaign so other units can find and clone it. Returns the created shared campaign. */
  createSharedCampaign: GqlSharedCampaign;
  /** Create a Show & Sell event on a Unit Campaign: required location, optional address, immutable UTC interval, the Unit's split default or an override, and We Owe off unless turned on. Overlapping events are allowed. Unit Admin for the campaign's Unit. */
  createShowAndSell: GqlShowAndSellAdmin;
  /** Record one sale at the table, as one atomic write: the sale row, the We Owe obligations its lines create, the per-product allocation and balance writes with one `EVENT_IMMEDIATE_SALE` movement each, the event's cumulative productIds, and the event version. Only `immediateQty` consumes stock — a We Owe quantity is owed, not sold, and reserves nothing. A line's product name, unit price, subtotal and the sale total are computed from this campaign's catalog, so no input carries money. Allowed while the event is active or ended; while it is reopened only the draft sale is written and re-finalization applies the effect. The plan is refused before anything is written when it would not fit one transaction or would leave the event no longer finalizable, and a retried request writes nothing twice. `buyerName` is required exactly when some line creates We Owe, because an obligation has no Account, only a name. Unit Admin for the event's Unit. */
  createShowAndSellSale: GqlShowAndSellSalePayload;
  /** Create a unit; the caller becomes its initial Unit Admin. Returns the Unit and the creator grant. */
  createUnit: GqlCreateUnitPayload;
  /** Create a Unit Campaign. Unit Admin for the parent Unit. */
  createUnitCampaign: GqlUnitCampaignAdmin;
  /** Generate a 16-character, 14-day, single-use unit admin invite. Unit Admin for that Unit. */
  createUnitInvite: GqlUnitInvite;
  /** Create a named Unit payment method. Unit Admin; Cash/Check/Other names reserved case-insensitively; at most 50 active custom methods. */
  createUnitPaymentMethod: GqlUnitPaymentMethod;
  /** Deactivate a Unit payment method (soft deactivate only). Unit Admin; historical sales remain readable. */
  deactivateUnitPaymentMethod: GqlUnitPaymentMethod;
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
  /** Delete a shared campaign the caller created. Returns true on success. */
  deleteSharedCampaign: Scalars['Boolean']['output'];
  /** Delete one slot, only while it holds no active signup, so a deletion can never silently cancel a participant: their signups are cancelled by cancelling them. The parent id is part of the key, so a slot id from another event is not found. The delete and the event version it bumps commit together. Allowed only while the event is scheduled. Unit Admin for the event's Unit. */
  deleteShowAndSellSlot: Scalars['Boolean']['output'];
  /** Remove a Unit payment method's QR image and reference. Unit Admin; sale history is unchanged. */
  deleteUnitPaymentMethodQrCode: GqlUnitPaymentMethod;
  /** Approve an ended event in one atomic write: freeze the sale/work/return inputs, publish Scout credit and scoped totals, release this event's remaining allocation, reconcile returned stock, reduce later open allocations by earlier-event priority, and move the event to FINALIZED with approved/latest pointers. Every return, every leftover cent, the counted cash and its explanations, and the read event version are required; a stale source fails the whole plan. A return line whose variance changes stock is a stock-only adjustment: it carries the required reason and names the movement that moved the stock. The same mutation approves a REOPENED event: the version the reopen suspended and its Scout credits are superseded, the new version's allocation targets are written from the corrected sale set AND from any allocation target the drafts saved for a product the event already held, and stock and later allocations move by the net difference against that version's return baseline only — never by a second full reallocation. Stock that difference frees includes a We Owe reservation the drafts cancelled, and a later event is served from that larger pool. A positive net difference for a product this Unit has no stock row for creates that row. That same approval writes the We Owe reconciliation the drafts deferred: corrected, cancelled and closed quantities, the reservation no longer owed released against the corrected remainder, and a supplemental obligation for any added quantity — a fulfilled quantity is never rewritten. Unit Admin for the event's Unit. */
  finalizeShowAndSell: GqlFinalizationResult;
  /** Fulfill part or all of one individual Order line from Unit stock or an external Council supply. Unit Admin for the Order's immutable originating Unit. Unit stock is taken only for KERNEL_STOCK, and never more than the line still owes. */
  fulfillIndividualOrderLine: GqlFulfillIndividualOrderLinePayload;
  /** Record that part of a We Owe obligation was delivered, from one stock source. `KERNEL_STOCK` may only reach the reserved quantity and moves physical Unit stock on hand and sold product in our possession together; `EXTERNAL_COUNCIL` may only reach the uncovered quantity and moves no Unit stock. Partial fulfillment is allowed, and the obligation closes only when nothing is owed and nothing is held. Unit Admin only. */
  fulfillWeOwe: GqlFulfillWeOwePayload;
  /** Issue unassigned Unit stock to an ACTIVE Scout on this campaign's roster. Unit Admin for the parent Unit; Unit stock down, Stock with Scouts up, total unit-owned stock unchanged, and no Order, sale, credit, or We Owe effect. */
  issueStockToScout: GqlIssueStockToScoutPayload;
  /** Join a Unit Campaign with a join code. Any authenticated account with Owner or WRITE on the Scout. */
  joinUnitCampaign: GqlUnitCampaignMembership;
  /** Place a public order on a campaign whose share token is in the request. Returns the buyer's receipt. A never-enabled campaign, a disabled campaign, and a bad token all return NOT_FOUND so probing cannot distinguish them; a campaign at its order cap returns PUBLIC_ORDER_LIMIT_EXCEEDED. */
  publicCreateOrder: GqlPublicOrderReceipt;
  /** Receive stock for one catalog product. Unit Admin for the parent Unit; creates no Order, payment, credit, or We Owe obligation. */
  recordInventoryReceipt: GqlInventoryPosition;
  /** Redeem an invite code to grant the caller access to a profile. Returns the created share. */
  redeemProfileInvite: GqlShare;
  /** Redeem a single-use, unexpired invite to become a Unit Admin. Any authenticated account. */
  redeemUnitInvite: GqlUnitAccessGrant;
  /** Remove a Scout from a Unit Campaign roster (sets REMOVED). Unit Admin for the parent Unit. */
  removeUnitCampaignMembership: GqlUnitCampaignMembership;
  /** Reopen a finalized event so it can be corrected and approved again: suspend the standing version and its Scout credit, subtract that credit from the Unit-Campaign-scoped totals, clear the approved pointer while retaining the latest/history pointer, and move the event to REOPENED with an incremented version. The reason is required and stays on the suspended version forever. No stock, allocation, sale, signup, work, or We Owe row moves — corrections take effect only at re-finalization. Unit Admin for the event's Unit. */
  reopenShowAndSell: GqlReopenShowAndSellResult;
  /** Get pre-signed S3 credentials to upload a QR code for one of the caller's payment methods. */
  requestPaymentMethodQRCodeUpload: GqlS3UploadInfo;
  /** Pre-sign a scoped S3 POST for one payment method's shared QR image. Unit Admin; PNG/JPEG/WebP up to 5 MB. */
  requestUnitPaymentMethodQrUpload: GqlS3UploadInfo;
  /** Return one Scout's unsold Stock with Scouts to Unit stock as one atomic batch: any over-return or oversized batch refuses the whole request. Unit Admin for the parent Unit. */
  returnStockFromScout: GqlReturnStockFromScoutPayload;
  /** Undo one fulfillment, restoring the line's unfulfilled quantity and only the stock source that fulfillment took. Unit Admin for the Order's immutable originating Unit. At most one reversal exists per fulfillment, and the deterministic key is what enforces it. */
  reverseIndividualOrderFulfillment: GqlReverseIndividualOrderFulfillmentPayload;
  /** Remove a share's access to a profile the caller owns. Returns true on success. */
  revokeShare: Scalars['Boolean']['output'];
  /** Revoke a Unit Admin grant; the last grant returns CONFLICT. Unit Admin for that Unit. */
  revokeUnitAccessGrant: GqlUnit;
  /** Revoke an unused unit invite. Unit Admin for that Unit. */
  revokeUnitInvite: Scalars['Boolean']['output'];
  /** Set how much of a We Owe obligation Unit stock is currently held against. Reserving leaves sellable/unassigned stock without moving anything physically; the target may be zero, which releases the whole reservation, and it may never exceed what the obligation still owes or what the campaign has unassigned. Unit Admin only. */
  setWeOweReservation: GqlSetWeOweReservationPayload;
  /** Share a profile the caller owns directly with another account by email. Returns the created share. */
  shareProfileDirect: GqlShare;
  /** Take a Scout's place in one slot of a scheduled event. The whole aggregate commits at once — signup, cross-campaign commitment projection, slot counter, the Scout's commitment guard, and the event version — so the row the next overlap check reads is never behind the signup it should block. Unit Admin of the event's Unit, or Owner/WRITE for that Scout; the Scout must hold ACTIVE membership of the event's Unit Campaign. A duplicate in the slot, a full slot, or a time that overlaps any commitment the Scout already holds — including at another Show & Sell — is refused and writes nothing. */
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
  /** Update a shared campaign the caller created. Only provided fields change. Returns the updated shared campaign. */
  updateSharedCampaign: GqlSharedCampaign;
  /** Edit an event's location, address, split override, or We Owe setting. There is no time input: times are immutable, and the workflow for a wrong time is cancel-and-recreate. Allowed while scheduled, running, or ended, and as a draft while reopened; refused once finalized or cancelled, and refused when turning We Owe off would strand an open obligation. Unit Admin for the event's Unit. */
  updateShowAndSell: GqlShowAndSellAdmin;
  /** Save the Kernel's rounding draft for the cents the split left unassigned: whole non-negative cents per unique eligible confirmed participant, and the draft total never above the unassigned cents the split produces. The draft is work in progress — assigning too little stays legal, and finalization is what demands every cent assigned — while an ineligible name, a duplicate name, negative cents, or an over-sum is refused whole and writes nothing. Allowed while scheduled, running, or ended, and as a draft again after a reopening; refused once finalized or cancelled. The answer is the whole fresh preview — pool, shares, residue, returns, cash and blockers — with no Scout credit approved anywhere. Unit Admin for the event's Unit. */
  updateShowAndSellRoundingDraft: GqlFinalizationPreview;
  /** Update a unit's metadata and settings. Unit Admin for that Unit. */
  updateUnit: GqlUnit;
  /** Update a Unit Campaign's name, year, and active state. Unit Admin for the parent Unit. */
  updateUnitCampaign: GqlUnitCampaignAdmin;
  /** Rename a Unit payment method under its stable paymentMethodId. Unit Admin; historical sale snapshots keep the old name. */
  updateUnitPaymentMethod: GqlUnitPaymentMethod;
  /** Add or edit one working slot of an event: an interval inside the event's immutable interval, an optional label, and a capacity of 1-100. Any duration is legal — no hour or half-hour is assumed. Allowed only while the event is scheduled, at most 20 slots per event, and an edit revalidates the signups the slot already holds: a capacity below the active count, or a new time that would put an already-signed-up Scout into overlap with another slot of this event or with a commitment at any other Show & Sell, is refused and writes nothing. The slot row and the event version commit together, so a caller holding a stale event version writes nothing. Unit Admin for the event's Unit. */
  upsertShowAndSellSlot: GqlShowAndSellSlot;
  /** Void a whole sale, and nothing less: the sale goes `VOIDED` with the actor, instant and reason, its stock is handed back through one `EVENT_IMMEDIATE_SALE` movement per product, and each of its We Owe obligations closes as cancelled with its reservation released. A line whose quantity the buyer already holds makes the void impossible — that obligation is fulfilled, and voiding it as unfulfilled would rewrite stock the Unit no longer has. The whole sale is one transaction: a void that cannot be completed writes nothing. Unit Admin for the event's Unit. */
  voidShowAndSellSale: GqlShowAndSellSalePayload;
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
export type GqlMutation_AdminUpdateCampaignSharedCodeArgs = {
  campaignId: Scalars['ID']['input'];
  sharedCampaignCode?: InputMaybe<Scalars['String']['input']>;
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
export type GqlMutation_CorrectShowAndSellSaleArgs = {
  input: GqlCorrectShowAndSellSaleInput;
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
export type GqlMutation_CreateSharedCampaignArgs = {
  input: GqlCreateSharedCampaignInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_CreateShowAndSellArgs = {
  input: GqlCreateShowAndSellInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_CreateShowAndSellSaleArgs = {
  input: GqlCreateShowAndSellSaleInput;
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
export type GqlMutation_CreateUnitPaymentMethodArgs = {
  input: GqlCreateUnitPaymentMethodInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_DeactivateUnitPaymentMethodArgs = {
  input: GqlDeactivateUnitPaymentMethodInput;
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
export type GqlMutation_DeleteSharedCampaignArgs = {
  sharedCampaignCode: Scalars['String']['input'];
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
export type GqlMutation_FinalizeShowAndSellArgs = {
  input: GqlFinalizeShowAndSellInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_FulfillIndividualOrderLineArgs = {
  input: GqlFulfillIndividualOrderLineInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_FulfillWeOweArgs = {
  input: GqlFulfillWeOweInput;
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
export type GqlMutation_ReopenShowAndSellArgs = {
  input: GqlReopenShowAndSellInput;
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
export type GqlMutation_SetWeOweReservationArgs = {
  input: GqlSetWeOweReservationInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_ShareProfileDirectArgs = {
  input: GqlShareProfileDirectInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_SignupScoutForShowAndSellSlotArgs = {
  input: GqlSignupShowAndSellSlotInput;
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
export type GqlMutation_UpdateSharedCampaignArgs = {
  input: GqlUpdateSharedCampaignInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_UpdateShowAndSellArgs = {
  input: GqlUpdateShowAndSellInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_UpdateShowAndSellRoundingDraftArgs = {
  input: GqlUpdateShowAndSellRoundingDraftInput;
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
export type GqlMutation_UpdateUnitPaymentMethodArgs = {
  input: GqlUpdateUnitPaymentMethodInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_UpsertShowAndSellSlotArgs = {
  input: GqlUpsertShowAndSellSlotInput;
};

/** The root mutation object for the KernelWorx API. */
export type GqlMutation_VoidShowAndSellSaleArgs = {
  input: GqlVoidShowAndSellSaleInput;
};

/** A customer order placed in a campaign. */
export type GqlOrder = {
  __typename?: 'Order';
  /** The ID of the campaign the order belongs to. */
  campaignId: Scalars['ID']['output'];
  /** The catalog this order was sold from, resolved from the Order's immutable originating Unit Campaign catalog when unitCampaignId is set and the Scout Campaign's current catalog otherwise. Returns the stored catalog including soft-deleted ones, or throws NOT_FOUND if the origin catalog row is missing. */
  catalog?: Maybe<GqlCatalog>;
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
  /** Serialization version for fulfillment and reversal of this order's lines. Every fulfillment and every reversal increments it, including an external-Council change that touches no inventory version. Null when no fulfillment version was recorded. */
  fulfillmentVersion?: Maybe<Scalars['Int']['output']>;
  /** The fulfillment and reversal history of this order's lines, in the participant-safe projection: no actor account, no inventory movement id, no other administrative audit. Paginated so a participant can reach her own whole history herself - no admin-only surface is needed to see what was omitted. A Unit Admin reads the full audit through `orderFulfillments`. */
  fulfillments: GqlParticipantOrderFulfillmentConnection;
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
  /** The order's payment-verification state. Absent when payment verification was never recorded; the public path always writes NEW. */
  status?: Maybe<GqlOrderStatus>;
  /** The order's total amount (the sum of the line-item subtotals). */
  totalAmount: Scalars['Float']['output'];
  /** The Unit Campaign the campaign was joined to when this order was created; null for an independent campaign. Captured immutably at order creation. */
  unitCampaignId?: Maybe<Scalars['ID']['output']>;
  /** The Unit the campaign was joined to when this order was created; null for an independent campaign. Captured immutably at order creation. */
  unitId?: Maybe<Scalars['ID']['output']>;
  /** When the order was last updated. */
  updatedAt: Scalars['AWSDateTime']['output'];
};

/** A customer order placed in a campaign. */
export type GqlOrder_FulfillmentsArgs = {
  page?: InputMaybe<GqlPageInput>;
};

/** A page of Order results from listOrdersByCampaign, with a token for fetching the next page. */
export type GqlOrderConnection = {
  __typename?: 'OrderConnection';
  /** Token to pass to listOrdersByCampaign to fetch the next page, or null if there are no more results. */
  nextToken?: Maybe<Scalars['String']['output']>;
  /** The orders on this page. */
  orders: Array<GqlOrder>;
};

/** One append-only fulfillment or reversal record for an Order's lines. This is the full administrative audit - actor account and inventory movement id included - reachable only through the Unit-Admin `orderFulfillments` query, never through `Order.fulfillments`. */
export type GqlOrderFulfillment = {
  __typename?: 'OrderFulfillment';
  /** The account that recorded the fulfillment or reversal. Administrative audit: never on the participant projection. */
  actorAccountId: Scalars['ID']['output'];
  /** The Scout Campaign the Order belongs to. */
  campaignId: Scalars['ID']['output'];
  /** When the record was written; also its position in the Order's sort-key history. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** Unique fulfillment/reversal identity. */
  fulfillmentId: Scalars['ID']['output'];
  /** Inventory movement this record moved stock or custody for; required for KERNEL_STOCK and SCOUT_CUSTODY sources, null for EXTERNAL_COUNCIL. */
  inventoryMovementId?: Maybe<Scalars['ID']['output']>;
  /** The fulfilled line inside the Order. */
  lineItemId: Scalars['ID']['output'];
  /** The Order this record belongs to. */
  orderId: Scalars['ID']['output'];
  /** The product of the fulfilled line. */
  productId: Scalars['ID']['output'];
  /** The Scout Profile that owns the Order. */
  profileId: Scalars['ID']['output'];
  /** Amount fulfilled or reversed; always a positive integer. */
  quantity: Scalars['Int']['output'];
  /** FULFILL or REVERSAL. */
  recordType: GqlOrderFulfillmentRecordType;
  /** The fulfillment this record reverses; required on REVERSAL rows. */
  reversalOfFulfillmentId?: Maybe<Scalars['ID']['output']>;
  /** Which stock source the record consumed or restored. */
  source: GqlOrderFulfillmentSource;
  /** Originating Unit Campaign scope copied immutably from the Order; null for an independent campaign. */
  unitCampaignId?: Maybe<Scalars['ID']['output']>;
  /** Originating Unit scope copied immutably from the Order; null for an independent campaign. */
  unitId?: Maybe<Scalars['ID']['output']>;
};

/** One Order's full fulfillment and reversal audit history, oldest first. */
export type GqlOrderFulfillmentConnection = {
  __typename?: 'OrderFulfillmentConnection';
  /** The fulfillment and reversal records, with the administrative audit fields. */
  items: Array<GqlOrderFulfillment>;
  /** Pagination state for this read. */
  pageInfo: GqlPageInfo;
};

/** How a new individual Order draws on Stock with Scouts at creation. Absent means NONE. */
export type GqlOrderFulfillmentMode =
  /** A door-to-door sale: consume min(orderedQty, availableWithScoutQty) per line out of Stock with Scouts, never blocking for insufficient Stock with Scouts balance and never decrementing Unit stock. */
  | 'CONSUME_SCOUT_CUSTODY'
  /** An ordinary order: no Stock with Scouts balance is consumed and no fulfillment record is written. */
  | 'NONE';

/** Direction of an OrderFulfillment record: a fulfillment or its reversal. Quantity is always positive; this field carries the direction. */
export type GqlOrderFulfillmentRecordType =
  /** Positive fulfillment of an Order line. */
  | 'FULFILL'
  /** Reversal of an earlier fulfillment: restores demand and only the original stock source. */
  | 'REVERSAL';

/** Where the stock consumed by an Order line fulfillment came from. */
export type GqlOrderFulfillmentSource =
  /** Council demand consumed without moving Unit stock. */
  | 'EXTERNAL_COUNCIL'
  /** Unit stock: physical stock held by the Unit Campaign. */
  | 'KERNEL_STOCK'
  /** Stock a Scout carries on the Unit's behalf. */
  | 'SCOUT_CUSTODY';

/** The payment-verification state of an order. Authenticated orders leave this absent; the public path always writes NEW. */
export type GqlOrderStatus =
  /** The seller confirmed the buyer paid. */
  | 'CONFIRMED'
  /** Created, awaiting the seller's off-platform payment verification. */
  | 'NEW';

/** Server-issued cursor state for one page of a Show & Sell connection. */
export type GqlPageInfo = {
  __typename?: 'PageInfo';
  /** Opaque cursor to pass back as `page.cursor` to fetch the next page, or null when no results remain. */
  endCursor?: Maybe<Scalars['String']['output']>;
  /** True while more results remain after this page. */
  hasNextPage: Scalars['Boolean']['output'];
};

/** Pagination parameters for a list resolver: a limit (default 50, max 100) and an opaque cursor. */
export type GqlPageInput = {
  /** Opaque cursor from a previous page; omit to start from the first page. */
  cursor?: InputMaybe<Scalars['String']['input']>;
  /** Maximum number of items to return in the page (1-100). Defaults to 50. */
  limit?: InputMaybe<Scalars['Int']['input']>;
};

/** One commitment as the Scout who holds it sees it: the interval it blocks, the event it belongs to, and the signup version its cancellation conditions on. It carries no actor, no account, and no other Unit's bookkeeping — a cross-Unit commitment list must not disclose which Unit owns the other one. Confirmed work minutes are deliberately absent: they belong to the signup, and a Scout reads them on `ParticipantSignup`. */
export type GqlParticipantCommitment = {
  __typename?: 'ParticipantCommitment';
  /** The interval's end. */
  endAt: Scalars['AWSDateTime']['output'];
  /** The event the commitment belongs to. */
  showAndSellId: Scalars['ID']['output'];
  /** The signup version; the caller's own cancellation conditions on it. */
  signupVersion: Scalars['Int']['output'];
  /** The slot the commitment was written for. */
  slotId: Scalars['ID']['output'];
  /** The interval's start, as the commitment projection stores it. */
  startAt: Scalars['AWSDateTime']['output'];
  /** ACTIVE or CANCELLED — only ACTIVE commitments block a new signup. */
  status: GqlSignupStatus;
};

/** A page of one Scout's commitments. */
export type GqlParticipantCommitmentConnection = {
  __typename?: 'ParticipantCommitmentConnection';
  /** The commitments on this page, soonest first. */
  items: Array<GqlParticipantCommitment>;
  /** Cursor state for this page. */
  pageInfo: GqlPageInfo;
};

/** Participant-visible state of a Scout's credit row (SUPERSEDED is never exposed). */
export type GqlParticipantCreditState =
  /** Credit stands under the approved finalization version. */
  | 'APPROVED'
  /** Credit is suspended while the event is reopened. */
  | 'SUSPENDED';

/** The participant-safe projection of an OrderFulfillment: the custody/quantity history of the caller's own Order lines, with no actor account, no inventory movement id, and no other administrative audit. The full audit is served only by the Unit-Admin `orderFulfillments` query. */
export type GqlParticipantOrderFulfillment = {
  __typename?: 'ParticipantOrderFulfillment';
  /** When the record was written. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** Unique fulfillment/reversal identity. */
  fulfillmentId: Scalars['ID']['output'];
  /** The line inside the Order this record belongs to. */
  lineItemId: Scalars['ID']['output'];
  /** The product of the fulfilled line. */
  productId: Scalars['ID']['output'];
  /** Amount fulfilled or reversed; always a positive integer. */
  quantity: Scalars['Int']['output'];
  /** FULFILL or REVERSAL. */
  recordType: GqlOrderFulfillmentRecordType;
  /** The fulfillment this record reverses, when it is a reversal. */
  reversalOfFulfillmentId?: Maybe<Scalars['ID']['output']>;
  /** Which stock source the record consumed or restored. */
  source: GqlOrderFulfillmentSource;
};

/** A page of one Order's participant-safe fulfillment history. Newest records first, each page oldest-first within itself; `pageInfo.endCursor` is null once the history is exhausted, so a participant pages through the whole of it without any administrative surface. */
export type GqlParticipantOrderFulfillmentConnection = {
  __typename?: 'ParticipantOrderFulfillmentConnection';
  /** The records on this page, oldest first within the page. */
  items: Array<GqlParticipantOrderFulfillment>;
  /** Cursor state for this read: `endCursor` is null and `hasNextPage` false when no records remain. */
  pageInfo: GqlPageInfo;
};

/** One Order line in the projection the Scout who sold it may read: the sale's own facts — what was ordered, at what price, how much of it was fulfilled, the Order total and date, and the scope it was taken under. There is deliberately no customer name, phone, address, payment method, actor, or administrative audit field anywhere on this type, and no aggregate summary: a Scout answering "what did I sell" is not handed the buyer's contact detail or the Unit's books. */
export type GqlParticipantOrderLineFact = {
  __typename?: 'ParticipantOrderLineFact';
  /** The Scout Campaign the Order was placed under. */
  campaignId: Scalars['ID']['output'];
  /** Units already fulfilled against this line. Defaults to 0 when unset. */
  fulfilledQuantity: Scalars['Int']['output'];
  /** Serialization version for fulfilling and reversing this Order's lines. Defaults to 0 when unset. */
  fulfillmentVersion: Scalars['Int']['output'];
  /** The stable line identity. Absent when no stable line identity is recorded. */
  lineItemId?: Maybe<Scalars['ID']['output']>;
  /** The Order's business moment. */
  orderDate: Scalars['AWSDateTime']['output'];
  /** The Order this line belongs to. */
  orderId: Scalars['ID']['output'];
  /** The whole Order's total in whole cents. */
  orderTotalCents: Scalars['Int']['output'];
  /** The unit price the Order captured, in whole cents. */
  pricePerUnitCents: Scalars['Int']['output'];
  /** The product as the Order captured it. */
  productId: Scalars['ID']['output'];
  /** The product's display name as the Order captured it. */
  productName: Scalars['String']['output'];
  /** The Scout who took the Order — always a Scout the caller may read. */
  profileId: Scalars['ID']['output'];
  /** Units ordered on this line. */
  quantity: Scalars['Int']['output'];
  /** quantity times pricePerUnitCents, in whole cents. */
  subtotalCents: Scalars['Int']['output'];
  /** The Unit Campaign the sale was taken under, captured immutably at Order creation; null when no origin scope was captured. */
  unitCampaignId?: Maybe<Scalars['ID']['output']>;
  /** The Unit the sale was taken under, captured immutably at Order creation; null when no origin scope was captured. */
  unitId?: Maybe<Scalars['ID']['output']>;
};

/** A page of one Scout Campaign's Order lines for the caller's own scope, newest first. */
export type GqlParticipantOrderLineFactConnection = {
  __typename?: 'ParticipantOrderLineFactConnection';
  /** The Order lines on this page. */
  items: Array<GqlParticipantOrderLineFact>;
  /** Cursor state for this page. */
  pageInfo: GqlPageInfo;
};

/** One Scout's pending credit on an event nothing has approved. Three facts and the identity they belong to: the pool, the expected cash, the returns, the blockers to approval, and every other Scout's share stay behind the admin preview, so a pending figure on a participant screen cannot be used to reconstruct them. */
export type GqlParticipantPendingAllocation = {
  __typename?: 'ParticipantPendingAllocation';
  /** The Scout Campaign that would be credited. */
  campaignId: Scalars['ID']['output'];
  /** When this picture was computed; pending is never stored, so it is always this read's own moment. */
  computedAt: Scalars['AWSDateTime']['output'];
  /** The event version this picture was computed against. */
  eventVersion: Scalars['Int']['output'];
  /** The computed share — base plus any rounding draft — approved by nothing. */
  pendingAmountCents: Scalars['Int']['output'];
  /** The Scout who would be credited. */
  profileId: Scalars['ID']['output'];
  /** The event whose credit is still pending. */
  showAndSellId: Scalars['ID']['output'];
  /** The Unit Campaign the event belongs to. */
  unitCampaignId: Scalars['ID']['output'];
};

/** Paginated ParticipantPendingAllocation collection. */
export type GqlParticipantPendingAllocationConnection = {
  __typename?: 'ParticipantPendingAllocationConnection';
  items: Array<GqlParticipantPendingAllocation>;
  pageInfo: GqlPageInfo;
};

/** One Scout's own credit, in the projection a participant may see: the amount, the minutes it was measured against, whether it still stands, and the event version it was approved against. There is deliberately no finalization identity, actor, cash, return, or buyer field anywhere on this type, and no way to name the version the row came from — answering what a Scout earned does not hand them the Unit's bookkeeping or another Scout's allocation. */
export type GqlParticipantSalesCredit = {
  __typename?: 'ParticipantSalesCredit';
  /** Confirmed minutes as the approval used them. */
  actualMinutes: Scalars['Int']['output'];
  /** The credit in whole cents. */
  amountCents: Scalars['Int']['output'];
  /** The Scout Campaign credited. */
  campaignId: Scalars['ID']['output'];
  /** APPROVED, or SUSPENDED by a reopen that has not been re-approved. */
  creditState: GqlParticipantCreditState;
  /** The event version this credit was approved against, so a screen reading an event that has since moved can say so. */
  eventVersion: Scalars['Int']['output'];
  /** The Scout credited. */
  profileId: Scalars['ID']['output'];
  /** The event that produced this credit. */
  showAndSellId: Scalars['ID']['output'];
  /** The Unit Campaign the credit belongs to. */
  unitCampaignId: Scalars['ID']['output'];
  /** When this credit last moved with its version. */
  updatedAt: Scalars['AWSDateTime']['output'];
};

/** Paginated ParticipantSalesCredit collection. */
export type GqlParticipantSalesCreditConnection = {
  __typename?: 'ParticipantSalesCreditConnection';
  items: Array<GqlParticipantSalesCredit>;
  pageInfo: GqlPageInfo;
};

/** One signup as the Scout who holds it sees it: which slot, whether it is still active, how much work was confirmed, and the signup version `cancelShowAndSellSignup` conditions on. The actor fields are administrative and appear on `ShowAndSellSignup` instead. */
export type GqlParticipantSignup = {
  __typename?: 'ParticipantSignup';
  /** Confirmed work minutes; 0 means the work is not confirmed yet. */
  actualMinutes: Scalars['Int']['output'];
  /** When the slot ends. */
  endAt: Scalars['AWSDateTime']['output'];
  /** The event signed up for. */
  showAndSellId: Scalars['ID']['output'];
  /** The signup version; the caller's own cancellation conditions on it. */
  signupVersion: Scalars['Int']['output'];
  /** The slot signed up for. */
  slotId: Scalars['ID']['output'];
  /** When the slot runs. */
  startAt: Scalars['AWSDateTime']['output'];
  /** ACTIVE or CANCELLED. */
  status: GqlSignupStatus;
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
  /** The product's unit price. */
  price: Scalars['Float']['output'];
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
  /** The product's unit price. */
  price: Scalars['Float']['input'];
  /** The product's stable identifier. Preserved on update when present; generated on create or when omitted. */
  productId?: InputMaybe<Scalars['ID']['input']>;
  /** The product's display name. */
  productName: Scalars['String']['input'];
  /** The display order of the product within the catalog. */
  sortOrder: Scalars['Int']['input'];
};

/** One product and how many units of it it names. */
export type GqlProductQuantityInput = {
  /** The product. */
  productId: Scalars['ID']['input'];
  /** Positive number of units. */
  quantity: Scalars['Int']['input'];
};

/** One product's confirmed physical return at first finalization. Every OPEN allocation of the event must be answered; a variance needs a reason because it is a stock-only adjustment. */
export type GqlProductReturnInput = {
  /** The quantity actually handed back (0-1,000,000). */
  actualQty: Scalars['Int']['input'];
  /** The allocated product being counted. */
  productId: Scalars['ID']['input'];
  /** Why expected and actual differ; required exactly when they do. */
  reason?: InputMaybe<Scalars['String']['input']>;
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
  /** Must be true; the order is refused otherwise. */
  acknowledgementsAccepted: Scalars['Boolean']['input'];
  /** The buyer's address; all four fields are required when provided. Either phone or address is required. */
  address?: InputMaybe<GqlAddressInput>;
  /** The campaign's ID in bare (unprefixed) form. */
  campaignId: Scalars['ID']['input'];
  /** The buyer's email address. */
  email?: InputMaybe<Scalars['AWSEmail']['input']>;
  /** The buyer's first name (up to 100 characters). */
  firstName: Scalars['String']['input'];
  /** The buyer's last name (up to 100 characters). */
  lastName: Scalars['String']['input'];
  /** The line items to order (1-20 items, each with quantity 1-999). */
  lineItems: Array<GqlLineItemInput>;
  /** Free-text notes about the order (up to 500 characters). */
  notes?: InputMaybe<Scalars['String']['input']>;
  /** The payment method name; must be on the campaign's public allowlist. */
  paymentMethod: Scalars['String']['input'];
  /** The buyer's phone number (US 10-digit format). Either phone or address is required. */
  phone?: InputMaybe<Scalars['String']['input']>;
  /** The campaign's rotatable public share token. */
  token: Scalars['String']['input'];
};

/** A line item on the buyer's receipt: the product and price captured at order time. */
export type GqlPublicLineItem = {
  __typename?: 'PublicLineItem';
  /** The product's unit price captured from the catalog at order time. */
  pricePerUnit: Scalars['Float']['output'];
  /** The ID of the product. */
  productId: Scalars['ID']['output'];
  /** The product's display name as captured at order time. */
  productName: Scalars['String']['output'];
  /** The quantity ordered. */
  quantity: Scalars['Int']['output'];
  /** quantity times pricePerUnit. */
  subtotal: Scalars['Float']['output'];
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
  /** The buyer's receipt link as a site-relative path (/r/<campaignId>/<orderSuffix>/<receiptToken>): a resolver has no site origin, so the success screen resolves it against its own origin. The emailed copy is composed with an absolute origin. */
  receiptUrl?: Maybe<Scalars['String']['output']>;
  /** The order's total amount. */
  totalAmount: Scalars['Float']['output'];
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
  /** The order's total amount. */
  totalAmount: Scalars['Float']['output'];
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
  /** Lifetime count of public orders placed on this campaign, including orders that were later deleted; counts against the campaign's public order cap. */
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
  /** The product's unit price. */
  price: Scalars['Float']['output'];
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
  /** List all shared campaigns created by the given account (admin only). */
  adminGetUserSharedCampaigns: Array<GqlSharedCampaign>;
  /** List all Cognito users, merged with their stored Account data, with pagination (admin only). */
  adminListUsers: GqlAdminUserConnection;
  /** Search users by email, name, or accountId (admin only). */
  adminSearchUser: Array<GqlAdminUser>;
  /** One Unit Campaign's allocation rows, product then event: the interval each was decided on, and allocated/sold/released/remaining quantities with the row's version. Raw facts only — no assigned/unassigned/overage total is computed here, because the browser fetches every page and adds them up itself. Unit Admin for the campaign's Unit. */
  eventInventoryAllocations: GqlEventInventoryAllocationConnection;
  /** Find active shared campaigns that exactly match the given unit and season (unitType, unitNumber, city, state, campaignName, and campaignYear). Inactive shared campaigns are excluded. */
  findSharedCampaigns: Array<GqlSharedCampaign>;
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
  /** Fetch a single shared campaign by its bearer code. Returns null when the code is unknown or the shared campaign is inactive. */
  getSharedCampaign?: Maybe<GqlSharedCampaign>;
  /** One Unit Campaign's inventory movement history, newest first. Unit Admin for the parent Unit. */
  inventoryMovements: GqlInventoryMovementConnection;
  /** What a Unit Campaign holds per product, with the derived quantities computed server-side. Unit Admin for the parent Unit. */
  inventoryPositions: GqlInventoryPositionConnection;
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
  /** List the active shared campaigns the caller has created, most recent first. */
  listMySharedCampaigns: Array<GqlSharedCampaign>;
  /** List seller profiles that have been shared to the caller, each annotated with the caller's permissions. */
  listMyShares: Array<GqlSharedProfile>;
  /** List the orders in a campaign, with pagination. The caller must have read access to the campaign's profile. */
  listOrdersByCampaign: GqlOrderConnection;
  /** List the shares (access grants) on a profile. The caller must have write access to the profile. */
  listSharesByProfile: Array<GqlShare>;
  /** The payment methods available to the caller: the caller's stored custom methods plus the built-in "Cash" and "Check" methods, sorted by name. */
  myPaymentMethods: Array<GqlPaymentMethod>;
  /** One Scout's commitments across every Unit Campaign, soonest first, with no actor or account field. Profile READ/Owner/WRITE for that Scout; a Unit Admin must supply an authorized `unitId` and then sees only that Unit's commitments, so the endpoint is never a window onto another Unit's schedule. */
  myScoutCommitments: GqlParticipantCommitmentConnection;
  /** One Scout's own custody in one Unit Campaign. Profile Owner/WRITE/READ for that Scout, or Unit Admin for the parent Unit; never another Scout's rows. */
  myScoutCustody: Array<GqlScoutCustodyBalance>;
  /** Every Unit Campaign where this Scout has a custody record, including campaigns the Scout has since left. Profile Owner/WRITE/READ for that Scout; never another Scout's scopes, and no actor, quantity, or audit fields. */
  myScoutCustodyScopes: Array<GqlScoutCustodyScope>;
  /** The Units on which the caller holds a Unit Admin grant. No cross-Unit data. */
  myUnits: GqlUnitConnection;
  /** One Order's full fulfillment and reversal audit, oldest first, including who recorded each record and which inventory movement moved the stock. Unit Admin for the Order's immutable originating Unit; a participant reads the audit-free `Order.fulfillments` instead. */
  orderFulfillments: GqlOrderFulfillmentConnection;
  /** The payment methods stored for a profile's owner. The caller must have access to the profile; READ-only callers see the method names but not their QR codes (qrCodeUrl is null). */
  paymentMethodsForProfile: Array<GqlPaymentMethod>;
  /** Fetch the public order page's offer: seller, campaign, catalog products, and allowed payment methods. A campaign that never enabled public orders, is disabled, or carries a token mismatch all return the same NOT_FOUND, so probing cannot distinguish them. */
  publicGetOrderOffer: GqlPublicOrderOffer;
  /** Fetch the buyer's receipt for a public order. Served to an API-key caller; the receipt token in the URL is the authorization. An unknown campaign/suffix, an absent or mismatched token, and a token that does not match the order all return the same NOT_FOUND. */
  publicGetOrderReceipt: GqlPublicOrderReceiptLookup;
  /** This Scout Campaign's own credit in the participant projection: amount, minutes, whether it stands, and the event version it was approved against — with no finalization identity, actor, cash, return, or buyer fact on the surface, and no other Scout's rows for a participant caller. Profile READ/Owner/WRITE for the Scout; a Unit Admin must name the `unitCampaignId` it is reading for and receives only that scope. Credit from two Scout Campaigns stays two answers, and the current approved total for one scope is the scoped total record, never a rollup computed here. */
  scoutCampaignCreditAllocations: GqlParticipantSalesCreditConnection;
  /** One Scout Campaign's Order lines in the participant projection: the sale's own facts, with no customer name, phone, address, payment method, actor, or administrative audit field, and no server-computed summary. Profile READ/Owner/WRITE for the selling Scout answers only their own rows; a Unit Admin must supply an authorized `unitCampaignId` and receives only that scope, so the endpoint is never a window onto another Unit's sales or a buyer's contact detail. */
  scoutCampaignOrderLines: GqlParticipantOrderLineFactConnection;
  /** What the visible Scout is owed by events nothing has approved yet: pending amount, the event version it was computed against, and the moment it was computed — nothing else. Computed from the finalization preview on every call and stored nowhere, so approving a version retires the pending rows, reopening brings them back, and the approved credit itself is untouched in the other read. Same scope rules as `scoutCampaignCreditAllocations`; the event's pool, cash, returns, and other Scouts' shares never cross. */
  scoutCampaignPendingAllocations: GqlParticipantPendingAllocationConnection;
  /** What a Unit Campaign has out with its Scouts, per Scout and in aggregate. Unit Admin for the parent Unit. */
  scoutCustodyBalances: GqlScoutCustodyBalanceConnection;
  /** One event as its Unit Admin manages it: identity, immutable times, split and We Owe settings, allocations, slots, status, and the version the next write conditions on. Unit Admin for the event's Unit. */
  showAndSell: GqlShowAndSellAdmin;
  /** One finalization version's full record — pool, split, cash reconciliation, status, actor audit, and the version it replaced — or null when that id does not exist on this event. The heavy collections come from the paginated child reads below, so this detail never hides a size limit. Unit Admin for the event's Unit. */
  showAndSellFinalization?: Maybe<GqlShowAndSellFinalization>;
  /** One version's Scout credit: base share, Kernel rounding cents, total, minutes and the version-derived status — approved, suspended, or superseded exactly as the version stands, never re-derived from live rows. Refused for a finalization id that names nothing. The cursor is scoped to event and version. Unit Admin for the event's Unit. */
  showAndSellFinalizationCredits: GqlScoutSalesAllocationConnection;
  /** The whole pending finalization picture for one event, computed on every call and approved by none of them: one whole-event pool from active sales (a We Owe sale's total is already inside it), EQUAL or TIME_WORKED base shares from eligible confirmed work with the round-down residue reported as unassigned cents, the Kernel's rounding draft riding onto the participant rows, expected returns from the event's open allocations, expected cash classified by the snapshotted method code alone, and the named blockers that would stop approval. Nothing is persisted: no finalization, credit, total, or movement row, and the event version does not move. A FINALIZED event refuses — its credit is approved and final, and that answer is read from the finalization rows, not recomputed beside them; a cancelled event has no pool to split. Unit Admin for the event's Unit. */
  showAndSellFinalizationPreview: GqlFinalizationPreview;
  /** One version's return reconciliation per product: what was assigned, what was expected back, what came back, the variance, the net stock effect, and any linked stock-only adjustment with its reason. Refused for a finalization id that names nothing. The cursor is scoped to event and version. Unit Admin for the event's Unit. */
  showAndSellFinalizationReturnLines: GqlReturnReconciliationLineConnection;
  /** One version's frozen sales: buyer, lines, totals and payment snapshots exactly as the approval recorded them, after later corrections and voids moved the live rows. Refused for a finalization id that names nothing, so an empty page always means "this version held no such row". The cursor is scoped to event and version. Unit Admin for the event's Unit. */
  showAndSellFinalizationSaleSnapshots: GqlFinalizationSaleSnapshotConnection;
  /** One version's frozen per-slot work: participant, slot, campaign, confirmed minutes and the signup version copied — the minutes as the approval saw them, immune to later corrections. Refused for a finalization id that names nothing. The cursor is scoped to event and version. Unit Admin for the event's Unit. */
  showAndSellFinalizationWorkSnapshots: GqlFinalizationWorkSnapshotConnection;
  /** One event's finalization history, oldest version first: every APPROVED, SUSPENDED and SUPERSEDED version with its number, approval time, and the version it replaced. Versions are appended, never replaced, which is what lets a historical report name the version it was assembled from. An event never finalized answers an empty page. The cursor is scoped to the event. Unit Admin for the event's Unit. */
  showAndSellFinalizations: GqlShowAndSellFinalizationSummaryConnection;
  /** One event's participant view for one Scout: the slots and that Scout's commitments. Profile Owner/WRITE or READ for that Scout, or a Unit Admin for the event's Unit. An unjoined Scout, another Unit's event, or a Scout the caller cannot read returns `NOT_FOUND`, and no administrative field is present. */
  showAndSellOpportunity: GqlShowAndSellOpportunity;
  /** An event's sales, raw and paginated: every buyer, line and payment detail an administrative screen needs, with the sale revision an optimistic-concurrency write conditions on. Unit Admin for the event's Unit; contains buyer/payment snapshots, never a participant projection. */
  showAndSellSales: GqlShowAndSellSaleConnection;
  /** The authorized facts one browser needs to generate a slot's calendar invite itself: identity, location, IANA timezone, and UTC times. Data only — no server generates, stores, or emails a file, and the READ-only collaborator's read surface stops short of it. Unit Admin, or Profile Owner/WRITE for that exact Scout. */
  showAndSellSignupCalendarData: GqlCalendarInviteData;
  /** An event's signups with the full actor and confirmation audit: who placed each, who confirmed the work, and the version each cancellation or confirmation conditions on. Unit Admin for the event's Unit. */
  showAndSellSignups: GqlShowAndSellSignupConnection;
  /** A Unit Campaign's events, soonest first, with optional state and date-window filters. Unit Admin for the campaign's Unit. */
  showAndSells: GqlShowAndSellAdminConnection;
  /** The unit's settings and admin count. Unit Admin for that Unit. */
  unit?: Maybe<GqlUnit>;
  /** The unit's admin grants; account email/name limited to administration needs. Unit Admin. */
  unitAdmins: GqlUnitAccessGrantConnection;
  /** The campaign's join code and settings. Unit Admin for the parent Unit. */
  unitCampaign?: Maybe<GqlUnitCampaignAdmin>;
  /** The campaign's catalog and product inputs for browser sales sheets. Unit Admin for the parent Unit. */
  unitCampaignCatalog?: Maybe<GqlUnitCampaignCatalog>;
  /** Every credit row this Unit Campaign's finalizations approved, raw and paginated: finalization, event, Scout, base share, Kernel rounding, total, minutes, status, and the version chain each row belongs to. No seller summary and no per-Scout total is computed here — the browser composes those over exactly these rows, so a report and this screen cannot drift apart by deriving the same number twice. A Scout's not-yet-approved share is never mixed in: pending comes from `showAndSellFinalizationPreview`, never from an approved history. Filters are optional and each is part of the cursor scope. Unit Admin for the campaign's Unit. */
  unitCampaignCreditAllocations: GqlScoutSalesAllocationConnection;
  /** The exact catalog and authoritative Unit defaults a caller holding Owner or WRITE on profileId needs to create a Scout Campaign that joins this code. Not a bare-code preview. */
  unitCampaignJoinContext: GqlUnitCampaignJoinContext;
  /** The member-safe preview of a campaign from its join code; any authenticated account. No inventory, roster, or grant data. */
  unitCampaignJoinInfo?: Maybe<GqlUnitCampaignJoinPreview>;
  /** The events one Unit Campaign is offering to the caller's own Scouts, soonest first, with the slots, the room left in them, and each Scout's signups. Profile Owner/WRITE or READ for a joined Scout; a Scout removed from the roster keeps visibility of what they already took part in and gains no new opportunity. No stock, sale, buyer, cash, or actor field is on this surface, and a Unit Admin uses `showAndSells` instead. */
  unitCampaignOpportunities: GqlShowAndSellOpportunityConnection;
  /** Every Order line this Unit Campaign holds, one row per line, newest first, with the customer contact, payment detail, and origin scope the Seller Report and Order Details screens show. Raw facts only — no per-seller, per-Scout, or per-campaign total is computed here, because the browser fetches every page and adds them up itself. Orders another Unit took under the same Scout Campaign are not answered here, and neither is an independent sale that carries no Unit scope. Unit Admin for the campaign's Unit. */
  unitCampaignOrderLines: GqlAdminOrderLineFactConnection;
  /** What each Scout is owed by this Unit Campaign's events that nothing has approved yet: pending amount, the event version it was computed against, and the moment it was computed. Computed from each open event's finalization preview once per cursor walk and served from a short-lived snapshot across its pages, so approving a version retires the pending rows, reopening brings them back, and approved credit stays in `unitCampaignCreditAllocations`. Unit Admin for the campaign's Unit. */
  unitCampaignPendingAllocations: GqlParticipantPendingAllocationConnection;
  /** A Unit Campaign's roster, including removed history. Unit Admin for the parent Unit. */
  unitCampaignRoster: GqlUnitCampaignMembershipConnection;
  /** The Unit Campaign's display name for a caller with Unit Admin on its Unit, or Profile READ access to `profileId` that is linked to this Unit Campaign (membership, custody, or an eligible Scout); NOT_FOUND otherwise. */
  unitCampaignScopeName: Scalars['String']['output'];
  /** A Unit's campaigns. Unit Admin for the parent Unit. */
  unitCampaigns: GqlUnitCampaignConnection;
  /** The unit's active, unused invites; the code is returned only for them. Unit Admin. */
  unitInvites: GqlUnitInviteConnection;
  /** A short-lived pre-signed GET for one payment method's QR image, for browser embedding. Unit Admin only. */
  unitPaymentMethodQrDownloadUrl: GqlUnitPaymentMethodQrDownload;
  /** The Unit's payment methods: computed built-in Cash/Check/Other first, then custom methods. Unit Admin; at most 50 active custom methods. */
  unitPaymentMethods: Array<GqlUnitPaymentMethod>;
  /** The individual Orders one Scout Campaign holds for this Unit Campaign, newest first, in the projection a fulfillment write needs: origin scope, the stable line identity, each line's fulfilled quantity, and the version the next fulfillment conditions on. Unit Admin for the Unit Campaign, which is the Order's immutable origin; Orders another Unit took under the same Scout Campaign are not answered here, and no customer contact detail is. */
  unitScoutCampaignOrders: GqlUnitOrderConnection;
  /** One We Owe obligation with its full fulfillment history: the quantities each source covered, the inventory movement a Unit stock fulfillment consumed, and the versions a follow-up write conditions on. `NOT_FOUND` for another Unit's obligation or an unknown id. Unit Admin only. */
  weOweObligation: GqlWeOweObligationDetail;
  /** One Unit Campaign's We Owe obligations, open obligations first then newest first: filter by event, product, or state. `status` filters by `OPEN` or `CLOSED`. Obligations have no due date, aging, or assignee fields to filter on. Buyer-name filters match the snapshot the obligation carries, exactly or by prefix. Unit Admin only. */
  weOweObligations: GqlWeOweObligationConnection;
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
export type GqlQuery_AdminGetUserSharedCampaignsArgs = {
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
export type GqlQuery_EventInventoryAllocationsArgs = {
  page?: InputMaybe<GqlPageInput>;
  productId?: InputMaybe<Scalars['ID']['input']>;
  showAndSellId?: InputMaybe<Scalars['ID']['input']>;
  status?: InputMaybe<GqlAllocationStatus>;
  unitCampaignId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_FindSharedCampaignsArgs = {
  campaignName: Scalars['String']['input'];
  campaignYear: Scalars['Int']['input'];
  city: Scalars['String']['input'];
  state: Scalars['String']['input'];
  unitNumber: Scalars['Int']['input'];
  unitType: Scalars['String']['input'];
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
export type GqlQuery_GetSharedCampaignArgs = {
  sharedCampaignCode: Scalars['String']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_InventoryMovementsArgs = {
  dateRange?: InputMaybe<GqlDateRangeFilter>;
  movementType?: InputMaybe<GqlInventoryMovementType>;
  page?: InputMaybe<GqlPageInput>;
  productId?: InputMaybe<Scalars['ID']['input']>;
  profileId?: InputMaybe<Scalars['ID']['input']>;
  showAndSellId?: InputMaybe<Scalars['ID']['input']>;
  unitCampaignId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_InventoryPositionsArgs = {
  page?: InputMaybe<GqlPageInput>;
  productIds?: InputMaybe<Array<Scalars['ID']['input']>>;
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
export type GqlQuery_MyScoutCommitmentsArgs = {
  includeCancelled?: InputMaybe<Scalars['Boolean']['input']>;
  page?: InputMaybe<GqlPageInput>;
  profileId: Scalars['ID']['input'];
  unitId?: InputMaybe<Scalars['ID']['input']>;
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_MyScoutCustodyArgs = {
  profileId: Scalars['ID']['input'];
  unitCampaignId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_MyScoutCustodyScopesArgs = {
  profileId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_MyUnitsArgs = {
  page?: InputMaybe<GqlPageInput>;
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_OrderFulfillmentsArgs = {
  orderId: Scalars['ID']['input'];
  page?: InputMaybe<GqlPageInput>;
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
export type GqlQuery_ScoutCampaignCreditAllocationsArgs = {
  campaignId: Scalars['ID']['input'];
  creditState?: InputMaybe<GqlParticipantCreditState>;
  page?: InputMaybe<GqlPageInput>;
  unitCampaignId?: InputMaybe<Scalars['ID']['input']>;
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ScoutCampaignOrderLinesArgs = {
  campaignId: Scalars['ID']['input'];
  dateRange?: InputMaybe<GqlDateRangeFilter>;
  fulfilled?: InputMaybe<Scalars['Boolean']['input']>;
  page?: InputMaybe<GqlPageInput>;
  productId?: InputMaybe<Scalars['ID']['input']>;
  unitCampaignId?: InputMaybe<Scalars['ID']['input']>;
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ScoutCampaignPendingAllocationsArgs = {
  campaignId: Scalars['ID']['input'];
  page?: InputMaybe<GqlPageInput>;
  unitCampaignId?: InputMaybe<Scalars['ID']['input']>;
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ScoutCustodyBalancesArgs = {
  page?: InputMaybe<GqlPageInput>;
  productId?: InputMaybe<Scalars['ID']['input']>;
  profileId?: InputMaybe<Scalars['ID']['input']>;
  unitCampaignId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ShowAndSellArgs = {
  showAndSellId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ShowAndSellFinalizationArgs = {
  finalizationId: Scalars['ID']['input'];
  showAndSellId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ShowAndSellFinalizationCreditsArgs = {
  finalizationId: Scalars['ID']['input'];
  page?: InputMaybe<GqlPageInput>;
  showAndSellId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ShowAndSellFinalizationPreviewArgs = {
  showAndSellId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ShowAndSellFinalizationReturnLinesArgs = {
  finalizationId: Scalars['ID']['input'];
  page?: InputMaybe<GqlPageInput>;
  showAndSellId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ShowAndSellFinalizationSaleSnapshotsArgs = {
  finalizationId: Scalars['ID']['input'];
  page?: InputMaybe<GqlPageInput>;
  showAndSellId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ShowAndSellFinalizationWorkSnapshotsArgs = {
  finalizationId: Scalars['ID']['input'];
  page?: InputMaybe<GqlPageInput>;
  showAndSellId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ShowAndSellFinalizationsArgs = {
  page?: InputMaybe<GqlPageInput>;
  showAndSellId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ShowAndSellOpportunityArgs = {
  profileId: Scalars['ID']['input'];
  showAndSellId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ShowAndSellSalesArgs = {
  page?: InputMaybe<GqlPageInput>;
  showAndSellId: Scalars['ID']['input'];
  status?: InputMaybe<GqlSaleStatus>;
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ShowAndSellSignupCalendarDataArgs = {
  profileId: Scalars['ID']['input'];
  showAndSellId: Scalars['ID']['input'];
  slotId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ShowAndSellSignupsArgs = {
  page?: InputMaybe<GqlPageInput>;
  showAndSellId: Scalars['ID']['input'];
  status?: InputMaybe<GqlSignupStatus>;
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_ShowAndSellsArgs = {
  dateRange?: InputMaybe<GqlDateRangeFilter>;
  page?: InputMaybe<GqlPageInput>;
  status?: InputMaybe<GqlShowAndSellStatus>;
  unitCampaignId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitArgs = {
  unitId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitAdminsArgs = {
  page?: InputMaybe<GqlPageInput>;
  unitId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitCampaignArgs = {
  unitCampaignId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitCampaignCatalogArgs = {
  unitCampaignId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitCampaignCreditAllocationsArgs = {
  campaignId?: InputMaybe<Scalars['ID']['input']>;
  page?: InputMaybe<GqlPageInput>;
  profileId?: InputMaybe<Scalars['ID']['input']>;
  showAndSellId?: InputMaybe<Scalars['ID']['input']>;
  status?: InputMaybe<GqlAllocationCreditStatus>;
  unitCampaignId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitCampaignJoinContextArgs = {
  joinCode: Scalars['String']['input'];
  profileId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitCampaignJoinInfoArgs = {
  joinCode: Scalars['String']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitCampaignOpportunitiesArgs = {
  includePast?: InputMaybe<Scalars['Boolean']['input']>;
  page?: InputMaybe<GqlPageInput>;
  unitCampaignId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitCampaignOrderLinesArgs = {
  campaignId?: InputMaybe<Scalars['ID']['input']>;
  dateRange?: InputMaybe<GqlDateRangeFilter>;
  fulfilled?: InputMaybe<Scalars['Boolean']['input']>;
  page?: InputMaybe<GqlPageInput>;
  productId?: InputMaybe<Scalars['ID']['input']>;
  profileId?: InputMaybe<Scalars['ID']['input']>;
  unitCampaignId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitCampaignPendingAllocationsArgs = {
  page?: InputMaybe<GqlPageInput>;
  unitCampaignId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitCampaignRosterArgs = {
  page?: InputMaybe<GqlPageInput>;
  status?: InputMaybe<GqlMembershipStatus>;
  unitCampaignId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitCampaignScopeNameArgs = {
  profileId: Scalars['ID']['input'];
  unitCampaignId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitCampaignsArgs = {
  isActive?: InputMaybe<Scalars['Boolean']['input']>;
  page?: InputMaybe<GqlPageInput>;
  unitId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitInvitesArgs = {
  page?: InputMaybe<GqlPageInput>;
  unitId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitPaymentMethodQrDownloadUrlArgs = {
  paymentMethodId: Scalars['ID']['input'];
  unitId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitPaymentMethodsArgs = {
  includeInactive?: InputMaybe<Scalars['Boolean']['input']>;
  unitId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_UnitScoutCampaignOrdersArgs = {
  campaignId: Scalars['ID']['input'];
  page?: InputMaybe<GqlPageInput>;
  unitCampaignId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_WeOweObligationArgs = {
  weOweId: Scalars['ID']['input'];
};

/** The root query object for the KernelWorx API. */
export type GqlQuery_WeOweObligationsArgs = {
  buyerName?: InputMaybe<Scalars['String']['input']>;
  buyerNamePrefix?: InputMaybe<Scalars['String']['input']>;
  page?: InputMaybe<GqlPageInput>;
  productId?: InputMaybe<Scalars['ID']['input']>;
  showAndSellId?: InputMaybe<Scalars['ID']['input']>;
  status?: InputMaybe<GqlWeOweStatus>;
  unitCampaignId: Scalars['ID']['input'];
};

/** Input for recordInventoryReceipt. Stock only: no Order, payment, credit, or We Owe effect. */
export type GqlRecordInventoryReceiptInput = {
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** Business moment the stock arrived; defaults to now. */
  occurredAt?: InputMaybe<Scalars['AWSDateTime']['input']>;
  /** The catalog product received; must be a product of this campaign's catalog. */
  productId: Scalars['ID']['input'];
  /** Positive number of units received. */
  quantity: Scalars['Int']['input'];
  /** The Unit Campaign receiving the stock. */
  unitCampaignId: Scalars['ID']['input'];
};

/** Input for redeemProfileInvite. Redeems an invite code to gain access to a profile. */
export type GqlRedeemProfileInviteInput = {
  /** The invite code to redeem. */
  inviteCode: Scalars['ID']['input'];
};

/** Input for redeemUnitInvite. Redeems a single-use, unexpired invite to grant Unit Admin. */
export type GqlRedeemUnitInviteInput = {
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The invite code to redeem. */
  inviteCode: Scalars['String']['input'];
};

/** Input for removeUnitCampaignMembership. Sets the roster status to REMOVED; blocks new signups only. */
export type GqlRemoveUnitCampaignMembershipInput = {
  /** The Scout Campaign to remove from the roster. */
  campaignId: Scalars['ID']['input'];
  /** The ScoutCampaignMembershipGuard version the caller last read (optimistic concurrency). */
  guardVersion: GqlVersionedInput;
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The membership version the caller last read (optimistic concurrency). */
  membershipVersion: GqlVersionedInput;
  /** The Unit Campaign the membership is on. */
  unitCampaignId: Scalars['ID']['input'];
};

/** Input for reopenShowAndSell. A finalized event can be corrected only after saying why; the reason is kept on the suspended version forever. */
export type GqlReopenShowAndSellInput = {
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** Why the approved version is being set aside; preserved on that version. */
  reason: Scalars['String']['input'];
  /** The finalized event being reopened. */
  showAndSellId: Scalars['ID']['input'];
  /** The event version the caller last read (optimistic concurrency). */
  version: GqlVersionedInput;
};

/** The reopened event, the version it suspended, and that version's now-suspended Scout credits. Returned stock, sales, work and obligations are untouched. */
export type GqlReopenShowAndSellResult = {
  __typename?: 'ReopenShowAndSellResult';
  /** The event as it now stands: REOPENED with its approved pointer cleared and its history pointer retained. */
  event: GqlShowAndSellAdmin;
  /** The suspended version, carrying the reopen actor, instant and reason. */
  finalization: GqlShowAndSellFinalization;
  /** The suspended Scout allocations of that version; no longer part of approved totals. */
  scoutAllocations: Array<GqlScoutSalesAllocation>;
};

/** Input for requestUnitPaymentMethodQrUpload. Reuses the existing QR validation: PNG/JPEG/WebP, 5 MB maximum. */
export type GqlRequestUnitPaymentMethodQrUploadInput = {
  /** The image content type the browser uploads: image/png, image/jpeg, or image/webp. */
  contentType: Scalars['String']['input'];
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The method's stable paymentMethodId (built-in IDs have no QR image). */
  paymentMethodId: Scalars['ID']['input'];
  /** Lowercase hex SHA-256 of the exact bytes being uploaded; the object name commits to it and confirm proves the object matches it. */
  sha256: Scalars['String']['input'];
  /** The owning Unit. */
  unitId: Scalars['ID']['input'];
};

/** One product's return reconciliation on a finalization version: expected from the assignment and sales, actual as the Kernel confirmed, and the derived variance and net stock effect — with the stock-only adjustment linked whenever the variance changed stock. */
export type GqlReturnReconciliationLine = {
  __typename?: 'ReturnReconciliationLine';
  /** What actually came back, confirmed at approval. */
  actualQty: Scalars['Int']['output'];
  /** Quantity assigned to the event. */
  allocatedQty: Scalars['Int']['output'];
  /** What the arithmetic expected back. */
  expectedQty: Scalars['Int']['output'];
  /** The finalization version holding this line. */
  finalizationId: Scalars['ID']['output'];
  /** actualQty minus allocatedQty: the version's effect on Unit stock. */
  netStockEffectQty: Scalars['Int']['output'];
  /** The product returned. */
  productId: Scalars['ID']['output'];
  /** The Kernel's reason for a variance; null when there is none to explain. */
  reason?: Maybe<Scalars['String']['output']>;
  /** The stock-only adjustment linked when the variance moved stock; null when it did not. */
  reconciliationMovementId?: Maybe<Scalars['ID']['output']>;
  /** actualQty minus expectedQty. */
  varianceQty: Scalars['Int']['output'];
};

/** Paginated ReturnReconciliationLine collection. */
export type GqlReturnReconciliationLineConnection = {
  __typename?: 'ReturnReconciliationLineConnection';
  items: Array<GqlReturnReconciliationLine>;
  pageInfo: GqlPageInfo;
};

/** Input for returnStockFromScout. One atomic batch: every product returns or none does. */
export type GqlReturnStockFromScoutInput = {
  /** The Scout Campaign the custody was issued under; must match the custody rows. */
  campaignId: Scalars['ID']['input'];
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** Non-empty, at most one entry per product; the batch must fit the 90-action write plan. */
  items: Array<GqlProductQuantityInput>;
  /** Business moment of the return; defaults to now. */
  occurredAt?: InputMaybe<Scalars['AWSDateTime']['input']>;
  /** The Scout returning the stock. A removed Scout's Stock with Scouts balance still returns. */
  profileId: Scalars['ID']['input'];
  /** The Unit Campaign taking the stock back. */
  unitCampaignId: Scalars['ID']['input'];
};

/** What one return batch produced, in the order the request named its products. */
export type GqlReturnStockFromScoutPayload = {
  __typename?: 'ReturnStockFromScoutPayload';
  /** Each returned product's custody row for that Scout. */
  custodyBalances: Array<GqlScoutCustodyBalance>;
  /** Each returned product's position, with Unit stock back up. */
  inventoryPositions: Array<GqlInventoryPosition>;
};

/** Input for reverseIndividualOrderFulfillment. Undoes one fulfillment and returns only the stock source it took. */
export type GqlReverseIndividualOrderFulfillmentInput = {
  /** The FULFILL record to reverse. A REVERSAL cannot be reversed. */
  fulfillmentId: Scalars['ID']['input'];
  /** The Order.fulfillmentVersion this caller read. */
  fulfillmentVersion: GqlVersionedInput;
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The Order the fulfillment belongs to. */
  orderId: Scalars['ID']['input'];
};

/** What one reversal produced. `inventoryPosition` is absent exactly when the reversed source moved no Unit stock. */
export type GqlReverseIndividualOrderFulfillmentPayload = {
  __typename?: 'ReverseIndividualOrderFulfillmentPayload';
  /** The product's stock position, present only when the reversed source was KERNEL_STOCK. */
  inventoryPosition?: Maybe<GqlInventoryPosition>;
  /** The Order after the reversal as the allowlisted `UnitOrder` projection, with the line's fulfilledQuantity back down and fulfillmentVersion moved. Carries no customer contact, payment, total, status, or note fields. */
  order: GqlUnitOrder;
  /** The append-only REVERSAL record this request wrote, linked to the fulfillment it undoes. */
  reversal: GqlOrderFulfillment;
};

/** Input for revokeShare. Removes a share's access to a profile (owner only). */
export type GqlRevokeShareInput = {
  /** The ID of the profile the share is on. */
  profileId: Scalars['ID']['input'];
  /** The ID of the account whose access should be revoked. */
  targetAccountId: Scalars['ID']['input'];
};

/** Input for revokeUnitAccessGrant. Revokes a Unit Admin grant; the last grant returns CONFLICT. */
export type GqlRevokeUnitAccessGrantInput = {
  /** The account whose grant is revoked. */
  accountId: Scalars['ID']['input'];
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The Unit the grant is on. */
  unitId: Scalars['ID']['input'];
  /** The Unit version the caller last read (optimistic concurrency). */
  version: GqlVersionedInput;
};

/** Input for revokeUnitInvite. Revokes an unused invite. */
export type GqlRevokeUnitInviteInput = {
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The invite code to revoke. */
  inviteCode: Scalars['String']['input'];
  /** The Unit the invite belongs to. */
  unitId: Scalars['ID']['input'];
};

/** One participant's share of the leftover cents in the Kernel's rounding draft. */
export type GqlRoundingDraftAssignmentInput = {
  /** Whole cents assigned to this participant; never negative. */
  cents: Scalars['Int']['input'];
  /** The eligible confirmed participant receiving these cents. */
  profileId: Scalars['ID']['input'];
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

/** How one sale was paid, snapshotted at entry. Exactly one method per sale: a split is recorded as Other with an explanation, because two methods on one sale would leave the cash drawer with no single answer. */
export type GqlSalePaymentSnapshot = {
  __typename?: 'SalePaymentSnapshot';
  /** The method's display name as this Unit named it at entry; a later rename does not reach this sale. */
  displayName: Scalars['String']['output'];
  /** `CASH`, `CHECK`, `OTHER`, or `CUSTOM:<paymentMethodId>`; the only thing that decides whether this sale counts as expected cash. */
  methodCode: Scalars['String']['output'];
  /** Required exactly for `OTHER`: what the unusual payment actually was. */
  otherDetails?: Maybe<Scalars['String']['output']>;
};

/** Lifecycle state of a pooled Show & Sell sale. */
export type GqlSaleStatus =
  /** Active sale counted in the event pool. */
  | 'ACTIVE'
  /** Voided sale kept as history. */
  | 'VOIDED';

/** Stock with Scouts for one Scout and one product in one Unit Campaign: unsold unit-owned stock issued for individual sales. Stock with Scouts is not sellable Unit stock until it is returned or consumed by a sale; it still counts in total unit-owned stock. */
export type GqlScoutCustodyBalance = {
  __typename?: 'ScoutCustodyBalance';
  /** The Scout Campaign used for this Scout's individual sales. */
  campaignId: Scalars['ID']['output'];
  /** When the custody row was created. */
  createdAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** The product the Scout holds. */
  productId: Scalars['ID']['output'];
  /** The Scout holding the stock. */
  profileId: Scalars['ID']['output'];
  /** The Unit Campaign the custody belongs to. */
  unitCampaignId: Scalars['ID']['output'];
  /** When the custody row was last written. */
  updatedAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** Custody version, incremented by every issue, sale, and return on this row. */
  version: Scalars['Int']['output'];
  /** Unsold units belonging to the Unit with this Scout; never negative. */
  withScoutQty: Scalars['Int']['output'];
};

/** A page of Stock with Scouts balances, ordered by product then Scout. Carries the aggregate the inventory board needs alongside the per-Scout rows. */
export type GqlScoutCustodyBalanceConnection = {
  __typename?: 'ScoutCustodyBalanceConnection';
  /** The custody rows on this page. */
  items: Array<GqlScoutCustodyBalance>;
  /** Cursor state for this page. */
  pageInfo: GqlPageInfo;
  /** Total Stock with Scouts quantity across the whole filtered set, not just this page. */
  totalWithScoutQty: Scalars['Int']['output'];
};

/** One Unit Campaign where a Scout has or had stock issued, independent of sales or credit activity. */
export type GqlScoutCustodyScope = {
  __typename?: 'ScoutCustodyScope';
  /** The Scout Campaign used when the stock was issued. */
  campaignId: Scalars['ID']['output'];
  /** The Scout holding the stock. */
  profileId: Scalars['ID']['output'];
  /** The Unit Campaign the custody belongs to. */
  unitCampaignId: Scalars['ID']['output'];
};

/** One Scout's credit under one finalization version. The status is the version's: an approved version's credit is APPROVED, and a reopen suspends it as a unit — never a third, torn state. ``amountCents`` is always base plus rounding; the row carries its scope so a report never joins back to the version to know which Unit Campaign owns it. */
export type GqlScoutSalesAllocation = {
  __typename?: 'ScoutSalesAllocation';
  /** Confirmed minutes as the approval copied them. */
  actualMinutes: Scalars['Int']['output'];
  /** Stable id of this credit row. */
  allocationId: Scalars['ID']['output'];
  /** baseAmountCents plus roundingCreditCents. */
  amountCents: Scalars['Int']['output'];
  /** The round-down base share of the whole-event pool. */
  baseAmountCents: Scalars['Int']['output'];
  /** The Scout Campaign credited. */
  campaignId: Scalars['ID']['output'];
  /** When the credit was approved. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** The finalization version that approved this credit. */
  finalizationId: Scalars['ID']['output'];
  /** The Scout credited. */
  profileId: Scalars['ID']['output'];
  /** The Kernel-assigned rounding cents. */
  roundingCreditCents: Scalars['Int']['output'];
  /** The event finalized. */
  showAndSellId: Scalars['ID']['output'];
  /** APPROVED, SUSPENDED or SUPERSEDED — moves exactly as the version moves. */
  status: GqlAllocationCreditStatus;
  /** The Unit Campaign the credit belongs to. */
  unitCampaignId: Scalars['ID']['output'];
  /** When the credit last moved with its version. */
  updatedAt: Scalars['AWSDateTime']['output'];
  /** Which approval of this event produced the version: 1, 2, 3 ... A credit row names its version by id; the number a report sorts and prints lives on the version itself. */
  versionNumber: Scalars['Int']['output'];
};

/** Paginated ScoutSalesAllocation collection. */
export type GqlScoutSalesAllocationConnection = {
  __typename?: 'ScoutSalesAllocationConnection';
  items: Array<GqlScoutSalesAllocation>;
  pageInfo: GqlPageInfo;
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

/** Input for setWeOweReservation. */
export type GqlSetWeOweReservationInput = {
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The reservation target: 0 through the remaining quantity, and no more than the campaign's unassigned stock. A target below the current reservation releases the excess back to sellable stock. */
  targetReservedQty: Scalars['Int']['input'];
  /** The obligation's version this caller read. */
  version: GqlVersionedInput;
  /** The obligation to reserve against. */
  weOweId: Scalars['ID']['input'];
};

/** What one reservation write did: the obligation as it stands and the product's stock position. */
export type GqlSetWeOweReservationPayload = {
  __typename?: 'SetWeOweReservationPayload';
  /** The product's position after the write: physical stock unchanged, sold-in-possession moved. */
  inventoryPosition: GqlInventoryPosition;
  /** The obligation after the write, with its reserved and uncovered quantities moved. */
  obligation: GqlWeOweObligation;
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

/**
 * A campaign shared by its creator so other scouts and units can clone it into their own campaigns.
 *
 * Looked up by its bearer `sharedCampaignCode` (getSharedCampaign) or by an exact unit-and-season match (findSharedCampaigns). Inactive shared campaigns resolve to null and are filtered out of lists.
 */
export type GqlSharedCampaign = {
  __typename?: 'SharedCampaign';
  /** The campaign's display name (for example "Fall" or "Spring"). */
  campaignName: Scalars['String']['output'];
  /** The campaign's year (for example 2024). */
  campaignYear: Scalars['Int']['output'];
  /** The catalog this shared campaign sells from; null if the catalog is soft-deleted or missing. */
  catalog?: Maybe<GqlCatalog>;
  /** The ID of the catalog this shared campaign sells from. */
  catalogId: Scalars['ID']['output'];
  /** The city, part of the unit's identity. */
  city: Scalars['String']['output'];
  /** When the shared campaign was created. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** The ID of the account that created this shared campaign. */
  createdBy: Scalars['ID']['output'];
  /** The display name of the creator. */
  createdByName: Scalars['String']['output'];
  /** A message from the creator to whoever uses the shared campaign. */
  creatorMessage?: Maybe<Scalars['String']['output']>;
  /** A description of the campaign. */
  description?: Maybe<Scalars['String']['output']>;
  /** The campaign's end date, if set. */
  endDate?: Maybe<Scalars['AWSDate']['output']>;
  /** Whether the shared campaign is active. Inactive shared campaigns are not returned by lookups or lists. */
  isActive: Scalars['Boolean']['output'];
  /** The shared campaign's code, the credential used to look up and redeem it. */
  sharedCampaignCode: Scalars['String']['output'];
  /** The campaign's start date, if set. */
  startDate?: Maybe<Scalars['AWSDate']['output']>;
  /** The state, part of the unit's identity. */
  state: Scalars['String']['output'];
  /** The scout unit number. */
  unitNumber: Scalars['Int']['output'];
  /** The scout unit type. */
  unitType: Scalars['String']['output'];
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

/** A Show & Sell event as its Unit Admin manages it: identity, the immutable interval, the split and We Owe settings, the products it has ever held, its allocations and slots, its finalization pointers, and the audit of who wrote what. */
export type GqlShowAndSellAdmin = {
  __typename?: 'ShowAndSellAdmin';
  /** Optional address. */
  address?: Maybe<Scalars['String']['output']>;
  /** This event's stock allocations, read authoritatively through `productIds` rather than through an index. */
  allocations: Array<GqlShowAndSellAllocation>;
  /** The approved credit version, or null while credit is pending or the event is reopened. */
  approvedFinalizationId?: Maybe<Scalars['ID']['output']>;
  /** The reason a Unit Admin gave when cancelling; null unless it was cancelled. */
  cancellationReason?: Maybe<Scalars['String']['output']>;
  /** When the event was cancelled; null unless it was. */
  cancelledAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** Account that cancelled the event; null unless it was cancelled. */
  cancelledByAccountId?: Maybe<Scalars['ID']['output']>;
  /** When the event was created. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** Account that created the event. */
  createdByAccountId: Scalars['ID']['output'];
  /** Event end; immutable, and always after startAt. */
  endAt: Scalars['AWSDateTime']['output'];
  /** The most recent finalization version, for history. */
  latestFinalizationId?: Maybe<Scalars['ID']['output']>;
  /** Required short name of where the event is. */
  locationName: Scalars['String']['output'];
  /** Number of this event's stock allocations currently in the OPEN state. */
  openAllocationCount: Scalars['Int']['output'];
  /** Every product this event has ever been allocated or sold, in the order they were added; no event-wide cap. */
  productIds: Array<Scalars['ID']['output']>;
  /** The event's stable ID; never derived from location or times. */
  showAndSellId: Scalars['ID']['output'];
  /** Number of working slots on this event. */
  slotCount: Scalars['Int']['output'];
  /** This event's working slots, soonest first. */
  slots: Array<GqlShowAndSellSlot>;
  /** How earnings split: the Unit default inherited at creation, or this event's override. */
  splitMethod: GqlSplitMethod;
  /** Event start; immutable after creation, so a wrong time is cancelled and recreated. */
  startAt: Scalars['AWSDateTime']['output'];
  /** Where the event stands, combining the calendar and any workflow state written for it. */
  status: GqlShowAndSellStatus;
  /** The Unit Campaign this event belongs to; the scope of its stock, roster, and credit. */
  unitCampaignId: Scalars['ID']['output'];
  /** The owning Unit, read off the event rather than claimed by the caller. */
  unitId: Scalars['ID']['output'];
  /** When the event was last written. */
  updatedAt: Scalars['AWSDateTime']['output'];
  /** Account that last wrote the event. */
  updatedByAccountId: Scalars['ID']['output'];
  /** Event version; every event-state write conditions on it, so a stale read cancels the write. */
  version: Scalars['Int']['output'];
  /** Whether We Owe may be offered at this event; off unless a Kernel turns it on. */
  weOweEnabled: Scalars['Boolean']['output'];
};

/** A page of a Unit Campaign's events. */
export type GqlShowAndSellAdminConnection = {
  __typename?: 'ShowAndSellAdminConnection';
  /** The events on this page, soonest first. */
  items: Array<GqlShowAndSellAdmin>;
  /** Cursor state for this page. */
  pageInfo: GqlPageInfo;
};

/** One event's reservation of one product: the quantities an admin sees, and the interval the overlap rule was decided on. `remainingQty` is stored rather than derived so no reader can compute a different answer than the write that maintained it. */
export type GqlShowAndSellAllocation = {
  __typename?: 'ShowAndSellAllocation';
  /** Quantity reserved to this event. */
  allocatedQty: Scalars['Int']['output'];
  /** When the allocation was created. */
  createdAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** The event's end, denormalized onto the allocation for authoritative overlap checks. */
  endAt: Scalars['AWSDateTime']['output'];
  /** The catalog product reserved. */
  productId: Scalars['ID']['output'];
  /** Quantity released back to the campaign by a cancellation or finalization. */
  releasedQty: Scalars['Int']['output'];
  /** Still unsold and unreleased. */
  remainingQty: Scalars['Int']['output'];
  /** The event holding the reservation. */
  showAndSellId: Scalars['ID']['output'];
  /** Quantity sold at this event. */
  soldQty: Scalars['Int']['output'];
  /** The event's start, denormalized onto the allocation for authoritative overlap checks. */
  startAt: Scalars['AWSDateTime']['output'];
  /** OPEN, RELEASED, or CANCELLED. */
  status: GqlAllocationStatus;
  /** The Unit Campaign whose stock is reserved. */
  unitCampaignId: Scalars['ID']['output'];
  /** When the allocation was last written. */
  updatedAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** Allocation version; every allocation write and the cancellation condition on it. */
  version: Scalars['Int']['output'];
};

/** The cash reconciliation as approved: every number derived from the two the Kernel typed, each nonzero difference carrying its explanation. */
export type GqlShowAndSellCashReconciliation = {
  __typename?: 'ShowAndSellCashReconciliation';
  /** The amount counted at the table. */
  actualCashCents: Scalars['Int']['output'];
  /** calculatedExpectedCents plus manualAdjustmentCents. */
  adjustedExpectedCents: Scalars['Int']['output'];
  /** Expected cash decided by the payment snapshots alone. */
  calculatedExpectedCents: Scalars['Int']['output'];
  /** actualCashCents minus adjustedExpectedCents. */
  discrepancyCents: Scalars['Int']['output'];
  /** Required exactly when the discrepancy is nonzero. */
  discrepancyExplanation?: Maybe<Scalars['String']['output']>;
  /** The Kernel's signed adjustment to that expectation. */
  manualAdjustmentCents: Scalars['Int']['output'];
  /** Required exactly when the adjustment is nonzero. */
  manualAdjustmentReason?: Maybe<Scalars['String']['output']>;
};

/** One line of a correction: the same three numbers, plus the stable line id when the line already exists. A line that names no id is supplemental, and a line the correction leaves out is voided. */
export type GqlShowAndSellCorrectionLineInput = {
  /** The line's whole immediate quantity after the correction, never an amount to add. */
  immediateQty: Scalars['Int']['input'];
  /** The line being corrected; omit for a new supplemental line. A line id from another sale is not found here. */
  lineItemId?: InputMaybe<Scalars['ID']['input']>;
  productId: Scalars['ID']['input'];
  /** The line's whole We Owe quantity after the correction; it may not fall below what that line has already fulfilled, nor above what was entered. */
  weOweQty: Scalars['Int']['input'];
};

/** One finalization version's full record. The audit fields answer their questions only once the version reached that state; the collections of rows the version froze come from the child reads, not from here. */
export type GqlShowAndSellFinalization = {
  __typename?: 'ShowAndSellFinalization';
  /** When it was approved. */
  approvedAt: Scalars['AWSDateTime']['output'];
  /** The Kernel who approved it. */
  approvedByAccountId: Scalars['ID']['output'];
  /** The cash reconciliation as approved. */
  cash: GqlShowAndSellCashReconciliation;
  /** Stable id of this finalization version. */
  finalizationId: Scalars['ID']['output'];
  /** The version this one replaced; null on a first approval. */
  previousFinalizationId?: Maybe<Scalars['ID']['output']>;
  /** The event this version finalizes. */
  showAndSellId: Scalars['ID']['output'];
  /** The event version the approval conditioned on. */
  sourceEventVersion: Scalars['Int']['output'];
  /** The split method the shares were computed under. */
  splitMethod: GqlSplitMethod;
  /** APPROVED, SUSPENDED or SUPERSEDED. */
  status: GqlFinalizationStatus;
  /** When this version was suspended; null until then. */
  suspendedAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** Who reopened the event and suspended this version; null until then. */
  suspendedByAccountId?: Maybe<Scalars['ID']['output']>;
  /** The reopen's reason, kept on the version forever; null until then. */
  suspensionReason?: Maybe<Scalars['String']['output']>;
  /** The Unit Campaign that owns the event. */
  unitCampaignId: Scalars['ID']['output'];
  /** One-based version number; re-finalization appends the next one. */
  versionNumber: Scalars['Int']['output'];
  /** The whole-event sales pool this version split. */
  wholePoolCents: Scalars['Int']['output'];
};

/** A finalization version as the discovery list shows it — enough to pick a version and follow the chain, and nothing heavier. */
export type GqlShowAndSellFinalizationSummary = {
  __typename?: 'ShowAndSellFinalizationSummary';
  /** When it was approved. */
  approvedAt: Scalars['AWSDateTime']['output'];
  /** Stable id of this finalization version. */
  finalizationId: Scalars['ID']['output'];
  /** The version this one replaced; null on a first approval. */
  previousFinalizationId?: Maybe<Scalars['ID']['output']>;
  /** APPROVED, SUSPENDED or SUPERSEDED. */
  status: GqlFinalizationStatus;
  /** One-based version number. */
  versionNumber: Scalars['Int']['output'];
};

/** Paginated ShowAndSellFinalizationSummary collection. */
export type GqlShowAndSellFinalizationSummaryConnection = {
  __typename?: 'ShowAndSellFinalizationSummaryConnection';
  items: Array<GqlShowAndSellFinalizationSummary>;
  pageInfo: GqlPageInfo;
};

/** One event as a Scout sees it: where and when it runs, whether We Owe is offered, how the pool splits, the slots with room left, and this Scout's own signups. It carries no inventory, sale, buyer, cash, finalization, actor, or tenancy field, and it hands the browser no stock number to do arithmetic against. */
export type GqlShowAndSellOpportunity = {
  __typename?: 'ShowAndSellOpportunity';
  /** Optional address. */
  address?: Maybe<Scalars['String']['output']>;
  /** Event end. */
  endAt: Scalars['AWSDateTime']['output'];
  /** The event version a signup or cancellation conditions on. */
  eventVersion: Scalars['Int']['output'];
  /** Required short name of where the event is. */
  locationName: Scalars['String']['output'];
  /** This Scout's signups for this event, cancelled ones included. */
  mySignups: Array<GqlParticipantSignup>;
  /** The event on offer. */
  showAndSellId: Scalars['ID']['output'];
  /** The event's slots, soonest first, with how many places each one still has. */
  slots: Array<GqlShowAndSellOpportunitySlot>;
  /** How earnings split among participants. */
  splitMethod: GqlSplitMethod;
  /** Event start. */
  startAt: Scalars['AWSDateTime']['output'];
  /** Where the event stands; an ended or cancelled event is history, not an offer. */
  status: GqlShowAndSellStatus;
  /** The Unit's IANA timezone, so the browser can render the interval in local time and build an ICS itself. */
  timezone: Scalars['String']['output'];
  /** Whether We Owe may be offered at this event. */
  weOweEnabled: Scalars['Boolean']['output'];
};

/** A page of the events one Unit Campaign is offering to one caller's Scouts. */
export type GqlShowAndSellOpportunityConnection = {
  __typename?: 'ShowAndSellOpportunityConnection';
  /** The opportunities on this page, soonest first. */
  items: Array<GqlShowAndSellOpportunity>;
  /** Cursor state for this page. */
  pageInfo: GqlPageInfo;
};

/** One slot a Scout can choose: when it runs, what it is called, how many places it has, and how many are left. `openCapacity` is computed server-side so the browser cannot do its own arithmetic against a capacity it hopes for. */
export type GqlShowAndSellOpportunitySlot = {
  __typename?: 'ShowAndSellOpportunitySlot';
  /** Maximum active signups (1-100). */
  capacity: Scalars['Int']['output'];
  /** Slot end. */
  endAt: Scalars['AWSDateTime']['output'];
  /** Display label; absent when the Kernel never named the slot. */
  label?: Maybe<Scalars['String']['output']>;
  /** Places still open, computed from the slot's own maintained counter. */
  openCapacity: Scalars['Int']['output'];
  /** The slot's stable ID. */
  slotId: Scalars['ID']['output'];
  /** Slot start. */
  startAt: Scalars['AWSDateTime']['output'];
};

/** One pooled sale of a Show & Sell event, at its current revision. Administrative only: buyer contact detail is never part of a participant-safe projection. */
export type GqlShowAndSellSale = {
  __typename?: 'ShowAndSellSale';
  buyerEmail?: Maybe<Scalars['String']['output']>;
  /** The buyer's name as the admin recorded it; required whenever any line creates We Owe, because an obligation has no Account, only a name. */
  buyerName?: Maybe<Scalars['String']['output']>;
  buyerPhone?: Maybe<Scalars['String']['output']>;
  createdAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** The account that entered the sale. */
  enteredByAccountId: Scalars['ID']['output'];
  /** What this sale adds to the cash drawer: its total exactly when `methodCode` is `CASH`, and nothing otherwise — never inferred from a display name or an Other note. */
  expectedCashCents: Scalars['Int']['output'];
  lineItems: Array<GqlShowAndSellSaleLine>;
  paymentMethodSnapshot: GqlSalePaymentSnapshot;
  /** This sale's revision counter, and its optimistic-concurrency token: `correctShowAndSellSale` and `voidShowAndSellSale` condition on it. */
  revision: Scalars['Int']['output'];
  /** When the sale actually happened, which may be earlier than when it was entered; always inside the event's immutable interval. */
  saleAt: Scalars['AWSDateTime']['output'];
  saleId: Scalars['ID']['output'];
  showAndSellId: Scalars['ID']['output'];
  /** `ACTIVE` or `VOIDED`. */
  status: GqlSaleStatus;
  /** The sum of the line subtotals, in cents. */
  totalCents: Scalars['Int']['output'];
  unitCampaignId: Scalars['ID']['output'];
  unitId: Scalars['ID']['output'];
  updatedAt?: Maybe<Scalars['AWSDateTime']['output']>;
  voidedAt?: Maybe<Scalars['AWSDateTime']['output']>;
  voidedByAccountId?: Maybe<Scalars['ID']['output']>;
};

/** A page of one event's sales, raw. */
export type GqlShowAndSellSaleConnection = {
  __typename?: 'ShowAndSellSaleConnection';
  /** The sale rows on this page, by sale time then sale id. */
  items: Array<GqlShowAndSellSale>;
  /** Cursor state for this page. */
  pageInfo: GqlPageInfo;
};

/** One line of a pooled sale, with the product's identity and price as this campaign's catalog carried them at the moment of the sale. A later rename or price change never reaches a sale that already happened. */
export type GqlShowAndSellSaleLine = {
  __typename?: 'ShowAndSellSaleLine';
  /** Items handed to the buyer at the table; this is the quantity that consumes the event's stock. */
  immediateQty: Scalars['Int']['output'];
  /** The line's stable identity, minted by the server at entry and kept across corrections; a correction addresses a line by it. */
  lineItemId: Scalars['ID']['output'];
  /** The catalog product sold. */
  productId: Scalars['ID']['output'];
  /** The product's display name as the campaign's catalog carried it at entry. */
  productNameSnapshot: Scalars['String']['output'];
  /** (immediateQty + weOweQty) * unitPriceCentsSnapshot, computed by the server. */
  subtotalCents: Scalars['Int']['output'];
  /** One item's price in cents as the catalog carried it at entry. */
  unitPriceCentsSnapshot: Scalars['Int']['output'];
  /** Items the Unit owes the buyer later; this quantity consumes no stock until it is reserved. */
  weOweQty: Scalars['Int']['output'];
};

/** One line as entered: the product and how much of it goes now versus on We Owe. Product name, unit price, subtotal and total are computed by the server from this campaign's catalog, so they are not inputs and cannot be offered. */
export type GqlShowAndSellSaleLineInput = {
  /** Items handed over at the table (>= 0); this is what consumes the event's stock. */
  immediateQty: Scalars['Int']['input'];
  /** A product of this campaign's catalog; any other id is refused and writes nothing. */
  productId: Scalars['ID']['input'];
  /** Items the Unit owes the buyer later (>= 0). immediateQty + weOweQty must be at least 1. */
  weOweQty: Scalars['Int']['input'];
};

/** What one sale write did. Every quantity is read back from the rows the write committed, so the answer is the same one a later read gives. */
export type GqlShowAndSellSalePayload = {
  __typename?: 'ShowAndSellSalePayload';
  /** The event's allocation rows for the products this sale touched; empty while the event is reopened, where no stock moved. */
  allocations: Array<GqlShowAndSellAllocation>;
  /** True when the event was reopened and only the draft sale was written: the stock effect belongs to re-finalization. */
  draftOnly: Scalars['Boolean']['output'];
  /** The event's version after this write, which is what makes an approved finalization stale. */
  eventVersion: Scalars['Int']['output'];
  /** Each touched product's position, with the stock this sale consumed or handed back; empty while the event is reopened. */
  inventoryPositions: Array<GqlInventoryPosition>;
  /** This sale's We Owe obligations after the write, including any an obligation-target correction closed. */
  obligations: Array<GqlWeOweObligation>;
  /** The whole revision this write replaced, exactly as it stood: the lines, total, buyer fields, payment snapshot and status the correction or void archived, plus who corrected them, when, and why. Null on a create, which had no previous revision — the prior revision is included on a correction. */
  priorRevision?: Maybe<GqlShowAndSellSaleRevision>;
  /** The sale as this write left it, at its new revision. */
  sale: GqlShowAndSellSale;
  /** One warning per product whose sale left this campaign's open allocations above sellable stock; empty when nothing is over-assigned. A sale is never clamped to fit, so this is how a table learns the pool it sold from is thinner than the allocations promise. */
  warnings: Array<GqlAllocationWarning>;
};

/** One whole previous revision of a sale, kept immutable by the correction that replaced it. It carries the line items, total, buyer fields, payment snapshot and sale time as they stood, plus who corrected them, when, and why. */
export type GqlShowAndSellSaleRevision = {
  __typename?: 'ShowAndSellSaleRevision';
  buyerEmail?: Maybe<Scalars['String']['output']>;
  buyerName?: Maybe<Scalars['String']['output']>;
  buyerPhone?: Maybe<Scalars['String']['output']>;
  correctedAt: Scalars['AWSDateTime']['output'];
  correctedByAccountId: Scalars['ID']['output'];
  enteredByAccountId: Scalars['ID']['output'];
  lineItems: Array<GqlShowAndSellSaleLine>;
  paymentMethodSnapshot: GqlSalePaymentSnapshot;
  reason: Scalars['String']['output'];
  /** The revision number this snapshot is. */
  revision: Scalars['Int']['output'];
  saleAt: Scalars['AWSDateTime']['output'];
  saleId: Scalars['ID']['output'];
  showAndSellId: Scalars['ID']['output'];
  /** The sale's status as this revision had it, so a void that is later corrected still reads as a void at the revision that was voided. */
  status: GqlSaleStatus;
  totalCents: Scalars['Int']['output'];
};

/** One Scout's signup for one slot, with its audit trail. The actor fields are why this type is administrative: a Scout sees `ParticipantSignup` instead. */
export type GqlShowAndSellSignup = {
  __typename?: 'ShowAndSellSignup';
  /** Confirmed work minutes; 0 until a Kernel confirms the work, and setting it back to 0 un-confirms it. */
  actualMinutes: Scalars['Int']['output'];
  /** The Scout's own Scout Campaign, kept for credit and Order identity. */
  campaignId: Scalars['ID']['output'];
  /** When the work was confirmed; null until it is. */
  confirmedAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** Account that confirmed the work; null until it is confirmed. */
  confirmedByAccountId?: Maybe<Scalars['ID']['output']>;
  /** When the signup was created. */
  createdAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** The Scout holding (or having held) the place. */
  profileId: Scalars['ID']['output'];
  /** The event signed up for. */
  showAndSellId: Scalars['ID']['output'];
  /** Account that placed the signup — the Scout's own WRITE Account or a Unit Admin. */
  signedUpByAccountId: Scalars['ID']['output'];
  /** The slot signed up for. */
  slotId: Scalars['ID']['output'];
  /** ACTIVE or CANCELLED. */
  status: GqlSignupStatus;
  /** The Unit Campaign whose roster and credit scope this signup belongs to. */
  unitCampaignId: Scalars['ID']['output'];
  /** When the signup was last written. */
  updatedAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** Signup version; work confirmation and cancellation condition on it. */
  version: Scalars['Int']['output'];
};

/** A page of an event's signups with their work and audit. */
export type GqlShowAndSellSignupConnection = {
  __typename?: 'ShowAndSellSignupConnection';
  /** The signup rows on this page, by slot then Scout. */
  items: Array<GqlShowAndSellSignup>;
  /** Cursor state for this page. */
  pageInfo: GqlPageInfo;
};

/** One working slot of an event: an arbitrary interval inside the event's immutable interval, a capacity, and the counter every signup write maintains transactionally. */
export type GqlShowAndSellSlot = {
  __typename?: 'ShowAndSellSlot';
  /** Active signups now holding a place in this slot. */
  activeSignupCount: Scalars['Int']['output'];
  /** Maximum active signups (1-100). */
  capacity: Scalars['Int']['output'];
  /** When the slot was created. */
  createdAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** Slot end; never after the event's endAt, and always after its own startAt. */
  endAt: Scalars['AWSDateTime']['output'];
  /** Display label; absent when the Kernel never named the slot. */
  label?: Maybe<Scalars['String']['output']>;
  /** The event this slot belongs to. */
  showAndSellId: Scalars['ID']['output'];
  /** The slot's stable ID. */
  slotId: Scalars['ID']['output'];
  /** Slot start; never before the event's startAt. */
  startAt: Scalars['AWSDateTime']['output'];
  /** When the slot was last written. */
  updatedAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** Slot version; signup, capacity and slot edits condition on it. */
  version: Scalars['Int']['output'];
};

/** Where a Show & Sell event stands: the three calendar states read from the immutable interval, and the three a workflow records. There is no rescheduled state, and an ended event is not a finalized one. */
export type GqlShowAndSellStatus =
  /** Between startAt and endAt. */
  | 'ACTIVE'
  /** Cancelled before startAt by a Unit Admin; terminal, with its reason and actor stored. */
  | 'CANCELLED'
  /** At or after endAt, awaiting finalization. */
  | 'ENDED'
  /** Credit approved against a finalization version. */
  | 'FINALIZED'
  /** A finalized version suspended for correction; approved credit cleared, history preserved. */
  | 'REOPENED'
  /** Before its startAt; cancellable by a Unit Admin. */
  | 'SCHEDULED';

/** The pending work picture after a confirmation batch, computed and never approved: the minutes Kernels have confirmed and the minimum finalization write set that picture implies. Approving credit is finalization's job, not this read's. */
export type GqlShowAndSellWorkPreview = {
  __typename?: 'ShowAndSellWorkPreview';
  /** Distinct Scouts behind those rows. */
  confirmedParticipants: Scalars['Int']['output'];
  /** Signup rows carrying confirmed work (actualMinutes > 0). */
  confirmedWorkRows: Scalars['Int']['output'];
  /** The event version this preview was computed against, moved by this batch. */
  eventVersion: Scalars['Int']['output'];
  /** The actions finalization will need for this event's product and work set, including the writes a reopen would owe to retire this approval; the feasibility answer this same batch checks before it stages a write. */
  minimumFinalizationActions: Scalars['Int']['output'];
  /** Confirmed minutes across the whole event, all Scouts summed. */
  totalConfirmedMinutes: Scalars['Int']['output'];
};

/** Input for signupScoutForShowAndSellSlot. The Scout's identity arrives as the pair the roster keys on — the joined Scout Campaign and the SellerProfile — and both are consistency checks against the roster row, never the basis of access. */
export type GqlSignupShowAndSellSlotInput = {
  /** The Scout Campaign whose roster membership carries the signup; it must be the Campaign joined to the event's Unit Campaign. */
  campaignId: Scalars['ID']['input'];
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The Scout taking the place. */
  profileId: Scalars['ID']['input'];
  /** The event being signed up for; it must still be scheduled. */
  showAndSellId: Scalars['ID']['input'];
  /** The slot to take a place in. */
  slotId: Scalars['ID']['input'];
};

/** A Scout's signup for one slot: ACTIVE holds a place and counts against capacity, CANCELLED is history that is never deleted. */
export type GqlSignupStatus =
  /** Holding a place in the slot. */
  | 'ACTIVE'
  /** Cancelled; the row stays for history and reports. */
  | 'CANCELLED';

/** How event earnings are split between participants. */
export type GqlSplitMethod =
  /** Split equally among eligible participants. */
  | 'EQUAL'
  /** Split in proportion to confirmed work minutes. */
  | 'TIME_WORKED';

/** Input for transferProfileOwnership. Transfers a profile's ownership to an account that already has a share. */
export type GqlTransferProfileOwnershipInput = {
  /** The ID of the account to become the new owner; it must already hold a share on the profile. */
  newOwnerAccountId: Scalars['ID']['input'];
  /** The ID of the profile to transfer (the caller must be the owner or an admin). */
  profileId: Scalars['ID']['input'];
};

/** A scout unit: a type/number/city/state identity plus its settings and authoritative admin count. */
export type GqlUnit = {
  __typename?: 'Unit';
  /** Authoritative count of access grants; always at least 1. */
  adminCount: Scalars['Int']['output'];
  /** Geographic discriminator: the city. */
  city: Scalars['String']['output'];
  /** Primary presentation basis for the unit's needs report. */
  councilNeedBasis: GqlCouncilNeedBasis;
  /** When the unit was created. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** The account that created the unit and is its initial Unit Admin. */
  createdByAccountId: Scalars['ID']['output'];
  /** Display name; generated from the metadata when the caller omits it. */
  displayName?: Maybe<Scalars['String']['output']>;
  /** Normalized unitType#unitNumber#city#state key used for duplicate lookup only; never grants access. */
  metadataKey?: Maybe<Scalars['String']['output']>;
  /** Unit-wide default split method for new events. */
  splitDefault: GqlSplitMethod;
  /** Geographic discriminator: the state. */
  state: Scalars['String']['output'];
  /** Timezone for display and calendar generation. */
  timezone: Scalars['String']['output'];
  /** The unit's stable ID; never derived from metadata. */
  unitId: Scalars['ID']['output'];
  /** The scout unit number (a display value; not globally unique). */
  unitNumber: Scalars['Int']['output'];
  /** The scout unit type, for example Pack or Troop. */
  unitType: Scalars['String']['output'];
  /** When the unit was last updated. */
  updatedAt: Scalars['AWSDateTime']['output'];
  /** Optimistic-concurrency version protecting grant and settings mutations. */
  version: Scalars['Int']['output'];
};

/** A Unit administrator's access grant to a Unit, with the account's identity limited to what administration needs. */
export type GqlUnitAccessGrant = {
  __typename?: 'UnitAccessGrant';
  /** The granted account's ID. */
  accountId: Scalars['ID']['output'];
  /** When the grant started; no automatic expiry. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** The Unit Admin (or creator) who created the grant. */
  createdByAccountId: Scalars['ID']['output'];
  /** The granted account's email, limited to administration needs. */
  email?: Maybe<Scalars['String']['output']>;
  /** The granted account's display name, limited to administration needs. */
  name?: Maybe<Scalars['String']['output']>;
  /** The stored role; only UNIT_ADMIN exists. */
  role: GqlUnitRole;
  /** The Unit this grant is on. */
  unitId: Scalars['ID']['output'];
};

/** A page of unit admin grants. */
export type GqlUnitAccessGrantConnection = {
  __typename?: 'UnitAccessGrantConnection';
  /** The grants on this page. */
  items: Array<GqlUnitAccessGrant>;
  /** Cursor state for the next page. */
  pageInfo: GqlPageInfo;
};

/** The administrative view of a Unit Campaign, including its reusable join code and settings. */
export type GqlUnitCampaignAdmin = {
  __typename?: 'UnitCampaignAdmin';
  /** The sales-season name. */
  campaignName: Scalars['String']['output'];
  /** The sales year. */
  campaignYear: Scalars['Int']['output'];
  /** The existing catalog used by this campaign (immutable after creation). */
  catalogId: Scalars['ID']['output'];
  /** The catalog's display name, read from the catalog row at read time; null when unreadable. */
  catalogName?: Maybe<Scalars['String']['output']>;
  /** When the campaign was created. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** The Unit Admin who created the campaign. */
  createdByAccountId: Scalars['ID']['output'];
  /** Deactivation has no inventory or obligation side effects. */
  isActive: Scalars['Boolean']['output'];
  /** The reusable campaign-join credential. */
  joinCode: Scalars['String']['output'];
  /** The Unit Campaign's stable ID. */
  unitCampaignId: Scalars['ID']['output'];
  /** The parent Unit. */
  unitId: Scalars['ID']['output'];
  /** When the campaign was last updated. */
  updatedAt: Scalars['AWSDateTime']['output'];
  /** The Unit Admin who last updated the campaign. */
  updatedByAccountId: Scalars['ID']['output'];
  /** Optimistic-concurrency version for metadata and deactivation updates. */
  version: Scalars['Int']['output'];
};

/** The Unit Campaign's catalog and product inputs for browser sales sheets (including events with no sales). */
export type GqlUnitCampaignCatalog = {
  __typename?: 'UnitCampaignCatalog';
  /** The catalog's ID. */
  catalogId: Scalars['ID']['output'];
  /** The catalog's display name. */
  catalogName: Scalars['String']['output'];
  /** The catalog's products, in display order. */
  products: Array<GqlProduct>;
};

/** A page of a Unit's campaigns. */
export type GqlUnitCampaignConnection = {
  __typename?: 'UnitCampaignConnection';
  /** The campaigns on this page. */
  items: Array<GqlUnitCampaignAdmin>;
  /** Cursor state for the next page. */
  pageInfo: GqlPageInfo;
};

/** The exact catalog and authoritative Unit defaults for creating a Scout Campaign to join a Unit Campaign. Returned only to a caller holding Owner or WRITE on the target Scout profile; never exposed on the bare-code preview. */
export type GqlUnitCampaignJoinContext = {
  __typename?: 'UnitCampaignJoinContext';
  /** The exact catalog ID the Unit Campaign sells from, which the Scout Campaign must match. */
  catalogId: Scalars['ID']['output'];
  /** The Scout unit city from the Unit record. */
  city: Scalars['String']['output'];
  /** The Scout unit state from the Unit record. */
  state: Scalars['String']['output'];
  /** The ID of the Unit Campaign this join context belongs to, for createCampaign join authorization. */
  unitCampaignId: Scalars['ID']['output'];
  /** The Scout unit number from the Unit record. */
  unitNumber: Scalars['Int']['output'];
  /** The Scout unit type from the Unit record. */
  unitType: Scalars['String']['output'];
};

/** The member-safe preview of a Unit Campaign, exposed to any authenticated account via the join code. Carries no join code, IDs, catalog ID, or settings. */
export type GqlUnitCampaignJoinPreview = {
  __typename?: 'UnitCampaignJoinPreview';
  /** The sales-season name. */
  campaignName: Scalars['String']['output'];
  /** The sales year. */
  campaignYear: Scalars['Int']['output'];
  /** The campaign catalog's display name. */
  catalogName: Scalars['String']['output'];
  /** Whether the campaign is currently active. */
  isActive: Scalars['Boolean']['output'];
  /** The parent unit's display name. */
  unitDisplayName: Scalars['String']['output'];
};

/** A roster link between a Unit Campaign and a Scout (Campaign/Profile). */
export type GqlUnitCampaignMembership = {
  __typename?: 'UnitCampaignMembership';
  /** The existing Scout Campaign (immutable). */
  campaignId: Scalars['ID']['output'];
  /** The joined Scout Campaign's display name, read at read time; empty when its row cannot be read. */
  campaignName: Scalars['String']['output'];
  /** The Scout Campaign's membership-guard version that `removeUnitCampaignMembership` must match. Returned here because removal moves two rows and both versions come from the caller: a roster row the admin can act on answers its guard version, so the client is never asked to supply a number no query gave it. Null on a REMOVED row — its slot is already free and no removal starts from that row. */
  guardVersion?: Maybe<Scalars['Int']['output']>;
  /** When the Scout joined. */
  joinedAt: Scalars['AWSDateTime']['output'];
  /** The account that redeemed the join code. */
  joinedByAccountId: Scalars['ID']['output'];
  /** The Scout's profile identity. */
  profileId: Scalars['ID']['output'];
  /** When the Scout was removed, or null when not removed. */
  removedAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** The Unit Admin who removed the Scout, or null when not removed. */
  removedByAccountId?: Maybe<Scalars['ID']['output']>;
  /** The catalog the joined Scout Campaign sells from, or null when its row cannot be read. An individual Order is priced in this catalog while this Unit Campaign's stock is keyed to this campaign's own catalog, and product identity is catalog-scoped, so a door-to-door sale that consumes this campaign's stock is only possible when the two catalogs are the same one. */
  scoutCampaignCatalogId?: Maybe<Scalars['ID']['output']>;
  /** The Scout's display name, read from the profile row at read time. A roster is acted on by a person, so an id alone cannot tell two Scouts apart; the empty string means the profile row cannot be read, which is when the caller shows the id it already has. */
  scoutName: Scalars['String']['output'];
  /** ACTIVE allows new signups; REMOVED blocks them. */
  status: GqlMembershipStatus;
  /** The joined Unit Campaign. */
  unitCampaignId: Scalars['ID']['output'];
  /** Denormalized tenancy check: the parent Unit. */
  unitId: Scalars['ID']['output'];
  /** Optimistic-concurrency version for membership mutations and rejoin. */
  version: Scalars['Int']['output'];
};

/** A page of a Unit Campaign's roster (includes removed history). */
export type GqlUnitCampaignMembershipConnection = {
  __typename?: 'UnitCampaignMembershipConnection';
  /** The memberships on this page. */
  items: Array<GqlUnitCampaignMembership>;
  /** Cursor state for the next page. */
  pageInfo: GqlPageInfo;
};

/** A page of units. */
export type GqlUnitConnection = {
  __typename?: 'UnitConnection';
  /** The units on this page. */
  items: Array<GqlUnit>;
  /** Cursor state for the next page. */
  pageInfo: GqlPageInfo;
};

/** A single-use, 14-day credential a Unit Admin generates to add another Unit Admin. */
export type GqlUnitInvite = {
  __typename?: 'UnitInvite';
  /** When the invite was created. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** The Unit Admin who generated the invite. */
  createdByAccountId: Scalars['ID']['output'];
  /** When the invite expires (at most 14 days from creation). */
  expiresAt: Scalars['AWSDateTime']['output'];
  /** The 16-character bearer code; returned only for active, unused invites. */
  inviteCode: Scalars['String']['output'];
  /** The Unit this invite joins. */
  unitId: Scalars['ID']['output'];
};

/** A page of unit invites (only active, unused invites are returned). */
export type GqlUnitInviteConnection = {
  __typename?: 'UnitInviteConnection';
  /** The invites on this page. */
  items: Array<GqlUnitInvite>;
  /** Cursor state for the next page. */
  pageInfo: GqlPageInfo;
};

/** One individual Order in the projection a Unit Admin fulfills: the Order, the immutable Unit scope it was taken under, and each line's stable identity with its fulfilled quantity. Deliberately not the legacy `Order` shape - customer contact details are not part of administering stock, and this projection carries none of them. */
export type GqlUnitOrder = {
  __typename?: 'UnitOrder';
  /** The Scout Campaign the Order was placed under. */
  campaignId: Scalars['ID']['output'];
  /** The customer name the Scout recorded on the Order. */
  customerName: Scalars['String']['output'];
  /** Serialization version for fulfilling and reversing this Order's lines. Defaults to 0 when unset. */
  fulfillmentVersion?: Maybe<Scalars['Int']['output']>;
  /** The Order's lines, each with the identity a fulfillment names. */
  lineItems: Array<GqlUnitOrderLine>;
  /** Business moment of the Order. */
  orderDate: Scalars['AWSDateTime']['output'];
  /** The Order ID. */
  orderId: Scalars['ID']['output'];
  /** The Scout who took the Order. */
  profileId: Scalars['ID']['output'];
  /** The Unit Campaign that is this Order's immutable origin. */
  unitCampaignId: Scalars['ID']['output'];
  /** The Unit that owns the stock: the origin captured at sale time. */
  unitId: Scalars['ID']['output'];
};

/** A page of one Unit Campaign's individual Orders, newest first. */
export type GqlUnitOrderConnection = {
  __typename?: 'UnitOrderConnection';
  /** The Orders on this page. */
  items: Array<GqlUnitOrder>;
  /** Cursor state for this page. */
  pageInfo: GqlPageInfo;
};

/** One line of a Unit-scope Order: what was ordered, the stable id a fulfillment names, and how much of it is already fulfilled. */
export type GqlUnitOrderLine = {
  __typename?: 'UnitOrderLine';
  /** Units already fulfilled on this line. Defaults to 0 when unset. */
  fulfilledQuantity: Scalars['Int']['output'];
  /** The stable line identity. Absent when no stable line identity is recorded; such a line cannot be fulfilled by name. */
  lineItemId?: Maybe<Scalars['ID']['output']>;
  /** The product this line names. */
  productId: Scalars['ID']['output'];
  /** The product's name as the Order recorded it. */
  productName: Scalars['String']['output'];
  /** Units ordered on this line. */
  quantity: Scalars['Int']['output'];
};

/** A Unit-managed payment method. Built-in Cash/Check/Other are computed on every read and are never stored; custom methods carry a stable ID that survives renames. */
export type GqlUnitPaymentMethod = {
  __typename?: 'UnitPaymentMethod';
  /** When the method was created; null for the computed built-ins. */
  createdAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** The Unit Admin who created it; null for the computed built-ins. */
  createdByAccountId?: Maybe<Scalars['ID']['output']>;
  /** The current name shown to users; historical sale snapshots keep the name captured at sale time. */
  displayName: Scalars['String']['output'];
  /** Inactive methods are unavailable for new sales but preserved for history. */
  isActive: Scalars['Boolean']['output'];
  /** Stable ID within the method's history; built-ins report CASH, CHECK, or OTHER. */
  paymentMethodId: Scalars['ID']['output'];
  /** S3 key of the optional shared QR image; null when none is attached. Unit Admin reads only. */
  qrCodeS3Key?: Maybe<Scalars['String']['output']>;
  /** The owning Unit. */
  unitId: Scalars['ID']['output'];
  /** When the method was last updated; null for the computed built-ins. */
  updatedAt?: Maybe<Scalars['AWSDateTime']['output']>;
  /** The Unit Admin who last updated it; null for the computed built-ins. */
  updatedByAccountId?: Maybe<Scalars['ID']['output']>;
  /** Optimistic-concurrency version for rename and QR mutations; built-ins report 0 and are not mutable. */
  version: Scalars['Int']['output'];
};

/** A short-lived pre-signed GET for one payment method's QR image. Not a report download. */
export type GqlUnitPaymentMethodQrDownload = {
  __typename?: 'UnitPaymentMethodQrDownload';
  /** The pre-signed S3 GET URL the browser embeds; it stops working at expiresAt. */
  downloadUrl: Scalars['String']['output'];
  /** When the URL stops working. */
  expiresAt: Scalars['AWSDateTime']['output'];
};

/** The stored role on a Unit access grant. Only one role exists; 'Unit Kernel' is a display synonym, not a stored value. */
export type GqlUnitRole =
  /** Full Unit administrator. */
  'UNIT_ADMIN';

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
  /** New line items; replaces the existing ones and recomputes the total. A line that already has fulfillment must appear in the new list under its own `lineItemId`, with its product unchanged and a quantity at least what it has fulfilled. */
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

/** Input for updateSharedCampaign. Only the provided fields are changed. */
export type GqlUpdateSharedCampaignInput = {
  /** New creator message. */
  creatorMessage?: InputMaybe<Scalars['String']['input']>;
  /** New description. */
  description?: InputMaybe<Scalars['String']['input']>;
  /** Set to true or false to activate or deactivate the shared campaign. */
  isActive?: InputMaybe<Scalars['Boolean']['input']>;
  /** The shared campaign's code. */
  sharedCampaignCode: Scalars['String']['input'];
};

/** Input for updateShowAndSell. There is deliberately no startAt or endAt: rescheduling is not a feature, and a cancelled-and-recreated event keeps the audit of the one it replaces. */
export type GqlUpdateShowAndSellInput = {
  /** New address; send null to clear it, omit to leave it alone. */
  address?: InputMaybe<Scalars['String']['input']>;
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** New location name; omit to leave it alone. */
  locationName?: InputMaybe<Scalars['String']['input']>;
  /** The event to edit. */
  showAndSellId: Scalars['ID']['input'];
  /** New split override for this event; omit to leave it alone. */
  splitMethod?: InputMaybe<GqlSplitMethod>;
  /** The event version the caller last read (optimistic concurrency). */
  version: GqlVersionedInput;
  /** Turn We Owe on or off; refused when switching it off would strand an open We Owe obligation. */
  weOweEnabled?: InputMaybe<Scalars['Boolean']['input']>;
};

/** Input for updateShowAndSellRoundingDraft. The draft is one complete answer, not a merge: a participant left out of ``assignments`` holds zero draft cents afterwards. */
export type GqlUpdateShowAndSellRoundingDraftInput = {
  /** The complete draft: unique eligible participants, non-negative integer cents, total at most the split's unassigned cents. */
  assignments: Array<GqlRoundingDraftAssignmentInput>;
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The event whose finalization is being drafted. */
  showAndSellId: Scalars['ID']['input'];
  /** The event version the caller last read (optimistic concurrency). */
  version: GqlVersionedInput;
};

/** Input for updateUnitCampaign. Only name/year/isActive change; catalogId is immutable. */
export type GqlUpdateUnitCampaignInput = {
  /** The sales-season name. */
  campaignName?: InputMaybe<Scalars['String']['input']>;
  /** The sales year. */
  campaignYear?: InputMaybe<Scalars['Int']['input']>;
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** Activate or deactivate the campaign. */
  isActive?: InputMaybe<Scalars['Boolean']['input']>;
  /** The Unit Campaign to update. */
  unitCampaignId: Scalars['ID']['input'];
  /** The version the caller last read (optimistic concurrency). */
  version: GqlVersionedInput;
};

/** Input for updateUnit. Only metadata/settings fields may change; unitId and adminCount are not editable. */
export type GqlUpdateUnitInput = {
  /** Geographic discriminator: the city. */
  city?: InputMaybe<Scalars['String']['input']>;
  /** Primary presentation basis for the unit's needs report. */
  councilNeedBasis?: InputMaybe<GqlCouncilNeedBasis>;
  /** Display name. */
  displayName?: InputMaybe<Scalars['String']['input']>;
  /** Set true to confirm an exact unitType/unitNumber/city/state duplicate. */
  duplicateConfirmed?: InputMaybe<Scalars['Boolean']['input']>;
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** Unit-wide default split method for new events. */
  splitDefault?: InputMaybe<GqlSplitMethod>;
  /** Geographic discriminator: the state. */
  state?: InputMaybe<Scalars['String']['input']>;
  /** Timezone for display and calendar generation. */
  timezone?: InputMaybe<Scalars['String']['input']>;
  /** The Unit to update. */
  unitId: Scalars['ID']['input'];
  /** The scout unit number. */
  unitNumber?: InputMaybe<Scalars['Int']['input']>;
  /** The scout unit type. */
  unitType?: InputMaybe<Scalars['String']['input']>;
  /** The version the caller last read (optimistic concurrency). */
  version: GqlVersionedInput;
};

/** Input for updateUnitPaymentMethod. A rename is a key-changing update; historical sale snapshots are never rewritten. */
export type GqlUpdateUnitPaymentMethodInput = {
  /** The new display name; same reserved/duplicate-name rules as create. */
  displayName: Scalars['String']['input'];
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** The method's stable paymentMethodId (built-in IDs cannot be renamed). */
  paymentMethodId: Scalars['ID']['input'];
  /** The owning Unit. */
  unitId: Scalars['ID']['input'];
  /** The version the caller last read (optimistic concurrency). */
  version: GqlVersionedInput;
};

/** Input for upsertShowAndSellSlot. A create names no slot and no slot version; an edit names both. Slot writes are allowed only while the event is scheduled. */
export type GqlUpsertShowAndSellSlotInput = {
  /** Maximum active signups for this slot (1-100); never below the signups the slot already holds. */
  capacity: Scalars['Int']['input'];
  /** Slot end (ISO 8601 UTC); never after the event's endAt and always after its own startAt. Any duration — no hour or half-hour is assumed. */
  endAt: Scalars['AWSDateTime']['input'];
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** Display label; null clears it, and a created slot simply has none. */
  label?: InputMaybe<Scalars['String']['input']>;
  /** The event whose slot board is being edited; the parent is part of the slot's key. */
  showAndSellId: Scalars['ID']['input'];
  /** The slot being edited; omit to add a slot whose id the server mints. */
  slotId?: InputMaybe<Scalars['ID']['input']>;
  /** The slot version the caller last read; required when `slotId` names an existing slot, omitted when creating one. */
  slotVersion?: InputMaybe<GqlVersionedInput>;
  /** Slot start (ISO 8601 UTC); never before the event's startAt. */
  startAt: Scalars['AWSDateTime']['input'];
  /** The event version the caller last read (optimistic concurrency). */
  version: GqlVersionedInput;
};

/** One blocker to approval, naming the field it belongs to and, when it is about one product or one participant, that id. Used by previews to explain why finalization would currently be refused. */
export type GqlValidationIssue = {
  __typename?: 'ValidationIssue';
  /** Stable machine-readable code: EVENT_NOT_ENDED, NO_CONFIRMED_WORK, ROUNDING_CENTS_UNASSIGNED, ROUNDING_PARTICIPANT_INELIGIBLE, ROUNDING_OVERSUM, RETURN_TARGET_BELOW_SALES. */
  code: Scalars['String']['output'];
  /** The field or input area the blocker belongs to. */
  field: Scalars['String']['output'];
  /** The same answer in one sentence, for a screen with no code table. */
  message: Scalars['String']['output'];
  /** Set when the blocker is about one product. */
  productId?: Maybe<Scalars['ID']['output']>;
  /** Set when the blocker is about one participant. */
  profileId?: Maybe<Scalars['ID']['output']>;
};

/** Optimistic-concurrency version carried by a version-changing operation. */
export type GqlVersionedInput = {
  /** The version the caller last read; a mismatch returns CONFLICT. */
  expectedVersion: Scalars['Int']['input'];
};

/** Input for voidShowAndSellSale. A void is whole-sale only: correcting one line is a correction, and a voided sale is history that a new sale replaces. */
export type GqlVoidShowAndSellSaleInput = {
  /** Idempotency for the mutation. */
  idempotency: GqlIdempotencyInput;
  /** Why the sale is being voided; a void with no reason is refused. */
  reason: Scalars['String']['input'];
  /** The sale to void. */
  saleId: Scalars['ID']['input'];
  /** The sale's revision the caller last read. */
  saleVersion: GqlVersionedInput;
  /** The event that owns the sale. */
  showAndSellId: Scalars['ID']['input'];
  /** The event version the caller last read. */
  version: GqlVersionedInput;
};

/** Why a We Owe obligation closed: an audit detail on a CLOSED row, never a report-status category. */
export type GqlWeOweCloseReason =
  /** A sale correction or void took the remaining quantity back. */
  | 'CANCELLED'
  /** The buyer received the whole owed quantity. */
  | 'FULFILLED';

/** Append-only audit record of one We Owe fulfillment. Never edited: a mistake is corrected by a later fulfillment, never by rewriting this one. The record carries no obligation-state field — the obligation row is the aggregate it belongs to. */
export type GqlWeOweFulfillment = {
  __typename?: 'WeOweFulfillment';
  /** The Unit Admin who recorded the fulfillment. */
  actorAccountId: Scalars['ID']['output'];
  /** When the record was written; the obligation's fulfillment history is read oldest first by this moment. */
  createdAt: Scalars['AWSDateTime']['output'];
  /** The fulfillment's stable identity, minted by the server at write time. */
  fulfillmentId: Scalars['ID']['output'];
  /** The inventory movement that moved the stock, required for KERNEL_STOCK and absent for EXTERNAL_COUNCIL — matching the stock source. */
  inventoryMovementId?: Maybe<Scalars['ID']['output']>;
  /** The quantity fulfilled; positive on every record, never negative. */
  quantity: Scalars['Int']['output'];
  /** Which stock source this fulfillment drew on. */
  source: GqlWeOweFulfillmentSource;
  /** The obligation this fulfillment was written against. */
  weOweId: Scalars['ID']['output'];
};

/** Which stock source a We Owe fulfillment draws on. KERNEL_STOCK moves physical stock and sold-in-possession together; EXTERNAL_COUNCIL closes the supplied quantity and changes no Unit stock. */
export type GqlWeOweFulfillmentSource =
  /** Stock a Council supplied without moving any Unit stock. */
  | 'EXTERNAL_COUNCIL'
  /** Physical stock the Unit holds against the obligation (reserved). */
  | 'KERNEL_STOCK';

/** One We Owe obligation a sale created. The buyer is a name, not an Account: nothing here identifies or contacts a user of the system, and there is deliberately no due date, assignee, or aging field — a Unit prioritizes what it owes by looking at the list. */
export type GqlWeOweObligation = {
  __typename?: 'WeOweObligation';
  buyerName: Scalars['String']['output'];
  /** Quantity a correction or void took back before it was fulfilled. */
  cancelledQty: Scalars['Int']['output'];
  /** `FULFILLED` or `CANCELLED`, set only when the obligation closed. */
  closeReason?: Maybe<GqlWeOweCloseReason>;
  closedAt?: Maybe<Scalars['AWSDateTime']['output']>;
  createdAt?: Maybe<Scalars['AWSDateTime']['output']>;
  fulfilledQty: Scalars['Int']['output'];
  /** The line of that sale the obligation came from. */
  lineItemId: Scalars['ID']['output'];
  /** What the sale originally owed this buyer; a correction never raises it. */
  originalQty: Scalars['Int']['output'];
  productId: Scalars['ID']['output'];
  productNameSnapshot: Scalars['String']['output'];
  /** originalQty - fulfilledQty - cancelledQty. */
  remainingQty: Scalars['Int']['output'];
  /** Quantity stock is currently held against; moves only with a reservation. */
  reservedQty: Scalars['Int']['output'];
  /** The sale that created the obligation. */
  saleId: Scalars['ID']['output'];
  showAndSellId: Scalars['ID']['output'];
  /** `OPEN` or `CLOSED`; the reason an obligation closed is an audit field, never a third status. */
  status: GqlWeOweStatus;
  /** remainingQty - reservedQty: the part no stock is promised to yet. */
  uncoveredQty: Scalars['Int']['output'];
  unitCampaignId: Scalars['ID']['output'];
  /** The owed quantity priced at the sale's snapshot price, in cents. */
  valueCentsSnapshot: Scalars['Int']['output'];
  version: Scalars['Int']['output'];
  weOweId: Scalars['ID']['output'];
};

/** A page of We Owe obligations. No due date, no aging, no assignee — the Unit prioritizes by looking at the list. */
export type GqlWeOweObligationConnection = {
  __typename?: 'WeOweObligationConnection';
  /** The obligations on this page: open obligations first, then newest first within each state. */
  items: Array<GqlWeOweObligation>;
  /** Cursor state for this page. */
  pageInfo: GqlPageInfo;
};

/** The direct We Owe read: one obligation and its full append-only fulfillment history, oldest first. */
export type GqlWeOweObligationDetail = {
  __typename?: 'WeOweObligationDetail';
  /** Every fulfillment this obligation has ever had, oldest first. */
  fulfillments: Array<GqlWeOweFulfillment>;
  /** The obligation as it stands. */
  obligation: GqlWeOweObligation;
};

/** The two report states a We Owe obligation has. There is no third state: a reason an obligation closed is audit detail on the CLOSED row, never another category a report has to bucket. */
export type GqlWeOweStatus =
  /** Nothing is owed and nothing is reserved. */
  | 'CLOSED'
  /** Something is still owed, or stock is still held against it. */
  | 'OPEN';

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
  sharedCampaignCode?: string | null | undefined;
  isActive: boolean;
  createdAt: string;
  updatedAt: string;
  totalOrders?: number | null | undefined;
  totalRevenue?: number | null | undefined;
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
  totalAmount: number;
  notes?: string | null | undefined;
  createdAt: string;
  updatedAt: string;
  status?: GqlOrderStatus | null | undefined;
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
    productId: string;
    productName: string;
    quantity: number;
    pricePerUnit: number;
    subtotal: number;
    lineItemId?: string | null | undefined;
    fulfilledQuantity?: number | null | undefined;
  }>;
};

export type GqlOrderCatalogFieldsFragment = {
  __typename?: 'Order';
  catalog?:
    | {
        __typename?: 'Catalog';
        products: Array<{ __typename?: 'Product'; productId: string; productName: string; price: number }>;
      }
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
    price: number;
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

export type GqlListMySharesSummaryQueryVariables = Exact<{ [key: string]: never }>;

export type GqlListMySharesSummaryQuery = {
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
      sharedCampaignCode?: string | null | undefined;
      isActive: boolean;
      createdAt: string;
      updatedAt: string;
      totalOrders?: number | null | undefined;
      totalRevenue?: number | null | undefined;
      unitCampaignId?: string | null | undefined;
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
        activeUnitCampaignId?: string | null | undefined;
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
        sharedCampaignCode?: string | null | undefined;
        isActive: boolean;
        createdAt: string;
        updatedAt: string;
        totalOrders?: number | null | undefined;
        totalRevenue?: number | null | undefined;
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
                price: number;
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
      totalAmount: number;
      notes?: string | null | undefined;
      createdAt: string;
      updatedAt: string;
      status?: GqlOrderStatus | null | undefined;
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
        productId: string;
        productName: string;
        quantity: number;
        pricePerUnit: number;
        subtotal: number;
        lineItemId?: string | null | undefined;
        fulfilledQuantity?: number | null | undefined;
      }>;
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
        totalAmount: number;
        notes?: string | null | undefined;
        createdAt: string;
        updatedAt: string;
        status?: GqlOrderStatus | null | undefined;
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
          productId: string;
          productName: string;
          quantity: number;
          pricePerUnit: number;
          subtotal: number;
          lineItemId?: string | null | undefined;
          fulfilledQuantity?: number | null | undefined;
        }>;
        catalog?:
          | {
              __typename?: 'Catalog';
              products: Array<{ __typename?: 'Product'; productId: string; productName: string; price: number }>;
            }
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
      price: number;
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
      price: number;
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
          price: number;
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
    sharedCampaignCode?: string | null | undefined;
    isActive: boolean;
    createdAt: string;
    updatedAt: string;
    totalOrders?: number | null | undefined;
    totalRevenue?: number | null | undefined;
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
    sharedCampaignCode?: string | null | undefined;
    isActive: boolean;
    createdAt: string;
    updatedAt: string;
    totalOrders?: number | null | undefined;
    totalRevenue?: number | null | undefined;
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
    totalAmount: number;
    notes?: string | null | undefined;
    createdAt: string;
    updatedAt: string;
    status?: GqlOrderStatus | null | undefined;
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
      productId: string;
      productName: string;
      quantity: number;
      pricePerUnit: number;
      subtotal: number;
      lineItemId?: string | null | undefined;
      fulfilledQuantity?: number | null | undefined;
    }>;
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
    totalAmount: number;
    notes?: string | null | undefined;
    createdAt: string;
    updatedAt: string;
    status?: GqlOrderStatus | null | undefined;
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
      productId: string;
      productName: string;
      quantity: number;
      pricePerUnit: number;
      subtotal: number;
      lineItemId?: string | null | undefined;
      fulfilledQuantity?: number | null | undefined;
    }>;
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
      price: number;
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
      price: number;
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

export type GqlSharedCampaignFieldsFragment = {
  __typename?: 'SharedCampaign';
  sharedCampaignCode: string;
  catalogId: string;
  campaignName: string;
  campaignYear: number;
  startDate?: string | null | undefined;
  endDate?: string | null | undefined;
  unitType: string;
  unitNumber: number;
  city: string;
  state: string;
  createdBy: string;
  createdByName: string;
  creatorMessage?: string | null | undefined;
  description?: string | null | undefined;
  isActive: boolean;
  createdAt: string;
  catalog?: { __typename?: 'Catalog'; catalogId: string; catalogName: string } | null | undefined;
};

export type GqlSharedCampaignListFieldsFragment = {
  __typename?: 'SharedCampaign';
  sharedCampaignCode: string;
  catalogId: string;
  campaignName: string;
  campaignYear: number;
  startDate?: string | null | undefined;
  endDate?: string | null | undefined;
  unitType: string;
  unitNumber: number;
  city: string;
  state: string;
  createdBy: string;
  createdByName: string;
  creatorMessage?: string | null | undefined;
  description?: string | null | undefined;
  isActive: boolean;
  createdAt: string;
};

export type GqlGetSharedCampaignQueryVariables = Exact<{
  sharedCampaignCode: Scalars['String']['input'];
}>;

export type GqlGetSharedCampaignQuery = {
  __typename?: 'Query';
  getSharedCampaign?:
    | {
        __typename?: 'SharedCampaign';
        sharedCampaignCode: string;
        catalogId: string;
        campaignName: string;
        campaignYear: number;
        startDate?: string | null | undefined;
        endDate?: string | null | undefined;
        unitType: string;
        unitNumber: number;
        city: string;
        state: string;
        createdBy: string;
        createdByName: string;
        creatorMessage?: string | null | undefined;
        description?: string | null | undefined;
        isActive: boolean;
        createdAt: string;
        catalog?: { __typename?: 'Catalog'; catalogId: string; catalogName: string } | null | undefined;
      }
    | null
    | undefined;
};

export type GqlListMySharedCampaignsQueryVariables = Exact<{ [key: string]: never }>;

export type GqlListMySharedCampaignsQuery = {
  __typename?: 'Query';
  listMySharedCampaigns: Array<{
    __typename?: 'SharedCampaign';
    sharedCampaignCode: string;
    catalogId: string;
    campaignName: string;
    campaignYear: number;
    startDate?: string | null | undefined;
    endDate?: string | null | undefined;
    unitType: string;
    unitNumber: number;
    city: string;
    state: string;
    createdBy: string;
    createdByName: string;
    creatorMessage?: string | null | undefined;
    description?: string | null | undefined;
    isActive: boolean;
    createdAt: string;
  }>;
};

export type GqlFindSharedCampaignsQueryVariables = Exact<{
  unitType: Scalars['String']['input'];
  unitNumber: Scalars['Int']['input'];
  city: Scalars['String']['input'];
  state: Scalars['String']['input'];
  campaignName: Scalars['String']['input'];
  campaignYear: Scalars['Int']['input'];
}>;

export type GqlFindSharedCampaignsQuery = {
  __typename?: 'Query';
  findSharedCampaigns: Array<{
    __typename?: 'SharedCampaign';
    sharedCampaignCode: string;
    catalogId: string;
    campaignName: string;
    campaignYear: number;
    startDate?: string | null | undefined;
    endDate?: string | null | undefined;
    unitType: string;
    unitNumber: number;
    city: string;
    state: string;
    createdBy: string;
    createdByName: string;
    creatorMessage?: string | null | undefined;
    description?: string | null | undefined;
    isActive: boolean;
    createdAt: string;
    catalog?: { __typename?: 'Catalog'; catalogId: string; catalogName: string } | null | undefined;
  }>;
};

export type GqlCreateSharedCampaignMutationVariables = Exact<{
  input: GqlCreateSharedCampaignInput;
}>;

export type GqlCreateSharedCampaignMutation = {
  __typename?: 'Mutation';
  createSharedCampaign: {
    __typename?: 'SharedCampaign';
    sharedCampaignCode: string;
    catalogId: string;
    campaignName: string;
    campaignYear: number;
    startDate?: string | null | undefined;
    endDate?: string | null | undefined;
    unitType: string;
    unitNumber: number;
    city: string;
    state: string;
    createdBy: string;
    createdByName: string;
    creatorMessage?: string | null | undefined;
    description?: string | null | undefined;
    isActive: boolean;
    createdAt: string;
    catalog?: { __typename?: 'Catalog'; catalogId: string; catalogName: string } | null | undefined;
  };
};

export type GqlUpdateSharedCampaignMutationVariables = Exact<{
  input: GqlUpdateSharedCampaignInput;
}>;

export type GqlUpdateSharedCampaignMutation = {
  __typename?: 'Mutation';
  updateSharedCampaign: {
    __typename?: 'SharedCampaign';
    sharedCampaignCode: string;
    catalogId: string;
    campaignName: string;
    campaignYear: number;
    startDate?: string | null | undefined;
    endDate?: string | null | undefined;
    unitType: string;
    unitNumber: number;
    city: string;
    state: string;
    createdBy: string;
    createdByName: string;
    creatorMessage?: string | null | undefined;
    description?: string | null | undefined;
    isActive: boolean;
    createdAt: string;
    catalog?: { __typename?: 'Catalog'; catalogId: string; catalogName: string } | null | undefined;
  };
};

export type GqlDeleteSharedCampaignMutationVariables = Exact<{
  sharedCampaignCode: Scalars['String']['input'];
}>;

export type GqlDeleteSharedCampaignMutation = { __typename?: 'Mutation'; deleteSharedCampaign: boolean };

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
      price: number;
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
    sharedCampaignCode?: string | null | undefined;
    createdAt: string;
    updatedAt: string;
  }>;
};

export type GqlAdminGetUserSharedCampaignsQueryVariables = Exact<{
  accountId: Scalars['ID']['input'];
}>;

export type GqlAdminGetUserSharedCampaignsQuery = {
  __typename?: 'Query';
  adminGetUserSharedCampaigns: Array<{
    __typename?: 'SharedCampaign';
    sharedCampaignCode: string;
    catalogId: string;
    campaignName: string;
    campaignYear: number;
    startDate?: string | null | undefined;
    endDate?: string | null | undefined;
    unitType: string;
    unitNumber: number;
    city: string;
    state: string;
    createdBy: string;
    createdByName: string;
    createdAt: string;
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

export type GqlAdminUpdateCampaignSharedCodeMutationVariables = Exact<{
  campaignId: Scalars['ID']['input'];
  sharedCampaignCode?: InputMaybe<Scalars['String']['input']>;
}>;

export type GqlAdminUpdateCampaignSharedCodeMutation = {
  __typename?: 'Mutation';
  adminUpdateCampaignSharedCode: {
    __typename?: 'Campaign';
    campaignId: string;
    sharedCampaignCode?: string | null | undefined;
  };
};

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
      price: number;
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
  version: number;
  createdAt: string;
  updatedAt: string;
  createdByAccountId: string;
};

export type GqlUnitAccessGrantFieldsFragment = {
  __typename?: 'UnitAccessGrant';
  unitId: string;
  accountId: string;
  role: GqlUnitRole;
  email?: string | null | undefined;
  name?: string | null | undefined;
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

export type GqlUnitCampaignFieldsFragment = {
  __typename?: 'UnitCampaignAdmin';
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
  createdByAccountId: string;
  updatedByAccountId: string;
};

export type GqlUnitCampaignMembershipFieldsFragment = {
  __typename?: 'UnitCampaignMembership';
  unitCampaignId: string;
  unitId: string;
  campaignId: string;
  profileId: string;
  scoutName: string;
  campaignName: string;
  scoutCampaignCatalogId?: string | null | undefined;
  status: GqlMembershipStatus;
  joinedByAccountId: string;
  joinedAt: string;
  removedByAccountId?: string | null | undefined;
  removedAt?: string | null | undefined;
  version: number;
  guardVersion?: number | null | undefined;
};

export type GqlMyUnitsQueryVariables = Exact<{
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlMyUnitsQuery = {
  __typename?: 'Query';
  myUnits: {
    __typename?: 'UnitConnection';
    items: Array<{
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
      version: number;
      createdAt: string;
      updatedAt: string;
      createdByAccountId: string;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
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
        version: number;
        createdAt: string;
        updatedAt: string;
        createdByAccountId: string;
      }
    | null
    | undefined;
};

export type GqlListUnitAdminsQueryVariables = Exact<{
  unitId: Scalars['ID']['input'];
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListUnitAdminsQuery = {
  __typename?: 'Query';
  unitAdmins: {
    __typename?: 'UnitAccessGrantConnection';
    items: Array<{
      __typename?: 'UnitAccessGrant';
      unitId: string;
      accountId: string;
      role: GqlUnitRole;
      email?: string | null | undefined;
      name?: string | null | undefined;
      createdByAccountId: string;
      createdAt: string;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlListUnitInvitesQueryVariables = Exact<{
  unitId: Scalars['ID']['input'];
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListUnitInvitesQuery = {
  __typename?: 'Query';
  unitInvites: {
    __typename?: 'UnitInviteConnection';
    items: Array<{
      __typename?: 'UnitInvite';
      inviteCode: string;
      unitId: string;
      createdByAccountId: string;
      createdAt: string;
      expiresAt: string;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlListUnitCampaignsQueryVariables = Exact<{
  unitId: Scalars['ID']['input'];
  isActive?: InputMaybe<Scalars['Boolean']['input']>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListUnitCampaignsQuery = {
  __typename?: 'Query';
  unitCampaigns: {
    __typename?: 'UnitCampaignConnection';
    items: Array<{
      __typename?: 'UnitCampaignAdmin';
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
      createdByAccountId: string;
      updatedByAccountId: string;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlGetUnitCampaignQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
}>;

export type GqlGetUnitCampaignQuery = {
  __typename?: 'Query';
  unitCampaign?:
    | {
        __typename?: 'UnitCampaignAdmin';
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
        createdByAccountId: string;
        updatedByAccountId: string;
      }
    | null
    | undefined;
};

export type GqlGetUnitCampaignScopeNameQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  profileId: Scalars['ID']['input'];
}>;

export type GqlGetUnitCampaignScopeNameQuery = { __typename?: 'Query'; unitCampaignScopeName: string };

export type GqlGetUnitCampaignCatalogQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
}>;

export type GqlGetUnitCampaignCatalogQuery = {
  __typename?: 'Query';
  unitCampaignCatalog?:
    | {
        __typename?: 'UnitCampaignCatalog';
        catalogId: string;
        catalogName: string;
        products: Array<{
          __typename?: 'Product';
          productId: string;
          productName: string;
          description?: string | null | undefined;
          price: number;
          sortOrder: number;
        }>;
      }
    | null
    | undefined;
};

export type GqlListUnitCampaignRosterQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  status?: InputMaybe<GqlMembershipStatus>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListUnitCampaignRosterQuery = {
  __typename?: 'Query';
  unitCampaignRoster: {
    __typename?: 'UnitCampaignMembershipConnection';
    items: Array<{
      __typename?: 'UnitCampaignMembership';
      unitCampaignId: string;
      unitId: string;
      campaignId: string;
      profileId: string;
      scoutName: string;
      campaignName: string;
      scoutCampaignCatalogId?: string | null | undefined;
      status: GqlMembershipStatus;
      joinedByAccountId: string;
      joinedAt: string;
      removedByAccountId?: string | null | undefined;
      removedAt?: string | null | undefined;
      version: number;
      guardVersion?: number | null | undefined;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlGetUnitCampaignJoinInfoQueryVariables = Exact<{
  joinCode: Scalars['String']['input'];
}>;

export type GqlGetUnitCampaignJoinInfoQuery = {
  __typename?: 'Query';
  unitCampaignJoinInfo?:
    | {
        __typename?: 'UnitCampaignJoinPreview';
        unitDisplayName: string;
        campaignName: string;
        campaignYear: number;
        catalogName: string;
        isActive: boolean;
      }
    | null
    | undefined;
};

export type GqlGetUnitCampaignJoinContextQueryVariables = Exact<{
  joinCode: Scalars['String']['input'];
  profileId: Scalars['ID']['input'];
}>;

export type GqlGetUnitCampaignJoinContextQuery = {
  __typename?: 'Query';
  unitCampaignJoinContext: {
    __typename?: 'UnitCampaignJoinContext';
    unitCampaignId: string;
    catalogId: string;
    unitType: string;
    unitNumber: number;
    city: string;
    state: string;
  };
};

export type GqlCreateUnitMutationVariables = Exact<{
  input: GqlCreateUnitInput;
}>;

export type GqlCreateUnitMutation = {
  __typename?: 'Mutation';
  createUnit: {
    __typename?: 'CreateUnitPayload';
    unit: {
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
      version: number;
      createdAt: string;
      updatedAt: string;
      createdByAccountId: string;
    };
    grant: {
      __typename?: 'UnitAccessGrant';
      unitId: string;
      accountId: string;
      role: GqlUnitRole;
      email?: string | null | undefined;
      name?: string | null | undefined;
      createdByAccountId: string;
      createdAt: string;
    };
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
    version: number;
    createdAt: string;
    updatedAt: string;
    createdByAccountId: string;
  };
};

export type GqlRevokeUnitAccessGrantMutationVariables = Exact<{
  input: GqlRevokeUnitAccessGrantInput;
}>;

export type GqlRevokeUnitAccessGrantMutation = {
  __typename?: 'Mutation';
  revokeUnitAccessGrant: {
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
    version: number;
    createdAt: string;
    updatedAt: string;
    createdByAccountId: string;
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
    name?: string | null | undefined;
    createdByAccountId: string;
    createdAt: string;
  };
};

export type GqlRevokeUnitInviteMutationVariables = Exact<{
  input: GqlRevokeUnitInviteInput;
}>;

export type GqlRevokeUnitInviteMutation = { __typename?: 'Mutation'; revokeUnitInvite: boolean };

export type GqlUnitPaymentMethodFieldsFragment = {
  __typename?: 'UnitPaymentMethod';
  paymentMethodId: string;
  unitId: string;
  displayName: string;
  isActive: boolean;
  qrCodeS3Key?: string | null | undefined;
  createdAt?: string | null | undefined;
  version: number;
};

export type GqlListUnitPaymentMethodsQueryVariables = Exact<{
  unitId: Scalars['ID']['input'];
  includeInactive?: InputMaybe<Scalars['Boolean']['input']>;
}>;

export type GqlListUnitPaymentMethodsQuery = {
  __typename?: 'Query';
  unitPaymentMethods: Array<{
    __typename?: 'UnitPaymentMethod';
    paymentMethodId: string;
    unitId: string;
    displayName: string;
    isActive: boolean;
    qrCodeS3Key?: string | null | undefined;
    createdAt?: string | null | undefined;
    version: number;
  }>;
};

export type GqlUnitPaymentMethodQrDownloadUrlQueryVariables = Exact<{
  unitId: Scalars['ID']['input'];
  paymentMethodId: Scalars['ID']['input'];
}>;

export type GqlUnitPaymentMethodQrDownloadUrlQuery = {
  __typename?: 'Query';
  unitPaymentMethodQrDownloadUrl: {
    __typename?: 'UnitPaymentMethodQrDownload';
    downloadUrl: string;
    expiresAt: string;
  };
};

export type GqlCreateUnitPaymentMethodMutationVariables = Exact<{
  input: GqlCreateUnitPaymentMethodInput;
}>;

export type GqlCreateUnitPaymentMethodMutation = {
  __typename?: 'Mutation';
  createUnitPaymentMethod: {
    __typename?: 'UnitPaymentMethod';
    paymentMethodId: string;
    unitId: string;
    displayName: string;
    isActive: boolean;
    qrCodeS3Key?: string | null | undefined;
    createdAt?: string | null | undefined;
    version: number;
  };
};

export type GqlUpdateUnitPaymentMethodMutationVariables = Exact<{
  input: GqlUpdateUnitPaymentMethodInput;
}>;

export type GqlUpdateUnitPaymentMethodMutation = {
  __typename?: 'Mutation';
  updateUnitPaymentMethod: {
    __typename?: 'UnitPaymentMethod';
    paymentMethodId: string;
    unitId: string;
    displayName: string;
    isActive: boolean;
    qrCodeS3Key?: string | null | undefined;
    createdAt?: string | null | undefined;
    version: number;
  };
};

export type GqlDeactivateUnitPaymentMethodMutationVariables = Exact<{
  input: GqlDeactivateUnitPaymentMethodInput;
}>;

export type GqlDeactivateUnitPaymentMethodMutation = {
  __typename?: 'Mutation';
  deactivateUnitPaymentMethod: {
    __typename?: 'UnitPaymentMethod';
    paymentMethodId: string;
    unitId: string;
    displayName: string;
    isActive: boolean;
    qrCodeS3Key?: string | null | undefined;
    createdAt?: string | null | undefined;
    version: number;
  };
};

export type GqlRequestUnitPaymentMethodQrUploadMutationVariables = Exact<{
  input: GqlRequestUnitPaymentMethodQrUploadInput;
}>;

export type GqlRequestUnitPaymentMethodQrUploadMutation = {
  __typename?: 'Mutation';
  requestUnitPaymentMethodQrUpload: {
    __typename?: 'S3UploadInfo';
    uploadUrl: string;
    fields: Record<string, unknown>;
    s3Key: string;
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
    unitId: string;
    displayName: string;
    isActive: boolean;
    qrCodeS3Key?: string | null | undefined;
    createdAt?: string | null | undefined;
    version: number;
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
    unitId: string;
    displayName: string;
    isActive: boolean;
    qrCodeS3Key?: string | null | undefined;
    createdAt?: string | null | undefined;
    version: number;
  };
};

export type GqlCreateUnitCampaignMutationVariables = Exact<{
  input: GqlCreateUnitCampaignInput;
}>;

export type GqlCreateUnitCampaignMutation = {
  __typename?: 'Mutation';
  createUnitCampaign: {
    __typename?: 'UnitCampaignAdmin';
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
    createdByAccountId: string;
    updatedByAccountId: string;
  };
};

export type GqlUpdateUnitCampaignMutationVariables = Exact<{
  input: GqlUpdateUnitCampaignInput;
}>;

export type GqlUpdateUnitCampaignMutation = {
  __typename?: 'Mutation';
  updateUnitCampaign: {
    __typename?: 'UnitCampaignAdmin';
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
    createdByAccountId: string;
    updatedByAccountId: string;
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
    campaignId: string;
    profileId: string;
    scoutName: string;
    campaignName: string;
    scoutCampaignCatalogId?: string | null | undefined;
    status: GqlMembershipStatus;
    joinedByAccountId: string;
    joinedAt: string;
    removedByAccountId?: string | null | undefined;
    removedAt?: string | null | undefined;
    version: number;
    guardVersion?: number | null | undefined;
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
    campaignId: string;
    profileId: string;
    scoutName: string;
    campaignName: string;
    scoutCampaignCatalogId?: string | null | undefined;
    status: GqlMembershipStatus;
    joinedByAccountId: string;
    joinedAt: string;
    removedByAccountId?: string | null | undefined;
    removedAt?: string | null | undefined;
    version: number;
    guardVersion?: number | null | undefined;
  };
};

export type GqlInventoryPositionFieldsFragment = {
  __typename?: 'InventoryPosition';
  unitCampaignId: string;
  productId: string;
  kernelPhysicalQty: number;
  soldInPossessionQty: number;
  councilOnOrderQty: number;
  version: number;
  createdAt?: string | null | undefined;
  updatedAt?: string | null | undefined;
  sellableKernelQty: number;
  assignedOpenQty: number;
  unassignedKernelQty: number;
  assignmentOverageQty: number;
  withScoutQty: number;
  totalUnitOwnedUndeliveredQty: number;
};

export type GqlInventoryMovementFieldsFragment = {
  __typename?: 'InventoryMovement';
  movementId: string;
  unitCampaignId: string;
  productId: string;
  movementType: GqlInventoryMovementType;
  kernelPhysicalDelta: number;
  soldPossessionDelta: number;
  withScoutDelta: number;
  assignedDelta: number;
  councilOnOrderDelta: number;
  profileId?: string | null | undefined;
  showAndSellId?: string | null | undefined;
  orderId?: string | null | undefined;
  fulfillmentId?: string | null | undefined;
  reason?: string | null | undefined;
  actorAccountId: string;
  actorDisplayName?: string | null | undefined;
  occurredAt: string;
  idempotencyKey: string;
  inventoryVersion?: number | null | undefined;
};

export type GqlScoutCustodyBalanceFieldsFragment = {
  __typename?: 'ScoutCustodyBalance';
  unitCampaignId: string;
  productId: string;
  profileId: string;
  campaignId: string;
  withScoutQty: number;
  version: number;
  createdAt?: string | null | undefined;
  updatedAt?: string | null | undefined;
};

export type GqlOrderFulfillmentFieldsFragment = {
  __typename?: 'OrderFulfillment';
  fulfillmentId: string;
  orderId: string;
  campaignId: string;
  profileId: string;
  unitId?: string | null | undefined;
  unitCampaignId?: string | null | undefined;
  lineItemId: string;
  productId: string;
  recordType: GqlOrderFulfillmentRecordType;
  quantity: number;
  source: GqlOrderFulfillmentSource;
  inventoryMovementId?: string | null | undefined;
  reversalOfFulfillmentId?: string | null | undefined;
  actorAccountId: string;
  createdAt: string;
};

export type GqlUnitOrderFieldsFragment = {
  __typename?: 'UnitOrder';
  orderId: string;
  profileId: string;
  campaignId: string;
  unitId: string;
  unitCampaignId: string;
  customerName: string;
  orderDate: string;
  fulfillmentVersion?: number | null | undefined;
  lineItems: Array<{
    __typename?: 'UnitOrderLine';
    productId: string;
    productName: string;
    quantity: number;
    lineItemId?: string | null | undefined;
    fulfilledQuantity: number;
  }>;
};

export type GqlGetInventoryPositionsQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  productIds?: InputMaybe<Array<Scalars['ID']['input']> | Scalars['ID']['input']>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlGetInventoryPositionsQuery = {
  __typename?: 'Query';
  inventoryPositions: {
    __typename?: 'InventoryPositionConnection';
    items: Array<{
      __typename?: 'InventoryPosition';
      unitCampaignId: string;
      productId: string;
      kernelPhysicalQty: number;
      soldInPossessionQty: number;
      councilOnOrderQty: number;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
      sellableKernelQty: number;
      assignedOpenQty: number;
      unassignedKernelQty: number;
      assignmentOverageQty: number;
      withScoutQty: number;
      totalUnitOwnedUndeliveredQty: number;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlGetInventoryMovementsQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  productId?: InputMaybe<Scalars['ID']['input']>;
  movementType?: InputMaybe<GqlInventoryMovementType>;
  showAndSellId?: InputMaybe<Scalars['ID']['input']>;
  profileId?: InputMaybe<Scalars['ID']['input']>;
  dateRange?: InputMaybe<GqlDateRangeFilter>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlGetInventoryMovementsQuery = {
  __typename?: 'Query';
  inventoryMovements: {
    __typename?: 'InventoryMovementConnection';
    items: Array<{
      __typename?: 'InventoryMovement';
      movementId: string;
      unitCampaignId: string;
      productId: string;
      movementType: GqlInventoryMovementType;
      kernelPhysicalDelta: number;
      soldPossessionDelta: number;
      withScoutDelta: number;
      assignedDelta: number;
      councilOnOrderDelta: number;
      profileId?: string | null | undefined;
      showAndSellId?: string | null | undefined;
      orderId?: string | null | undefined;
      fulfillmentId?: string | null | undefined;
      reason?: string | null | undefined;
      actorAccountId: string;
      actorDisplayName?: string | null | undefined;
      occurredAt: string;
      idempotencyKey: string;
      inventoryVersion?: number | null | undefined;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlGetScoutCustodyBalancesQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  profileId?: InputMaybe<Scalars['ID']['input']>;
  productId?: InputMaybe<Scalars['ID']['input']>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlGetScoutCustodyBalancesQuery = {
  __typename?: 'Query';
  scoutCustodyBalances: {
    __typename?: 'ScoutCustodyBalanceConnection';
    totalWithScoutQty: number;
    items: Array<{
      __typename?: 'ScoutCustodyBalance';
      unitCampaignId: string;
      productId: string;
      profileId: string;
      campaignId: string;
      withScoutQty: number;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlGetOrderFulfillmentsQueryVariables = Exact<{
  orderId: Scalars['ID']['input'];
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlGetOrderFulfillmentsQuery = {
  __typename?: 'Query';
  orderFulfillments: {
    __typename?: 'OrderFulfillmentConnection';
    items: Array<{
      __typename?: 'OrderFulfillment';
      fulfillmentId: string;
      orderId: string;
      campaignId: string;
      profileId: string;
      unitId?: string | null | undefined;
      unitCampaignId?: string | null | undefined;
      lineItemId: string;
      productId: string;
      recordType: GqlOrderFulfillmentRecordType;
      quantity: number;
      source: GqlOrderFulfillmentSource;
      inventoryMovementId?: string | null | undefined;
      reversalOfFulfillmentId?: string | null | undefined;
      actorAccountId: string;
      createdAt: string;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlListUnitScoutCampaignOrdersQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  campaignId: Scalars['ID']['input'];
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListUnitScoutCampaignOrdersQuery = {
  __typename?: 'Query';
  unitScoutCampaignOrders: {
    __typename?: 'UnitOrderConnection';
    items: Array<{
      __typename?: 'UnitOrder';
      orderId: string;
      profileId: string;
      campaignId: string;
      unitId: string;
      unitCampaignId: string;
      customerName: string;
      orderDate: string;
      fulfillmentVersion?: number | null | undefined;
      lineItems: Array<{
        __typename?: 'UnitOrderLine';
        productId: string;
        productName: string;
        quantity: number;
        lineItemId?: string | null | undefined;
        fulfilledQuantity: number;
      }>;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlAdminOrderLineFactFieldsFragment = {
  __typename?: 'AdminOrderLineFact';
  orderId: string;
  campaignId: string;
  profileId: string;
  unitId?: string | null | undefined;
  unitCampaignId?: string | null | undefined;
  productId: string;
  productName: string;
  lineItemId?: string | null | undefined;
  quantity: number;
  fulfilledQuantity: number;
  pricePerUnitCents: number;
  subtotalCents: number;
  orderTotalCents: number;
  paymentMethod: string;
  orderDate: string;
  fulfillmentVersion: number;
};

export type GqlSellerCreditRowFieldsFragment = {
  __typename?: 'ScoutSalesAllocation';
  allocationId: string;
  finalizationId: string;
  versionNumber: number;
  showAndSellId: string;
  unitCampaignId: string;
  campaignId: string;
  profileId: string;
  actualMinutes: number;
  baseAmountCents: number;
  roundingCreditCents: number;
  amountCents: number;
  status: GqlAllocationCreditStatus;
};

export type GqlListUnitCampaignCreditAllocationsQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  campaignId?: InputMaybe<Scalars['ID']['input']>;
  profileId?: InputMaybe<Scalars['ID']['input']>;
  status?: InputMaybe<GqlAllocationCreditStatus>;
  showAndSellId?: InputMaybe<Scalars['ID']['input']>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListUnitCampaignCreditAllocationsQuery = {
  __typename?: 'Query';
  unitCampaignCreditAllocations: {
    __typename?: 'ScoutSalesAllocationConnection';
    items: Array<{
      __typename?: 'ScoutSalesAllocation';
      allocationId: string;
      finalizationId: string;
      versionNumber: number;
      showAndSellId: string;
      unitCampaignId: string;
      campaignId: string;
      profileId: string;
      actualMinutes: number;
      baseAmountCents: number;
      roundingCreditCents: number;
      amountCents: number;
      status: GqlAllocationCreditStatus;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlParticipantPendingAllocationFieldsFragment = {
  __typename?: 'ParticipantPendingAllocation';
  showAndSellId: string;
  unitCampaignId: string;
  campaignId: string;
  profileId: string;
  pendingAmountCents: number;
  eventVersion: number;
  computedAt: string;
};

export type GqlListUnitCampaignPendingAllocationsQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListUnitCampaignPendingAllocationsQuery = {
  __typename?: 'Query';
  unitCampaignPendingAllocations: {
    __typename?: 'ParticipantPendingAllocationConnection';
    items: Array<{
      __typename?: 'ParticipantPendingAllocation';
      showAndSellId: string;
      unitCampaignId: string;
      campaignId: string;
      profileId: string;
      pendingAmountCents: number;
      eventVersion: number;
      computedAt: string;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlListScoutCampaignPendingAllocationsQueryVariables = Exact<{
  campaignId: Scalars['ID']['input'];
  unitCampaignId?: InputMaybe<Scalars['ID']['input']>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListScoutCampaignPendingAllocationsQuery = {
  __typename?: 'Query';
  scoutCampaignPendingAllocations: {
    __typename?: 'ParticipantPendingAllocationConnection';
    items: Array<{
      __typename?: 'ParticipantPendingAllocation';
      showAndSellId: string;
      unitCampaignId: string;
      campaignId: string;
      profileId: string;
      pendingAmountCents: number;
      eventVersion: number;
      computedAt: string;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlParticipantOrderLineFactFieldsFragment = {
  __typename?: 'ParticipantOrderLineFact';
  orderId: string;
  lineItemId?: string | null | undefined;
  campaignId: string;
  profileId: string;
  unitId?: string | null | undefined;
  unitCampaignId?: string | null | undefined;
  productId: string;
  productName: string;
  quantity: number;
  fulfilledQuantity: number;
  pricePerUnitCents: number;
  subtotalCents: number;
  orderDate: string;
  fulfillmentVersion: number;
};

export type GqlListScoutCampaignOrderLinesQueryVariables = Exact<{
  campaignId: Scalars['ID']['input'];
  unitCampaignId?: InputMaybe<Scalars['ID']['input']>;
  productId?: InputMaybe<Scalars['ID']['input']>;
  fulfilled?: InputMaybe<Scalars['Boolean']['input']>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListScoutCampaignOrderLinesQuery = {
  __typename?: 'Query';
  scoutCampaignOrderLines: {
    __typename?: 'ParticipantOrderLineFactConnection';
    items: Array<{
      __typename?: 'ParticipantOrderLineFact';
      orderId: string;
      lineItemId?: string | null | undefined;
      campaignId: string;
      profileId: string;
      unitId?: string | null | undefined;
      unitCampaignId?: string | null | undefined;
      productId: string;
      productName: string;
      quantity: number;
      fulfilledQuantity: number;
      pricePerUnitCents: number;
      subtotalCents: number;
      orderDate: string;
      fulfillmentVersion: number;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlParticipantSalesCreditFieldsFragment = {
  __typename?: 'ParticipantSalesCredit';
  showAndSellId: string;
  unitCampaignId: string;
  campaignId: string;
  profileId: string;
  actualMinutes: number;
  amountCents: number;
  creditState: GqlParticipantCreditState;
  eventVersion: number;
  updatedAt: string;
};

export type GqlListScoutCampaignCreditAllocationsQueryVariables = Exact<{
  campaignId: Scalars['ID']['input'];
  unitCampaignId?: InputMaybe<Scalars['ID']['input']>;
  creditState?: InputMaybe<GqlParticipantCreditState>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListScoutCampaignCreditAllocationsQuery = {
  __typename?: 'Query';
  scoutCampaignCreditAllocations: {
    __typename?: 'ParticipantSalesCreditConnection';
    items: Array<{
      __typename?: 'ParticipantSalesCredit';
      showAndSellId: string;
      unitCampaignId: string;
      campaignId: string;
      profileId: string;
      actualMinutes: number;
      amountCents: number;
      creditState: GqlParticipantCreditState;
      eventVersion: number;
      updatedAt: string;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlMyScoutCustodyQueryVariables = Exact<{
  profileId: Scalars['ID']['input'];
  unitCampaignId: Scalars['ID']['input'];
}>;

export type GqlMyScoutCustodyQuery = {
  __typename?: 'Query';
  myScoutCustody: Array<{
    __typename?: 'ScoutCustodyBalance';
    unitCampaignId: string;
    productId: string;
    profileId: string;
    campaignId: string;
    withScoutQty: number;
    version: number;
  }>;
};

export type GqlMyScoutCustodyScopesQueryVariables = Exact<{
  profileId: Scalars['ID']['input'];
}>;

export type GqlMyScoutCustodyScopesQuery = {
  __typename?: 'Query';
  myScoutCustodyScopes: Array<{
    __typename?: 'ScoutCustodyScope';
    unitCampaignId: string;
    profileId: string;
    campaignId: string;
  }>;
};

export type GqlListUnitCampaignOrderLinesQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  campaignId?: InputMaybe<Scalars['ID']['input']>;
  profileId?: InputMaybe<Scalars['ID']['input']>;
  productId?: InputMaybe<Scalars['ID']['input']>;
  fulfilled?: InputMaybe<Scalars['Boolean']['input']>;
  dateRange?: InputMaybe<GqlDateRangeFilter>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListUnitCampaignOrderLinesQuery = {
  __typename?: 'Query';
  unitCampaignOrderLines: {
    __typename?: 'AdminOrderLineFactConnection';
    items: Array<{
      __typename?: 'AdminOrderLineFact';
      orderId: string;
      campaignId: string;
      profileId: string;
      unitId?: string | null | undefined;
      unitCampaignId?: string | null | undefined;
      productId: string;
      productName: string;
      lineItemId?: string | null | undefined;
      quantity: number;
      fulfilledQuantity: number;
      pricePerUnitCents: number;
      subtotalCents: number;
      orderTotalCents: number;
      paymentMethod: string;
      orderDate: string;
      fulfillmentVersion: number;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlRecordInventoryReceiptMutationVariables = Exact<{
  input: GqlRecordInventoryReceiptInput;
}>;

export type GqlRecordInventoryReceiptMutation = {
  __typename?: 'Mutation';
  recordInventoryReceipt: {
    __typename?: 'InventoryPosition';
    unitCampaignId: string;
    productId: string;
    kernelPhysicalQty: number;
    soldInPossessionQty: number;
    councilOnOrderQty: number;
    version: number;
    createdAt?: string | null | undefined;
    updatedAt?: string | null | undefined;
    sellableKernelQty: number;
    assignedOpenQty: number;
    unassignedKernelQty: number;
    assignmentOverageQty: number;
    withScoutQty: number;
    totalUnitOwnedUndeliveredQty: number;
  };
};

export type GqlAdjustInventoryMutationVariables = Exact<{
  input: GqlAdjustInventoryInput;
}>;

export type GqlAdjustInventoryMutation = {
  __typename?: 'Mutation';
  adjustInventory: {
    __typename?: 'InventoryPosition';
    unitCampaignId: string;
    productId: string;
    kernelPhysicalQty: number;
    soldInPossessionQty: number;
    councilOnOrderQty: number;
    version: number;
    createdAt?: string | null | undefined;
    updatedAt?: string | null | undefined;
    sellableKernelQty: number;
    assignedOpenQty: number;
    unassignedKernelQty: number;
    assignmentOverageQty: number;
    withScoutQty: number;
    totalUnitOwnedUndeliveredQty: number;
  };
};

export type GqlAdjustCouncilOnOrderMutationVariables = Exact<{
  input: GqlAdjustCouncilOnOrderInput;
}>;

export type GqlAdjustCouncilOnOrderMutation = {
  __typename?: 'Mutation';
  adjustCouncilOnOrder: {
    __typename?: 'InventoryPosition';
    unitCampaignId: string;
    productId: string;
    kernelPhysicalQty: number;
    soldInPossessionQty: number;
    councilOnOrderQty: number;
    version: number;
    createdAt?: string | null | undefined;
    updatedAt?: string | null | undefined;
    sellableKernelQty: number;
    assignedOpenQty: number;
    unassignedKernelQty: number;
    assignmentOverageQty: number;
    withScoutQty: number;
    totalUnitOwnedUndeliveredQty: number;
  };
};

export type GqlIssueStockToScoutMutationVariables = Exact<{
  input: GqlIssueStockToScoutInput;
}>;

export type GqlIssueStockToScoutMutation = {
  __typename?: 'Mutation';
  issueStockToScout: {
    __typename?: 'IssueStockToScoutPayload';
    inventoryPosition: {
      __typename?: 'InventoryPosition';
      unitCampaignId: string;
      productId: string;
      kernelPhysicalQty: number;
      soldInPossessionQty: number;
      councilOnOrderQty: number;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
      sellableKernelQty: number;
      assignedOpenQty: number;
      unassignedKernelQty: number;
      assignmentOverageQty: number;
      withScoutQty: number;
      totalUnitOwnedUndeliveredQty: number;
    };
    custodyBalance: {
      __typename?: 'ScoutCustodyBalance';
      unitCampaignId: string;
      productId: string;
      profileId: string;
      campaignId: string;
      withScoutQty: number;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
    };
  };
};

export type GqlReturnStockFromScoutMutationVariables = Exact<{
  input: GqlReturnStockFromScoutInput;
}>;

export type GqlReturnStockFromScoutMutation = {
  __typename?: 'Mutation';
  returnStockFromScout: {
    __typename?: 'ReturnStockFromScoutPayload';
    inventoryPositions: Array<{
      __typename?: 'InventoryPosition';
      unitCampaignId: string;
      productId: string;
      kernelPhysicalQty: number;
      soldInPossessionQty: number;
      councilOnOrderQty: number;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
      sellableKernelQty: number;
      assignedOpenQty: number;
      unassignedKernelQty: number;
      assignmentOverageQty: number;
      withScoutQty: number;
      totalUnitOwnedUndeliveredQty: number;
    }>;
    custodyBalances: Array<{
      __typename?: 'ScoutCustodyBalance';
      unitCampaignId: string;
      productId: string;
      profileId: string;
      campaignId: string;
      withScoutQty: number;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
    }>;
  };
};

export type GqlOrderWriteStateFragment = {
  __typename?: 'Order';
  orderId: string;
  fulfillmentVersion?: number | null | undefined;
  lineItems: Array<{
    __typename?: 'LineItem';
    lineItemId?: string | null | undefined;
    productId: string;
    quantity: number;
    fulfilledQuantity?: number | null | undefined;
  }>;
};

export type GqlUnitOrderWriteStateFragment = {
  __typename?: 'UnitOrder';
  orderId: string;
  fulfillmentVersion?: number | null | undefined;
  lineItems: Array<{
    __typename?: 'UnitOrderLine';
    lineItemId?: string | null | undefined;
    productId: string;
    quantity: number;
    fulfilledQuantity: number;
  }>;
};

export type GqlRecordCustodySaleMutationVariables = Exact<{
  input: GqlCreateOrderInput;
}>;

export type GqlRecordCustodySaleMutation = {
  __typename?: 'Mutation';
  createOrder: {
    __typename?: 'Order';
    orderId: string;
    fulfillmentVersion?: number | null | undefined;
    lineItems: Array<{
      __typename?: 'LineItem';
      lineItemId?: string | null | undefined;
      productId: string;
      quantity: number;
      fulfilledQuantity?: number | null | undefined;
    }>;
  };
};

export type GqlFulfillIndividualOrderLineMutationVariables = Exact<{
  input: GqlFulfillIndividualOrderLineInput;
}>;

export type GqlFulfillIndividualOrderLineMutation = {
  __typename?: 'Mutation';
  fulfillIndividualOrderLine: {
    __typename?: 'FulfillIndividualOrderLinePayload';
    order: {
      __typename?: 'UnitOrder';
      orderId: string;
      fulfillmentVersion?: number | null | undefined;
      lineItems: Array<{
        __typename?: 'UnitOrderLine';
        lineItemId?: string | null | undefined;
        productId: string;
        quantity: number;
        fulfilledQuantity: number;
      }>;
    };
    fulfillment: {
      __typename?: 'OrderFulfillment';
      fulfillmentId: string;
      orderId: string;
      campaignId: string;
      profileId: string;
      unitId?: string | null | undefined;
      unitCampaignId?: string | null | undefined;
      lineItemId: string;
      productId: string;
      recordType: GqlOrderFulfillmentRecordType;
      quantity: number;
      source: GqlOrderFulfillmentSource;
      inventoryMovementId?: string | null | undefined;
      reversalOfFulfillmentId?: string | null | undefined;
      actorAccountId: string;
      createdAt: string;
    };
    inventoryPosition?:
      | {
          __typename?: 'InventoryPosition';
          unitCampaignId: string;
          productId: string;
          kernelPhysicalQty: number;
          soldInPossessionQty: number;
          councilOnOrderQty: number;
          version: number;
          createdAt?: string | null | undefined;
          updatedAt?: string | null | undefined;
          sellableKernelQty: number;
          assignedOpenQty: number;
          unassignedKernelQty: number;
          assignmentOverageQty: number;
          withScoutQty: number;
          totalUnitOwnedUndeliveredQty: number;
        }
      | null
      | undefined;
  };
};

export type GqlReverseIndividualOrderFulfillmentMutationVariables = Exact<{
  input: GqlReverseIndividualOrderFulfillmentInput;
}>;

export type GqlReverseIndividualOrderFulfillmentMutation = {
  __typename?: 'Mutation';
  reverseIndividualOrderFulfillment: {
    __typename?: 'ReverseIndividualOrderFulfillmentPayload';
    order: {
      __typename?: 'UnitOrder';
      orderId: string;
      fulfillmentVersion?: number | null | undefined;
      lineItems: Array<{
        __typename?: 'UnitOrderLine';
        lineItemId?: string | null | undefined;
        productId: string;
        quantity: number;
        fulfilledQuantity: number;
      }>;
    };
    reversal: {
      __typename?: 'OrderFulfillment';
      fulfillmentId: string;
      orderId: string;
      campaignId: string;
      profileId: string;
      unitId?: string | null | undefined;
      unitCampaignId?: string | null | undefined;
      lineItemId: string;
      productId: string;
      recordType: GqlOrderFulfillmentRecordType;
      quantity: number;
      source: GqlOrderFulfillmentSource;
      inventoryMovementId?: string | null | undefined;
      reversalOfFulfillmentId?: string | null | undefined;
      actorAccountId: string;
      createdAt: string;
    };
    inventoryPosition?:
      | {
          __typename?: 'InventoryPosition';
          unitCampaignId: string;
          productId: string;
          kernelPhysicalQty: number;
          soldInPossessionQty: number;
          councilOnOrderQty: number;
          version: number;
          createdAt?: string | null | undefined;
          updatedAt?: string | null | undefined;
          sellableKernelQty: number;
          assignedOpenQty: number;
          unassignedKernelQty: number;
          assignmentOverageQty: number;
          withScoutQty: number;
          totalUnitOwnedUndeliveredQty: number;
        }
      | null
      | undefined;
  };
};

export type GqlShowAndSellAllocationFieldsFragment = {
  __typename?: 'ShowAndSellAllocation';
  unitCampaignId: string;
  productId: string;
  showAndSellId: string;
  startAt: string;
  endAt: string;
  status: GqlAllocationStatus;
  allocatedQty: number;
  soldQty: number;
  releasedQty: number;
  remainingQty: number;
  version: number;
  createdAt?: string | null | undefined;
  updatedAt?: string | null | undefined;
};

export type GqlShowAndSellSlotFieldsFragment = {
  __typename?: 'ShowAndSellSlot';
  showAndSellId: string;
  slotId: string;
  label?: string | null | undefined;
  startAt: string;
  endAt: string;
  capacity: number;
  activeSignupCount: number;
  version: number;
  createdAt?: string | null | undefined;
  updatedAt?: string | null | undefined;
};

export type GqlShowAndSellSignupFieldsFragment = {
  __typename?: 'ShowAndSellSignup';
  showAndSellId: string;
  slotId: string;
  profileId: string;
  unitCampaignId: string;
  campaignId: string;
  status: GqlSignupStatus;
  actualMinutes: number;
  signedUpByAccountId: string;
  confirmedByAccountId?: string | null | undefined;
  confirmedAt?: string | null | undefined;
  version: number;
  createdAt?: string | null | undefined;
  updatedAt?: string | null | undefined;
};

export type GqlShowAndSellAdminFieldsFragment = {
  __typename?: 'ShowAndSellAdmin';
  showAndSellId: string;
  unitId: string;
  unitCampaignId: string;
  locationName: string;
  address?: string | null | undefined;
  startAt: string;
  endAt: string;
  status: GqlShowAndSellStatus;
  splitMethod: GqlSplitMethod;
  weOweEnabled: boolean;
  productIds: Array<string>;
  version: number;
  createdAt: string;
  updatedAt: string;
  createdByAccountId: string;
  updatedByAccountId: string;
  cancelledByAccountId?: string | null | undefined;
  cancelledAt?: string | null | undefined;
  cancellationReason?: string | null | undefined;
  allocations: Array<{
    __typename?: 'ShowAndSellAllocation';
    unitCampaignId: string;
    productId: string;
    showAndSellId: string;
    startAt: string;
    endAt: string;
    status: GqlAllocationStatus;
    allocatedQty: number;
    soldQty: number;
    releasedQty: number;
    remainingQty: number;
    version: number;
    createdAt?: string | null | undefined;
    updatedAt?: string | null | undefined;
  }>;
  slots: Array<{
    __typename?: 'ShowAndSellSlot';
    showAndSellId: string;
    slotId: string;
    label?: string | null | undefined;
    startAt: string;
    endAt: string;
    capacity: number;
    activeSignupCount: number;
    version: number;
    createdAt?: string | null | undefined;
    updatedAt?: string | null | undefined;
  }>;
};

export type GqlShowAndSellWorkPreviewFieldsFragment = {
  __typename?: 'ShowAndSellWorkPreview';
  eventVersion: number;
  totalConfirmedMinutes: number;
  confirmedWorkRows: number;
  confirmedParticipants: number;
  minimumFinalizationActions: number;
};

export type GqlParticipantSignupFieldsFragment = {
  __typename?: 'ParticipantSignup';
  showAndSellId: string;
  slotId: string;
  startAt: string;
  endAt: string;
  status: GqlSignupStatus;
  actualMinutes: number;
  signupVersion: number;
};

export type GqlGetShowAndSellQueryVariables = Exact<{
  showAndSellId: Scalars['ID']['input'];
}>;

export type GqlGetShowAndSellQuery = {
  __typename?: 'Query';
  showAndSell: {
    __typename?: 'ShowAndSellAdmin';
    showAndSellId: string;
    unitId: string;
    unitCampaignId: string;
    locationName: string;
    address?: string | null | undefined;
    startAt: string;
    endAt: string;
    status: GqlShowAndSellStatus;
    splitMethod: GqlSplitMethod;
    weOweEnabled: boolean;
    productIds: Array<string>;
    version: number;
    createdAt: string;
    updatedAt: string;
    createdByAccountId: string;
    updatedByAccountId: string;
    cancelledByAccountId?: string | null | undefined;
    cancelledAt?: string | null | undefined;
    cancellationReason?: string | null | undefined;
    allocations: Array<{
      __typename?: 'ShowAndSellAllocation';
      unitCampaignId: string;
      productId: string;
      showAndSellId: string;
      startAt: string;
      endAt: string;
      status: GqlAllocationStatus;
      allocatedQty: number;
      soldQty: number;
      releasedQty: number;
      remainingQty: number;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
    }>;
    slots: Array<{
      __typename?: 'ShowAndSellSlot';
      showAndSellId: string;
      slotId: string;
      label?: string | null | undefined;
      startAt: string;
      endAt: string;
      capacity: number;
      activeSignupCount: number;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
    }>;
  };
};

export type GqlListShowAndSellsQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  status?: InputMaybe<GqlShowAndSellStatus>;
  dateRange?: InputMaybe<GqlDateRangeFilter>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListShowAndSellsQuery = {
  __typename?: 'Query';
  showAndSells: {
    __typename?: 'ShowAndSellAdminConnection';
    items: Array<{
      __typename?: 'ShowAndSellAdmin';
      showAndSellId: string;
      unitId: string;
      unitCampaignId: string;
      locationName: string;
      address?: string | null | undefined;
      startAt: string;
      endAt: string;
      status: GqlShowAndSellStatus;
      splitMethod: GqlSplitMethod;
      weOweEnabled: boolean;
      openAllocationCount: number;
      slotCount: number;
      version: number;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlCreateShowAndSellMutationVariables = Exact<{
  input: GqlCreateShowAndSellInput;
}>;

export type GqlCreateShowAndSellMutation = {
  __typename?: 'Mutation';
  createShowAndSell: {
    __typename?: 'ShowAndSellAdmin';
    showAndSellId: string;
    unitId: string;
    unitCampaignId: string;
    locationName: string;
    address?: string | null | undefined;
    startAt: string;
    endAt: string;
    status: GqlShowAndSellStatus;
    splitMethod: GqlSplitMethod;
    weOweEnabled: boolean;
    productIds: Array<string>;
    version: number;
    createdAt: string;
    updatedAt: string;
    createdByAccountId: string;
    updatedByAccountId: string;
    cancelledByAccountId?: string | null | undefined;
    cancelledAt?: string | null | undefined;
    cancellationReason?: string | null | undefined;
    allocations: Array<{
      __typename?: 'ShowAndSellAllocation';
      unitCampaignId: string;
      productId: string;
      showAndSellId: string;
      startAt: string;
      endAt: string;
      status: GqlAllocationStatus;
      allocatedQty: number;
      soldQty: number;
      releasedQty: number;
      remainingQty: number;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
    }>;
    slots: Array<{
      __typename?: 'ShowAndSellSlot';
      showAndSellId: string;
      slotId: string;
      label?: string | null | undefined;
      startAt: string;
      endAt: string;
      capacity: number;
      activeSignupCount: number;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
    }>;
  };
};

export type GqlUpdateShowAndSellMutationVariables = Exact<{
  input: GqlUpdateShowAndSellInput;
}>;

export type GqlUpdateShowAndSellMutation = {
  __typename?: 'Mutation';
  updateShowAndSell: {
    __typename?: 'ShowAndSellAdmin';
    showAndSellId: string;
    unitId: string;
    unitCampaignId: string;
    locationName: string;
    address?: string | null | undefined;
    startAt: string;
    endAt: string;
    status: GqlShowAndSellStatus;
    splitMethod: GqlSplitMethod;
    weOweEnabled: boolean;
    productIds: Array<string>;
    version: number;
    createdAt: string;
    updatedAt: string;
    createdByAccountId: string;
    updatedByAccountId: string;
    cancelledByAccountId?: string | null | undefined;
    cancelledAt?: string | null | undefined;
    cancellationReason?: string | null | undefined;
    allocations: Array<{
      __typename?: 'ShowAndSellAllocation';
      unitCampaignId: string;
      productId: string;
      showAndSellId: string;
      startAt: string;
      endAt: string;
      status: GqlAllocationStatus;
      allocatedQty: number;
      soldQty: number;
      releasedQty: number;
      remainingQty: number;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
    }>;
    slots: Array<{
      __typename?: 'ShowAndSellSlot';
      showAndSellId: string;
      slotId: string;
      label?: string | null | undefined;
      startAt: string;
      endAt: string;
      capacity: number;
      activeSignupCount: number;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
    }>;
  };
};

export type GqlCancelShowAndSellMutationVariables = Exact<{
  input: GqlCancelShowAndSellInput;
}>;

export type GqlCancelShowAndSellMutation = {
  __typename?: 'Mutation';
  cancelShowAndSell: {
    __typename?: 'CancelShowAndSellPayload';
    event: {
      __typename?: 'ShowAndSellAdmin';
      showAndSellId: string;
      unitId: string;
      unitCampaignId: string;
      locationName: string;
      address?: string | null | undefined;
      startAt: string;
      endAt: string;
      status: GqlShowAndSellStatus;
      splitMethod: GqlSplitMethod;
      weOweEnabled: boolean;
      productIds: Array<string>;
      version: number;
      createdAt: string;
      updatedAt: string;
      createdByAccountId: string;
      updatedByAccountId: string;
      cancelledByAccountId?: string | null | undefined;
      cancelledAt?: string | null | undefined;
      cancellationReason?: string | null | undefined;
      allocations: Array<{
        __typename?: 'ShowAndSellAllocation';
        unitCampaignId: string;
        productId: string;
        showAndSellId: string;
        startAt: string;
        endAt: string;
        status: GqlAllocationStatus;
        allocatedQty: number;
        soldQty: number;
        releasedQty: number;
        remainingQty: number;
        version: number;
        createdAt?: string | null | undefined;
        updatedAt?: string | null | undefined;
      }>;
      slots: Array<{
        __typename?: 'ShowAndSellSlot';
        showAndSellId: string;
        slotId: string;
        label?: string | null | undefined;
        startAt: string;
        endAt: string;
        capacity: number;
        activeSignupCount: number;
        version: number;
        createdAt?: string | null | undefined;
        updatedAt?: string | null | undefined;
      }>;
    };
    releasedAllocations: Array<{
      __typename?: 'ShowAndSellAllocation';
      unitCampaignId: string;
      productId: string;
      showAndSellId: string;
      startAt: string;
      endAt: string;
      status: GqlAllocationStatus;
      allocatedQty: number;
      soldQty: number;
      releasedQty: number;
      remainingQty: number;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
    }>;
    cancelledSignups: Array<{
      __typename?: 'ShowAndSellSignup';
      showAndSellId: string;
      slotId: string;
      profileId: string;
      unitCampaignId: string;
      campaignId: string;
      status: GqlSignupStatus;
      actualMinutes: number;
      signedUpByAccountId: string;
      confirmedByAccountId?: string | null | undefined;
      confirmedAt?: string | null | undefined;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
    }>;
  };
};

export type GqlAssignShowAndSellInventoryMutationVariables = Exact<{
  input: GqlAssignShowAndSellInventoryInput;
}>;

export type GqlAssignShowAndSellInventoryMutation = {
  __typename?: 'Mutation';
  assignShowAndSellInventory: {
    __typename?: 'AssignShowAndSellInventoryPayload';
    allocations: Array<{
      __typename?: 'ShowAndSellAllocation';
      unitCampaignId: string;
      productId: string;
      showAndSellId: string;
      startAt: string;
      endAt: string;
      status: GqlAllocationStatus;
      allocatedQty: number;
      soldQty: number;
      releasedQty: number;
      remainingQty: number;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
    }>;
    inventoryPositions: Array<{
      __typename?: 'InventoryPosition';
      unitCampaignId: string;
      productId: string;
      kernelPhysicalQty: number;
      soldInPossessionQty: number;
      councilOnOrderQty: number;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
      sellableKernelQty: number;
      assignedOpenQty: number;
      unassignedKernelQty: number;
      assignmentOverageQty: number;
      withScoutQty: number;
      totalUnitOwnedUndeliveredQty: number;
    }>;
    warnings: Array<{
      __typename?: 'AllocationWarning';
      code: string;
      productId: string;
      currentStockQty: number;
      assignedQty: number;
      overageQty: number;
      message: string;
    }>;
  };
};

export type GqlListEventInventoryAllocationsQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  productId?: InputMaybe<Scalars['ID']['input']>;
  showAndSellId?: InputMaybe<Scalars['ID']['input']>;
  status?: InputMaybe<GqlAllocationStatus>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListEventInventoryAllocationsQuery = {
  __typename?: 'Query';
  eventInventoryAllocations: {
    __typename?: 'EventInventoryAllocationConnection';
    items: Array<{
      __typename?: 'ShowAndSellAllocation';
      unitCampaignId: string;
      productId: string;
      showAndSellId: string;
      startAt: string;
      endAt: string;
      status: GqlAllocationStatus;
      allocatedQty: number;
      soldQty: number;
      releasedQty: number;
      remainingQty: number;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlUpsertShowAndSellSlotMutationVariables = Exact<{
  input: GqlUpsertShowAndSellSlotInput;
}>;

export type GqlUpsertShowAndSellSlotMutation = {
  __typename?: 'Mutation';
  upsertShowAndSellSlot: {
    __typename?: 'ShowAndSellSlot';
    showAndSellId: string;
    slotId: string;
    label?: string | null | undefined;
    startAt: string;
    endAt: string;
    capacity: number;
    activeSignupCount: number;
    version: number;
    createdAt?: string | null | undefined;
    updatedAt?: string | null | undefined;
  };
};

export type GqlDeleteShowAndSellSlotMutationVariables = Exact<{
  input: GqlDeleteShowAndSellSlotInput;
}>;

export type GqlDeleteShowAndSellSlotMutation = { __typename?: 'Mutation'; deleteShowAndSellSlot: boolean };

export type GqlListShowAndSellSignupsQueryVariables = Exact<{
  showAndSellId: Scalars['ID']['input'];
  status?: InputMaybe<GqlSignupStatus>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListShowAndSellSignupsQuery = {
  __typename?: 'Query';
  showAndSellSignups: {
    __typename?: 'ShowAndSellSignupConnection';
    items: Array<{
      __typename?: 'ShowAndSellSignup';
      showAndSellId: string;
      slotId: string;
      profileId: string;
      unitCampaignId: string;
      campaignId: string;
      status: GqlSignupStatus;
      actualMinutes: number;
      signedUpByAccountId: string;
      confirmedByAccountId?: string | null | undefined;
      confirmedAt?: string | null | undefined;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlSignupScoutForShowAndSellSlotMutationVariables = Exact<{
  input: GqlSignupShowAndSellSlotInput;
}>;

export type GqlSignupScoutForShowAndSellSlotMutation = {
  __typename?: 'Mutation';
  signupScoutForShowAndSellSlot: {
    __typename?: 'ParticipantSignup';
    showAndSellId: string;
    slotId: string;
    startAt: string;
    endAt: string;
    status: GqlSignupStatus;
    actualMinutes: number;
    signupVersion: number;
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
    startAt: string;
    endAt: string;
    status: GqlSignupStatus;
    actualMinutes: number;
    signupVersion: number;
  };
};

export type GqlConfirmShowAndSellWorkMutationVariables = Exact<{
  input: GqlConfirmShowAndSellWorkInput;
}>;

export type GqlConfirmShowAndSellWorkMutation = {
  __typename?: 'Mutation';
  confirmShowAndSellWork: {
    __typename?: 'ConfirmShowAndSellWorkPayload';
    work: Array<{
      __typename?: 'ShowAndSellSignup';
      showAndSellId: string;
      slotId: string;
      profileId: string;
      unitCampaignId: string;
      campaignId: string;
      status: GqlSignupStatus;
      actualMinutes: number;
      signedUpByAccountId: string;
      confirmedByAccountId?: string | null | undefined;
      confirmedAt?: string | null | undefined;
      version: number;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
    }>;
    preview: {
      __typename?: 'ShowAndSellWorkPreview';
      eventVersion: number;
      totalConfirmedMinutes: number;
      confirmedWorkRows: number;
      confirmedParticipants: number;
      minimumFinalizationActions: number;
    };
  };
};

export type GqlShowAndSellOpportunityFieldsFragment = {
  __typename?: 'ShowAndSellOpportunity';
  showAndSellId: string;
  locationName: string;
  address?: string | null | undefined;
  startAt: string;
  endAt: string;
  status: GqlShowAndSellStatus;
  splitMethod: GqlSplitMethod;
  weOweEnabled: boolean;
  timezone: string;
  eventVersion: number;
  slots: Array<{
    __typename?: 'ShowAndSellOpportunitySlot';
    slotId: string;
    label?: string | null | undefined;
    startAt: string;
    endAt: string;
    capacity: number;
    openCapacity: number;
  }>;
  mySignups: Array<{
    __typename?: 'ParticipantSignup';
    showAndSellId: string;
    slotId: string;
    startAt: string;
    endAt: string;
    status: GqlSignupStatus;
    actualMinutes: number;
    signupVersion: number;
  }>;
};

export type GqlListScoutCampaignJoinsQueryVariables = Exact<{
  profileId: Scalars['ID']['input'];
  limit?: InputMaybe<Scalars['Int']['input']>;
  nextToken?: InputMaybe<Scalars['String']['input']>;
}>;

export type GqlListScoutCampaignJoinsQuery = {
  __typename?: 'Query';
  listCampaignsByProfile: {
    __typename?: 'CampaignConnection';
    nextToken?: string | null | undefined;
    campaigns: Array<{
      __typename?: 'Campaign';
      campaignId: string;
      campaignName: string;
      campaignYear: number;
      isActive: boolean;
      unitCampaignId?: string | null | undefined;
    }>;
  };
};

export type GqlListJoinCampaignsByProfileQueryVariables = Exact<{
  profileId: Scalars['ID']['input'];
  limit?: InputMaybe<Scalars['Int']['input']>;
  nextToken?: InputMaybe<Scalars['String']['input']>;
}>;

export type GqlListJoinCampaignsByProfileQuery = {
  __typename?: 'Query';
  listCampaignsByProfile: {
    __typename?: 'CampaignConnection';
    nextToken?: string | null | undefined;
    campaigns: Array<{
      __typename?: 'Campaign';
      campaignId: string;
      campaignName: string;
      campaignYear: number;
      createdAt: string;
      catalogId: string;
      isActive: boolean;
      unitCampaignId?: string | null | undefined;
      catalog?: { __typename?: 'Catalog'; catalogName: string } | null | undefined;
    }>;
  };
};

export type GqlListUnitCampaignOpportunitiesQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  includePast?: InputMaybe<Scalars['Boolean']['input']>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListUnitCampaignOpportunitiesQuery = {
  __typename?: 'Query';
  unitCampaignOpportunities: {
    __typename?: 'ShowAndSellOpportunityConnection';
    items: Array<{
      __typename?: 'ShowAndSellOpportunity';
      showAndSellId: string;
      locationName: string;
      address?: string | null | undefined;
      startAt: string;
      endAt: string;
      status: GqlShowAndSellStatus;
      splitMethod: GqlSplitMethod;
      weOweEnabled: boolean;
      timezone: string;
      eventVersion: number;
      slots: Array<{
        __typename?: 'ShowAndSellOpportunitySlot';
        slotId: string;
        label?: string | null | undefined;
        startAt: string;
        endAt: string;
        capacity: number;
        openCapacity: number;
      }>;
      mySignups: Array<{
        __typename?: 'ParticipantSignup';
        showAndSellId: string;
        slotId: string;
        startAt: string;
        endAt: string;
        status: GqlSignupStatus;
        actualMinutes: number;
        signupVersion: number;
      }>;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlGetShowAndSellOpportunityQueryVariables = Exact<{
  showAndSellId: Scalars['ID']['input'];
  profileId: Scalars['ID']['input'];
}>;

export type GqlGetShowAndSellOpportunityQuery = {
  __typename?: 'Query';
  showAndSellOpportunity: {
    __typename?: 'ShowAndSellOpportunity';
    showAndSellId: string;
    locationName: string;
    address?: string | null | undefined;
    startAt: string;
    endAt: string;
    status: GqlShowAndSellStatus;
    splitMethod: GqlSplitMethod;
    weOweEnabled: boolean;
    timezone: string;
    eventVersion: number;
    slots: Array<{
      __typename?: 'ShowAndSellOpportunitySlot';
      slotId: string;
      label?: string | null | undefined;
      startAt: string;
      endAt: string;
      capacity: number;
      openCapacity: number;
    }>;
    mySignups: Array<{
      __typename?: 'ParticipantSignup';
      showAndSellId: string;
      slotId: string;
      startAt: string;
      endAt: string;
      status: GqlSignupStatus;
      actualMinutes: number;
      signupVersion: number;
    }>;
  };
};

export type GqlParticipantCommitmentFieldsFragment = {
  __typename?: 'ParticipantCommitment';
  showAndSellId: string;
  slotId: string;
  startAt: string;
  endAt: string;
  status: GqlSignupStatus;
  signupVersion: number;
};

export type GqlListMyScoutCommitmentsQueryVariables = Exact<{
  profileId: Scalars['ID']['input'];
  unitId?: InputMaybe<Scalars['ID']['input']>;
  includeCancelled?: InputMaybe<Scalars['Boolean']['input']>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListMyScoutCommitmentsQuery = {
  __typename?: 'Query';
  myScoutCommitments: {
    __typename?: 'ParticipantCommitmentConnection';
    items: Array<{
      __typename?: 'ParticipantCommitment';
      showAndSellId: string;
      slotId: string;
      startAt: string;
      endAt: string;
      status: GqlSignupStatus;
      signupVersion: number;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlGetSignupCalendarDataQueryVariables = Exact<{
  showAndSellId: Scalars['ID']['input'];
  slotId: Scalars['ID']['input'];
  profileId: Scalars['ID']['input'];
}>;

export type GqlGetSignupCalendarDataQuery = {
  __typename?: 'Query';
  showAndSellSignupCalendarData: {
    __typename?: 'CalendarInviteData';
    unitId: string;
    unitDisplayName?: string | null | undefined;
    unitCampaignId: string;
    unitCampaignName: string;
    showAndSellId: string;
    slotId: string;
    profileId: string;
    slotLabel?: string | null | undefined;
    locationName: string;
    address?: string | null | undefined;
    timezone: string;
    slotStartAt: string;
    slotEndAt: string;
  };
};

export type GqlShowAndSellSaleLineFieldsFragment = {
  __typename?: 'ShowAndSellSaleLine';
  lineItemId: string;
  productId: string;
  productNameSnapshot: string;
  unitPriceCentsSnapshot: number;
  immediateQty: number;
  weOweQty: number;
  subtotalCents: number;
};

export type GqlShowAndSellSaleFieldsFragment = {
  __typename?: 'ShowAndSellSale';
  saleId: string;
  showAndSellId: string;
  unitId: string;
  unitCampaignId: string;
  saleAt: string;
  enteredByAccountId: string;
  buyerName?: string | null | undefined;
  buyerPhone?: string | null | undefined;
  buyerEmail?: string | null | undefined;
  totalCents: number;
  revision: number;
  status: GqlSaleStatus;
  voidedByAccountId?: string | null | undefined;
  voidedAt?: string | null | undefined;
  createdAt?: string | null | undefined;
  updatedAt?: string | null | undefined;
  expectedCashCents: number;
  lineItems: Array<{
    __typename?: 'ShowAndSellSaleLine';
    lineItemId: string;
    productId: string;
    productNameSnapshot: string;
    unitPriceCentsSnapshot: number;
    immediateQty: number;
    weOweQty: number;
    subtotalCents: number;
  }>;
  paymentMethodSnapshot: {
    __typename?: 'SalePaymentSnapshot';
    methodCode: string;
    displayName: string;
    otherDetails?: string | null | undefined;
  };
};

export type GqlWeOweObligationFieldsFragment = {
  __typename?: 'WeOweObligation';
  weOweId: string;
  unitCampaignId: string;
  showAndSellId: string;
  saleId: string;
  lineItemId: string;
  buyerName: string;
  productId: string;
  productNameSnapshot: string;
  originalQty: number;
  fulfilledQty: number;
  cancelledQty: number;
  reservedQty: number;
  remainingQty: number;
  uncoveredQty: number;
  valueCentsSnapshot: number;
  status: GqlWeOweStatus;
  closeReason?: GqlWeOweCloseReason | null | undefined;
  version: number;
  createdAt?: string | null | undefined;
  closedAt?: string | null | undefined;
};

export type GqlListShowAndSellSalesQueryVariables = Exact<{
  showAndSellId: Scalars['ID']['input'];
  status?: InputMaybe<GqlSaleStatus>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListShowAndSellSalesQuery = {
  __typename?: 'Query';
  showAndSellSales: {
    __typename?: 'ShowAndSellSaleConnection';
    items: Array<{
      __typename?: 'ShowAndSellSale';
      saleId: string;
      showAndSellId: string;
      unitId: string;
      unitCampaignId: string;
      saleAt: string;
      enteredByAccountId: string;
      buyerName?: string | null | undefined;
      buyerPhone?: string | null | undefined;
      buyerEmail?: string | null | undefined;
      totalCents: number;
      revision: number;
      status: GqlSaleStatus;
      voidedByAccountId?: string | null | undefined;
      voidedAt?: string | null | undefined;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
      expectedCashCents: number;
      lineItems: Array<{
        __typename?: 'ShowAndSellSaleLine';
        lineItemId: string;
        productId: string;
        productNameSnapshot: string;
        unitPriceCentsSnapshot: number;
        immediateQty: number;
        weOweQty: number;
        subtotalCents: number;
      }>;
      paymentMethodSnapshot: {
        __typename?: 'SalePaymentSnapshot';
        methodCode: string;
        displayName: string;
        otherDetails?: string | null | undefined;
      };
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlListWeOweObligationsQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  showAndSellId?: InputMaybe<Scalars['ID']['input']>;
  productId?: InputMaybe<Scalars['ID']['input']>;
  status?: InputMaybe<GqlWeOweStatus>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListWeOweObligationsQuery = {
  __typename?: 'Query';
  weOweObligations: {
    __typename?: 'WeOweObligationConnection';
    items: Array<{
      __typename?: 'WeOweObligation';
      weOweId: string;
      unitCampaignId: string;
      showAndSellId: string;
      saleId: string;
      lineItemId: string;
      buyerName: string;
      productId: string;
      productNameSnapshot: string;
      originalQty: number;
      fulfilledQty: number;
      cancelledQty: number;
      reservedQty: number;
      remainingQty: number;
      uncoveredQty: number;
      valueCentsSnapshot: number;
      status: GqlWeOweStatus;
      closeReason?: GqlWeOweCloseReason | null | undefined;
      version: number;
      createdAt?: string | null | undefined;
      closedAt?: string | null | undefined;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlWeOweFulfillmentFieldsFragment = {
  __typename?: 'WeOweFulfillment';
  fulfillmentId: string;
  weOweId: string;
  quantity: number;
  source: GqlWeOweFulfillmentSource;
  inventoryMovementId?: string | null | undefined;
  actorAccountId: string;
  createdAt: string;
};

export type GqlGetWeOweObligationQueryVariables = Exact<{
  weOweId: Scalars['ID']['input'];
}>;

export type GqlGetWeOweObligationQuery = {
  __typename?: 'Query';
  weOweObligation: {
    __typename?: 'WeOweObligationDetail';
    obligation: {
      __typename?: 'WeOweObligation';
      weOweId: string;
      unitCampaignId: string;
      showAndSellId: string;
      saleId: string;
      lineItemId: string;
      buyerName: string;
      productId: string;
      productNameSnapshot: string;
      originalQty: number;
      fulfilledQty: number;
      cancelledQty: number;
      reservedQty: number;
      remainingQty: number;
      uncoveredQty: number;
      valueCentsSnapshot: number;
      status: GqlWeOweStatus;
      closeReason?: GqlWeOweCloseReason | null | undefined;
      version: number;
      createdAt?: string | null | undefined;
      closedAt?: string | null | undefined;
    };
    fulfillments: Array<{
      __typename?: 'WeOweFulfillment';
      fulfillmentId: string;
      weOweId: string;
      quantity: number;
      source: GqlWeOweFulfillmentSource;
      inventoryMovementId?: string | null | undefined;
      actorAccountId: string;
      createdAt: string;
    }>;
  };
};

export type GqlCreateShowAndSellSaleMutationVariables = Exact<{
  input: GqlCreateShowAndSellSaleInput;
}>;

export type GqlCreateShowAndSellSaleMutation = {
  __typename?: 'Mutation';
  createShowAndSellSale: {
    __typename?: 'ShowAndSellSalePayload';
    eventVersion: number;
    draftOnly: boolean;
    sale: {
      __typename?: 'ShowAndSellSale';
      saleId: string;
      showAndSellId: string;
      unitId: string;
      unitCampaignId: string;
      saleAt: string;
      enteredByAccountId: string;
      buyerName?: string | null | undefined;
      buyerPhone?: string | null | undefined;
      buyerEmail?: string | null | undefined;
      totalCents: number;
      revision: number;
      status: GqlSaleStatus;
      voidedByAccountId?: string | null | undefined;
      voidedAt?: string | null | undefined;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
      expectedCashCents: number;
      lineItems: Array<{
        __typename?: 'ShowAndSellSaleLine';
        lineItemId: string;
        productId: string;
        productNameSnapshot: string;
        unitPriceCentsSnapshot: number;
        immediateQty: number;
        weOweQty: number;
        subtotalCents: number;
      }>;
      paymentMethodSnapshot: {
        __typename?: 'SalePaymentSnapshot';
        methodCode: string;
        displayName: string;
        otherDetails?: string | null | undefined;
      };
    };
    warnings: Array<{
      __typename?: 'AllocationWarning';
      productId: string;
      currentStockQty: number;
      assignedQty: number;
      overageQty: number;
      message: string;
    }>;
    obligations: Array<{
      __typename?: 'WeOweObligation';
      weOweId: string;
      unitCampaignId: string;
      showAndSellId: string;
      saleId: string;
      lineItemId: string;
      buyerName: string;
      productId: string;
      productNameSnapshot: string;
      originalQty: number;
      fulfilledQty: number;
      cancelledQty: number;
      reservedQty: number;
      remainingQty: number;
      uncoveredQty: number;
      valueCentsSnapshot: number;
      status: GqlWeOweStatus;
      closeReason?: GqlWeOweCloseReason | null | undefined;
      version: number;
      createdAt?: string | null | undefined;
      closedAt?: string | null | undefined;
    }>;
  };
};

export type GqlCorrectShowAndSellSaleMutationVariables = Exact<{
  input: GqlCorrectShowAndSellSaleInput;
}>;

export type GqlCorrectShowAndSellSaleMutation = {
  __typename?: 'Mutation';
  correctShowAndSellSale: {
    __typename?: 'ShowAndSellSalePayload';
    eventVersion: number;
    draftOnly: boolean;
    sale: {
      __typename?: 'ShowAndSellSale';
      saleId: string;
      showAndSellId: string;
      unitId: string;
      unitCampaignId: string;
      saleAt: string;
      enteredByAccountId: string;
      buyerName?: string | null | undefined;
      buyerPhone?: string | null | undefined;
      buyerEmail?: string | null | undefined;
      totalCents: number;
      revision: number;
      status: GqlSaleStatus;
      voidedByAccountId?: string | null | undefined;
      voidedAt?: string | null | undefined;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
      expectedCashCents: number;
      lineItems: Array<{
        __typename?: 'ShowAndSellSaleLine';
        lineItemId: string;
        productId: string;
        productNameSnapshot: string;
        unitPriceCentsSnapshot: number;
        immediateQty: number;
        weOweQty: number;
        subtotalCents: number;
      }>;
      paymentMethodSnapshot: {
        __typename?: 'SalePaymentSnapshot';
        methodCode: string;
        displayName: string;
        otherDetails?: string | null | undefined;
      };
    };
    priorRevision?:
      | {
          __typename?: 'ShowAndSellSaleRevision';
          saleId: string;
          showAndSellId: string;
          revision: number;
          saleAt: string;
          enteredByAccountId: string;
          buyerName?: string | null | undefined;
          buyerPhone?: string | null | undefined;
          buyerEmail?: string | null | undefined;
          totalCents: number;
          status: GqlSaleStatus;
          correctedByAccountId: string;
          correctedAt: string;
          reason: string;
          lineItems: Array<{
            __typename?: 'ShowAndSellSaleLine';
            lineItemId: string;
            productId: string;
            productNameSnapshot: string;
            unitPriceCentsSnapshot: number;
            immediateQty: number;
            weOweQty: number;
            subtotalCents: number;
          }>;
          paymentMethodSnapshot: {
            __typename?: 'SalePaymentSnapshot';
            methodCode: string;
            displayName: string;
            otherDetails?: string | null | undefined;
          };
        }
      | null
      | undefined;
    warnings: Array<{
      __typename?: 'AllocationWarning';
      productId: string;
      currentStockQty: number;
      assignedQty: number;
      overageQty: number;
      message: string;
    }>;
    obligations: Array<{
      __typename?: 'WeOweObligation';
      weOweId: string;
      unitCampaignId: string;
      showAndSellId: string;
      saleId: string;
      lineItemId: string;
      buyerName: string;
      productId: string;
      productNameSnapshot: string;
      originalQty: number;
      fulfilledQty: number;
      cancelledQty: number;
      reservedQty: number;
      remainingQty: number;
      uncoveredQty: number;
      valueCentsSnapshot: number;
      status: GqlWeOweStatus;
      closeReason?: GqlWeOweCloseReason | null | undefined;
      version: number;
      createdAt?: string | null | undefined;
      closedAt?: string | null | undefined;
    }>;
  };
};

export type GqlVoidShowAndSellSaleMutationVariables = Exact<{
  input: GqlVoidShowAndSellSaleInput;
}>;

export type GqlVoidShowAndSellSaleMutation = {
  __typename?: 'Mutation';
  voidShowAndSellSale: {
    __typename?: 'ShowAndSellSalePayload';
    eventVersion: number;
    draftOnly: boolean;
    sale: {
      __typename?: 'ShowAndSellSale';
      saleId: string;
      showAndSellId: string;
      unitId: string;
      unitCampaignId: string;
      saleAt: string;
      enteredByAccountId: string;
      buyerName?: string | null | undefined;
      buyerPhone?: string | null | undefined;
      buyerEmail?: string | null | undefined;
      totalCents: number;
      revision: number;
      status: GqlSaleStatus;
      voidedByAccountId?: string | null | undefined;
      voidedAt?: string | null | undefined;
      createdAt?: string | null | undefined;
      updatedAt?: string | null | undefined;
      expectedCashCents: number;
      lineItems: Array<{
        __typename?: 'ShowAndSellSaleLine';
        lineItemId: string;
        productId: string;
        productNameSnapshot: string;
        unitPriceCentsSnapshot: number;
        immediateQty: number;
        weOweQty: number;
        subtotalCents: number;
      }>;
      paymentMethodSnapshot: {
        __typename?: 'SalePaymentSnapshot';
        methodCode: string;
        displayName: string;
        otherDetails?: string | null | undefined;
      };
    };
    priorRevision?:
      | {
          __typename?: 'ShowAndSellSaleRevision';
          saleId: string;
          showAndSellId: string;
          revision: number;
          saleAt: string;
          enteredByAccountId: string;
          buyerName?: string | null | undefined;
          buyerPhone?: string | null | undefined;
          buyerEmail?: string | null | undefined;
          totalCents: number;
          status: GqlSaleStatus;
          correctedByAccountId: string;
          correctedAt: string;
          reason: string;
          lineItems: Array<{
            __typename?: 'ShowAndSellSaleLine';
            lineItemId: string;
            productId: string;
            productNameSnapshot: string;
            unitPriceCentsSnapshot: number;
            immediateQty: number;
            weOweQty: number;
            subtotalCents: number;
          }>;
          paymentMethodSnapshot: {
            __typename?: 'SalePaymentSnapshot';
            methodCode: string;
            displayName: string;
            otherDetails?: string | null | undefined;
          };
        }
      | null
      | undefined;
    warnings: Array<{
      __typename?: 'AllocationWarning';
      productId: string;
      currentStockQty: number;
      assignedQty: number;
      overageQty: number;
      message: string;
    }>;
    obligations: Array<{
      __typename?: 'WeOweObligation';
      weOweId: string;
      unitCampaignId: string;
      showAndSellId: string;
      saleId: string;
      lineItemId: string;
      buyerName: string;
      productId: string;
      productNameSnapshot: string;
      originalQty: number;
      fulfilledQty: number;
      cancelledQty: number;
      reservedQty: number;
      remainingQty: number;
      uncoveredQty: number;
      valueCentsSnapshot: number;
      status: GqlWeOweStatus;
      closeReason?: GqlWeOweCloseReason | null | undefined;
      version: number;
      createdAt?: string | null | undefined;
      closedAt?: string | null | undefined;
    }>;
  };
};

export type GqlSetWeOweReservationMutationVariables = Exact<{
  input: GqlSetWeOweReservationInput;
}>;

export type GqlSetWeOweReservationMutation = {
  __typename?: 'Mutation';
  setWeOweReservation: {
    __typename?: 'SetWeOweReservationPayload';
    obligation: {
      __typename?: 'WeOweObligation';
      weOweId: string;
      unitCampaignId: string;
      showAndSellId: string;
      saleId: string;
      lineItemId: string;
      buyerName: string;
      productId: string;
      productNameSnapshot: string;
      originalQty: number;
      fulfilledQty: number;
      cancelledQty: number;
      reservedQty: number;
      remainingQty: number;
      uncoveredQty: number;
      valueCentsSnapshot: number;
      status: GqlWeOweStatus;
      closeReason?: GqlWeOweCloseReason | null | undefined;
      version: number;
      createdAt?: string | null | undefined;
      closedAt?: string | null | undefined;
    };
  };
};

export type GqlFulfillWeOweMutationVariables = Exact<{
  input: GqlFulfillWeOweInput;
}>;

export type GqlFulfillWeOweMutation = {
  __typename?: 'Mutation';
  fulfillWeOwe: {
    __typename?: 'FulfillWeOwePayload';
    obligation: {
      __typename?: 'WeOweObligation';
      weOweId: string;
      unitCampaignId: string;
      showAndSellId: string;
      saleId: string;
      lineItemId: string;
      buyerName: string;
      productId: string;
      productNameSnapshot: string;
      originalQty: number;
      fulfilledQty: number;
      cancelledQty: number;
      reservedQty: number;
      remainingQty: number;
      uncoveredQty: number;
      valueCentsSnapshot: number;
      status: GqlWeOweStatus;
      closeReason?: GqlWeOweCloseReason | null | undefined;
      version: number;
      createdAt?: string | null | undefined;
      closedAt?: string | null | undefined;
    };
    fulfillment: {
      __typename?: 'WeOweFulfillment';
      fulfillmentId: string;
      weOweId: string;
      quantity: number;
      source: GqlWeOweFulfillmentSource;
      createdAt: string;
    };
  };
};

export type GqlFinalizationBaseAllocationFieldsFragment = {
  __typename?: 'FinalizationBaseAllocation';
  profileId: string;
  campaignId: string;
  actualMinutes: number;
  baseAmountCents: number;
  roundingCreditCents: number;
  amountCents: number;
};

export type GqlFinalizationReturnLineFieldsFragment = {
  __typename?: 'FinalizationReturnPreviewLine';
  productId: string;
  allocatedQty: number;
  soldQty: number;
  expectedQty: number;
};

export type GqlFinalizationPreviewFieldsFragment = {
  __typename?: 'FinalizationPreview';
  wholePoolCents: number;
  unassignedCents: number;
  eventVersion: number;
  baseAllocations: Array<{
    __typename?: 'FinalizationBaseAllocation';
    profileId: string;
    campaignId: string;
    actualMinutes: number;
    baseAmountCents: number;
    roundingCreditCents: number;
    amountCents: number;
  }>;
  returnLines: Array<{
    __typename?: 'FinalizationReturnPreviewLine';
    productId: string;
    allocatedQty: number;
    soldQty: number;
    expectedQty: number;
  }>;
  cashPreview: { __typename?: 'FinalizationCashPreview'; calculatedExpectedCents: number };
  issues: Array<{
    __typename?: 'ValidationIssue';
    code: string;
    field: string;
    message: string;
    productId?: string | null | undefined;
    profileId?: string | null | undefined;
  }>;
};

export type GqlShowAndSellFinalizationSummaryFieldsFragment = {
  __typename?: 'ShowAndSellFinalizationSummary';
  finalizationId: string;
  versionNumber: number;
  status: GqlFinalizationStatus;
  approvedAt: string;
  previousFinalizationId?: string | null | undefined;
};

export type GqlShowAndSellCashReconciliationFieldsFragment = {
  __typename?: 'ShowAndSellCashReconciliation';
  calculatedExpectedCents: number;
  manualAdjustmentCents: number;
  manualAdjustmentReason?: string | null | undefined;
  adjustedExpectedCents: number;
  actualCashCents: number;
  discrepancyCents: number;
  discrepancyExplanation?: string | null | undefined;
};

export type GqlShowAndSellFinalizationFieldsFragment = {
  __typename?: 'ShowAndSellFinalization';
  finalizationId: string;
  showAndSellId: string;
  unitCampaignId: string;
  versionNumber: number;
  status: GqlFinalizationStatus;
  wholePoolCents: number;
  splitMethod: GqlSplitMethod;
  previousFinalizationId?: string | null | undefined;
  approvedByAccountId: string;
  approvedAt: string;
  suspendedByAccountId?: string | null | undefined;
  suspendedAt?: string | null | undefined;
  suspensionReason?: string | null | undefined;
  sourceEventVersion: number;
  cash: {
    __typename?: 'ShowAndSellCashReconciliation';
    calculatedExpectedCents: number;
    manualAdjustmentCents: number;
    manualAdjustmentReason?: string | null | undefined;
    adjustedExpectedCents: number;
    actualCashCents: number;
    discrepancyCents: number;
    discrepancyExplanation?: string | null | undefined;
  };
};

export type GqlScoutSalesAllocationFieldsFragment = {
  __typename?: 'ScoutSalesAllocation';
  allocationId: string;
  finalizationId: string;
  profileId: string;
  campaignId: string;
  actualMinutes: number;
  baseAmountCents: number;
  roundingCreditCents: number;
  amountCents: number;
  status: GqlAllocationCreditStatus;
};

export type GqlGetShowAndSellFinalizationPreviewQueryVariables = Exact<{
  showAndSellId: Scalars['ID']['input'];
}>;

export type GqlGetShowAndSellFinalizationPreviewQuery = {
  __typename?: 'Query';
  showAndSellFinalizationPreview: {
    __typename?: 'FinalizationPreview';
    wholePoolCents: number;
    unassignedCents: number;
    eventVersion: number;
    baseAllocations: Array<{
      __typename?: 'FinalizationBaseAllocation';
      profileId: string;
      campaignId: string;
      actualMinutes: number;
      baseAmountCents: number;
      roundingCreditCents: number;
      amountCents: number;
    }>;
    returnLines: Array<{
      __typename?: 'FinalizationReturnPreviewLine';
      productId: string;
      allocatedQty: number;
      soldQty: number;
      expectedQty: number;
    }>;
    cashPreview: { __typename?: 'FinalizationCashPreview'; calculatedExpectedCents: number };
    issues: Array<{
      __typename?: 'ValidationIssue';
      code: string;
      field: string;
      message: string;
      productId?: string | null | undefined;
      profileId?: string | null | undefined;
    }>;
  };
};

export type GqlListShowAndSellFinalizationsQueryVariables = Exact<{
  showAndSellId: Scalars['ID']['input'];
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListShowAndSellFinalizationsQuery = {
  __typename?: 'Query';
  showAndSellFinalizations: {
    __typename?: 'ShowAndSellFinalizationSummaryConnection';
    items: Array<{
      __typename?: 'ShowAndSellFinalizationSummary';
      finalizationId: string;
      versionNumber: number;
      status: GqlFinalizationStatus;
      approvedAt: string;
      previousFinalizationId?: string | null | undefined;
    }>;
    pageInfo: { __typename?: 'PageInfo'; hasNextPage: boolean; endCursor?: string | null | undefined };
  };
};

export type GqlGetShowAndSellFinalizationQueryVariables = Exact<{
  showAndSellId: Scalars['ID']['input'];
  finalizationId: Scalars['ID']['input'];
}>;

export type GqlGetShowAndSellFinalizationQuery = {
  __typename?: 'Query';
  showAndSellFinalization?:
    | {
        __typename?: 'ShowAndSellFinalization';
        finalizationId: string;
        showAndSellId: string;
        unitCampaignId: string;
        versionNumber: number;
        status: GqlFinalizationStatus;
        wholePoolCents: number;
        splitMethod: GqlSplitMethod;
        previousFinalizationId?: string | null | undefined;
        approvedByAccountId: string;
        approvedAt: string;
        suspendedByAccountId?: string | null | undefined;
        suspendedAt?: string | null | undefined;
        suspensionReason?: string | null | undefined;
        sourceEventVersion: number;
        cash: {
          __typename?: 'ShowAndSellCashReconciliation';
          calculatedExpectedCents: number;
          manualAdjustmentCents: number;
          manualAdjustmentReason?: string | null | undefined;
          adjustedExpectedCents: number;
          actualCashCents: number;
          discrepancyCents: number;
          discrepancyExplanation?: string | null | undefined;
        };
      }
    | null
    | undefined;
};

export type GqlFinalizationSaleSnapshotFieldsFragment = {
  __typename?: 'FinalizationSaleSnapshot';
  finalizationId: string;
  saleId: string;
  saleAt: string;
  buyerName?: string | null | undefined;
  buyerPhone?: string | null | undefined;
  buyerEmail?: string | null | undefined;
  totalCents: number;
  revision: number;
  paymentMethodSnapshot: {
    __typename?: 'SalePaymentSnapshot';
    methodCode: string;
    displayName: string;
    otherDetails?: string | null | undefined;
  };
  lineItems: Array<{
    __typename?: 'ShowAndSellSaleLine';
    lineItemId: string;
    productId: string;
    productNameSnapshot: string;
    unitPriceCentsSnapshot: number;
    immediateQty: number;
    weOweQty: number;
    subtotalCents: number;
  }>;
};

export type GqlListFinalizationSaleSnapshotsQueryVariables = Exact<{
  showAndSellId: Scalars['ID']['input'];
  finalizationId: Scalars['ID']['input'];
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListFinalizationSaleSnapshotsQuery = {
  __typename?: 'Query';
  showAndSellFinalizationSaleSnapshots: {
    __typename?: 'FinalizationSaleSnapshotConnection';
    items: Array<{
      __typename?: 'FinalizationSaleSnapshot';
      finalizationId: string;
      saleId: string;
      saleAt: string;
      buyerName?: string | null | undefined;
      buyerPhone?: string | null | undefined;
      buyerEmail?: string | null | undefined;
      totalCents: number;
      revision: number;
      paymentMethodSnapshot: {
        __typename?: 'SalePaymentSnapshot';
        methodCode: string;
        displayName: string;
        otherDetails?: string | null | undefined;
      };
      lineItems: Array<{
        __typename?: 'ShowAndSellSaleLine';
        lineItemId: string;
        productId: string;
        productNameSnapshot: string;
        unitPriceCentsSnapshot: number;
        immediateQty: number;
        weOweQty: number;
        subtotalCents: number;
      }>;
    }>;
    pageInfo: { __typename?: 'PageInfo'; hasNextPage: boolean; endCursor?: string | null | undefined };
  };
};

export type GqlListFinalizationWorkSnapshotsQueryVariables = Exact<{
  showAndSellId: Scalars['ID']['input'];
  finalizationId: Scalars['ID']['input'];
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListFinalizationWorkSnapshotsQuery = {
  __typename?: 'Query';
  showAndSellFinalizationWorkSnapshots: {
    __typename?: 'FinalizationWorkSnapshotConnection';
    items: Array<{
      __typename?: 'FinalizationWorkSnapshot';
      finalizationId: string;
      slotId: string;
      profileId: string;
      campaignId: string;
      actualMinutes: number;
      sourceSignupVersion: number;
    }>;
    pageInfo: { __typename?: 'PageInfo'; hasNextPage: boolean; endCursor?: string | null | undefined };
  };
};

export type GqlListFinalizationReturnLinesQueryVariables = Exact<{
  showAndSellId: Scalars['ID']['input'];
  finalizationId: Scalars['ID']['input'];
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListFinalizationReturnLinesQuery = {
  __typename?: 'Query';
  showAndSellFinalizationReturnLines: {
    __typename?: 'ReturnReconciliationLineConnection';
    items: Array<{
      __typename?: 'ReturnReconciliationLine';
      finalizationId: string;
      productId: string;
      allocatedQty: number;
      expectedQty: number;
      actualQty: number;
      varianceQty: number;
      netStockEffectQty: number;
      reason?: string | null | undefined;
    }>;
    pageInfo: { __typename?: 'PageInfo'; hasNextPage: boolean; endCursor?: string | null | undefined };
  };
};

export type GqlListFinalizationCreditsQueryVariables = Exact<{
  showAndSellId: Scalars['ID']['input'];
  finalizationId: Scalars['ID']['input'];
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListFinalizationCreditsQuery = {
  __typename?: 'Query';
  showAndSellFinalizationCredits: {
    __typename?: 'ScoutSalesAllocationConnection';
    items: Array<{
      __typename?: 'ScoutSalesAllocation';
      allocationId: string;
      finalizationId: string;
      profileId: string;
      campaignId: string;
      actualMinutes: number;
      baseAmountCents: number;
      roundingCreditCents: number;
      amountCents: number;
      status: GqlAllocationCreditStatus;
    }>;
    pageInfo: { __typename?: 'PageInfo'; hasNextPage: boolean; endCursor?: string | null | undefined };
  };
};

export type GqlUpdateShowAndSellRoundingDraftMutationVariables = Exact<{
  input: GqlUpdateShowAndSellRoundingDraftInput;
}>;

export type GqlUpdateShowAndSellRoundingDraftMutation = {
  __typename?: 'Mutation';
  updateShowAndSellRoundingDraft: {
    __typename?: 'FinalizationPreview';
    wholePoolCents: number;
    unassignedCents: number;
    eventVersion: number;
    baseAllocations: Array<{
      __typename?: 'FinalizationBaseAllocation';
      profileId: string;
      campaignId: string;
      actualMinutes: number;
      baseAmountCents: number;
      roundingCreditCents: number;
      amountCents: number;
    }>;
    returnLines: Array<{
      __typename?: 'FinalizationReturnPreviewLine';
      productId: string;
      allocatedQty: number;
      soldQty: number;
      expectedQty: number;
    }>;
    cashPreview: { __typename?: 'FinalizationCashPreview'; calculatedExpectedCents: number };
    issues: Array<{
      __typename?: 'ValidationIssue';
      code: string;
      field: string;
      message: string;
      productId?: string | null | undefined;
      profileId?: string | null | undefined;
    }>;
  };
};

export type GqlFinalizeShowAndSellMutationVariables = Exact<{
  input: GqlFinalizeShowAndSellInput;
}>;

export type GqlFinalizeShowAndSellMutation = {
  __typename?: 'Mutation';
  finalizeShowAndSell: {
    __typename?: 'FinalizationResult';
    finalization: {
      __typename?: 'ShowAndSellFinalization';
      finalizationId: string;
      showAndSellId: string;
      unitCampaignId: string;
      versionNumber: number;
      status: GqlFinalizationStatus;
      wholePoolCents: number;
      splitMethod: GqlSplitMethod;
      previousFinalizationId?: string | null | undefined;
      approvedByAccountId: string;
      approvedAt: string;
      suspendedByAccountId?: string | null | undefined;
      suspendedAt?: string | null | undefined;
      suspensionReason?: string | null | undefined;
      sourceEventVersion: number;
      cash: {
        __typename?: 'ShowAndSellCashReconciliation';
        calculatedExpectedCents: number;
        manualAdjustmentCents: number;
        manualAdjustmentReason?: string | null | undefined;
        adjustedExpectedCents: number;
        actualCashCents: number;
        discrepancyCents: number;
        discrepancyExplanation?: string | null | undefined;
      };
    };
    scoutAllocations: Array<{
      __typename?: 'ScoutSalesAllocation';
      allocationId: string;
      finalizationId: string;
      profileId: string;
      campaignId: string;
      actualMinutes: number;
      baseAmountCents: number;
      roundingCreditCents: number;
      amountCents: number;
      status: GqlAllocationCreditStatus;
    }>;
    warnings: Array<{ __typename?: 'AllocationWarning'; message: string }>;
  };
};

export type GqlReopenShowAndSellMutationVariables = Exact<{
  input: GqlReopenShowAndSellInput;
}>;

export type GqlReopenShowAndSellMutation = {
  __typename?: 'Mutation';
  reopenShowAndSell: {
    __typename?: 'ReopenShowAndSellResult';
    finalization: {
      __typename?: 'ShowAndSellFinalization';
      finalizationId: string;
      showAndSellId: string;
      unitCampaignId: string;
      versionNumber: number;
      status: GqlFinalizationStatus;
      wholePoolCents: number;
      splitMethod: GqlSplitMethod;
      previousFinalizationId?: string | null | undefined;
      approvedByAccountId: string;
      approvedAt: string;
      suspendedByAccountId?: string | null | undefined;
      suspendedAt?: string | null | undefined;
      suspensionReason?: string | null | undefined;
      sourceEventVersion: number;
      cash: {
        __typename?: 'ShowAndSellCashReconciliation';
        calculatedExpectedCents: number;
        manualAdjustmentCents: number;
        manualAdjustmentReason?: string | null | undefined;
        adjustedExpectedCents: number;
        actualCashCents: number;
        discrepancyCents: number;
        discrepancyExplanation?: string | null | undefined;
      };
    };
    scoutAllocations: Array<{
      __typename?: 'ScoutSalesAllocation';
      allocationId: string;
      finalizationId: string;
      profileId: string;
      campaignId: string;
      actualMinutes: number;
      baseAmountCents: number;
      roundingCreditCents: number;
      amountCents: number;
      status: GqlAllocationCreditStatus;
    }>;
  };
};

export type GqlGetInventoryPositionWatermarksQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  productIds?: InputMaybe<Array<Scalars['ID']['input']> | Scalars['ID']['input']>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlGetInventoryPositionWatermarksQuery = {
  __typename?: 'Query';
  inventoryPositions: {
    __typename?: 'InventoryPositionConnection';
    items: Array<{ __typename?: 'InventoryPosition'; unitCampaignId: string; productId: string; version: number }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlGetScoutCustodyBalanceWatermarksQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  profileId?: InputMaybe<Scalars['ID']['input']>;
  productId?: InputMaybe<Scalars['ID']['input']>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlGetScoutCustodyBalanceWatermarksQuery = {
  __typename?: 'Query';
  scoutCustodyBalances: {
    __typename?: 'ScoutCustodyBalanceConnection';
    items: Array<{
      __typename?: 'ScoutCustodyBalance';
      unitCampaignId: string;
      productId: string;
      profileId: string;
      version: number;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlListEventInventoryAllocationWatermarksQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  productId?: InputMaybe<Scalars['ID']['input']>;
  showAndSellId?: InputMaybe<Scalars['ID']['input']>;
  status?: InputMaybe<GqlAllocationStatus>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListEventInventoryAllocationWatermarksQuery = {
  __typename?: 'Query';
  eventInventoryAllocations: {
    __typename?: 'EventInventoryAllocationConnection';
    items: Array<{
      __typename?: 'ShowAndSellAllocation';
      unitCampaignId: string;
      productId: string;
      showAndSellId: string;
      version: number;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlListWeOweObligationWatermarksQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  showAndSellId?: InputMaybe<Scalars['ID']['input']>;
  productId?: InputMaybe<Scalars['ID']['input']>;
  status?: InputMaybe<GqlWeOweStatus>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListWeOweObligationWatermarksQuery = {
  __typename?: 'Query';
  weOweObligations: {
    __typename?: 'WeOweObligationConnection';
    items: Array<{ __typename?: 'WeOweObligation'; unitCampaignId: string; weOweId: string; version: number }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlListUnitCampaignOrderLineWatermarksQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  campaignId?: InputMaybe<Scalars['ID']['input']>;
  profileId?: InputMaybe<Scalars['ID']['input']>;
  productId?: InputMaybe<Scalars['ID']['input']>;
  fulfilled?: InputMaybe<Scalars['Boolean']['input']>;
  dateRange?: InputMaybe<GqlDateRangeFilter>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListUnitCampaignOrderLineWatermarksQuery = {
  __typename?: 'Query';
  unitCampaignOrderLines: {
    __typename?: 'AdminOrderLineFactConnection';
    items: Array<{
      __typename?: 'AdminOrderLineFact';
      unitCampaignId?: string | null | undefined;
      orderId: string;
      lineItemId?: string | null | undefined;
      productId: string;
      orderDate: string;
      fulfillmentVersion: number;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlListUnitCampaignRosterWatermarksQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  status?: InputMaybe<GqlMembershipStatus>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListUnitCampaignRosterWatermarksQuery = {
  __typename?: 'Query';
  unitCampaignRoster: {
    __typename?: 'UnitCampaignMembershipConnection';
    items: Array<{
      __typename?: 'UnitCampaignMembership';
      unitCampaignId: string;
      campaignId: string;
      profileId: string;
      version: number;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlListUnitCampaignCreditAllocationWatermarksQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  campaignId?: InputMaybe<Scalars['ID']['input']>;
  profileId?: InputMaybe<Scalars['ID']['input']>;
  status?: InputMaybe<GqlAllocationCreditStatus>;
  showAndSellId?: InputMaybe<Scalars['ID']['input']>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListUnitCampaignCreditAllocationWatermarksQuery = {
  __typename?: 'Query';
  unitCampaignCreditAllocations: {
    __typename?: 'ScoutSalesAllocationConnection';
    items: Array<{
      __typename?: 'ScoutSalesAllocation';
      unitCampaignId: string;
      allocationId: string;
      versionNumber: number;
      status: GqlAllocationCreditStatus;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlListScoutCampaignOrderLineWatermarksQueryVariables = Exact<{
  campaignId: Scalars['ID']['input'];
  unitCampaignId?: InputMaybe<Scalars['ID']['input']>;
  productId?: InputMaybe<Scalars['ID']['input']>;
  fulfilled?: InputMaybe<Scalars['Boolean']['input']>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListScoutCampaignOrderLineWatermarksQuery = {
  __typename?: 'Query';
  scoutCampaignOrderLines: {
    __typename?: 'ParticipantOrderLineFactConnection';
    items: Array<{
      __typename?: 'ParticipantOrderLineFact';
      profileId: string;
      unitCampaignId?: string | null | undefined;
      orderId: string;
      lineItemId?: string | null | undefined;
      productId: string;
      orderDate: string;
      fulfillmentVersion: number;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlListScoutCampaignCreditAllocationWatermarksQueryVariables = Exact<{
  campaignId: Scalars['ID']['input'];
  unitCampaignId?: InputMaybe<Scalars['ID']['input']>;
  creditState?: InputMaybe<GqlParticipantCreditState>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListScoutCampaignCreditAllocationWatermarksQuery = {
  __typename?: 'Query';
  scoutCampaignCreditAllocations: {
    __typename?: 'ParticipantSalesCreditConnection';
    items: Array<{
      __typename?: 'ParticipantSalesCredit';
      showAndSellId: string;
      campaignId: string;
      profileId: string;
      unitCampaignId: string;
      eventVersion: number;
      creditState: GqlParticipantCreditState;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlListUnitCampaignPendingAllocationWatermarksQueryVariables = Exact<{
  unitCampaignId: Scalars['ID']['input'];
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListUnitCampaignPendingAllocationWatermarksQuery = {
  __typename?: 'Query';
  unitCampaignPendingAllocations: {
    __typename?: 'ParticipantPendingAllocationConnection';
    items: Array<{
      __typename?: 'ParticipantPendingAllocation';
      showAndSellId: string;
      campaignId: string;
      profileId: string;
      unitCampaignId: string;
      eventVersion: number;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlListScoutCampaignPendingAllocationWatermarksQueryVariables = Exact<{
  campaignId: Scalars['ID']['input'];
  unitCampaignId?: InputMaybe<Scalars['ID']['input']>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListScoutCampaignPendingAllocationWatermarksQuery = {
  __typename?: 'Query';
  scoutCampaignPendingAllocations: {
    __typename?: 'ParticipantPendingAllocationConnection';
    items: Array<{
      __typename?: 'ParticipantPendingAllocation';
      showAndSellId: string;
      campaignId: string;
      profileId: string;
      unitCampaignId: string;
      eventVersion: number;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlListShowAndSellSaleWatermarksQueryVariables = Exact<{
  showAndSellId: Scalars['ID']['input'];
  status?: InputMaybe<GqlSaleStatus>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListShowAndSellSaleWatermarksQuery = {
  __typename?: 'Query';
  showAndSellSales: {
    __typename?: 'ShowAndSellSaleConnection';
    items: Array<{
      __typename?: 'ShowAndSellSale';
      unitCampaignId: string;
      showAndSellId: string;
      saleId: string;
      revision: number;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
  };
};

export type GqlListShowAndSellSignupWatermarksQueryVariables = Exact<{
  showAndSellId: Scalars['ID']['input'];
  status?: InputMaybe<GqlSignupStatus>;
  page?: InputMaybe<GqlPageInput>;
}>;

export type GqlListShowAndSellSignupWatermarksQuery = {
  __typename?: 'Query';
  showAndSellSignups: {
    __typename?: 'ShowAndSellSignupConnection';
    items: Array<{
      __typename?: 'ShowAndSellSignup';
      unitCampaignId: string;
      showAndSellId: string;
      slotId: string;
      profileId: string;
      version: number;
    }>;
    pageInfo: { __typename?: 'PageInfo'; endCursor?: string | null | undefined; hasNextPage: boolean };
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
      price: number;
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
    totalAmount: number;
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
    totalAmount: number;
    paymentMethodName: string;
    status: GqlOrderStatus;
    buyerFirstName: string;
    buyerLastName: string;
    lineItems: Array<{
      __typename?: 'PublicLineItem';
      productId: string;
      productName: string;
      quantity: number;
      pricePerUnit: number;
      subtotal: number;
    }>;
  };
};

export type GqlGetCampaignAccessQueryVariables = Exact<{
  campaignId: Scalars['ID']['input'];
}>;

export type GqlGetCampaignAccessQuery = {
  __typename?: 'Query';
  getCampaign?: { __typename?: 'Campaign'; campaignId: string } | null | undefined;
};

export type GqlGetProfileAccessQueryVariables = Exact<{
  profileId: Scalars['ID']['input'];
}>;

export type GqlGetProfileAccessQuery = {
  __typename?: 'Query';
  getProfile?: { __typename?: 'SellerProfile'; profileId: string } | null | undefined;
};
