/**
 * Show & Sell reporting assembly (checklist §7.2.4; spec §8, §9, §11, RPT-01).
 *
 * Two reports share one set of formulas here:
 *
 * - the **current operational** report, assembled from live event, allocation,
 *   sale, signup, and obligation facts. Its Scout shares are pending — computed
 *   from the current picture and stored nowhere (SPLIT-06);
 * - the **historical** report, assembled from one finalization version's four
 *   frozen collections: the sales, the per-slot work, the return reconciliation,
 *   and the Scout credit as that approval recorded them. A historical number is
 *   never re-derived from live rows, which is what lets a reopened and
 *   re-finalized event still print the version it names.
 *
 * The pool and the shares come from the same pure functions in both cases: one
 * whole-event pool from active sales including open We Owe sales (SPLIT-02,
 * OWE-03), EQUAL or TIME_WORKED base shares rounded down to whole cents with the
 * residue reported as unassigned, and the Kernel's own cent assignments applied
 * on top (SPLIT-10). Expected cash is classified by the snapshotted payment
 * method code alone, and **Other** is never parsed for cash content (CASH-01).
 */

import {
  centsTotal,
  columnLabel,
  compareText,
  qtyTotal,
  stableSortRows,
  sumCents,
  type ReportColumn,
  type ReportHeader,
  type ReportRowData,
  type ReportTable,
  type ReportTotal,
} from './reportModel';

/** One sale line as the sale record or the frozen snapshot recorded it. */
export interface SaleLineFact {
  lineItemId: string;
  productId: string;
  productNameSnapshot: string;
  unitPriceCentsSnapshot: number;
  immediateQty: number;
  weOweQty: number;
  subtotalCents: number;
}

/** One sale, live or frozen: its total, its payment snapshot, and its state. */
export interface SaleFact {
  saleId: string;
  showAndSellId: string;
  saleAt: string;
  buyerName?: string | null;
  paymentMethodCode: string;
  paymentMethodLabel?: string | null;
  totalCents: number;
  status: string;
  lineItems: readonly SaleLineFact[];
}

/** One signup: the work an event recorded, and whether it is confirmed. */
export interface SignupFact {
  showAndSellId: string;
  slotId: string;
  profileId: string;
  campaignId: string;
  status: string;
  actualMinutes: number;
  confirmedByAccountId?: string | null;
}

/** One event inventory allocation. */
export interface EventAllocationSummaryFact {
  productId: string;
  showAndSellId: string;
  status: string;
  allocatedQty: number;
  soldQty: number;
  releasedQty: number;
  remainingQty: number;
}

/** The event as its Unit Admin reads it. */
export interface ShowAndSellEventFact {
  showAndSellId: string;
  unitCampaignId: string;
  locationName: string;
  address?: string | null;
  startAt: string;
  endAt: string;
  status: string;
  splitMethod: string;
  weOweEnabled: boolean;
  version: number;
}

/** The finalization version one historical report describes. */
export interface FinalizationFact {
  finalizationId: string;
  showAndSellId: string;
  versionNumber: number;
  status: string;
  wholePoolCents: number;
  splitMethod: string;
  sourceEventVersion: number;
  approvedAt: string;
  previousFinalizationId?: string | null;
  cash: {
    calculatedExpectedCents: number;
    manualAdjustmentCents: number;
    adjustedExpectedCents: number;
    actualCashCents: number;
    discrepancyCents: number;
    discrepancyExplanation?: string | null;
  };
}

/** One frozen Scout credit row of a finalization version. */
export interface FinalizationCreditFact {
  allocationId: string;
  finalizationId: string;
  profileId: string;
  actualMinutes: number;
  baseAmountCents: number;
  roundingCreditCents: number;
  amountCents: number;
  status: string;
}

/** One frozen per-slot work row of a finalization version. */
export interface FinalizationWorkFact {
  finalizationId: string;
  slotId: string;
  profileId: string;
  actualMinutes: number;
}

