export type CouncilNeedBasis = 'PHYSICAL_STOCK' | 'AFTER_ASSIGNMENTS';

export interface ReportAddress {
  street?: string | null;
  city?: string | null;
  state?: string | null;
  zipCode?: string | null;
}

export interface ReportOrderLineItem {
  lineItemId?: string;
  productId?: string;
  productName: string;
  quantity: number;
  pricePerUnitCents?: number;
  subtotalCents?: number;
  fulfilledQuantity?: number;
}

export interface ReportOrder {
  orderId?: string;
  campaignId?: string;
  profileId?: string;
  customerName: string;
  customerPhone?: string | null;
  customerAddress?: ReportAddress | null;
  paymentMethod?: string | null;
  status?: string | null;
  orderDate?: string | null;
  lineItems: ReportOrderLineItem[];
  totalAmountCents?: number;
  totalAmount?: number;
}

export type ReportCell = string | number | null | undefined;

export type ReportSummaryMetric = {
  label: string;
  value: string;
  emphasis?: boolean;
  detail?: string;
};

export type ReportTableModel = {
  id: string;
  title: string;
  fileName: string;
  headers: string[];
  rows: ReportCell[][];
  footer?: ReportCell[];
  align?: Array<'left' | 'center' | 'right'>;
  sheetName?: string;
  emptyNote?: string;
};

export interface ReportUnit {
  unitId: string;
  displayName: string;
  councilNeedBasis: CouncilNeedBasis;
  timezone?: string;
  unitType?: string;
  unitNumber?: number;
  city?: string;
  state?: string;
  splitDefault?: string;
}

export interface ReportUnitCampaign {
  unitCampaignId: string;
  unitId?: string;
  campaignName?: string;
  campaignYear?: number;
  catalogId?: string;
  catalogName?: string;
  isActive?: boolean;
  version?: number;
}

export interface ReportProduct {
  productId: string;
  productName: string;
  priceCents?: number;
  sortOrder?: number;
  kernelPhysicalQty?: number;
  soldInPossessionQty?: number;
  councilOnOrderQty?: number;
}

export interface ReportMember {
  profileId: string;
  campaignId?: string;
  campaignName?: string;
  sellerName: string;
  status: string;
  version?: number;
  joinedAt?: string;
  removedAt?: string | null;
}

export interface ReportBalance {
  productId: string;
  kernelPhysicalQty?: number;
  soldInPossessionQty?: number;
  councilOnOrderQty?: number;
  version?: number;
}

export interface ReportCustody {
  profileId: string;
  productId: string;
  withScoutQty: number;
  campaignId?: string;
  unitCampaignId?: string;
  sellerName?: string;
  productName?: string;
  memberStatus?: string;
}

export interface ReportSlot {
  slotId: string;
  label?: string;
  startAt: string;
  endAt: string;
  capacity?: number;
  activeCount?: number;
}

export interface ReportEvent {
  showAndSellId: string;
  unitCampaignId?: string;
  locationName: string;
  startAt: string;
  endAt: string;
  status: string;
  effectiveStatus?: string;
  storedStatus?: string;
  timezone?: string;
  address?: string | null;
  splitMethod?: string;
  weOweEnabled?: boolean;
  version?: number;
  slots?: ReportSlot[];
}

export interface ReportAllocation {
  productId: string;
  showAndSellId: string;
  status: string;
  allocatedQty: number;
  remainingQty: number;
  soldQty?: number;
  releasedQty?: number;
  productName?: string;
  startAt?: string;
  endAt?: string;
}

export interface ReportSignup {
  showAndSellId: string;
  slotId?: string;
  profileId?: string;
  campaignId?: string;
  sellerName?: string;
  status: string;
  actualMinutes: number;
  startAt?: string;
  endAt?: string;
  locationName?: string;
  slotLabel?: string;
  timezone?: string;
  address?: string | null;
  eventStatus?: string;
  unitDisplayName?: string;
  campaignName?: string;
}

export interface ReportPaymentMethodSnapshot {
  methodCode?: string;
  displayName?: string;
  otherDetails?: string | null;
}

export interface ReportSaleLine {
  productId: string;
  productNameSnapshot?: string;
  productName?: string;
  immediateQty: number;
  weOweQty?: number;
  unitPriceCentsSnapshot?: number;
  subtotalCents?: number;
  lineItemId?: string;
}

export interface ReportSale {
  saleId: string;
  showAndSellId?: string;
  saleAt: string;
  status: string;
  lineItems: ReportSaleLine[];
  totalCents: number;
  paymentMethodSnapshot?: ReportPaymentMethodSnapshot;
  paymentMethod?: string;
  buyerName?: string;
}

export interface ReportWeOwe {
  weOweId: string;
  showAndSellId: string;
  productId: string;
  buyerName: string;
  originalQty: number;
  fulfilledQty: number;
  cancelledQty: number;
  remainingQty: number;
  reservedQty: number;
  status: string;
  uncoveredQty?: number;
  productNameSnapshot?: string;
  productName?: string;
  buyerPhone?: string | null;
  buyerEmail?: string | null;
  locationName?: string;
  unitPriceCentsSnapshot?: number;
  totalValueCents?: number;
  closeReason?: string | null;
  closeCategory?: string | null;
}

