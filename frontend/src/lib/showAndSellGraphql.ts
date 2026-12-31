/**
 * GraphQL documents for the Show & Sell operations (slices 3B and 5).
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
 * stand alone; opportunities embed slots and participant signups; sales
 * embed payment-method snapshots and sale lines (their revisions embed
 * both too); obligations embed their fulfillments; finalizations embed
 * warnings; previews and credit summaries inline their entry lists. Every
 * document that spreads a fragment interpolates it inside its own `gql`
 * template literal, so Apollo Client never resolves an undefined fragment
 * (error #124). The inventory assignment, the we-owe mutations, and
 * finalization borrow `INVENTORY_POSITION_FRAGMENT` from `./inventoryGraphql`
 * for the positions their results return.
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

/**
 * A Show & Sell event with its slots, window, split method, and we-owe flag.
 *
 * Deliberately frozen at the slice 3B field list: it does NOT select
 * `roundingDraft`, because slice 4 tests mock this exact fragment shape.
 * Documents that need the draft rounding assignments (the dataset query,
 * the rounding-draft mutation, finalization, and reopening) select
 * `roundingDraft { profileId cents }` alongside this spread instead.
 */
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

/** A participant-safe Show & Sell opportunity with its slots, catalog, payment methods, and the caller's own signups. */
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
    weOweEnabled
    catalogProducts {
      productId
      productName
      priceCents
      sortOrder
    }
    unitPaymentMethods {
      paymentMethodId
      displayName
      isBuiltIn
      isActive
      hasQrCode
    }
    slots {
      ...ShowAndSellSlotFields
    }
    mySignups {
      ...ParticipantSignupFields
    }
  }
`;

// ---------------------------------------------------------------------------
// Slice 5 fragments: sales, we-owe obligations, and finalization
// ---------------------------------------------------------------------------

/**
 * The payment method a buyer paid with, captured at sale time so later edits
 * to the method cannot rewrite sale history.
 */
export const PAYMENT_METHOD_SNAPSHOT_FRAGMENT = gql`
  fragment PaymentMethodSnapshotFields on PaymentMethodSnapshot {
    methodCode
    displayName
    otherDetails
  }
`;

/**
 * One product line of a Show & Sell sale, with the product, price, and
 * quantities captured at sale time.
 */
export const SHOW_AND_SELL_SALE_LINE_FRAGMENT = gql`
  fragment ShowAndSellSaleLineFields on ShowAndSellSaleLine {
    lineItemId
    productId
    productNameSnapshot
    unitPriceCentsSnapshot
    immediateQty
    weOweQty
    subtotalCents
  }
`;

/**
 * A sale recorded at a Show & Sell event, with its buyer, payment snapshot,
 * product lines, and every recorded correction in `priorRevisions`.
 */
export const SHOW_AND_SELL_SALE_FRAGMENT = gql`
  ${PAYMENT_METHOD_SNAPSHOT_FRAGMENT}
  ${SHOW_AND_SELL_SALE_LINE_FRAGMENT}
  fragment ShowAndSellSaleFields on ShowAndSellSale {
    saleId
    showAndSellId
    unitCampaignId
    saleAt
    status
    revision
    buyerName
    buyerPhone
    buyerEmail
    paymentMethodSnapshot {
      ...PaymentMethodSnapshotFields
    }
    lineItems {
      ...ShowAndSellSaleLineFields
    }
    totalCents
    priorRevisions {
      revision
      saleAt
      buyerName
      buyerPhone
      buyerEmail
      paymentMethodSnapshot {
        ...PaymentMethodSnapshotFields
      }
      lineItems {
        ...ShowAndSellSaleLineFields
      }
      totalCents
      editedByAccountId
      editedAt
      reason
    }
    enteredByAccountId
    voidedByAccountId
    voidedAt
    voidReason
    version
    createdAt
    updatedAt
  }
`;

/**
 * A we-owe obligation: stock a buyer was promised at a sale but has not yet
 * received, with every fulfillment recorded against it.
 */
export const WE_OWE_OBLIGATION_FRAGMENT = gql`
  fragment WeOweObligationFields on WeOweObligation {
    weOweId
    unitId
    unitCampaignId
    showAndSellId
    locationName
    saleId
    lineItemId
    productId
    productNameSnapshot
    unitPriceCentsSnapshot
    buyerName
    buyerPhone
    buyerEmail
    originalQty
    fulfilledQty
    cancelledQty
    remainingQty
    reservedQty
    uncoveredQty
    totalValueCents
    status
    closeReason
    fulfillments {
      fulfillmentId
      quantity
      source
      movementId
      occurredAt
      actorAccountId
      note
    }
    version
    createdAt
    updatedAt
  }