/** One frozen return reconciliation line of a finalization version. */
export interface FinalizationReturnFact {
  finalizationId: string;
  productId: string;
  allocatedQty: number;
  expectedQty: number;
  actualQty: number;
  varianceQty: number;
  netStockEffectQty: number;
  reason?: string | null;
}

/** What a current report reads. */
export interface CurrentShowAndSellInput {
  event: ShowAndSellEventFact;
  sales: readonly SaleFact[];
  signups: readonly SignupFact[];
  allocations: readonly EventAllocationSummaryFact[];
}

/** What a historical report reads: one version and its four collections. */
export interface HistoricalShowAndSellInput {
  event: ShowAndSellEventFact;
  finalization: FinalizationFact;
  saleSnapshots: readonly SaleFact[];
  workSnapshots: readonly FinalizationWorkFact[];
  returnLines: readonly FinalizationReturnFact[];
  creditRows: readonly FinalizationCreditFact[];
}

/** One Scout's share: the rounded base, the Kernel's cents, and the total. */
export interface SplitShareRow extends ReportRowData {
  profileId: string;
  actualMinutes: number;
  baseAmountCents: number;
  roundingCreditCents: number;
  amountCents: number;
  status: string;
}

/** The split answer: every share, and the cents no share has taken. */
export interface SplitResult {
  wholePoolCents: number;
  shares: SplitShareRow[];
  unassignedCents: number;
  error: string | null;
}

/** A report with more than one table; every table obeys the shared §7.2.1 contract. */
export interface ShowAndSellReportResult {
  header: ReportHeader;
  summary: ReportRowData;
  sales: ReportTable;
  allocations: ReportTable;
  participation: ReportTable;
  shares: ReportTable;
  payments: ReportTable;
  returns: ReportTable | null;
}

export const SALE_COLUMNS: readonly ReportColumn[] = [
  { key: 'saleId', label: 'Sale', kind: 'id' },
  { key: 'saleAt', label: 'Sold at', kind: 'instant' },
  { key: 'buyerName', label: 'Buyer', kind: 'text' },
  { key: 'productId', label: 'Product', kind: 'text' },
  { key: 'immediateQty', label: 'Taken immediately', kind: 'qty' },
  { key: 'weOweQty', label: 'We Owe quantity', kind: 'qty' },
  { key: 'paymentMethod', label: 'Payment method', kind: 'text' },
  { key: 'totalCents', label: 'Total', kind: 'cents' },
  { key: 'status', label: 'State', kind: 'text' },
];

export const SHARE_COLUMNS: readonly ReportColumn[] = [
  { key: 'profileId', label: 'Scout', kind: 'id' },
  { key: 'actualMinutes', label: 'Confirmed minutes', kind: 'qty' },
  { key: 'baseAmountCents', label: 'Base share', kind: 'cents' },
  { key: 'roundingCreditCents', label: 'Kernel-assigned cents', kind: 'cents' },
  { key: 'amountCents', label: 'Share', kind: 'cents' },
  { key: 'status', label: 'Credit state', kind: 'text' },
];

export const PARTICIPATION_COLUMNS: readonly ReportColumn[] = [
  { key: 'profileId', label: 'Scout', kind: 'id' },
  { key: 'slotId', label: 'Slot', kind: 'id' },
  { key: 'actualMinutes', label: 'Confirmed minutes', kind: 'qty' },
  { key: 'eligible', label: 'Counts toward the split', kind: 'bool' },
];

export const ALLOCATION_COLUMNS: readonly ReportColumn[] = [
  { key: 'productId', label: 'Product', kind: 'text' },
  { key: 'allocatedQty', label: 'Assigned', kind: 'qty' },
  { key: 'soldQty', label: 'Sold at the event', kind: 'qty' },
  { key: 'releasedQty', label: 'Released', kind: 'qty' },
  { key: 'remainingQty', label: 'Still owed to the event', kind: 'qty' },
];

