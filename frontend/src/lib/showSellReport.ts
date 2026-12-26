import { finalizationStateLabel } from './finalization';
import {
  assembleReport,
  assertSameOrigin,
  centsTotal,
  columnLabel,
  compareText,
  qtyTotal,
  stableSortRows,
  sumCents,
  type ReportCellValue,
  type ReportColumn,
  type ReportHeader,
  type ReportRowData,
  type ReportTable,
} from './reportModel';
import { saleStatusLabel } from './saleDesk';
import { showAndSellStatusLabel, splitMethodLabel } from './showSell';

function formatText(label: (raw: string) => string): (value: ReportCellValue) => string {
  return (value) => (value === null || value === '' ? '' : label(String(value)));
}

const FORMAT_SALE_STATUS = formatText(saleStatusLabel);
const FORMAT_FINALIZATION_STATE = formatText(finalizationStateLabel);
const FORMAT_SHOW_AND_SELL_STATUS = formatText(showAndSellStatusLabel);
const FORMAT_SPLIT_METHOD = formatText(splitMethodLabel);

export interface SaleLineFact {
  lineItemId: string;
  productId: string;
  productNameSnapshot: string;
  unitPriceCentsSnapshot: number;
  immediateQty: number;
  weOweQty: number;
  subtotalCents: number;
}

export interface SalePaymentSnapshotFact {
  methodCode: string;
  displayName: string;
  otherDetails?: string | null;
}

export interface CurrentSaleFact {
  saleId: string;
  showAndSellId: string;
  saleAt: string;
  buyerName?: string | null;
  paymentMethodSnapshot: SalePaymentSnapshotFact;
  totalCents: number;
  status: string;
  lineItems: readonly SaleLineFact[];
}

export interface FrozenSaleSnapshotFact {
  finalizationId: string;
  saleId: string;
  saleAt: string;
  buyerName?: string | null;
  paymentMethodSnapshot: SalePaymentSnapshotFact;
  totalCents: number;
  lineItems: readonly SaleLineFact[];
}

export type AnySaleFact = CurrentSaleFact | FrozenSaleSnapshotFact;

export interface SignupFact {
  showAndSellId: string;
  slotId: string;
  profileId: string;
  campaignId: string;
  status: string;
  actualMinutes: number;
  confirmedByAccountId?: string | null;
}

export interface EventAllocationSummaryFact {
  productId: string;
  showAndSellId: string;
  status: string;
  allocatedQty: number;
  soldQty: number;
  releasedQty: number;
  remainingQty: number;
}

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
    manualAdjustmentReason?: string | null;
    adjustedExpectedCents: number;
    actualCashCents: number;
    discrepancyCents: number;
    discrepancyExplanation?: string | null;
  };
}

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

export interface FinalizationWorkFact {
  finalizationId: string;
  slotId: string;
  profileId: string;
  actualMinutes: number;
}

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

export interface RoundingDraftFact {
  profileId: string;
  roundingCreditCents: number;
}

export interface CurrentShowAndSellInput {
  event: ShowAndSellEventFact;
  sales: readonly CurrentSaleFact[];
  signups: readonly SignupFact[];
  allocations: readonly EventAllocationSummaryFact[];
  roundingCredits?: readonly RoundingDraftFact[];
}

export interface HistoricalShowAndSellInput {
  event: ShowAndSellEventFact;
  finalization: FinalizationFact;
  saleSnapshots: readonly FrozenSaleSnapshotFact[];
  workSnapshots: readonly FinalizationWorkFact[];
  returnLines: readonly FinalizationReturnFact[];
  creditRows: readonly FinalizationCreditFact[];
}

export interface SplitShareRow extends ReportRowData {
  profileId: string;
  actualMinutes: number;
  baseAmountCents: number;
  roundingCreditCents: number;
  amountCents: number;
  status: string;
}

export interface SplitResult {
  wholePoolCents: number;
  shares: SplitShareRow[];
  unassignedCents: number;
  error: string | null;
}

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
  { key: 'status', label: 'State', kind: 'text', format: FORMAT_SALE_STATUS },
];

