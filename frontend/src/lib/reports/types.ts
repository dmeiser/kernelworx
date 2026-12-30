/**
 * Structural input/output types for the Slice 6A reporting suite.
 *
 * Every input interface is a structural subset of the Show & Sell GraphQL
 * shapes in `lib/showAndSellGraphql.ts` / `lib/inventoryGraphql.ts` (and the
 * schema types they mirror in `tofu/application/schema/schema.graphql`), so
 * the generated `Gql*` fragment types assign to them without casts. Money is
 * integer cents everywhere (`*Cents`); the builders render display strings
 * through `formatCents` from `../money` and never do float arithmetic.
 */

/** One exported table: a header row plus data rows, ready for CSV/XLSX export. */
export interface ReportTable {
  headers: string[];
  rows: (string | number)[][];
}

/** One sheet of a workbook export: its name plus its table. */
export interface WorkbookSheet {
  name: string;
  headers: string[];
  rows: (string | number)[][];
}

/** The lifecycle state of a Show & Sell sale (schema `ShowAndSellSaleStatus`). */
export type ShowAndSellSaleStatus = 'ACTIVE' | 'VOIDED';

/** Whether a we-owe obligation still expects delivery (schema `WeOweStatus`). */
export type WeOweStatus = 'OPEN' | 'CLOSED';

/** The basis a unit uses to determine its council need (schema `CouncilNeedBasis`). */
export type CouncilNeedBasis = 'PHYSICAL_STOCK' | 'AFTER_ASSIGNMENTS';

/** Whether a signup stands or was cancelled (schema signup statuses). */
export type SignupStatus = 'ACTIVE' | 'CANCELLED';

/** The outcome of a finalization (schema `FinalizationStatus`). */
export type FinalizationStatus = 'APPROVED' | 'SUSPENDED' | 'SUPERSEDED';

/** The payment method a buyer paid with, captured at sale time. */
export interface PaymentMethodSnapshotInput {
  methodCode: string;
  displayName: string;
  otherDetails?: string | null;
}

/** One product line of a Show & Sell sale, with sale-time price and quantities. */
export interface SaleLineInput {
  lineItemId: string;
  productId: string;
  productNameSnapshot: string;
  unitPriceCentsSnapshot: number;
  immediateQty: number;
  weOweQty: number;
  subtotalCents: number;
}

/** One recorded sale at a Show & Sell event. */
export interface SaleInput {
  saleId: string;
  showAndSellId: string;
  saleAt: string;
  status: ShowAndSellSaleStatus;
  paymentMethodSnapshot: PaymentMethodSnapshotInput;
  lineItems: SaleLineInput[];
  totalCents: number;
}

/** A scout's signup for an event slot, with the work minutes they logged. */
export interface SignupInput {
  profileId: string;
  sellerName: string | null;
  slotId: string;
  status: SignupStatus;
  actualMinutes: number;
}

/** The cash summary of a finalization (schema `FinalizationCashSummary`). */
export interface FinalizationCashInput {
  calculatedExpectedCashCents: number;
  manualAdjustmentCents: number;
  adjustedExpectedCashCents: number;
  actualCashCents: number;
  discrepancyCents: number;
}

/** One scout's credit computed at finalization. */
export interface FinalizationCreditInput {
  profileId: string;
  sellerName: string | null;
  campaignId: string;
  actualMinutes: number;
  baseShareCents: number;
  roundingCents: number;
  totalCreditCents: number;
}

/** A Show & Sell finalization: the settled record of an event's sales and cash. */
export interface FinalizationInput {
  finalizationId: string;
  versionNumber: number;
  status: FinalizationStatus;
  wholePoolCents: number;
  cash: FinalizationCashInput;
  saleCount: number;
  totalConfirmedMinutes: number;
  credits: FinalizationCreditInput[];
}

/** A Show & Sell event with its sales, signups, and finalization history. */
export interface ShowAndSellEventInput {
  showAndSellId: string;
  locationName: string;
  startAt: string;
  endAt: string;
  status: string;
  effectiveStatus: string;
  weOweEnabled?: boolean;
  approvedFinalizationId: string | null;
  sales: SaleInput[];
  signups: SignupInput[];
  finalizations: FinalizationInput[];
}

/** One product's inventory position on a unit campaign's ledger. */
export interface InventoryPositionInput {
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
  updatedAt?: string | null;
}

/** One scout's custody balance for a product on a unit campaign. */
export interface ScoutCustodyInput {
  unitCampaignId: string;
  profileId: string;
  sellerName: string | null;
  campaignId: string;
  productId: string;
  productName: string;
  withScoutQty: number;
  version: number;
  updatedAt?: string | null;
}

/** A we-owe obligation: stock promised at a sale but not yet delivered. */
export interface WeOweObligationInput {
  weOweId: string;
  unitCampaignId: string;
  showAndSellId: string;
  locationName: string;
  saleId: string;
  lineItemId: string;
  productId: string;
  productNameSnapshot: string;
  unitPriceCentsSnapshot: number;
  buyerName: string;
  originalQty: number;
  fulfilledQty: number;
  cancelledQty: number;
  remainingQty: number;
  reservedQty: number;
  uncoveredQty: number;
  totalValueCents: number;
  status: WeOweStatus;
  closeReason: string | null;
}