export const PAYMENT_COLUMNS: readonly ReportColumn[] = [
  { key: 'methodCode', label: 'Payment method', kind: 'text' },
  { key: 'saleCount', label: 'Sales', kind: 'qty' },
  { key: 'totalCents', label: 'Total', kind: 'cents' },
];

export const RETURN_COLUMNS: readonly ReportColumn[] = [
  { key: 'productId', label: 'Product', kind: 'text' },
  { key: 'allocatedQty', label: 'Assigned', kind: 'qty' },
  { key: 'expectedQty', label: 'Expected back', kind: 'qty' },
  { key: 'actualQty', label: 'Returned', kind: 'qty' },
  { key: 'varianceQty', label: 'Variance', kind: 'qty' },
  { key: 'netStockEffectQty', label: 'Net stock effect', kind: 'qty' },
  { key: 'reason', label: 'Reconciliation reason', kind: 'text' },
];

/** True for a sale the event's pool counts: a voided sale is history, not revenue. */
export function isCountedSale(sale: SaleFact): boolean {
  return sale.status !== 'VOID' && sale.status !== 'VOIDED';
}

/**
 * The whole-event sales pool (SPLIT-02, OWE-03).
 *
 * One pool per event: slot totals never make separate pools, and a We Owe sale's
 * total is already inside it, because the credit is approved at finalization even
 * while the delivery stays open.
 */
export function wholeEventPoolCents(sales: readonly SaleFact[]): number {
  return sumCents(
    sales.filter(isCountedSale).map((sale) => sale.totalCents),
    'A sale total',
  );
}

/**
 * The work a split may divide the pool by: confirmed, active signups.
 *
 * An unconfirmed signup is not eligible work (FIN-01 step 2), and a cancelled one
 * is history the audit keeps but the split ignores. Minutes of the same Scout
 * across slots add together, which is what TIME_WORKED means (SPLIT-04).
 */
export function confirmedMinutesByScout(signups: readonly SignupFact[]): Map<string, number> {
  const minutes = new Map<string, number>();
  for (const signup of signups) {
    if (signup.status !== 'ACTIVE' || !signup.confirmedByAccountId) continue;
    minutes.set(signup.profileId, (minutes.get(signup.profileId) ?? 0) + Math.max(0, signup.actualMinutes));
  }
  return minutes;
}

/**
 * The split itself: base shares rounded down, plus the Kernel's cents (SPLIT-10).
 *
 * Shares are floor-rounded so they never exceed the pool; the residue is reported
 * as unassigned cents rather than handed to a rounding winner. The Kernel's
 * assignments are applied on top, and an assignment that names a Scout with no
 * eligible work, or that exceeds the residue, is refused with a named error —
 * the event cannot be finalized while a cent is unassigned or over-assigned.
 */
export function splitShares(
  wholePoolCents: number,
  minutesByScout: ReadonlyMap<string, number>,
  splitMethod: string,
  roundingCredits: ReadonlyMap<string, number> = new Map(),
): SplitResult {
  const scouts = [...minutesByScout.entries()].filter(([, minutes]) => minutes > 0);
  const totalMinutes = minutesOf(scouts);
  const shares = scouts.map(([profileId, minutes]) => baseShare(profileId, minutes, scouts.length, totalMinutes, splitMethod, wholePoolCents));
  const residue = wholePoolCents - sumCents(shares.map((share) => share.baseAmountCents), 'A base share');
  const error = roundingError(residue, scouts, roundingCredits);
  if (error !== null) return { wholePoolCents, shares: [], unassignedCents: residue, error };
  applyRoundingCredits(shares, roundingCredits);
  const assigned = sumCents([...roundingCredits.values()], 'A rounding credit');
  return { wholePoolCents, shares, unassignedCents: residue - assigned, error: null };
}

