/**
 * Adapters from the generated GraphQL dataset queries to the structural
 * reporting inputs (Slice 6A reporting suite).
 *
 * `unitCampaignDataset` arrives FLAT: sales, signups, and finalizations are
 * top-level lists keyed by `showAndSellId`, while the report builders want
 * them nested per event. This module regroups them onto their events, maps
 * `custodyBalances` to `scoutCustody`, and normalizes every nullable GraphQL
 * field (`approvedFinalizationId`, `closeReason`, `sellerName`,
 * `otherDetails`, `updatedAt`) to a clean `string | null` — never
 * `undefined` — so the structural inputs stay cast-free and exact.
 *
 * The scout-side dataset needs no adapter: `ScoutCampaignDatasetInput` is
 * aligned 1:1 with `GqlScoutCampaignDatasetQuery['scoutCampaignDataset']`,
 * which already carries only participant-safe fields (SEC-PARTICIPANT-
 * PROJECTION: no finalization IDs, actor IDs, cash, or buyer PII).
 */

import type { GqlUnitCampaignDatasetQuery } from '../../types';
import type {
  FinalizationCreditInput,
  FinalizationInput,
  InventoryPositionInput,
  SaleInput,
  ScoutCreditSummaryInput,
  ScoutCustodyInput,
  ShowAndSellEventInput,
  SignupInput,
  UnitCampaignDatasetInput,
  UnitCampaignRosterMemberInput,
  WeOweObligationInput,
} from './types';

/** The flat unit campaign dataset exactly as the generated query returns it. */
type RawUnitDataset = GqlUnitCampaignDatasetQuery['unitCampaignDataset'];
type RawEvent = RawUnitDataset['events'][number];
type RawSale = RawUnitDataset['sales'][number];
type RawSignup = RawUnitDataset['signups'][number];
type RawFinalization = RawUnitDataset['finalizations'][number];
type RawCustodyBalance = RawUnitDataset['custodyBalances'][number];
type RawInventoryPosition = RawUnitDataset['inventoryPositions'][number];
type RawCreditSummary = RawUnitDataset['creditSummaries'][number];
type RawWeOweObligation = RawUnitDataset['weOweObligations'][number];
type RawRosterMember = RawUnitDataset['roster'][number];

/** One sale, with its payment snapshot's nullable details normalized. */
function toSaleInput(sale: RawSale): SaleInput {
  return {
    saleId: sale.saleId,
    showAndSellId: sale.showAndSellId,
    saleAt: sale.saleAt,
    status: sale.status,
    paymentMethodSnapshot: {
      methodCode: sale.paymentMethodSnapshot.methodCode,
      displayName: sale.paymentMethodSnapshot.displayName,
      otherDetails: sale.paymentMethodSnapshot.otherDetails ?? null,
    },
    lineItems: sale.lineItems,
    totalCents: sale.totalCents,
  };
}

/** One signup, reduced to the structural input the builders read. */
function toSignupInput(signup: RawSignup): SignupInput {
  return {
    profileId: signup.profileId,
    sellerName: signup.sellerName ?? null,
    slotId: signup.slotId,
    status: signup.status,
    actualMinutes: signup.actualMinutes,
  };
}

/** One finalization's scout credit, with its seller name normalized. */
function toFinalizationCreditInput(credit: RawFinalization['credits'][number]): FinalizationCreditInput {
  return {
    profileId: credit.profileId,
    sellerName: credit.sellerName ?? null,
    campaignId: credit.campaignId,
    actualMinutes: credit.actualMinutes,
    baseShareCents: credit.baseShareCents,
    roundingCents: credit.roundingCents,
    totalCreditCents: credit.totalCreditCents,
  };
}

/** One finalization: its settled money, counts, and scout credits. */
function toFinalizationInput(finalization: RawFinalization): FinalizationInput {
  return {
    finalizationId: finalization.finalizationId,
    versionNumber: finalization.versionNumber,
    status: finalization.status,
    wholePoolCents: finalization.wholePoolCents,
    cash: {
      calculatedExpectedCashCents: finalization.cash.calculatedExpectedCashCents,
      manualAdjustmentCents: finalization.cash.manualAdjustmentCents,
      adjustedExpectedCashCents: finalization.cash.adjustedExpectedCashCents,
      actualCashCents: finalization.cash.actualCashCents,
      discrepancyCents: finalization.cash.discrepancyCents,
    },
    saleCount: finalization.saleCount,
    totalConfirmedMinutes: finalization.totalConfirmedMinutes,
    credits: finalization.credits.map(toFinalizationCreditInput),
  };
}

/** One event with its own sales, signups, and finalizations grouped back onto it. */
function toEventInput(event: RawEvent, sales: RawSale[], signups: RawSignup[], finalizations: RawFinalization[]): ShowAndSellEventInput {
  const ownSales = sales.filter((sale) => sale.showAndSellId === event.showAndSellId);
  const ownSignups = signups.filter((signup) => signup.showAndSellId === event.showAndSellId);
  const ownFinalizations = finalizations.filter((finalization) => finalization.showAndSellId === event.showAndSellId);
  return {
    showAndSellId: event.showAndSellId,
    locationName: event.locationName,
    startAt: event.startAt,
    endAt: event.endAt,
    status: event.status,
    effectiveStatus: event.effectiveStatus,
    weOweEnabled: event.weOweEnabled,
    approvedFinalizationId: event.approvedFinalizationId ?? null,
    sales: ownSales.map(toSaleInput),
    signups: ownSignups.map(toSignupInput),
    finalizations: ownFinalizations.map(toFinalizationInput),
  };
}