/** One scout-credit event entry: a single finalization's credit to one scout. */
export interface ScoutCreditEventEntryInput {
  showAndSellId: string;
  finalizationId: string;
  amountCents: number;
  actualMinutes: number;
}

/** A scout's credit summary on a seller campaign. */
export interface ScoutCreditSummaryInput {
  unitCampaignId: string;
  campaignId: string;
  profileId: string;
  sellerName: string | null;
  approvedAmountCents: number;
  entries: ScoutCreditEventEntryInput[];
}

/**
 * One order line as shown on the unit's order list, with the seller context
 * and the sale-time price the report needs (the Slice 6A order-line shape).
 */
export interface UnitCampaignOrderLineInput {
  orderId: string;
  profileId: string;
  campaignId: string;
  sellerName: string | null;
  orderDate: string;
  productId: string;
  productName: string;
  quantity: number;
  fulfilledQuantity: number;
  pricePerUnitCents: number;
  subtotalCents: number;
}

/** One product line of a scout's own order (schema `LineItem`). */
export interface ScoutOrderLineInput {
  productId: string;
  productName: string;
  quantity: number;
  pricePerUnitCents: number;
  subtotalCents: number;
  fulfilledQuantity?: number | null;
}

/** An order as the scout who placed it sees it (schema `Order`). */
export interface ScoutOrderInput {
  orderId: string;
  orderDate: string;
  status?: string;
  lineItems: ScoutOrderLineInput[];
  totalAmountCents: number;
}

/** A participant-safe signup for an event slot. */
export interface ParticipantSignupInput {
  showAndSellId: string;
  slotId: string;
  status: SignupStatus;
  actualMinutes: number;
}

/** A unit campaign roster membership row (active or removed). */
export interface UnitCampaignRosterMemberInput {
  profileId: string;
  campaignId: string;
  sellerName: string | null;
  status: string;
}

/**
 * The unit admin's dataset for one unit campaign: every Slice 6A report
 * (Show & Sell, seller, inventory & council, we-owe) is built from this one
 * object, so the screens, the CSV, and the XLSX all read the same snapshot.
 */
export interface UnitCampaignDatasetInput {
  unitCampaignId: string;
  campaignName: string;
  campaignYear: number;
  councilNeedBasis: CouncilNeedBasis;
  events: ShowAndSellEventInput[];
  inventoryPositions: InventoryPositionInput[];
  scoutCustody: ScoutCustodyInput[];
  creditSummaries: ScoutCreditSummaryInput[];
  weOweObligations: WeOweObligationInput[];
  roster?: UnitCampaignRosterMemberInput[];
}

/**
 * The participant-side dataset for one scout campaign, aligned 1:1 with
 * `GqlScoutCampaignDatasetQuery['scoutCampaignDataset']` so the generated
 * type assigns to it with zero casts: the campaign's identity and its
 * unit-campaign linkage, the participant-safe custody scopes, event
 * commitments, approved credits, the campaign-level credit total, and
 * pending allocations. The GraphQL shape carries NO finalization IDs,
 * actor IDs, cash, or other scouts' data (SEC-PARTICIPANT-PROJECTION),
 * and nothing here reintroduces them.
 */
export interface ScoutCampaignDatasetInput {
  profileId: string;
  sellerName?: string | null;
  campaignId: string;
  campaignName: string;
  campaignYear: number;
  isJoinedToUnitCampaign: boolean;
  unitId?: string | null;
  unitDisplayName?: string | null;
  unitTimezone?: string | null;
  unitCampaignId?: string | null;
  unitCampaignName?: string | null;
  custodyScopes: CustodyScope[];
  commitments: ScoutCommitment[];
  approvedCredits: ApprovedCredit[];
  approvedCreditTotalCents: number;
  pendingAllocations: PendingAllocation[];
}

// ---------------------------------------------------------------------------
// Output report types
// ---------------------------------------------------------------------------

/** Per-event summary row of the Show & Sell report. */
export interface ShowAndSellEventReportRow {
  showAndSellId: string;
  locationName: string;
  startAt: string;
  endAt: string;
  effectiveStatus: string;
  saleCount: number;
  wholePoolCents: number;
  cashExpectedCents: number;
  actualCashCents: number;
  discrepancyCents: number;
  totalConfirmedMinutes: number;
  approvedVersionNumber: number;
  paymentMethodBreakdown: Record<string, number>;
}

/** Cross-event totals of the Show & Sell report. */
export interface ShowAndSellReportTotals {
  totalPoolCents: number;
  totalSalesCount: number;
  totalConfirmedMinutes: number;
}

/** The complete Show & Sell report: per-event rows, totals, and exports. */
export interface ShowAndSellReport {
  events: ShowAndSellEventReportRow[];
  totals: ShowAndSellReportTotals;
  table: ReportTable;
  sheets: WorkbookSheet[];
}

