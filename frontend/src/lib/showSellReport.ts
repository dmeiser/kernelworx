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
  assembleReport,
  assertSameOrigin,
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
} from './reportModel';

/** One sale line as the sale record or the frozen snapshot recorded it. */
export interface SaleLineFact {
  lineItemId: string;
  productId: string;
  productNameSnapshot: string;
  unitPriceCentsSnapshot: number;
  immediateQty: number;
  weOweQty: number;
  /** `(immediateQty + weOweQty) * unitPriceCentsSnapshot`, computed by the server. */
  subtotalCents: number;
}

/** How one sale was paid, snapshotted at entry (PAY-06). Exactly one method per sale. */
export interface SalePaymentSnapshotFact {
  /** `CASH`, `CHECK`, `OTHER`, or `CUSTOM:<id>`; the only thing that decides expected cash. */
  methodCode: string;
  /** The method's name as this Unit named it at entry; a later rename does not reach the sale. */
  displayName: string;
  /** Required exactly for `OTHER`: what the unusual payment actually was (PAY-07). */
  otherDetails?: string | null;
}

/** One sale at its current revision (§5.14). */
export interface CurrentSaleFact {
  saleId: string;
  showAndSellId: string;
  saleAt: string;
  buyerName?: string | null;
  paymentMethodSnapshot: SalePaymentSnapshotFact;
  totalCents: number;
  /** `ACTIVE` or `VOIDED`; a void is history the pool no longer counts. */
  status: string;
  lineItems: readonly SaleLineFact[];
}

/**
 * One sale as a finalization version froze it (§5.16).
 *
 * The snapshot names no event and no state, because the version it came from is
 * both: it reproduces the sale as the approval saw it, and later corrections or
 * voids of the live sale do not reach it. Reading it as though it carried a live
 * `status` would make a historical report ask a question the frozen record never answers.
 */
export interface FrozenSaleSnapshotFact {
  finalizationId: string;
  saleId: string;
  saleAt: string;
  buyerName?: string | null;
  paymentMethodSnapshot: SalePaymentSnapshotFact;
  totalCents: number;
  lineItems: readonly SaleLineFact[];
}

/** Either kind of sale, for the formulas that read only what both carry. */
export type AnySaleFact = CurrentSaleFact | FrozenSaleSnapshotFact;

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
    /** Required exactly when the adjustment is nonzero (CASH-02). */
    manualAdjustmentReason?: string | null;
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

/** One Kernel rounding-draft assignment, as the finalization preview carries it (SPLIT-10). */
export interface RoundingDraftFact {
  profileId: string;
  /** Cents the draft has assigned to this participant; zero until a draft says otherwise. */
  roundingCreditCents: number;
}

/** What a current report reads. */
export interface CurrentShowAndSellInput {
  event: ShowAndSellEventFact;
  sales: readonly CurrentSaleFact[];
  signups: readonly SignupFact[];
  allocations: readonly EventAllocationSummaryFact[];
  /**
   * The Kernel's rounding draft for the event, from the same preview that answers
   * `FinalizationBaseAllocation.roundingCreditCents`. Without it the pending share
   * is the base alone, and the report disagrees with the preview the moment a
   * residue cent is assigned.
   */
  roundingCredits?: readonly RoundingDraftFact[];
}

