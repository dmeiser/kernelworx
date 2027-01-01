/**
 * GraphQL documents for the unit & scout campaign reporting datasets
 * (slice 6A; Cognito-only).
 *
 * These mirror `tofu/application/schema/schema.graphql` one-for-one;
 * `npm run codegen` turns them into the `Gql*` operation types in
 * `src/types/graphql-generated.ts`. The three queries are server-assembled
 * reporting views, each a single snapshot instant: `unitCampaignDataset` is
 * the unit admin's full campaign report (unit, campaign, roster, inventory
 * and custody snapshots, every Show & Sell event with its allocations,
 * signups, sales, finalizations, and credit summaries),
 * `unitCampaignOrderLines` is its PII-redacted, paginated order history,
 * and `scoutCampaignDataset` is the participant-safe view of one seller
 * campaign (linkage, custody scopes, opportunities, commitments, approved
 * credits, and pending allocations).
 *
 * Every document spreads the composable fragments from `./inventoryGraphql`
 * (inventory positions, scout custody balances) and `./showAndSellGraphql`
 * (events, allocations, signups, sales, finalizations, credit summaries,
 * and opportunities) and interpolates every fragment
 * definition inside its own `gql` template literal, so Apollo Client never
 * resolves an undefined fragment (error #124). `SHOW_AND_SELL_FRAGMENT` is
 * deliberately frozen without `roundingDraft` (slice 4 tests mock that exact
 * shape), so the dataset selects `roundingDraft { profileId cents }`
 * alongside the spread, matching `SHOW_AND_SELL_DATASET`. The
 * participant-safe list types (`ParticipantCustodyBalance`,
 * `ParticipantCommitment`, `ParticipantApprovedCredit`, and
 * `ParticipantPendingAllocation`) have no shared fragments yet, so the scout
 * dataset selects their fields inline.
 */

import { gql } from '@apollo/client';

import {
  INVENTORY_POSITION_FRAGMENT,
  SCOUT_CUSTODY_BALANCE_FRAGMENT,
} from './inventoryGraphql';
import {
  EVENT_INVENTORY_ALLOCATION_FRAGMENT,
  SCOUT_CAMPAIGN_CREDIT_SUMMARY_FRAGMENT,
  SHOW_AND_SELL_FINALIZATION_FRAGMENT,
  SHOW_AND_SELL_FRAGMENT,
  SHOW_AND_SELL_OPPORTUNITY_FRAGMENT,
  SHOW_AND_SELL_SALE_FRAGMENT,
  SHOW_AND_SELL_SIGNUP_FRAGMENT,
} from './showAndSellGraphql';

/** The unit admin's full reporting dataset for one unit campaign, as of one snapshot instant. */
export const UNIT_CAMPAIGN_DATASET = gql`
  ${INVENTORY_POSITION_FRAGMENT}
  ${SCOUT_CUSTODY_BALANCE_FRAGMENT}
  ${SHOW_AND_SELL_FRAGMENT}
  ${EVENT_INVENTORY_ALLOCATION_FRAGMENT}
  ${SHOW_AND_SELL_SIGNUP_FRAGMENT}
  ${SHOW_AND_SELL_SALE_FRAGMENT}
  ${SHOW_AND_SELL_FINALIZATION_FRAGMENT}
  ${SCOUT_CAMPAIGN_CREDIT_SUMMARY_FRAGMENT}
  query UnitCampaignDataset($unitCampaignId: ID!) {
    unitCampaignDataset(unitCampaignId: $unitCampaignId) {
      unitId
      unitDisplayName
      unitType
      unitNumber
      city
      state
      unitTimezone
      splitDefault
      councilNeedBasis
      unitCampaignId
      campaignName
      campaignYear
      isActive
      catalogId
      catalogName
      catalogProducts {
        productId
        productName
        description
        priceCents
        sortOrder
      }
      roster {
        profileId
        campaignId
        sellerName
        campaignName
        scoutCampaignCatalogId
        status
        joinedAt
        removedAt
        version
      }
      inventoryPositions {
        ...InventoryPositionFields
      }
      custodyBalances {
        ...ScoutCustodyBalanceFields
      }
      events {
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
      finalizations {
        ...ShowAndSellFinalizationFields
      }
      creditSummaries {
        ...ScoutCampaignCreditSummaryFields
      }
      snapshotAt
    }
  }
`;

/** The unit admin's PII-redacted order lines from a unit campaign's seller campaigns, paginated. */
export const UNIT_CAMPAIGN_ORDER_LINES = gql`
  query UnitCampaignOrderLines($unitCampaignId: ID!, $limit: Int, $nextToken: String) {
    unitCampaignOrderLines(unitCampaignId: $unitCampaignId, limit: $limit, nextToken: $nextToken) {
      items {
        orderId
        lineItemId
        profileId
        campaignId
        sellerName
        orderDate
        productId
        productName
        quantity
        fulfilledQuantity
        pricePerUnitCents
        subtotalCents
      }
      nextToken
    }
  }
`;

