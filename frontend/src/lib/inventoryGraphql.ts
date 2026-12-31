/**
 * GraphQL documents for the Show & Sell inventory & fulfillment operations
 * (slice 3).
 *
 * These mirror `tofu/application/schema/schema.graphql` one-for-one;
 * `npm run codegen` turns them into the `Gql*` operation types in
 * `src/types/graphql-generated.ts`. Every inventory mutation input carries a
 * required `idempotencyKey` (minted by `lib/idempotency.ts`) so a retried
 * request replays the original write instead of recording a duplicate
 * movement.
 *
 * The fragments compose bottom-up: inventory positions, scout custody
 * balances, ledger movements, and order fulfillments stand alone; the unit
 * order fragment embeds the fulfillment fragment. Every document that
 * spreads a fragment interpolates it inside its own `gql` template literal,
 * so Apollo Client never resolves an undefined fragment (error #124).
 */

import { gql } from '@apollo/client';

/** One product's inventory position on a unit campaign's ledger. */
export const INVENTORY_POSITION_FRAGMENT = gql`
  fragment InventoryPositionFields on InventoryPosition {
    productId
    productName
    kernelPhysicalQty
    soldInPossessionQty
    sellableKernelQty
    assignedOpenQty
    unassignedKernelQty
    assignmentOverageQty
    withScoutQty
    totalUnitOwnedUndeliveredQty
    councilOnOrderQty
    unfulfilledIndividualQty
    uncoveredWeOweQty
    actualCouncilDemandQty
    physicalStockCouncilNeed
    afterAssignmentsCouncilNeed
    version
    updatedAt
  }
`;

/** One scout's custody balance for a product on a unit campaign. */
export const SCOUT_CUSTODY_BALANCE_FRAGMENT = gql`
  fragment ScoutCustodyBalanceFields on ScoutCustodyBalance {
    unitCampaignId
    profileId
    sellerName
    campaignId
    productId
    productName
    withScoutQty
    version
    updatedAt
  }
`;

/** One inventory movement recorded on a unit campaign's ledger. */
export const INVENTORY_MOVEMENT_FRAGMENT = gql`
  fragment InventoryMovementFields on InventoryMovement {
    movementId
    unitCampaignId
    productId
    movementType
    physicalDelta
    soldInPossessionDelta
    councilOnOrderDelta
    custodyDelta
    profileId
    orderId
    fulfillmentId
    showAndSellId
    reason
    occurredAt
    actorAccountId
    idempotencyKey
  }
`;

/** One stock-consumption record against an order line (or its reversal). */
export const ORDER_FULFILLMENT_FRAGMENT = gql`
  fragment OrderFulfillmentFields on OrderFulfillment {
    fulfillmentId
    lineItemId
    productId
    quantity
    source
    recordType
    reversalOfFulfillmentId
    occurredAt
    actorAccountId
    movementId
  }
`;

/** An order as shown on the unit's order list, strictly PII-redacted. */
export const UNIT_ORDER_FRAGMENT = gql`
  ${ORDER_FULFILLMENT_FRAGMENT}
  fragment UnitOrderFields on UnitOrder {
    orderId
    profileId
    campaignId
    sellerName
    unitId
    unitCampaignId
    orderDate
    fulfillmentVersion
    lineItems {
      lineItemId
      productId
      productName
      quantity
      fulfilledQuantity
    }
    fulfillments {
      ...OrderFulfillmentFields
    }
  }
`;

// ---------------------------------------------------------------------------
// Queries
// ---------------------------------------------------------------------------

/** A unit campaign's full inventory snapshot: every position plus every scout custody balance. */
export const UNIT_CAMPAIGN_INVENTORY = gql`
  ${INVENTORY_POSITION_FRAGMENT}
  ${SCOUT_CUSTODY_BALANCE_FRAGMENT}
  query UnitCampaignInventory($unitCampaignId: ID!) {
    unitCampaignInventory(unitCampaignId: $unitCampaignId) {
      unitCampaignId
      unitId
      councilNeedBasis
      positions {
        ...InventoryPositionFields
      }
      scoutCustody {
        ...ScoutCustodyBalanceFields
      }
    }
  }
`;

/** The inventory movements recorded on a unit campaign's ledger, newest first. */
export const INVENTORY_MOVEMENTS = gql`
  ${INVENTORY_MOVEMENT_FRAGMENT}
  query InventoryMovements(
    $unitCampaignId: ID!
    $productId: ID
    $movementType: InventoryMovementType
    $profileId: ID
    $startAt: AWSDateTime
    $endAt: AWSDateTime
    $limit: Int
    $nextToken: String
  ) {
    inventoryMovements(
      unitCampaignId: $unitCampaignId
      productId: $productId
      movementType: $movementType
      profileId: $profileId
      startAt: $startAt
      endAt: $endAt
      limit: $limit
      nextToken: $nextToken
    ) {
      items {
        ...InventoryMovementFields
      }
      nextToken
    }
  }
`;

