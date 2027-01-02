/**
 * GraphQL documents for the Show & Sell unit operations (slice 2).
 *
 * These mirror `tofu/application/schema/schema.graphql` one-for-one;
 * `npm run codegen` turns them into the `Gql*` operation types in
 * `src/types/graphql-generated.ts`. Every unit mutation input carries a
 * required `idempotencyKey` (minted by `lib/idempotency.ts`) so a retried
 * request replays the original write instead of creating a duplicate.
 *
 * The fragments compose bottom-up: payment methods, access grants, invites,
 * and campaign memberships stand alone; campaigns embed memberships; and the
 * unit fragment embeds all of them, so a single `...UnitFields` selection
 * fetches the whole unit graph in one round trip.
 */

import { gql } from '@apollo/client';

/** A payment method the unit sells with (built-in Cash/Check included). */
export const UNIT_PAYMENT_METHOD_FRAGMENT = gql`
  fragment UnitPaymentMethodFields on UnitPaymentMethod {
    paymentMethodId
    displayName
    isBuiltIn
    isActive
    hasQrCode
    qrCodeUrl
    version
    createdAt
    updatedAt
  }
`;

/** One account's access grant to a unit. */
export const UNIT_ACCESS_GRANT_FRAGMENT = gql`
  fragment UnitAccessGrantFields on UnitAccessGrant {
    unitId
    accountId
    role
    email
    displayName
    createdByAccountId
    createdAt
  }
`;

/** A pending invite to join a unit. */
export const UNIT_INVITE_FRAGMENT = gql`
  fragment UnitInviteFields on UnitInvite {
    inviteCode
    unitId
    createdByAccountId
    createdAt
    expiresAt
  }
`;

/** One seller's membership in a unit campaign. */
export const UNIT_CAMPAIGN_MEMBERSHIP_FRAGMENT = gql`
  fragment UnitCampaignMembershipFields on UnitCampaignMembership {
    unitCampaignId
    unitId
    profileId
    campaignId
    sellerName
    campaignName
    status
    joinedByAccountId
    joinedAt
    removedByAccountId
    removedAt
    version
  }
`;

/** A campaign run by a scout unit, with the sellers who joined it. */
export const UNIT_CAMPAIGN_FRAGMENT = gql`
  ${UNIT_CAMPAIGN_MEMBERSHIP_FRAGMENT}
  fragment UnitCampaignFields on UnitCampaign {
    unitCampaignId
    unitId
    campaignName
    campaignYear
    catalogId
    catalogName
    joinCode
    isActive
    version
    createdAt
    updatedAt
    memberships {
      ...UnitCampaignMembershipFields
    }
  }
`;

/** A scout unit with its grants, invites, payment methods, and campaigns. */
export const UNIT_FRAGMENT = gql`
  ${UNIT_ACCESS_GRANT_FRAGMENT}
  ${UNIT_INVITE_FRAGMENT}
  ${UNIT_PAYMENT_METHOD_FRAGMENT}
  ${UNIT_CAMPAIGN_FRAGMENT}
  fragment UnitFields on Unit {
    unitId
    unitType
    unitNumber
    city
    state
    displayName
    timezone
    splitDefault
    councilNeedBasis
    adminCount
    activeInviteCount
    version
    createdAt
    updatedAt
    grants {
      ...UnitAccessGrantFields
    }
    invites {
      ...UnitInviteFields
    }
    paymentMethods {
      ...UnitPaymentMethodFields
    }
    campaigns {
      ...UnitCampaignFields
    }
    duplicateMetadataWarning
  }
`;

// ---------------------------------------------------------------------------
// Queries
// ---------------------------------------------------------------------------

/** The scout units the caller belongs to (holds an access grant to). */
export const MY_UNITS = gql`
  ${UNIT_FRAGMENT}
  query MyUnits {
    myUnits {
      ...UnitFields
    }
  }
`;

/** Caller's eligibility for the top-level Show & Sells navigation hub. */
export const MY_SHOW_AND_SELL_ACCESS = gql`
  query MyShowAndSellAccess {
    myShowAndSellAccess {
      isUnitAdmin
      hasJoinedScoutCampaign
    }
  }
`;

/** A single unit, or null when the caller holds no grant to it. */
export const GET_UNIT = gql`
  ${UNIT_FRAGMENT}
  query GetUnit($unitId: ID!) {
    unit(unitId: $unitId) {
      ...UnitFields
    }
  }
`;

/** A pre-signed S3 GET URL for one of the unit's payment method QR codes. */
export const UNIT_PAYMENT_METHOD_QR_DOWNLOAD_URL = gql`
  query UnitPaymentMethodQrDownloadUrl($unitId: ID!, $paymentMethodId: ID!) {
    unitPaymentMethodQrDownloadUrl(unitId: $unitId, paymentMethodId: $paymentMethodId)
  }
`;

/** Pre-signed GET URL for an active unit payment method QR, scoped to a joined scout campaign. */
export const PARTICIPANT_PAYMENT_METHOD_QR_DOWNLOAD_URL = gql`
  query ParticipantPaymentMethodQrDownloadUrl($campaignId: ID!, $paymentMethodId: ID!) {
    participantPaymentMethodQrDownloadUrl(campaignId: $campaignId, paymentMethodId: $paymentMethodId)
  }
`;

/** The join page's data for a unit campaign, resolved from its join code. */
export const UNIT_CAMPAIGN_JOIN_INFO = gql`
  query UnitCampaignJoinInfo($joinCode: String!) {
    unitCampaignJoinInfo(joinCode: $joinCode) {
      unitCampaignId
      unitId
      unitDisplayName
      unitType
      unitNumber
      city
      state
      campaignName
      campaignYear
      catalogId
      catalogName
      isActive
    }
  }
`;