function minutesOf(scouts: readonly (readonly [string, number])[]): number {
  return scouts.reduce((total, [, minutes]) => total + minutes, 0);
}

/** One Scout's floor-rounded base share, under the event's split method. */
function baseShare(
  profileId: string,
  minutes: number,
  eligibleScoutCount: number,
  totalMinutes: number,
  splitMethod: string,
  wholePoolCents: number,
): SplitShareRow {
  const base = splitMethod === 'TIME_WORKED' ? Math.floor((wholePoolCents * minutes) / totalMinutes) : Math.floor(wholePoolCents / eligibleScoutCount);
  return { profileId, actualMinutes: minutes, baseAmountCents: base, roundingCreditCents: 0, amountCents: base, status: 'PENDING' };
}

/** The two ways a rounding answer is wrong: a cent to a Scout who did not work, or more cents than the residue. */
function roundingError(
  residue: number,
  scouts: readonly (readonly [string, number])[],
  roundingCredits: ReadonlyMap<string, number>,
): string | null {
  const eligible = new Set(scouts.map(([profileId]) => profileId));
  for (const profileId of roundingCredits.keys()) {
    if (!eligible.has(profileId)) return `Scout ${profileId} has no confirmed work at this event, so no cent may be assigned to them.`;
  }
  const assigned = sumCents([...roundingCredits.values()], 'A rounding credit');
  if (assigned > residue) return `The rounding assigns ${assigned} cents, but the split left ${residue} to assign.`;
  return null;
}

function applyRoundingCredits(shares: SplitShareRow[], roundingCredits: ReadonlyMap<string, number>): void {
  for (const share of shares) {
    share.roundingCreditCents = roundingCredits.get(share.profileId) ?? 0;
    share.amountCents = share.baseAmountCents + share.roundingCreditCents;
  }
}

/** Expected cash from the snapshotted method code alone; **Other** is never parsed (CASH-01). */
export function expectedCashCents(sales: readonly SaleFact[]): number {
  return sumCents(
    sales.filter((sale) => isCountedSale(sale) && sale.paymentMethodCode === 'CASH').map((sale) => sale.totalCents),
    'A sale total',
  );
}

/** Sales per snapshotted payment method (PAY-07). */
function paymentTable(sales: readonly SaleFact[]): ReportTable {
  const byMethod = new Map<string, { totalCents: number; saleCount: number }>();
  for (const sale of sales.filter(isCountedSale)) {
    const current = byMethod.get(sale.paymentMethodCode) ?? { totalCents: 0, saleCount: 0 };
    byMethod.set(sale.paymentMethodCode, { totalCents: current.totalCents + sale.totalCents, saleCount: current.saleCount + 1 });
  }
  const rows = [...byMethod.entries()].map(([methodCode, figures]) => ({ methodCode, ...figures }));
  const sorted = stableSortRows(rows, (a, b) => compareText(a.methodCode, b.methodCode));
  return {
    columns: PAYMENT_COLUMNS,
    rows: sorted,
    totals: [qtyTotal(sorted, 'saleCount', columnLabel(PAYMENT_COLUMNS, 'saleCount')), centsTotal(sorted, 'totalCents', columnLabel(PAYMENT_COLUMNS, 'totalCents'))],
  };
}

/** One sale row per line, so a report shows quantities and the sale's money snapshot. */
function salesTable(sales: readonly SaleFact[]): ReportTable {
  const rows: ReportRowData[] = [];
  for (const sale of sales) {
    for (const line of sale.lineItems) {
      rows.push({
        saleId: sale.saleId,
        saleAt: sale.saleAt,
        buyerName: sale.buyerName ?? '',
        productId: line.productNameSnapshot,
        immediateQty: line.immediateQty,
        weOweQty: line.weOweQty,
        paymentMethod: sale.paymentMethodLabel ?? sale.paymentMethodCode,
        totalCents: sale.totalCents,
        status: sale.status,
      });
    }
  }
  const sorted = stableSortRows(rows, (a, b) => compareText(String(a.saleAt), String(b.saleAt)) || compareText(String(a.saleId), String(b.saleId)));
  return {
    columns: SALE_COLUMNS,
    rows: sorted,
    totals: [
      qtyTotal(sorted, 'immediateQty', columnLabel(SALE_COLUMNS, 'immediateQty')),
      qtyTotal(sorted, 'weOweQty', columnLabel(SALE_COLUMNS, 'weOweQty')),
    ],
  };
}

