/**
 * GraphQL documents for the Show & Sell operations (slice 3B).
 *
 * These mirror `tofu/application/schema/schema.graphql` one-for-one;
 * `npm run codegen` turns them into the `Gql*` operation types in
 * `src/types/graphql-generated.ts`. Every Show & Sell mutation input
 * carries a required `idempotencyKey` (minted by `lib/idempotency.ts`) so a
 * retried request replays the original write, and `expectedVersion` fields
 * guard against lost updates on concurrent writes.
 *
 * The fragments compose bottom-up: slots stand alone; events embed slots;
 * allocations and warnings stand alone; signups and participant signups
 * stand alone; opportunities embed slots and participant signups. Every
 * document that spreads a fragment interpolates it inside its own `gql`
 * template literal, so Apollo Client never resolves an undefined fragment
 * (error #124). The inventory assignment borrows `INVENTORY_POSITION_FRAGMENT`
 * from `./inventoryGraphql` for the positions its result returns.
 */

import { gql } from '@apollo/client';

import { INVENTORY_POSITION_FRAGMENT } from './inventoryGraphql';

/** One time slot within a Show & Sell event, with its capacity and active signup count. */
export const SHOW_AND_SELL_SLOT_FRAGMENT = gql`
  fragment ShowAndSellSlotFields on ShowAndSellSlot {
    slotId
    label
    startAt
    endAt
    capacity
    activeCount
    version
  }
`;

/** A Show & Sell event with its slots, window, split method, and we-owe flag. */
export const SHOW_AND_SELL_FRAGMENT = gql`
  ${SHOW_AND_SELL_SLOT_FRAGMENT}
  fragment ShowAndSellFields on ShowAndSell {
    showAndSellId
    unitId
    unitCampaignId
    locationName
    address
    startAt
    endAt
    status
    effectiveStatus
    splitMethod
    weOweEnabled
    slots {
      ...ShowAndSellSlotFields
    }
    productIds
    approvedFinalizationId
    latestFinalizationId
    cancellationReason
    version
    createdAt
    updatedAt
  }
`;

/** One product's stock allocation reserved for a Show & Sell event. */
export const EVENT_INVENTORY_ALLOCATION_FRAGMENT = gql`
  fragment EventInventoryAllocationFields on EventInventoryAllocation {
    unitCampaignId
    showAndSellId
    productId
    productName
    startAt
    endAt
    status
    allocatedQty
    soldQty
    releasedQty
    remainingQty
    version
    updatedAt
  }
`;

/** An over-allocation warning surfaced when an inventory assignment exceeds sellable stock. */
export const ALLOCATION_WARNING_FRAGMENT = gql`
  fragment AllocationWarningFields on AllocationWarning {
    code
    productId
    productName
    sellableKernelQty
    totalAssignedQty
    overageQty
    message
  }
`;

/** A scout's signup for an event slot, admin-visible: confirmation actor and timestamps included. */
export const SHOW_AND_SELL_SIGNUP_FRAGMENT = gql`
  fragment ShowAndSellSignupFields on ShowAndSellSignup {
    showAndSellId
    slotId
    unitCampaignId
    profileId
    sellerName
    campaignId
    status
    actualMinutes
    confirmedByAccountId
    confirmedAt
    version
    createdAt
    updatedAt
  }
`;

/** A scout signup as seen by participants: no confirmation actor and no stock or cash fields. */
export const PARTICIPANT_SIGNUP_FRAGMENT = gql`
  fragment ParticipantSignupFields on ParticipantSignup {
    showAndSellId
    slotId
    unitCampaignId
    profileId
    campaignId
    status
    actualMinutes
    version
  }
`;

/** A participant-safe Show & Sell opportunity with its slots and the caller's own signups. */
export const SHOW_AND_SELL_OPPORTUNITY_FRAGMENT = gql`
  ${SHOW_AND_SELL_SLOT_FRAGMENT}
  ${PARTICIPANT_SIGNUP_FRAGMENT}
  fragment ShowAndSellOpportunityFields on ShowAndSellOpportunity {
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
      ...ShowAndSellSlotFields
    }
    mySignups {
      ...ParticipantSignupFields
    }
  }
`;

// ---------------------------------------------------------------------------
// Queries
// ---------------------------------------------------------------------------

/** The Show & Sell events scheduled on a unit campaign, ordered by start time. */
export const UNIT_CAMPAIGN_SHOW_AND_SELLS = gql`
  ${SHOW_AND_SELL_FRAGMENT}
  query UnitCampaignShowAndSells($unitCampaignId: ID!) {
    unitCampaignShowAndSells(unitCampaignId: $unitCampaignId) {
      ...ShowAndSellFields
    }
  }
`;