// ---------------------------------------------------------------------------
// Mutations
// ---------------------------------------------------------------------------

/** Creates a scout unit the caller administers. */
export const CREATE_UNIT = gql`
  ${UNIT_FRAGMENT}
  mutation CreateUnit($input: CreateUnitInput!) {
    createUnit(input: $input) {
      ...UnitFields
    }
  }
`;

/** Updates a unit; only the provided fields change, `expectedVersion` guards concurrency. */
export const UPDATE_UNIT = gql`
  ${UNIT_FRAGMENT}
  mutation UpdateUnit($input: UpdateUnitInput!) {
    updateUnit(input: $input) {
      ...UnitFields
    }
  }
`;

/** Creates a redeemable invite to join a unit (admin only). */
export const CREATE_UNIT_INVITE = gql`
  ${UNIT_INVITE_FRAGMENT}
  mutation CreateUnitInvite($input: CreateUnitInviteInput!) {
    createUnitInvite(input: $input) {
      ...UnitInviteFields
    }
  }
`;

/** Revokes a pending invite; true on success. */
export const REVOKE_UNIT_INVITE = gql`
  mutation RevokeUnitInvite($input: RevokeUnitInviteInput!) {
    revokeUnitInvite(input: $input)
  }
`;

/** Redeems an invite code to gain UNIT_ADMIN access to a unit. */
export const REDEEM_UNIT_INVITE = gql`
  ${UNIT_ACCESS_GRANT_FRAGMENT}
  mutation RedeemUnitInvite($input: RedeemUnitInviteInput!) {
    redeemUnitInvite(input: $input) {
      ...UnitAccessGrantFields
    }
  }
`;

/** Revokes an account's access grant to a unit (admin only); true on success. */
export const REVOKE_UNIT_ACCESS_GRANT = gql`
  mutation RevokeUnitAccessGrant($input: RevokeUnitAccessGrantInput!) {
    revokeUnitAccessGrant(input: $input)
  }
`;

/** Creates or updates one of the unit's payment methods. */
export const UPSERT_UNIT_PAYMENT_METHOD = gql`
  ${UNIT_PAYMENT_METHOD_FRAGMENT}
  mutation UpsertUnitPaymentMethod($input: UpsertUnitPaymentMethodInput!) {
    upsertUnitPaymentMethod(input: $input) {
      ...UnitPaymentMethodFields
    }
  }
`;

/** Pre-signed S3 POST credentials for uploading a payment method's QR code. */
export const REQUEST_UNIT_PAYMENT_METHOD_QR_UPLOAD = gql`
  mutation RequestUnitPaymentMethodQrUpload($input: RequestUnitPaymentMethodQrUploadInput!) {
    requestUnitPaymentMethodQrUpload(input: $input) {
      uploadUrl
      fields
      s3Key
      paymentMethodId
    }
  }
`;

/** Confirms a QR code upload after the S3 POST completes; re-checks the SHA-256. */
export const CONFIRM_UNIT_PAYMENT_METHOD_QR_UPLOAD = gql`
  ${UNIT_PAYMENT_METHOD_FRAGMENT}
  mutation ConfirmUnitPaymentMethodQrUpload($input: ConfirmUnitPaymentMethodQrUploadInput!) {
    confirmUnitPaymentMethodQrUpload(input: $input) {
      ...UnitPaymentMethodFields
    }
  }
`;

/** Deletes the stored QR code for one of the unit's payment methods. */
export const DELETE_UNIT_PAYMENT_METHOD_QR_CODE = gql`
  ${UNIT_PAYMENT_METHOD_FRAGMENT}
  mutation DeleteUnitPaymentMethodQrCode($input: DeleteUnitPaymentMethodQrCodeInput!) {
    deleteUnitPaymentMethodQrCode(input: $input) {
      ...UnitPaymentMethodFields
    }
  }
`;

/** Creates a unit campaign selling from the given catalog. */
export const CREATE_UNIT_CAMPAIGN = gql`
  ${UNIT_CAMPAIGN_FRAGMENT}
  mutation CreateUnitCampaign($input: CreateUnitCampaignInput!) {
    createUnitCampaign(input: $input) {
      ...UnitCampaignFields
    }
  }
`;

/** Updates a unit campaign; only the provided fields change. */
export const UPDATE_UNIT_CAMPAIGN = gql`
  ${UNIT_CAMPAIGN_FRAGMENT}
  mutation UpdateUnitCampaign($input: UpdateUnitCampaignInput!) {
    updateUnitCampaign(input: $input) {
      ...UnitCampaignFields
    }
  }
`;

/** Joins a unit campaign with its join code, linking one of the caller's profiles. */
export const JOIN_UNIT_CAMPAIGN = gql`
  ${UNIT_CAMPAIGN_MEMBERSHIP_FRAGMENT}
  mutation JoinUnitCampaign($input: JoinUnitCampaignInput!) {
    joinUnitCampaign(input: $input) {
      ...UnitCampaignMembershipFields
    }
  }
`;

/** Removes a seller's membership from a unit campaign (admin only). */
export const REMOVE_UNIT_CAMPAIGN_MEMBERSHIP = gql`
  ${UNIT_CAMPAIGN_MEMBERSHIP_FRAGMENT}
  mutation RemoveUnitCampaignMembership($input: RemoveUnitCampaignMembershipInput!) {
    removeUnitCampaignMembership(input: $input) {
      ...UnitCampaignMembershipFields
    }
  }
`;
