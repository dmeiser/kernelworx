/**
 * The we-owe report builder (Slice 6A).
 *
 * Pure function over the unit campaign's we-owe obligations, optionally
 * filtered to OPEN or CLOSED rows: one row per obligation carrying buyer,
 * event, product, and every quantity the screen shows (original, fulfilled,
 * cancelled, remaining, reserved, uncovered) plus total value, status, and
 * close reason — deliberately NO due date, assignee, or aging fields, which
 * the schema does not track. Summary totals are computed over the FILTERED
 * rows so the report always describes what it shows.
 *
 * Money is integer cents; the value cell renders through `formatCents`.
 */

import { formatCents } from '../money';
import type {
  ReportTable,
  UnitCampaignDatasetInput,
  WeOweObligationInput,
  WeOweReport,
  WeOweReportFilter,
  WeOweReportRow,
  WeOweReportTotals,
  WorkbookSheet,
} from './types';

const OBLIGATION_HEADERS = [
  'We-Owe',
  'Buyer',
  'Event',
  'Location',
  'Product',
  'Original Qty',
  'Fulfilled',
  'Cancelled',
  'Remaining',
  'Reserved',
  'Uncovered',
  'Total Value',
  'Status',
  'Close Reason',
];

const TOTALS_HEADERS = ['Metric', 'Value'];

/** Whether one obligation survives the requested status filter. */
function matchesFilter(obligation: WeOweObligationInput, filter: WeOweReportFilter): boolean {
  if (filter === 'ALL') {
    return true;
  }
  return obligation.status === filter;
}

/** One obligation as a report row: every screen field, close reason kept nullable. */
function buildWeOweRow(obligation: WeOweObligationInput): WeOweReportRow {
  return {
    weOweId: obligation.weOweId,
    buyerName: obligation.buyerName,
    showAndSellId: obligation.showAndSellId,
    locationName: obligation.locationName,
    productId: obligation.productId,
    productName: obligation.productNameSnapshot,
    originalQty: obligation.originalQty,
    fulfilledQty: obligation.fulfilledQty,
    cancelledQty: obligation.cancelledQty,
    remainingQty: obligation.remainingQty,
    reservedQty: obligation.reservedQty,
    uncoveredQty: obligation.uncoveredQty,
    totalValueCents: obligation.totalValueCents,
    status: obligation.status,
    closeReason: obligation.closeReason,
  };
}

/** Summary totals over the filtered rows: status counts and quantity/value sums. */
function buildTotals(rows: WeOweReportRow[]): WeOweReportTotals {
  return {
    openCount: rows.filter((row) => row.status === 'OPEN').length,
    closedCount: rows.filter((row) => row.status === 'CLOSED').length,
    totalRemainingQty: rows.reduce((total, row) => total + row.remainingQty, 0),
    totalUncoveredQty: rows.reduce((total, row) => total + row.uncoveredQty, 0),
    totalValueCents: rows.reduce((total, row) => total + row.totalValueCents, 0),
  };
}

/** One row as a CSV/XLSX row: the value cell renders through `formatCents`, null close reason as empty. */
function obligationTableRow(row: WeOweReportRow): (string | number)[] {
  return [
    row.weOweId,
    row.buyerName,
    row.showAndSellId,
    row.locationName,
    row.productName,
    row.originalQty,
    row.fulfilledQty,
    row.cancelledQty,
    row.remainingQty,
    row.reservedQty,
    row.uncoveredQty,
    formatCents(row.totalValueCents),
    row.status,
    row.closeReason ?? '',
  ];
}

/** The totals sheet as metric/value rows. */
function totalsRows(totals: WeOweReportTotals): (string | number)[][] {
  return [
    ['Open Obligations', totals.openCount],
    ['Closed Obligations', totals.closedCount],
    ['Remaining Qty', totals.totalRemainingQty],
    ['Uncovered Qty', totals.totalUncoveredQty],
    ['Total Value', formatCents(totals.totalValueCents)],
  ];
}

/**
 * Builds the we-owe report: the obligations matching `filter` (default ALL),
 * summary totals over those rows, the CSV table, and the workbook sheets.
 */
export function buildWeOweReport(dataset: UnitCampaignDatasetInput, filter: WeOweReportFilter = 'ALL'): WeOweReport {
  const rows = dataset.weOweObligations.filter((obligation) => matchesFilter(obligation, filter)).map(buildWeOweRow);
  const totals = buildTotals(rows);
  const table: ReportTable = { headers: OBLIGATION_HEADERS, rows: rows.map(obligationTableRow) };
  const sheets: WorkbookSheet[] = [
    { name: 'We-Owe Obligations', headers: table.headers, rows: table.rows },
    { name: 'We-Owe Totals', headers: TOTALS_HEADERS, rows: totalsRows(totals) },
  ];
  return { rows, totals, table, sheets };
}