export interface ReportCashSummary {
  calculatedExpectedCashCents: number;
  manualAdjustmentCents: number;
  adjustedExpectedCashCents: number;
  actualCashCents: number;
  discrepancyCents: number;
  adjustmentReason?: string | null;
  discrepancyExplanation?: string | null;
}

export interface ReportFinalizationCredit {
  profileId: string;
  amountCents: number;
  actualMinutes: number;
  campaignId?: string;
  sellerName?: string | null;
  baseAmountCents?: number;
}

export interface ReportReturnLine {
  productId: string;
  productName?: string;
  allocatedQty: number;
  immediateSoldQty: number;
  actualReturnQty: number;
  varianceQty?: number;
  expectedReturnQty?: number;
}

export interface ReportFinalization {
  versionNumber: number;
  status: string;
  wholePoolCents: number;
  totalConfirmedMinutes?: number;
  finalizationId?: string;
  showAndSellId?: string;
  cash?: ReportCashSummary;
  credits?: ReportFinalizationCredit[];
  returnLines?: ReportReturnLine[];
  saleSnapshots?: ReportSale[];
  workSnapshots?: ReportSignup[];
}

export interface ReportCreditSummaryEntry {
  amountCents: number;
  actualMinutes?: number;
  finalizationId?: string;
  locationName?: string;
  sellerName?: string;
  unitDisplayName?: string;
  startAt?: string;
  endAt?: string;
  timezone?: string;
  showAndSellId?: string;
}

export interface ReportCreditSummary {
  profileId?: string;
  approvedAmountCents: number;
  campaignId?: string;
  sellerName?: string;
  byShowAndSellId?: Record<string, ReportCreditSummaryEntry>;
  entries?: ReportCreditSummaryEntry[];
  credits?: ReportFinalizationCredit[];
}

export interface ReportMovement {
  productId?: string;
  type?: string;
  movementType?: string;
  quantityDelta?: number;
  reason?: string;
  createdAt?: string;
}

export interface UnitCampaignDataset {
  unit: ReportUnit;
  unitCampaign: ReportUnitCampaign;
  products: ReportProduct[];
  members: ReportMember[];
  balances: ReportBalance[];
  custody: ReportCustody[];
  events: ReportEvent[];
  allocations: ReportAllocation[];
  signups: ReportSignup[];
  sales: ReportSale[];
  weOwe: ReportWeOwe[];
  finalizations: ReportFinalization[];
  creditSummaries: ReportCreditSummary[];
  movements: ReportMovement[];
}

export interface ReportFulfillment {
  lineItemId?: string;
  productId?: string;
  quantity?: number;
  fulfilledQty?: number;
  fulfilledQuantity?: number;
  source?: string;
}

export interface UnitCampaignOrderLine {
  orderId: string;
  campaignId: string;
  profileId: string;
  sellerName: string;
  orderDate: string;
  orderSortKey: string;
  status: string;
  paymentMethod: string;
  totalAmountCents: number;
  lineItems: ReportOrderLineItem[];
  fulfillments: ReportFulfillment[];
}

export type ReportFinalizationVersion = {
  versionNumber: number;
  status: string;
};

export interface ShowAndSellDataset {
  mode: 'live' | 'snapshot';
  finalizationVersion?: number;
  unit: ReportUnit;
  unitCampaign: ReportUnitCampaign;
  event: ReportEvent;
  products: ReportProduct[];
  members: ReportMember[];
  allocations?: ReportAllocation[];
  signups?: ReportSignup[];
  sales?: ReportSale[];
  weOwe?: ReportWeOwe[];
  finalizations?: ReportFinalization[];
  selectedFinalization?: ReportFinalization;
  availableFinalizationVersions: Array<ReportFinalizationVersion | number>;
}

export interface ReportCampaignInfo {
  campaignId: string;
  campaignName?: string;
  campaignYear?: number;
  sellerName?: string;
  profileId?: string;
  unitCampaignId?: string | null;
  unitCampaignName?: string | null;
  unitDisplayName?: string;
  timezone?: string;
}

export interface ScoutCampaignDataset {
  campaign: ReportCampaignInfo;
  products: ReportProduct[];
  orders: ReportOrder[];
  custody: ReportCustody[];
  creditSummary: ReportCreditSummary | null | undefined;
  mySignups: ReportSignup[];
}

export interface CalendarDataEntry {
  showAndSellId: string;
  slotId?: string;
  uid?: string;
  summary?: string;
  locationName?: string;
  address?: string | null;
  startAt: string;
  endAt: string;
  timezone?: string;
  unitDisplayName?: string;
  campaignName?: string;
  slotLabel?: string;
}

export interface CalendarDataResponse {
  campaignId: string;
  profileId: string;
  sellerName: string;
  unitId: string;
  unitCampaignId: string;
  timezone: string;
  unitDisplayName?: string;
  campaignName?: string;
  entries: CalendarDataEntry[];
}