/** The unit admin's schedule view for one event: the event, its allocations, and every signup. */
export const SHOW_AND_SELL_SCHEDULE = gql`
  ${SHOW_AND_SELL_FRAGMENT}
  ${EVENT_INVENTORY_ALLOCATION_FRAGMENT}
  ${SHOW_AND_SELL_SIGNUP_FRAGMENT}
  query ShowAndSellSchedule($showAndSellId: ID!) {
    showAndSellSchedule(showAndSellId: $showAndSellId) {
      event {
        ...ShowAndSellFields
      }
      unitTimezone
      allocations {
        ...EventInventoryAllocationFields
      }
      signups {
        ...ShowAndSellSignupFields
      }
    }
  }
`;

/** The Show & Sell events the caller's campaign can sign up for; includePast widens the window. */
export const SCOUT_CAMPAIGN_OPPORTUNITIES = gql`
  ${SHOW_AND_SELL_OPPORTUNITY_FRAGMENT}
  query ScoutCampaignOpportunities($campaignId: ID!, $includePast: Boolean) {
    scoutCampaignOpportunities(campaignId: $campaignId, includePast: $includePast) {
      ...ShowAndSellOpportunityFields
    }
  }
`;

// ---------------------------------------------------------------------------
// Mutations
// ---------------------------------------------------------------------------

/** Schedules a new Show & Sell event on a unit campaign; returns the created event. */
export const CREATE_SHOW_AND_SELL = gql`
  ${SHOW_AND_SELL_FRAGMENT}
  mutation CreateShowAndSell($input: CreateShowAndSellInput!) {
    createShowAndSell(input: $input) {
      ...ShowAndSellFields
    }
  }
`;

/** Edits a scheduled or active event's location, split method, or we-owe flag; returns the updated event. */
export const UPDATE_SHOW_AND_SELL = gql`
  ${SHOW_AND_SELL_FRAGMENT}
  mutation UpdateShowAndSell($input: UpdateShowAndSellInput!) {
    updateShowAndSell(input: $input) {
      ...ShowAndSellFields
    }
  }
`;

/** Cancels a scheduled or active event and releases its allocations; returns the updated event. */
export const CANCEL_SHOW_AND_SELL = gql`
  ${SHOW_AND_SELL_FRAGMENT}
  mutation CancelShowAndSell($input: CancelShowAndSellInput!) {
    cancelShowAndSell(input: $input) {
      ...ShowAndSellFields
    }
  }
`;

/** Assigns kernel stock to the event's products; returns the event, allocations, positions, and warnings. */
export const ASSIGN_SHOW_AND_SELL_INVENTORY = gql`
  ${SHOW_AND_SELL_FRAGMENT}
  ${EVENT_INVENTORY_ALLOCATION_FRAGMENT}
  ${ALLOCATION_WARNING_FRAGMENT}
  ${INVENTORY_POSITION_FRAGMENT}
  mutation AssignShowAndSellInventory($input: AssignShowAndSellInventoryInput!) {
    assignShowAndSellInventory(input: $input) {
      event {
        ...ShowAndSellFields
      }
      allocations {
        ...EventInventoryAllocationFields
      }
      positions {
        ...InventoryPositionFields
      }
      warnings {
        ...AllocationWarningFields
      }
    }
  }
`;

/** Creates or edits one time slot within the event; returns the updated event. */
export const UPSERT_SHOW_AND_SELL_SLOT = gql`
  ${SHOW_AND_SELL_FRAGMENT}
  mutation UpsertShowAndSellSlot($input: UpsertShowAndSellSlotInput!) {
    upsertShowAndSellSlot(input: $input) {
      ...ShowAndSellFields
    }
  }
`;

/** Deletes a slot with no active signups; returns the updated event. */
export const DELETE_SHOW_AND_SELL_SLOT = gql`
  ${SHOW_AND_SELL_FRAGMENT}
  mutation DeleteShowAndSellSlot($input: DeleteShowAndSellSlotInput!) {
    deleteShowAndSellSlot(input: $input) {
      ...ShowAndSellFields
    }
  }
`;

/** Signs one of the caller's profiles up for an event slot; returns the participant-safe signup. */
export const SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT = gql`
  ${PARTICIPANT_SIGNUP_FRAGMENT}
  mutation SignupScoutForShowAndSellSlot($input: SignupScoutForShowAndSellSlotInput!) {
    signupScoutForShowAndSellSlot(input: $input) {
      ...ParticipantSignupFields
    }
  }
`;

/** Cancels a scout's signup, freeing slot capacity; returns the participant-safe signup. */
export const CANCEL_SHOW_AND_SELL_SIGNUP = gql`
  ${PARTICIPANT_SIGNUP_FRAGMENT}
  mutation CancelShowAndSellSignup($input: CancelShowAndSellSignupInput!) {
    cancelShowAndSellSignup(input: $input) {
      ...ParticipantSignupFields
    }
  }
`;

/** Confirms the work scouts logged for the event, one entry per scout slot; returns the updated signups. */
export const CONFIRM_SHOW_AND_SELL_WORK = gql`
  ${SHOW_AND_SELL_SIGNUP_FRAGMENT}
  mutation ConfirmShowAndSellWork($input: ConfirmShowAndSellWorkInput!) {
    confirmShowAndSellWork(input: $input) {
      ...ShowAndSellSignupFields
    }
  }
`;