/** Variables for {@link LIST_SCOUT_REPORT_ORDERS}. */
export interface ListScoutReportOrdersVariables {
  campaignId: string;
  limit?: number | null;
  nextToken?: string | null;
}

/** One order line in {@link LIST_SCOUT_REPORT_ORDERS}: product/money fields only, zero buyer PII. */
export interface ScoutReportOrderLine {
  productId: string;
  productName: string;
  quantity: number;
  fulfilledQuantity: number | null;
  pricePerUnitCents: number;
  subtotalCents: number;
}

/** One order in {@link LIST_SCOUT_REPORT_ORDERS}: participant report fields only (no PII, no fulfillments). */
export interface ScoutReportOrder {
  orderId: string;
  orderDate: string;
  status: string | null;
  totalAmountCents: number;
  lineItems: ScoutReportOrderLine[];
}

/** Result shape of {@link LIST_SCOUT_REPORT_ORDERS} (local interface; no codegen dependency). */
export interface ListScoutReportOrdersQuery {
  listOrdersByCampaign: {
    orders: ScoutReportOrder[];
    nextToken?: string | null;
  };
}

/**
 * The scout report's own-orders query: a narrow projection over
 * `listOrdersByCampaign` selecting ONLY the fields `buildScoutCampaignReport`
 * consumes. It deliberately selects NO buyer PII (`customerName`,
 * `customerPhone`, `customerAddress`), NO `fulfillments { actorAccountId }`,
 * and NO `confirmedBy` / `notes` — unlike the shared `LIST_ORDERS_BY_CAMPAIGN`
 * document. Paginated via `nextToken`.
 */
export const LIST_SCOUT_REPORT_ORDERS = gql`
  query ListScoutReportOrders($campaignId: ID!, $limit: Int, $nextToken: String) {
    listOrdersByCampaign(campaignId: $campaignId, limit: $limit, nextToken: $nextToken) {
      orders {
        orderId
        orderDate
        status
        totalAmountCents
        lineItems {
          productId
          productName
          quantity
          fulfilledQuantity
          pricePerUnitCents
          subtotalCents
        }
      }
      nextToken
    }
  }
`;

/** The scout's full reporting dataset for one seller campaign, as of one snapshot instant. */
export const SCOUT_CAMPAIGN_DATASET = gql`
  ${SHOW_AND_SELL_OPPORTUNITY_FRAGMENT}
  query ScoutCampaignDataset($campaignId: ID!) {
    scoutCampaignDataset(campaignId: $campaignId) {
      profileId
      sellerName
      campaignId
      campaignName
      campaignYear
      isJoinedToUnitCampaign
      unitId
      unitDisplayName
      unitTimezone
      unitCampaignId
      unitCampaignName
      custodyScopes {
        productId
        productName
        withScoutQty
        version
        updatedAt
      }
      opportunities {
        ...ShowAndSellOpportunityFields
      }
      commitments {
        showAndSellId
        slotId
        slotLabel
        locationName
        address
        unitDisplayName
        unitTimezone
        startAt
        endAt
        actualMinutes
        status
      }
      approvedCredits {
        showAndSellId
        locationName
        startAt
        endAt
        amountCents
        actualMinutes
      }
      approvedCreditTotalCents
      pendingAllocations {
        showAndSellId
        locationName
        startAt
        endAt
        effectiveStatus
        actualMinutes
      }
      snapshotAt
    }
  }
`;

/** Result shape of {@link SCOUT_CAMPAIGN_CREDIT_SUMMARY} (local interface; no codegen dependency). */
export interface ScoutCampaignCreditSummaryQuery {
  scoutCampaignDataset: {
    isJoinedToUnitCampaign: boolean;
    approvedCreditTotalCents: number;
  };
}

/**
 * The narrow Show & Sell enrichment for the campaign summary page: ONLY the
 * joined flag and the campaign-level approved credit total, so the summary
 * never pulls the heavy full participant-safe dataset. Mirrors
 * `scoutCampaignDataset`'s single `campaignId` argument — the schema declares
 * no profile argument on this field, so the query passes campaignId only.
 */
export const SCOUT_CAMPAIGN_CREDIT_SUMMARY = gql`
  query ScoutCampaignCreditSummary($campaignId: ID!) {
    scoutCampaignDataset(campaignId: $campaignId) {
      isJoinedToUnitCampaign
      approvedCreditTotalCents
    }
  }
`;