`;

/**
 * A Show & Sell finalization: the settled record of an event's sales, cash,
 * returns, and scout credits, with the warnings raised while settling it.
 */
export const SHOW_AND_SELL_FINALIZATION_FRAGMENT = gql`
  ${ALLOCATION_WARNING_FRAGMENT}
  fragment ShowAndSellFinalizationFields on ShowAndSellFinalization {
    finalizationId
    showAndSellId
    unitCampaignId
    versionNumber
    status
    previousFinalizationId
    sourceEventVersion
    wholePoolCents
    splitMethod
    cash {
      calculatedExpectedCashCents
      manualAdjustmentCents
      manualAdjustmentReason
      adjustedExpectedCashCents
      actualCashCents
      discrepancyCents
      discrepancyExplanation
    }
    returnLines {
      productId
      productName
      expectedReturnQty
      actualReturnQty
      varianceQty
      reason
    }
    credits {
      profileId
      sellerName
      campaignId
      actualMinutes
      baseShareCents
      roundingCents
      totalCreditCents
    }
    warnings {
      ...AllocationWarningFields
    }
    saleCount
    totalConfirmedMinutes
    approvedByAccountId
    approvedAt
    suspendedByAccountId
    suspendedAt
    suspensionReason
  }
`;

/**
 * A dry-run preview of finalizing the event: the cash the sales calculate
 * to, the split it would apply, the returns and credits it would produce,
 * and whether finalization is allowed yet.
 */
export const SHOW_AND_SELL_FINALIZATION_PREVIEW_FRAGMENT = gql`
  fragment ShowAndSellFinalizationPreviewFields on ShowAndSellFinalizationPreview {
    wholePoolCents
    calculatedExpectedCashCents
    splitMethod
    totalConfirmedMinutes
    unassignedCents
    expectedReturns {
      productId
      productName
      expectedReturnQty
    }
    scoutPreviews {
      profileId
      sellerName
      campaignId
      actualMinutes
      baseShareCents
      roundingCents
      totalCreditCents
    }
    openWeOweCount
    canFinalize
    blockingReasons
  }