/** The PII-redacted orders of one seller campaign within a unit campaign. */
export const UNIT_SCOUT_CAMPAIGN_ORDERS = gql`
  ${UNIT_ORDER_FRAGMENT}
  query UnitScoutCampaignOrders($unitCampaignId: ID!, $campaignId: ID, $limit: Int, $nextToken: String) {
    unitScoutCampaignOrders(unitCampaignId: $unitCampaignId, campaignId: $campaignId, limit: $limit, nextToken: $nextToken) {
      items {
        ...UnitOrderFields
      }
      nextToken
    }
  }
`;

// ---------------------------------------------------------------------------
// Mutations
// ---------------------------------------------------------------------------

/** Records stock received into a unit campaign's ledger; returns the updated position. */
export const RECORD_INVENTORY_RECEIPT = gql`
  ${INVENTORY_POSITION_FRAGMENT}
  mutation RecordInventoryReceipt($input: RecordInventoryReceiptInput!) {
    recordInventoryReceipt(input: $input) {
      ...InventoryPositionFields
    }
  }
`;

/** Records stock received for multiple products in one atomic batch; returns the updated positions. */
export const RECORD_INVENTORY_RECEIPTS = gql`
  ${INVENTORY_POSITION_FRAGMENT}
  mutation RecordInventoryReceipts($input: RecordInventoryReceiptsInput!) {
    recordInventoryReceipts(input: $input) {
      ...InventoryPositionFields
    }
  }
`;

/** Applies a signed correction to the kernel physical stock; returns the updated position. */
export const ADJUST_INVENTORY = gql`
  ${INVENTORY_POSITION_FRAGMENT}
  mutation AdjustInventory($input: AdjustInventoryInput!) {
    adjustInventory(input: $input) {
      ...InventoryPositionFields
    }
  }
`;

/** Applies a signed correction to the council on-order quantity; returns the updated position. */
export const ADJUST_COUNCIL_ON_ORDER = gql`
  ${INVENTORY_POSITION_FRAGMENT}
  mutation AdjustCouncilOnOrder($input: AdjustCouncilOnOrderInput!) {
    adjustCouncilOnOrder(input: $input) {
      ...InventoryPositionFields
    }
  }
`;

/** Moves stock from the kernel stock into a scout's custody; returns the updated custody balance. */
export const ISSUE_STOCK_TO_SCOUT = gql`
  ${SCOUT_CUSTODY_BALANCE_FRAGMENT}
  mutation IssueStockToScout($input: IssueStockToScoutInput!) {
    issueStockToScout(input: $input) {
      ...ScoutCustodyBalanceFields
    }
  }
`;

/** Moves multiple products from kernel stock into one scout's custody atomically. */
export const ISSUE_STOCK_BATCH_TO_SCOUT = gql`
  ${INVENTORY_POSITION_FRAGMENT}
  ${SCOUT_CUSTODY_BALANCE_FRAGMENT}
  mutation IssueStockBatchToScout($input: IssueStockBatchToScoutInput!) {
    issueStockBatchToScout(input: $input) {
      positions {
        ...InventoryPositionFields
      }
      custodyBalances {
        ...ScoutCustodyBalanceFields
      }
    }
  }
`;

/** Returns stock from a scout's custody back to the ledger; the return batch is one call. */
export const RETURN_STOCK_FROM_SCOUT = gql`
  ${INVENTORY_POSITION_FRAGMENT}
  ${SCOUT_CUSTODY_BALANCE_FRAGMENT}
  mutation ReturnStockFromScout($input: ReturnStockFromScoutInput!) {
    returnStockFromScout(input: $input) {
      positions {
        ...InventoryPositionFields
      }
      custodyBalances {
        ...ScoutCustodyBalanceFields
      }
    }
  }
`;

/** Consumes stock for one line of one order and records the fulfillment; returns the updated order. */
export const FULFILL_INDIVIDUAL_ORDER_LINE = gql`
  ${UNIT_ORDER_FRAGMENT}
  mutation FulfillIndividualOrderLine($input: FulfillIndividualOrderLineInput!) {
    fulfillIndividualOrderLine(input: $input) {
      ...UnitOrderFields
    }
  }
`;

/** Reverses one order fulfillment, returning its stock; the reversal is one call. */
export const REVERSE_INDIVIDUAL_ORDER_FULFILLMENT = gql`
  ${UNIT_ORDER_FRAGMENT}
  mutation ReverseIndividualOrderFulfillment($input: ReverseIndividualOrderFulfillmentInput!) {
    reverseIndividualOrderFulfillment(input: $input) {
      ...UnitOrderFields
    }
  }
`;