export const SHARE_COLUMNS: readonly ReportColumn[] = [
  { key: 'profileId', label: 'Scout', kind: 'id' },
  { key: 'actualMinutes', label: 'Confirmed minutes', kind: 'qty' },
  { key: 'baseAmountCents', label: 'Base share', kind: 'cents' },
  { key: 'roundingCreditCents', label: 'Kernel-assigned cents', kind: 'cents' },
  { key: 'amountCents', label: 'Share', kind: 'cents' },
  { key: 'status', label: 'Credit state', kind: 'text', format: FORMAT_FINALIZATION_STATE },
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

export class ShowAndSellAssemblyError extends Error {
  readonly subject: string;
  constructor(subject: string, message: string) {
    super(message);
    this.name = 'ShowAndSellAssemblyError';
    this.subject = subject;
  }
}

export function isCountedSale(sale: CurrentSaleFact): boolean {
  return sale.status !== 'VOID' && sale.status !== 'VOIDED';
}

function isPoolSale(sale: AnySaleFact): boolean {
  return 'status' in sale ? isCountedSale(sale) : true;
}

export function wholeEventPoolCents(sales: readonly CurrentSaleFact[]): number {
  return sumCents(
    sales.filter(isCountedSale).map((sale) => sale.totalCents),
    'A sale total',
  );
}

export function confirmedMinutesByScout(signups: readonly SignupFact[]): Map<string, number> {
  const minutes = new Map<string, number>();
  for (const signup of signups) {
    if (signup.status !== 'ACTIVE' || !signup.confirmedByAccountId) continue;
    minutes.set(signup.profileId, (minutes.get(signup.profileId) ?? 0) + Math.max(0, signup.actualMinutes));
  }
  return minutes;
}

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

function roundingError(
  residue: number,
  scouts: readonly (readonly [string, number])[],
  roundingCredits: ReadonlyMap<string, number>,
): string | null {
  return negativeRoundingError(roundingCredits) ?? unassignedRoundingError(residue, scouts, roundingCredits);
}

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
    if (cents > 0 && !eligible.has(profileId))
      return `Scout ${profileId} has no confirmed work at this event, so no cent may be assigned to them.`;
  }
  const assigned = sumCents([...roundingCredits.values()], 'A rounding credit');
  if (assigned > residue)
    return `The rounding assigns ${assigned} cents, but the split left ${String(residue)} to assign.`;
  return null;
}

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

export function expectedCashCents(sales: readonly CurrentSaleFact[]): number {
  return sumCents(
    sales
      .filter((sale) => isCountedSale(sale) && sale.paymentMethodSnapshot.methodCode === 'CASH')
      .map((sale) => sale.totalCents),
    'A sale total',
  );
}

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

function approvedCreditCents(shares: readonly SplitShareRow[]): number {
  return sumCents(
    shares.filter((share) => share.status === 'APPROVED').map((share) => share.amountCents),
    'A share',
  );
}

const SUMMARY_IDENTITY_COLUMNS: readonly ReportColumn[] = [
  { key: 'showAndSellId', label: 'Event', kind: 'id' },
  { key: 'unitCampaignId', label: 'Unit Campaign', kind: 'id' },
  { key: 'locationName', label: 'Location', kind: 'text' },
  { key: 'startAt', label: 'Starts', kind: 'instant' },
  { key: 'endAt', label: 'Ends', kind: 'instant' },
  { key: 'status', label: 'Event state', kind: 'text', format: FORMAT_SHOW_AND_SELL_STATUS },
  { key: 'splitMethod', label: 'Split method', kind: 'text', format: FORMAT_SPLIT_METHOD },
  { key: 'weOweEnabled', label: 'We Owe enabled', kind: 'bool' },
  { key: 'wholePoolCents', label: 'Whole pool', kind: 'cents' },
];

const SUMMARY_SHARING_COLUMNS: readonly ReportColumn[] = [
  { key: 'expectedCashCents', label: 'Expected cash', kind: 'cents' },
  { key: 'allocatedCents', label: 'Allocated credit', kind: 'cents' },
  { key: 'unassignedCents', label: 'Unassigned cents', kind: 'cents' },
  { key: 'state', label: 'Credit state', kind: 'text', format: FORMAT_FINALIZATION_STATE },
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
  { key: 'state', label: 'Version state', kind: 'text', format: FORMAT_FINALIZATION_STATE },
  { key: 'expectedCashCents', label: 'Expected cash', kind: 'cents' },
  { key: 'manualAdjustmentCents', label: 'Cash adjustment', kind: 'cents' },
  { key: 'manualAdjustmentReason', label: 'Adjustment reason', kind: 'text' },
  { key: 'adjustedExpectedCents', label: 'Adjusted expected cash', kind: 'cents' },
  { key: 'actualCashCents', label: 'Actual cash', kind: 'cents' },
  { key: 'cashDiscrepancyCents', label: 'Cash discrepancy', kind: 'cents' },
  { key: 'discrepancyExplanation', label: 'Discrepancy explanation', kind: 'text' },
  { key: 'approvedCreditCents', label: 'Approved credit', kind: 'cents' },
];

export function summaryTableOf(header: ReportHeader, summary: ReportRowData, historical: boolean): ReportTable {
  return assembleReport(header, {
    columns: historical ? HISTORICAL_SUMMARY_COLUMNS : CURRENT_SUMMARY_COLUMNS,
    rows: [summary],
    totals: [],
  }).table;
}