`;

/**
 * A scout's credit summary on a seller campaign: every finalization's credit
 * entry behind the campaign-level total.
 */
export const SCOUT_CAMPAIGN_CREDIT_SUMMARY_FRAGMENT = gql`
  fragment ScoutCampaignCreditSummaryFields on ScoutCampaignCreditSummary {
    unitCampaignId
    campaignId
    profileId
    sellerName
    approvedAmountCents
    entries {
      showAndSellId
      finalizationId
      amountCents
      actualMinutes
    }
    version
    updatedAt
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

/** The unit admin's full dataset for one event: the event, catalog, payment methods, allocations, signups, sales, obligations, preview, and finalization history. */
export const SHOW_AND_SELL_DATASET = gql`
  ${SHOW_AND_SELL_FRAGMENT}
  ${EVENT_INVENTORY_ALLOCATION_FRAGMENT}
  ${SHOW_AND_SELL_SIGNUP_FRAGMENT}
  ${SHOW_AND_SELL_SALE_FRAGMENT}
  ${WE_OWE_OBLIGATION_FRAGMENT}
  ${SHOW_AND_SELL_FINALIZATION_PREVIEW_FRAGMENT}
  ${SHOW_AND_SELL_FINALIZATION_FRAGMENT}
  query ShowAndSellDataset($showAndSellId: ID!, $finalizationVersion: Int) {
    showAndSellDataset(showAndSellId: $showAndSellId, finalizationVersion: $finalizationVersion) {
      unitId
      unitDisplayName
      unitTimezone
      unitCampaignId
      campaignName
      campaignYear
      catalogId
      catalogProducts {
        productId
        productName
        description
        priceCents
        sortOrder
      }
      unitPaymentMethods {
        paymentMethodId
        displayName
        isBuiltIn
        isActive
        hasQrCode
      }
      event {
        ...ShowAndSellFields
        roundingDraft {
          profileId
          cents
        }
      }
      allocations {
        ...EventInventoryAllocationFields
      }
      signups {
        ...ShowAndSellSignupFields
      }
      sales {
        ...ShowAndSellSaleFields
      }
      weOweObligations {
        ...WeOweObligationFields
      }
      finalizationPreview {
        ...ShowAndSellFinalizationPreviewFields
      }
      finalizations {
        ...ShowAndSellFinalizationFields
      }
      selectedFinalization {
        ...ShowAndSellFinalizationFields
      }
    }
  }
`;

/** Every we-owe obligation on a unit campaign, optionally restricted to one status. */
export const UNIT_CAMPAIGN_WE_OWE_OBLIGATIONS = gql`
  ${WE_OWE_OBLIGATION_FRAGMENT}
  query UnitCampaignWeOweObligations($unitCampaignId: ID!, $status: WeOweStatus) {
    unitCampaignWeOweObligations(unitCampaignId: $unitCampaignId, status: $status) {
      ...WeOweObligationFields
    }
  }
`;

/** Every scout's credit summary on a seller campaign credited through the unit campaign's Show & Sell events. */
export const UNIT_CAMPAIGN_CREDIT_SUMMARIES = gql`
  ${SCOUT_CAMPAIGN_CREDIT_SUMMARY_FRAGMENT}
  query UnitCampaignCreditSummaries($unitCampaignId: ID!) {
    unitCampaignCreditSummaries(unitCampaignId: $unitCampaignId) {
      ...ScoutCampaignCreditSummaryFields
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

/**
 * Creates many time slots for the event in ONE mutation (the Generate Slots
 * dialog's bulk path); returns the updated event. Every slot carries its own
 * `startAt`/`endAt`/`capacity`, and the whole batch lands atomically under the
 * event's `expectedEventVersion` + a single `idempotencyKey`.
 */
export const CREATE_SHOW_AND_SELL_SLOTS = gql`
  ${SHOW_AND_SELL_FRAGMENT}
  mutation CreateShowAndSellSlots($input: CreateShowAndSellSlotsInput!) {
    createShowAndSellSlots(input: $input) {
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

/** Records a sale at the event with the buyer, payment method, and product lines; returns the created sale. */
export const CREATE_SHOW_AND_SELL_SALE = gql`
  ${SHOW_AND_SELL_SALE_FRAGMENT}
  mutation CreateShowAndSellSale($input: CreateShowAndSellSaleInput!) {
    createShowAndSellSale(input: $input) {
      ...ShowAndSellSaleFields
    }
  }
`;

/** Corrects a recorded sale; the correction appends to the sale's revision history; returns the corrected sale. */
export const CORRECT_SHOW_AND_SELL_SALE = gql`
  ${SHOW_AND_SELL_SALE_FRAGMENT}
  mutation CorrectShowAndSellSale($input: CorrectShowAndSellSaleInput!) {
    correctShowAndSellSale(input: $input) {
      ...ShowAndSellSaleFields
    }
  }
`;

/** Voids a recorded sale so it no longer counts toward the event's totals; returns the voided sale. */
export const VOID_SHOW_AND_SELL_SALE = gql`
  ${SHOW_AND_SELL_SALE_FRAGMENT}
  mutation VoidShowAndSellSale($input: VoidShowAndSellSaleInput!) {
    voidShowAndSellSale(input: $input) {
      ...ShowAndSellSaleFields
    }
  }
`;

/** Sets the kernel stock reserved for a we-owe obligation; returns the updated obligation and the touched position. */
export const SET_WE_OWE_RESERVATION = gql`
  ${WE_OWE_OBLIGATION_FRAGMENT}
  ${INVENTORY_POSITION_FRAGMENT}
  mutation SetWeOweReservation($input: SetWeOweReservationInput!) {
    setWeOweReservation(input: $input) {
      obligation {
        ...WeOweObligationFields
      }
      position {
        ...InventoryPositionFields
      }
    }
  }
`;

/** Delivers stock against a we-owe obligation, from the event's reserve or the council; returns the updated obligation and the touched position. */
export const FULFILL_WE_OWE = gql`
  ${WE_OWE_OBLIGATION_FRAGMENT}
  ${INVENTORY_POSITION_FRAGMENT}
  mutation FulfillWeOwe($input: FulfillWeOweInput!) {
    fulfillWeOwe(input: $input) {
      obligation {
        ...WeOweObligationFields
      }
      position {
        ...InventoryPositionFields
      }
    }
  }
`;

/** Persists the event's draft rounding assignments before finalization; returns the updated event with its draft. */
export const UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT = gql`
  ${SHOW_AND_SELL_FRAGMENT}
  mutation UpdateShowAndSellRoundingDraft($input: UpdateShowAndSellRoundingDraftInput!) {
    updateShowAndSellRoundingDraft(input: $input) {
      ...ShowAndSellFields
      roundingDraft {
        profileId
        cents
      }
    }
  }
`;

/** Settles the event's sales, cash, returns, and scout credits into an approved finalization; returns the finalized event, its finalization, warnings, and touched positions. */
export const FINALIZE_SHOW_AND_SELL = gql`
  ${SHOW_AND_SELL_FRAGMENT}
  ${SHOW_AND_SELL_FINALIZATION_FRAGMENT}
  ${ALLOCATION_WARNING_FRAGMENT}
  ${INVENTORY_POSITION_FRAGMENT}
  mutation FinalizeShowAndSell($input: FinalizeShowAndSellInput!) {
    finalizeShowAndSell(input: $input) {
      event {
        ...ShowAndSellFields
        roundingDraft {
          profileId
          cents
        }
      }
      finalization {
        ...ShowAndSellFinalizationFields
      }
      warnings {
        ...AllocationWarningFields
      }
      positions {
        ...InventoryPositionFields
      }
    }
  }
`;

/** Reopens a finalized event for corrections; the approved finalization is superseded; returns the reopened event and the superseded finalization. */
export const REOPEN_SHOW_AND_SELL = gql`
  ${SHOW_AND_SELL_FRAGMENT}
  ${SHOW_AND_SELL_FINALIZATION_FRAGMENT}
  mutation ReopenShowAndSell($input: ReopenShowAndSellInput!) {
    reopenShowAndSell(input: $input) {
      event {
        ...ShowAndSellFields
        roundingDraft {
          profileId
          cents
        }
      }
      finalization {
        ...ShowAndSellFinalizationFields
      }
    }
  }
`;