function allocationTable(allocations: readonly EventAllocationSummaryFact[]): ReportTable {
  const rows = allocations.map((row) => ({
    productId: row.productId,
    allocatedQty: row.allocatedQty,
    soldQty: row.soldQty,
    releasedQty: row.releasedQty,
    remainingQty: row.remainingQty,
  }));
  const sorted = stableSortRows(rows, (a, b) => compareText(String(a.productId), String(b.productId)));
  return {
    columns: ALLOCATION_COLUMNS,
    rows: sorted,
    totals: ['allocatedQty', 'soldQty', 'releasedQty', 'remainingQty'].map((key) => qtyTotal(sorted, key, columnLabel(ALLOCATION_COLUMNS, key))),
  };
}

function participationTable(rows: readonly ReportRowData[]): ReportTable {
  const sorted = stableSortRows([...rows], (a, b) => compareText(String(a.profileId), String(b.profileId)) || compareText(String(a.slotId), String(b.slotId)));
  return {
    columns: PARTICIPATION_COLUMNS,
    rows: sorted,
    totals: [qtyTotal(sorted, 'actualMinutes', columnLabel(PARTICIPATION_COLUMNS, 'actualMinutes'))],
  };
}

function shareTable(shares: readonly SplitShareRow[], totals: readonly ReportTotal[]): ReportTable {
  const sorted = stableSortRows([...shares], (a, b) => compareText(a.profileId, b.profileId));
  return {
    columns: SHARE_COLUMNS,
    rows: sorted,
    totals: [
      ...totals,
      centsTotal(sorted, 'baseAmountCents', columnLabel(SHARE_COLUMNS, 'baseAmountCents')),
      centsTotal(sorted, 'roundingCreditCents', columnLabel(SHARE_COLUMNS, 'roundingCreditCents')),
      centsTotal(sorted, 'amountCents', columnLabel(SHARE_COLUMNS, 'amountCents')),
    ],
  };
}

function returnsTable(lines: readonly FinalizationReturnFact[]): ReportTable {
  const rows = lines.map((line) => ({
    productId: line.productId,
    allocatedQty: line.allocatedQty,
    expectedQty: line.expectedQty,
    actualQty: line.actualQty,
    varianceQty: line.varianceQty,
    netStockEffectQty: line.netStockEffectQty,
    reason: line.reason ?? '',
  }));
  const sorted = stableSortRows(rows, (a, b) => compareText(String(a.productId), String(b.productId)));
  return {
    columns: RETURN_COLUMNS,
    rows: sorted,
    totals: ['allocatedQty', 'expectedQty', 'actualQty', 'varianceQty', 'netStockEffectQty'].map((key) => qtyTotal(sorted, key, columnLabel(RETURN_COLUMNS, key))),
  };
}