/** Per-scout summary row of the seller report. */
export interface SellerScoutRow {
  profileId: string;
  sellerName: string;
  campaignId: string;
  individualOrderCount: number;
  individualQuantity: number;
  individualSalesCents: number;
  showAndSellApprovedCents: number;
  combinedTotalCents: number;
  productQuantities: Record<string, number>;
}

/** One order-line detail row of the seller report. */
export interface SellerOrderDetailRow {
  orderId: string;
  sellerName: string;
  orderDate: string;
  productName: string;
  quantity: number;
  fulfilledQuantity: number;
  pricePerUnitCents: number;
  subtotalCents: number;
}

/** Cross-scout totals of the seller report. */
export interface SellerReportTotals {
  totalIndividualSalesCents: number;
  totalShowAndSellCents: number;
  grandTotalCents: number;
  totalOrders: number;
  totalLines: number;
}

/** The complete seller report: scout rows, order details, totals, exports. */
export interface SellerReport {
  scouts: SellerScoutRow[];
  orderDetails: SellerOrderDetailRow[];
  totals: SellerReportTotals;
  summaryTable: ReportTable;
  orderDetailsTable: ReportTable;
  sheets: WorkbookSheet[];
}

/** One product row of the inventory & council report: every position field plus the primary council need. */
export type InventoryProductRow = InventoryPositionInput & { primaryCouncilNeed: number };

/** One product held in a scout's custody. */
export interface CustodyItem {
  productId: string;
  productName: string;
  withScoutQty: number;
}

/** One scout's custody group: every product they hold, with the group total. */
export interface InventoryScoutCustodyGroup {
  profileId: string;
  sellerName: string;
  campaignId: string;
  totalQty: number;
  items: CustodyItem[];
}

/** The complete inventory & council report. */
export interface InventoryAndCouncilReport {
  primaryBasis: CouncilNeedBasis;
  products: InventoryProductRow[];
  custody: InventoryScoutCustodyGroup[];
  inventoryTable: ReportTable;
  custodyTable: ReportTable;
  sheets: WorkbookSheet[];
}

/** One filtered obligation row of the we-owe report. */
export interface WeOweReportRow {
  weOweId: string;
  buyerName: string;
  showAndSellId: string;
  locationName: string;
  productId: string;
  productName: string;
  originalQty: number;
  fulfilledQty: number;
  cancelledQty: number;
  remainingQty: number;
  reservedQty: number;
  uncoveredQty: number;
  totalValueCents: number;
  status: WeOweStatus;
  closeReason: string | null;
}

/** Summary totals of the we-owe report (computed over the filtered rows). */
export interface WeOweReportTotals {
  openCount: number;
  closedCount: number;
  totalRemainingQty: number;
  totalUncoveredQty: number;
  totalValueCents: number;
}

/** The complete we-owe report: filtered rows, totals, and exports. */
export interface WeOweReport {
  rows: WeOweReportRow[];
  totals: WeOweReportTotals;
  table: ReportTable;
  sheets: WorkbookSheet[];
}

/** Which statuses the we-owe report includes. */
export type WeOweReportFilter = 'ALL' | 'OPEN' | 'CLOSED';

/** One approved credit entry, participant-safe: no finalization ID ever appears (SEC-PARTICIPANT-PROJECTION). */
export interface ApprovedCredit {
  showAndSellId: string;
  locationName: string;
  startAt: string;
  endAt: string;
  amountCents: number;
  actualMinutes: number;
}

/** One Show & Sell event the scout has a pending allocation for, participant-safe. */
export interface PendingAllocation {
  showAndSellId: string;
  locationName: string;
  startAt: string;
  endAt: string;
  effectiveStatus: string;
  actualMinutes: number;
}

/** One product a scout holds in custody, participant-safe. */
export interface CustodyScope {
  productId: string;
  productName: string;
  withScoutQty: number;
}

/** One event commitment the scout stands behind, participant-safe. */
export interface ScoutCommitment {
  showAndSellId: string;
  slotId: string;
  slotLabel?: string | null;
  locationName: string;
  address?: string | null;
  unitDisplayName: string;
  unitTimezone: string;
  startAt: string;
  endAt: string;
  actualMinutes: number;
  status: SignupStatus;
}

/** The participant-safe summary of the Scout Campaign report. */
export interface ScoutCampaignSummary {
  profileId: string;
  sellerName: string;
  campaignId: string;
  campaignName: string;
  campaignYear: number;
  isJoinedToUnitCampaign: boolean;
  unitCampaignId: string | null;
  unitCampaignName: string | null;
  individualOrderCount: number;
  individualSalesCents: number;
  approvedCreditTotalCents: number;
  combinedTotalCents: number;
  approvedCredits: ApprovedCredit[];
  pendingAllocations: PendingAllocation[];
  custodyScopes: CustodyScope[];
  commitments: ScoutCommitment[];
}

/** The complete Scout Campaign report: the participant-safe summary plus exports. */
export interface ScoutCampaignReport {
  summary: ScoutCampaignSummary;
  sheets: WorkbookSheet[];
}