/** What a historical report reads: one version and its four collections. */
export interface HistoricalShowAndSellInput {
  event: ShowAndSellEventFact;
  finalization: FinalizationFact;
  saleSnapshots: readonly FrozenSaleSnapshotFact[];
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
  { key: 'productId', label: 'Product id', kind: 'id' },
  { key: 'productName', label: 'Product', kind: 'text' },
  { key: 'immediateQty', label: 'Taken immediately', kind: 'qty' },
  { key: 'weOweQty', label: 'We Owe quantity', kind: 'qty' },
  { key: 'lineSubtotalCents', label: 'Line total', kind: 'cents' },
  { key: 'paymentMethod', label: 'Payment method', kind: 'text' },
  { key: 'paymentOtherDetails', label: 'Other payment detail', kind: 'text' },
  { key: 'totalCents', label: 'Sale total', kind: 'cents' },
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

/** A split that cannot be printed: the draft is impossible, or the facts are not this event's. */
export class ShowAndSellAssemblyError extends Error {
  readonly subject: string;
  constructor(subject: string, message: string) {
    super(message);
    this.name = 'ShowAndSellAssemblyError';
    this.subject = subject;
  }
}

/** True for a live sale the event's pool counts: a voided sale is history, not revenue. */
export function isCountedSale(sale: CurrentSaleFact): boolean {
  return sale.status !== 'VOID' && sale.status !== 'VOIDED';
}

/**
 * Whether a sale belongs in a figure being recomputed.
 *
 * A live sale is counted unless it was voided. A frozen snapshot carries no state
 * at all, because the version that froze it already decided what it counted — so
 * every snapshot of a version is part of that version's answer.
 */
function isPoolSale(sale: AnySaleFact): boolean {
  return 'status' in sale ? isCountedSale(sale) : true;
}

/**
 * The whole-event sales pool (SPLIT-02, OWE-03).
 *
 * One pool per event: slot totals never make separate pools, and a We Owe sale's
 * total is already inside it, because the credit is approved at finalization even
 * while the delivery stays open.
 */
export function wholeEventPoolCents(sales: readonly CurrentSaleFact[]): number {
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
  const shares = scouts.map(([profileId, minutes]) =>
    baseShare(profileId, minutes, scouts.length, totalMinutes, splitMethod, wholePoolCents),
  );
  const residue =
    wholePoolCents -
    sumCents(
      shares.map((share) => share.baseAmountCents),
      'A base share',
    );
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
  const base =
    splitMethod === 'TIME_WORKED'
      ? Math.floor((wholePoolCents * minutes) / totalMinutes)
      : Math.floor(wholePoolCents / eligibleScoutCount);
  return {
    profileId,
    actualMinutes: minutes,
    baseAmountCents: base,
    roundingCreditCents: 0,
    amountCents: base,
    status: 'PENDING',
  };
}

/** The two ways a rounding answer is wrong: a cent to a Scout who did not work, or more cents than the residue. */
function roundingError(
  residue: number,
  scouts: readonly (readonly [string, number])[],
  roundingCredits: ReadonlyMap<string, number>,
): string | null {
  return negativeRoundingError(roundingCredits) ?? unassignedRoundingError(residue, scouts, roundingCredits);
}

/** A draft entry below zero is not a rounding answer; the raw contract names cents, never a debit. */
function negativeRoundingError(roundingCredits: ReadonlyMap<string, number>): string | null {
  for (const [profileId, cents] of roundingCredits) {
    if (cents < 0)
      return `Scout ${profileId} holds a rounding draft of ${String(cents)} cents, and no cent may be taken away by a draft.`;
  }
  return null;
}

function unassignedRoundingError(
  residue: number,
  scouts: readonly (readonly [string, number])[],
  roundingCredits: ReadonlyMap<string, number>,
): string | null {
  const eligible = new Set(scouts.map(([profileId]) => profileId));
  for (const [profileId, cents] of roundingCredits) {
    // A preview lists every participant, and one who holds zero cents was assigned
    // nothing — that is not a cent given to a Scout who did not work.
    if (cents > 0 && !eligible.has(profileId))
      return `Scout ${profileId} has no confirmed work at this event, so no cent may be assigned to them.`;
  }
  const assigned = sumCents([...roundingCredits.values()], 'A rounding credit');
  if (assigned > residue)
    return `The rounding assigns ${assigned} cents, but the split left ${String(residue)} to assign.`;
  return null;
}

/** The draft cents as one answer per Scout; the draft is a complete answer, so an absent Scout holds zero. */
function roundingMap(credits: readonly RoundingDraftFact[]): Map<string, number> {
  const byScout = new Map<string, number>();
  for (const credit of credits) {
    byScout.set(credit.profileId, (byScout.get(credit.profileId) ?? 0) + credit.roundingCreditCents);
  }
  return byScout;
}

function applyRoundingCredits(shares: SplitShareRow[], roundingCredits: ReadonlyMap<string, number>): void {
  for (const share of shares) {
    share.roundingCreditCents = roundingCredits.get(share.profileId) ?? 0;
    share.amountCents = share.baseAmountCents + share.roundingCreditCents;
  }
}

/** Expected cash from the snapshotted method code alone; **Other** is never parsed (CASH-01). */
export function expectedCashCents(sales: readonly CurrentSaleFact[]): number {
  return sumCents(
    sales
      .filter((sale) => isCountedSale(sale) && sale.paymentMethodSnapshot.methodCode === 'CASH')
      .map((sale) => sale.totalCents),
    'A sale total',
  );
}

/** Sales per snapshotted payment method (PAY-07). */
function paymentTable(sales: readonly AnySaleFact[]): ReportTable {
  const byMethod = new Map<string, { totalCents: number; saleCount: number }>();
  for (const sale of sales.filter(isPoolSale)) {
    const code = sale.paymentMethodSnapshot.methodCode;
    const current = byMethod.get(code) ?? { totalCents: 0, saleCount: 0 };
    byMethod.set(code, { totalCents: current.totalCents + sale.totalCents, saleCount: current.saleCount + 1 });
  }
  const rows = [...byMethod.entries()].map(([methodCode, figures]) => ({ methodCode, ...figures }));
  const sorted = stableSortRows(rows, (a, b) => compareText(a.methodCode, b.methodCode));
  return {
    columns: PAYMENT_COLUMNS,
    rows: sorted,
    totals: [
      qtyTotal(sorted, 'saleCount', columnLabel(PAYMENT_COLUMNS, 'saleCount')),
      centsTotal(sorted, 'totalCents', columnLabel(PAYMENT_COLUMNS, 'totalCents')),
    ],
  };
}

function saleStatusOf(sale: AnySaleFact): string | null {
  return 'status' in sale ? sale.status : null;
}

function saleRow(sale: AnySaleFact, line: SaleLineFact): ReportRowData {
  return {
    saleId: sale.saleId,
    saleAt: sale.saleAt,
    buyerName: sale.buyerName ?? '',
    productId: line.productId,
    productName: line.productNameSnapshot,
    immediateQty: line.immediateQty,
    weOweQty: line.weOweQty,
    lineSubtotalCents: line.subtotalCents,
    paymentMethod: sale.paymentMethodSnapshot.displayName,
    paymentOtherDetails: sale.paymentMethodSnapshot.otherDetails ?? '',
    totalCents: sale.totalCents,
    status: saleStatusOf(sale),
  };
}

/**
 * One row per sale line, for the sales the event's pool counts.
 *
 * The sale total is printed beside it as the sale's money snapshot, but the total
 * the table adds up is the line subtotal: a sale of three products appears on three
 * rows, and adding the sale total to each of them would count that sale three times.
 * A voided sale is excluded here exactly as it is excluded from the pool, the
 * expected-cash figure, and the payment table — the current report's sale totals
 * have to add up to the pool the summary states, and the summary counts no void.
 * `OTHER` keeps its detail column because PAY-07 requires the explanation to stay
 * available, and the payment name is the one the Unit used at entry.
 */
function salesTable(sales: readonly AnySaleFact[]): ReportTable {
  const rows: ReportRowData[] = [];
  for (const sale of sales.filter(isPoolSale)) {
    for (const line of sale.lineItems) rows.push(saleRow(sale, line));
  }
  const sorted = stableSortRows(
    rows,
    (a, b) =>
      compareText(String(a.saleAt), String(b.saleAt)) ||
      compareText(String(a.saleId), String(b.saleId)) ||
      compareText(String(a.productId), String(b.productId)),
  );
  return {
    columns: SALE_COLUMNS,
    rows: sorted,
    totals: [
      qtyTotal(sorted, 'immediateQty', columnLabel(SALE_COLUMNS, 'immediateQty')),
      qtyTotal(sorted, 'weOweQty', columnLabel(SALE_COLUMNS, 'weOweQty')),
      centsTotal(sorted, 'lineSubtotalCents', columnLabel(SALE_COLUMNS, 'lineSubtotalCents')),
    ],
  };
}

interface AllocationRow {
  productId: string;
  allocatedQty: number;
  soldQty: number;
  releasedQty: number;
  remainingQty: number;
}

/**
 * A version's allocation rows as its return lines froze them (RPT-01, FIN-02).
 *
 * The version froze no separate allocation collection: each `ReturnReconciliationLine`
 * carries `allocatedQty` and `expectedQty = allocatedQty - soldQty`, and the approval
 * released exactly that remainder (`remainingQty = 0`), with any count discrepancy
 * recorded on the return line itself rather than left assigned to the event.
 */
function historicalAllocationRows(lines: readonly FinalizationReturnFact[]): AllocationRow[] {
  return lines.map((line) => ({
    productId: line.productId,
    allocatedQty: line.allocatedQty,
    soldQty: line.allocatedQty - line.expectedQty,
    releasedQty: line.expectedQty,
    remainingQty: 0,
  }));
}

function allocationTable(allocations: readonly AllocationRow[]): ReportTable {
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
    totals: ['allocatedQty', 'soldQty', 'releasedQty', 'remainingQty'].map((key) =>
      qtyTotal(sorted, key, columnLabel(ALLOCATION_COLUMNS, key)),
    ),
  };
}