/** The current operational report: live facts, pending shares, previewed cash. */
export function assembleCurrentShowAndSellReport(
  input: CurrentShowAndSellInput,
  header: Omit<ReportHeader, 'report' | 'scope'>,
): ShowAndSellReportResult {
  const poolCents = wholeEventPoolCents(input.sales);
  const minutes = confirmedMinutesByScout(input.signups);
  const split = splitShares(poolCents, minutes, input.event.splitMethod);
  const participation = input.signups.map((signup) => ({
    profileId: signup.profileId,
    slotId: signup.slotId,
    actualMinutes: Math.max(0, signup.actualMinutes),
    eligible: signup.status === 'ACTIVE' && Boolean(signup.confirmedByAccountId),
  }));
  return {
    header: { ...header, report: 'show-and-sell-current', scope: { unitCampaignId: input.event.unitCampaignId, showAndSellId: input.event.showAndSellId } },
    summary: summaryRow(input.event, poolCents, expectedCashCents(input.sales), split.shares, 'PENDING', split.unassignedCents),
    sales: salesTable(input.sales),
    allocations: allocationTable(input.allocations),
    participation: participationTable(participation),
    shares: shareTable(split.shares, []),
    payments: paymentTable(input.sales),
    returns: null,
  };
}

/** The historical report for one finalization version and its four collections. */
export function assembleHistoricalShowAndSellReport(
  input: HistoricalShowAndSellInput,
  header: Omit<ReportHeader, 'report' | 'scope'>,
): ShowAndSellReportResult {
  const poolCents = input.finalization.wholePoolCents;
  const shares: SplitShareRow[] = input.creditRows.map((row) => ({
    profileId: row.profileId,
    actualMinutes: row.actualMinutes,
    baseAmountCents: row.baseAmountCents,
    roundingCreditCents: row.roundingCreditCents,
    amountCents: row.amountCents,
    status: row.status,
  }));
  const participation = input.workSnapshots.map((row) => ({
    profileId: row.profileId,
    slotId: row.slotId,
    actualMinutes: row.actualMinutes,
    eligible: true,
  }));
  const approved = shares.filter((share) => share.status === 'APPROVED');
  return {
    header: {
      ...header,
      report: 'show-and-sell-historical',
      scope: { unitCampaignId: input.event.unitCampaignId, showAndSellId: input.event.showAndSellId },
      finalizationId: input.finalization.finalizationId,
    },
    summary: {
      ...summaryRow(input.event, poolCents, input.finalization.cash.calculatedExpectedCents, shares, input.finalization.status, 0),
      manualAdjustmentCents: input.finalization.cash.manualAdjustmentCents,
      adjustedExpectedCents: input.finalization.cash.adjustedExpectedCents,
      actualCashCents: input.finalization.cash.actualCashCents,
      cashDiscrepancyCents: input.finalization.cash.discrepancyCents,
      discrepancyExplanation: input.finalization.cash.discrepancyExplanation ?? '',
      versionNumber: input.finalization.versionNumber,
      sourceEventVersion: input.finalization.sourceEventVersion,
      approvedCreditCents: approvedCreditCents(shares),
    },
    sales: salesTable(input.saleSnapshots),
    allocations: allocationTable([]),
    participation: participationTable(participation),
    shares: shareTable(shares, [centsTotal(approved, 'amountCents', 'Approved credit')]),
    payments: paymentTable(input.saleSnapshots),
    returns: returnsTable(input.returnLines),
  };
}

function summaryRow(
  event: ShowAndSellEventFact,
  poolCents: number,
  expectedCash: number,
  shares: readonly SplitShareRow[],
  state: string,
  unassignedCents: number,
): ReportRowData {
  return {
    showAndSellId: event.showAndSellId,
    unitCampaignId: event.unitCampaignId,
    locationName: event.locationName,
    startAt: event.startAt,
    endAt: event.endAt,
    status: event.status,
    splitMethod: event.splitMethod,
    weOweEnabled: event.weOweEnabled,
    wholePoolCents: poolCents,
    expectedCashCents: expectedCash,
    allocatedCents: sumCents(shares.map((share) => share.amountCents), 'A share'),
    unassignedCents,
    state,
  };
}

/** The cents a version's approved credit actually stands at (SPLIT-07, REOPEN-03). */
function approvedCreditCents(shares: readonly SplitShareRow[]): number {
  return sumCents(
    shares.filter((share) => share.status === 'APPROVED').map((share) => share.amountCents),
    'A share',
  );
}
