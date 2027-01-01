/**
 * The Show & Sell report builder (Slice 6A).
 *
 * Pure function over the unit campaign's event dataset: one summary row per
 * event (sale count, the approved finalization's pool/cash/minutes, and the
 * payment-method breakdown built from each counted sale's FROZEN payment
 * legs — every leg's `displayName`/`amountCents`, so a split sale
 * attributes each tender to its own method), cross-event totals, and the
 * CSV/XLSX tables. VOIDED sales are excluded from the pool, the sale
 * counts, and the breakdown — a voided sale no longer counts toward the
 * event's totals.
 *
 * All money is integer cents; display cells render through `formatCents`, so
 * the screen data, the CSV, and the XLSX carry identical amounts. No float
 * arithmetic anywhere.
 */

import { formatCents } from '../money';
import type {
  ReportTable,
  SaleInput,
  ShowAndSellEventInput,
  ShowAndSellEventReportRow,
  ShowAndSellReport,
  ShowAndSellReportTotals,
  UnitCampaignDatasetInput,
  WorkbookSheet,
} from './types';

/** The money/minutes fields one approved finalization contributes to an event row. */
interface FinalizationMoney {
  wholePoolCents: number;
  cashExpectedCents: number;
  actualCashCents: number;
  discrepancyCents: number;
  totalConfirmedMinutes: number;
  approvedVersionNumber: number;
}

/** An event with no approved finalization contributes zeros everywhere. */
const NO_FINALIZATION: FinalizationMoney = {
  wholePoolCents: 0,
  cashExpectedCents: 0,
  actualCashCents: 0,
  discrepancyCents: 0,
  totalConfirmedMinutes: 0,
  approvedVersionNumber: 0,
};

const EVENT_HEADERS = [
  'Show & Sell',
  'Location',
  'Start',
  'End',
  'Status',
  'Sales',
  'Pool',
  'Expected Cash',
  'Actual Cash',
  'Discrepancy',
  'Confirmed Minutes',
  'Approved Version',
  'Payment Methods',
];

const TOTALS_HEADERS = ['Metric', 'Value'];

/** A sale counts toward the event's totals unless it was voided. */
function isCountedSale(sale: SaleInput): boolean {
  return sale.status !== 'VOIDED';
}

/**
 * Sums every counted sale's payment legs under each leg's FROZEN display
 * name — frozen at sale time, so later edits to the method cannot rewrite
 * history. A single-method sale contributes its whole total under its one
 * method; a split sale contributes each leg's own `amountCents` under its
 * own `displayName` (a $45 sale tendered $20 Cash + $25 Credit Card adds
 * $20.00 to Cash and $25.00 to Credit Card, never $45.00 to one method).
 * Keys keep first-seen order; the table cell sorts them.
 */
function paymentMethodBreakdown(countedSales: SaleInput[]): Record<string, number> {
  const totals = new Map<string, number>();
  for (const sale of countedSales) {
    for (const leg of sale.payments) {
      totals.set(leg.displayName, (totals.get(leg.displayName) ?? 0) + leg.amountCents);
    }
  }
  // Object.fromEntries defines own data properties (even for "__proto__"),
  // never invoking Object.prototype setters.
  return Object.fromEntries(totals);
}

/** Reads the event's approved finalization, or zeros when none is approved. */
function finalizationMoney(event: ShowAndSellEventInput): FinalizationMoney {
  const approved = event.finalizations.find((finalization) => finalization.finalizationId === event.approvedFinalizationId);
  if (approved === undefined) {
    return NO_FINALIZATION;
  }
  return {
    wholePoolCents: approved.wholePoolCents,
    // Expected Cash must reconcile with Actual Cash and Discrepancy (which the
    // schema defines against the adjusted expected cash, after manual adjustments).
    cashExpectedCents: approved.cash.adjustedExpectedCashCents,
    actualCashCents: approved.cash.actualCashCents,
    discrepancyCents: approved.cash.discrepancyCents,
    totalConfirmedMinutes: approved.totalConfirmedMinutes,
    approvedVersionNumber: approved.versionNumber,
  };
}

/** One event's summary row: its sales, its approved finalization's money, and the breakdown. */
function buildEventRow(event: ShowAndSellEventInput): ShowAndSellEventReportRow {
  const countedSales = event.sales.filter(isCountedSale);
  const money = finalizationMoney(event);
  return {
    showAndSellId: event.showAndSellId,
    locationName: event.locationName,
    startAt: event.startAt,
    endAt: event.endAt,
    effectiveStatus: event.effectiveStatus,
    saleCount: countedSales.length,
    wholePoolCents: money.wholePoolCents,
    cashExpectedCents: money.cashExpectedCents,
    actualCashCents: money.actualCashCents,
    discrepancyCents: money.discrepancyCents,
    totalConfirmedMinutes: money.totalConfirmedMinutes,
    approvedVersionNumber: money.approvedVersionNumber,
    paymentMethodBreakdown: paymentMethodBreakdown(countedSales),
  };
}

/** Cross-event totals: pool, sales, and confirmed minutes (integer cents/counts). */
function buildTotals(rows: ShowAndSellEventReportRow[]): ShowAndSellReportTotals {
  return {
    totalPoolCents: rows.reduce((total, row) => total + row.wholePoolCents, 0),
    totalSalesCount: rows.reduce((total, row) => total + row.saleCount, 0),
    totalConfirmedMinutes: rows.reduce((total, row) => total + row.totalConfirmedMinutes, 0),
  };
}

/** Renders one event's payment-method breakdown as `Name: $amount` pairs, sorted by name. */
function breakdownCell(breakdown: Record<string, number>): string {
  const names = Object.keys(breakdown).sort();
  return names.map((name) => `${name}: ${formatCents(breakdown[name])}`).join('; ');
}

/** One event row as a CSV/XLSX row: money cells render through `formatCents`. */
function eventTableRow(row: ShowAndSellEventReportRow): (string | number)[] {
  return [
    row.showAndSellId,
    row.locationName,
    row.startAt,
    row.endAt,
    row.effectiveStatus,
    row.saleCount,
    formatCents(row.wholePoolCents),
    formatCents(row.cashExpectedCents),
    formatCents(row.actualCashCents),
    formatCents(row.discrepancyCents),
    row.totalConfirmedMinutes,
    row.approvedVersionNumber,
    breakdownCell(row.paymentMethodBreakdown),
  ];
}

/** The totals sheet as metric/value rows. */
function totalsRows(totals: ShowAndSellReportTotals): (string | number)[][] {
  return [
    ['Total Pool', formatCents(totals.totalPoolCents)],
    ['Total Sales', totals.totalSalesCount],
    ['Confirmed Minutes', totals.totalConfirmedMinutes],
  ];
}

/**
 * Builds the Show & Sell report: per-event summary rows (VOIDED sales
 * excluded), cross-event totals, the CSV table, and the workbook sheets.
 */
export function buildShowAndSellReport(dataset: UnitCampaignDatasetInput): ShowAndSellReport {
  const events = dataset.events.map(buildEventRow);
  const totals = buildTotals(events);
  const table: ReportTable = { headers: EVENT_HEADERS, rows: events.map(eventTableRow) };
  const sheets: WorkbookSheet[] = [
    { name: 'Show & Sell Summary', headers: table.headers, rows: table.rows },
    { name: 'Event Totals', headers: TOTALS_HEADERS, rows: totalsRows(totals) },
  ];
  return { events, totals, table, sheets };
}