/**
 * The participation table.
 *
 * The minutes total counts only the rows that count toward the split, so the
 * "Confirmed minutes" a reader adds up is the denominator TIME_WORKED actually
 * divided by — cancelled and unconfirmed signups stay on the page as history, at
 * zero contributed minutes in the total.
 */
function participationTable(rows: readonly ReportRowData[]): ReportTable {
  const sorted = stableSortRows(
    [...rows],
    (a, b) => compareText(String(a.profileId), String(b.profileId)) || compareText(String(a.slotId), String(b.slotId)),
  );
  return {
    columns: PARTICIPATION_COLUMNS,
    rows: sorted,
    totals: [
      qtyTotal(
        sorted.filter((row) => row.eligible === true),
        'actualMinutes',
        columnLabel(PARTICIPATION_COLUMNS, 'actualMinutes'),
      ),
    ],
  };
}

function shareTable(shares: readonly SplitShareRow[]): ReportTable {
  const sorted = stableSortRows([...shares], (a, b) => compareText(a.profileId, b.profileId));
  return {
    columns: SHARE_COLUMNS,
    rows: sorted,
    totals: [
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
    totals: ['allocatedQty', 'expectedQty', 'actualQty', 'varianceQty', 'netStockEffectQty'].map((key) =>
      qtyTotal(sorted, key, columnLabel(RETURN_COLUMNS, key)),
    ),
  };
}

/** Refuse a fact that belongs to another event than the one this report names. */
function assertCurrentScope(input: CurrentShowAndSellInput): void {
  const event = input.event.showAndSellId;
  for (const sale of input.sales)
    assertSameOrigin(sale.showAndSellId, event, `Sale ${sale.saleId}`, 'Show & Sell event');
  for (const signup of input.signups)
    assertSameOrigin(signup.showAndSellId, event, `Signup of Scout ${signup.profileId}`, 'Show & Sell event');
  for (const allocation of input.allocations)
    assertSameOrigin(
      allocation.showAndSellId,
      event,
      `Allocation of product ${allocation.productId}`,
      'Show & Sell event',
    );
}

/**
 * The split, or a refusal — never an empty table.
 *
 * `splitShares` answers an impossible draft (a cent to a Scout who did not work,
 * more cents than the residue, a negative entry) with an error rather than a
 * number. Printed as data, that answer would look like a split that paid nobody:
 * zero shares and the whole pool unassigned. The event's report refuses instead.
 */
function splitOrRefuse(
  input: CurrentShowAndSellInput,
  poolCents: number,
  minutes: ReadonlyMap<string, number>,
): SplitResult {
  const split = splitShares(poolCents, minutes, input.event.splitMethod, roundingMap(input.roundingCredits ?? []));
  if (split.error !== null)
    throw new ShowAndSellAssemblyError(
      input.event.showAndSellId,
      `The rounding draft cannot be printed: ${split.error}`,
    );
  return split;
}

/** The current operational report: live facts, pending shares, previewed cash. */
export function assembleCurrentShowAndSellReport(
  input: CurrentShowAndSellInput,
  header: Omit<ReportHeader, 'report' | 'scope'>,
): ShowAndSellReportResult {
  assertCurrentScope(input);
  const poolCents = wholeEventPoolCents(input.sales);
  const minutes = confirmedMinutesByScout(input.signups);
  const split = splitOrRefuse(input, poolCents, minutes);
  const participation = input.signups.map((signup) => ({
    profileId: signup.profileId,
    slotId: signup.slotId,
    actualMinutes: Math.max(0, signup.actualMinutes),
    // The split divides the pool by confirmed minutes, so a confirmed signup that
    // worked no minutes shares nothing; the page says so on the same row.
    eligible:
      signup.status === 'ACTIVE' && Boolean(signup.confirmedByAccountId) && Math.max(0, signup.actualMinutes) > 0,
  }));
  return {
    header: {
      ...header,
      report: 'show-and-sell-current',
      scope: { unitCampaignId: input.event.unitCampaignId, showAndSellId: input.event.showAndSellId },
    },
    summary: {
      ...summaryRow(
        input.event,
        poolCents,
        expectedCashCents(input.sales),
        split.shares,
        'PENDING',
        split.unassignedCents,
        input.event.splitMethod,
      ),
      voidedSaleCount: input.sales.filter((sale) => !isCountedSale(sale)).length,
    },
    sales: salesTable(input.sales),
    allocations: allocationTable(input.allocations),
    participation: participationTable(participation),
    shares: shareTable(split.shares),
    payments: paymentTable(input.sales),
    returns: null,
  };
}

/** The frozen collections must all be the version this report names. */
function frozenRowsOf(
  input: HistoricalShowAndSellInput,
): { subject: string; rows: readonly { finalizationId: string }[] }[] {
  return [
    { subject: 'Sale snapshot', rows: input.saleSnapshots },
    { subject: 'Work snapshot', rows: input.workSnapshots },
    { subject: 'Return line', rows: input.returnLines },
    { subject: 'Credit row', rows: input.creditRows },
  ];
}

/**
 * Refuse a historical dataset that crossed a re-finalization.
 *
 * A version's four frozen collections are what make its numbers unchangeable, and
 * the loader assembles them by separate reads. One row from the previous version
 * beside this version's rows would print a mixture that names one version, which
 * is exactly the promise this module exists to keep.
 */
function assertHistoricalScope(input: HistoricalShowAndSellInput): void {
  const version = input.finalization.finalizationId;
  assertSameOrigin(
    input.finalization.showAndSellId,
    input.event.showAndSellId,
    `Finalization ${version}`,
    'Show & Sell event',
  );
  for (const group of frozenRowsOf(input)) {
    for (const row of group.rows)
      assertSameOrigin(
        row.finalizationId,
        version,
        `${group.subject} frozen at ${row.finalizationId}`,
        'finalization version',
      );
  }
}

/** The historical report for one finalization version and its four collections. */
export function assembleHistoricalShowAndSellReport(
  input: HistoricalShowAndSellInput,
  header: Omit<ReportHeader, 'report' | 'scope'>,
): ShowAndSellReportResult {
  assertHistoricalScope(input);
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
  return {
    header: {
      ...header,
      report: 'show-and-sell-historical',
      scope: { unitCampaignId: input.event.unitCampaignId, showAndSellId: input.event.showAndSellId },
      finalizationId: input.finalization.finalizationId,
    },
    summary: {
      ...summaryRow(
        input.event,
        poolCents,
        input.finalization.cash.calculatedExpectedCents,
        shares,
        input.finalization.status,
        0,
        input.finalization.splitMethod,
      ),
      manualAdjustmentCents: input.finalization.cash.manualAdjustmentCents,
      manualAdjustmentReason: input.finalization.cash.manualAdjustmentReason ?? '',
      adjustedExpectedCents: input.finalization.cash.adjustedExpectedCents,
      actualCashCents: input.finalization.cash.actualCashCents,
      cashDiscrepancyCents: input.finalization.cash.discrepancyCents,
      discrepancyExplanation: input.finalization.cash.discrepancyExplanation ?? '',
      versionNumber: input.finalization.versionNumber,
      sourceEventVersion: input.finalization.sourceEventVersion,
      approvedCreditCents: approvedCreditCents(shares),
    },
    sales: salesTable(input.saleSnapshots),
    allocations: allocationTable(historicalAllocationRows(input.returnLines)),
    participation: participationTable(participation),
    shares: shareTable(shares),
    payments: paymentTable(input.saleSnapshots),
    returns: returnsTable(input.returnLines),
  };
}

/**
 * The one-line summary of an event's money.
 *
 * `splitMethod` is named separately from the event on purpose. The event record is
 * editable while an event is `REOPENED` — its draft edits change nothing that was
 * approved until it is finalized again — so a historical report that printed the
 * live method would let a draft edit rewrite a version that already stands. The
 * version froze the method it split under, and that is the answer a version prints.
 */
function summaryRow(
  event: ShowAndSellEventFact,
  poolCents: number,
  expectedCash: number,
  shares: readonly SplitShareRow[],
  state: string,
  unassignedCents: number,
  splitMethod: string,
): ReportRowData {
  return {
    showAndSellId: event.showAndSellId,
    unitCampaignId: event.unitCampaignId,
    locationName: event.locationName,
    startAt: event.startAt,
    endAt: event.endAt,
    status: event.status,
    splitMethod,
    weOweEnabled: event.weOweEnabled,
    wholePoolCents: poolCents,
    expectedCashCents: expectedCash,
    allocatedCents: sumCents(
      shares.map((share) => share.amountCents),
      'A share',
    ),
    unassignedCents,
    state,
  };
}

/**
 * The cents a version's approved credit actually stands at (SPLIT-07, REOPEN-03).
 *
 * This is a summary figure, not a table total: a totals list is keyed by column,
 * and the share table's `amountCents` total already names all of that version's
 * shares, approved or suspended. Putting the approved figure under the same key
 * would let one overwrite the other depending on reader order, and a reader that
 * iterates keys instead of columns would print it twice.
 */
function approvedCreditCents(shares: readonly SplitShareRow[]): number {
  return sumCents(
    shares.filter((share) => share.status === 'APPROVED').map((share) => share.amountCents),
    'A share',
  );
}

/**
 * The event's one-line money summary, as a table (checklist §7.4.2).
 *
 * The summary is where the pool, the expected cash, and the allocated credit live.
 * Rendered only on the screen, those figures would be absent from the CSV, the
 * workbook, and the printed sheet — and a reader reconciling a downloaded report
 * against a cash count would find no pool line at all. Column sets differ by
 * report: an operational summary has no cash reconciliation to print, and a version's
 * summary has adjustments and a discrepancy that a live event has not settled.
 */
const SUMMARY_IDENTITY_COLUMNS: readonly ReportColumn[] = [
  { key: 'showAndSellId', label: 'Event', kind: 'id' },
  { key: 'unitCampaignId', label: 'Unit Campaign', kind: 'id' },
  { key: 'locationName', label: 'Location', kind: 'text' },
  { key: 'startAt', label: 'Starts', kind: 'instant' },
  { key: 'endAt', label: 'Ends', kind: 'instant' },
  { key: 'status', label: 'Event state', kind: 'text' },
  { key: 'splitMethod', label: 'Split method', kind: 'text' },
  { key: 'weOweEnabled', label: 'We Owe enabled', kind: 'bool' },
  { key: 'wholePoolCents', label: 'Whole pool', kind: 'cents' },
];

const SUMMARY_SHARING_COLUMNS: readonly ReportColumn[] = [
  { key: 'expectedCashCents', label: 'Expected cash', kind: 'cents' },
  { key: 'allocatedCents', label: 'Allocated credit', kind: 'cents' },
  { key: 'unassignedCents', label: 'Unassigned cents', kind: 'cents' },
  { key: 'state', label: 'Credit state', kind: 'text' },
];

export const CURRENT_SUMMARY_COLUMNS: readonly ReportColumn[] = [
  ...SUMMARY_IDENTITY_COLUMNS,
  ...SUMMARY_SHARING_COLUMNS,
  { key: 'voidedSaleCount', label: 'Voided sales', kind: 'qty' },
];

export const HISTORICAL_SUMMARY_COLUMNS: readonly ReportColumn[] = [
  ...SUMMARY_IDENTITY_COLUMNS,
  { key: 'versionNumber', label: 'Version', kind: 'qty' },
  { key: 'sourceEventVersion', label: 'Event version finalized', kind: 'qty' },
  { key: 'state', label: 'Version state', kind: 'text' },
  { key: 'expectedCashCents', label: 'Expected cash', kind: 'cents' },
  { key: 'manualAdjustmentCents', label: 'Cash adjustment', kind: 'cents' },
  { key: 'manualAdjustmentReason', label: 'Adjustment reason', kind: 'text' },
  { key: 'adjustedExpectedCents', label: 'Adjusted expected cash', kind: 'cents' },
  { key: 'actualCashCents', label: 'Actual cash', kind: 'cents' },
  { key: 'cashDiscrepancyCents', label: 'Cash discrepancy', kind: 'cents' },
  { key: 'discrepancyExplanation', label: 'Discrepancy explanation', kind: 'text' },
  { key: 'approvedCreditCents', label: 'Approved credit', kind: 'cents' },
];

/** The summary row wrapped as a one-row table, so every writer carries it. */
export function summaryTableOf(header: ReportHeader, summary: ReportRowData, historical: boolean): ReportTable {
  return assembleReport(header, {
    columns: historical ? HISTORICAL_SUMMARY_COLUMNS : CURRENT_SUMMARY_COLUMNS,
    rows: [summary],
    totals: [],
  }).table;
}