/** One custody balance, mapped to the structural scout custody input. */
function toCustodyInput(balance: RawCustodyBalance): ScoutCustodyInput {
  return {
    unitCampaignId: balance.unitCampaignId,
    profileId: balance.profileId,
    sellerName: balance.sellerName ?? null,
    campaignId: balance.campaignId,
    productId: balance.productId,
    productName: balance.productName,
    withScoutQty: balance.withScoutQty,
    version: balance.version,
    updatedAt: balance.updatedAt,
  };
}

/** One inventory position, with its nullable updatedAt normalized. */
function toPositionInput(position: RawInventoryPosition): InventoryPositionInput {
  return {
    productId: position.productId,
    productName: position.productName,
    kernelPhysicalQty: position.kernelPhysicalQty,
    soldInPossessionQty: position.soldInPossessionQty,
    sellableKernelQty: position.sellableKernelQty,
    assignedOpenQty: position.assignedOpenQty,
    unassignedKernelQty: position.unassignedKernelQty,
    assignmentOverageQty: position.assignmentOverageQty,
    withScoutQty: position.withScoutQty,
    totalUnitOwnedUndeliveredQty: position.totalUnitOwnedUndeliveredQty,
    councilOnOrderQty: position.councilOnOrderQty,
    unfulfilledIndividualQty: position.unfulfilledIndividualQty,
    uncoveredWeOweQty: position.uncoveredWeOweQty,
    actualCouncilDemandQty: position.actualCouncilDemandQty,
    physicalStockCouncilNeed: position.physicalStockCouncilNeed,
    afterAssignmentsCouncilNeed: position.afterAssignmentsCouncilNeed,
    version: position.version,
    updatedAt: position.updatedAt ?? null,
  };
}

/** One credit summary, with its seller name normalized; its entries pass through. */
function toCreditSummaryInput(summary: RawCreditSummary): ScoutCreditSummaryInput {
  return {
    unitCampaignId: summary.unitCampaignId,
    campaignId: summary.campaignId,
    profileId: summary.profileId,
    sellerName: summary.sellerName ?? null,
    approvedAmountCents: summary.approvedAmountCents,
    entries: summary.entries,
  };
}

/** One we-owe obligation, with its close reason normalized. */
function toObligationInput(obligation: RawWeOweObligation): WeOweObligationInput {
  return {
    weOweId: obligation.weOweId,
    unitCampaignId: obligation.unitCampaignId,
    showAndSellId: obligation.showAndSellId,
    locationName: obligation.locationName,
    saleId: obligation.saleId,
    lineItemId: obligation.lineItemId,
    productId: obligation.productId,
    productNameSnapshot: obligation.productNameSnapshot,
    unitPriceCentsSnapshot: obligation.unitPriceCentsSnapshot,
    buyerName: obligation.buyerName,
    originalQty: obligation.originalQty,
    fulfilledQty: obligation.fulfilledQty,
    cancelledQty: obligation.cancelledQty,
    remainingQty: obligation.remainingQty,
    reservedQty: obligation.reservedQty,
    uncoveredQty: obligation.uncoveredQty,
    totalValueCents: obligation.totalValueCents,
    status: obligation.status,
    closeReason: obligation.closeReason ?? null,
  };
}

/** One roster membership row, with its nullable seller name normalized. */
function toRosterMemberInput(member: RawRosterMember): UnitCampaignRosterMemberInput {
  return {
    profileId: member.profileId,
    campaignId: member.campaignId,
    sellerName: member.sellerName ?? null,
    status: member.status,
  };
}

/**
 * Adapts the flat unit campaign dataset query result into the structural
 * reporting input: sales, signups, and finalizations are grouped onto their
 * events by `showAndSellId`, custody balances become `scoutCustody`, and
 * every nullable GraphQL field lands as a clean `string | null`.
 */
export function adaptUnitCampaignDataset(raw: RawUnitDataset): UnitCampaignDatasetInput {
  return {
    unitCampaignId: raw.unitCampaignId,
    campaignName: raw.campaignName,
    campaignYear: raw.campaignYear,
    councilNeedBasis: raw.councilNeedBasis,
    events: raw.events.map((event) => toEventInput(event, raw.sales, raw.signups, raw.finalizations)),
    inventoryPositions: raw.inventoryPositions.map(toPositionInput),
    scoutCustody: raw.custodyBalances.map(toCustodyInput),
    creditSummaries: raw.creditSummaries.map(toCreditSummaryInput),
    weOweObligations: raw.weOweObligations.map(toObligationInput),
    roster: raw.roster.map(toRosterMemberInput),
  };
}
