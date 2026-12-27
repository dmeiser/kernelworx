/**
 * The seller report builder (Slice 6A).
 *
 * Pure function over the unit campaign's credit summaries plus the fully
 * paginated order-line list (see `loadUnitOrderLines`): one row per scout
 * (individual orders and Show & Sell approved credit side by side), one
 * detail row per order line, cross-scout totals, and the CSV/XLSX tables.
 *
 * Scouts come from BOTH sources: a scout with individual orders but no
 * approved credit still gets a row (credit 0), and a scout credited through
 * Show & Sell but with no individual orders still gets a row (orders 0).
 * All money is integer cents; display cells render through `formatCents`.
 */

import { formatCents } from '../money';
import type {
  ReportTable,
  SellerOrderDetailRow,
  SellerReport,
  SellerReportTotals,
  SellerScoutRow,
  ScoutCreditSummaryInput,
  UnitCampaignOrderLineInput,
  UnitCampaignDatasetInput,
  UnitCampaignRosterMemberInput,
  WorkbookSheet,
} from './types';

/** One scout's accumulated identity and order lines, grouped by profileId. */
interface ScoutAccumulator {
  profileId: string;
  sellerName: string | null;
  campaignId: string;
  lines: UnitCampaignOrderLineInput[];
}

const SUMMARY_HEADERS = [
  'Scout',
  'Campaign',
  'Individual Orders',
  'Individual Quantity',
  'Individual Sales',
  'Show & Sell Approved',
  'Combined Total',
  'Product Quantities',
];

const ORDER_DETAILS_HEADERS = [
  'Order',
  'Seller',
  'Order Date',
  'Product',
  'Quantity',
  'Fulfilled',
  'Price Per Unit',
  'Subtotal',
];

const TOTALS_HEADERS = ['Metric', 'Value'];

/**
 * Groups order lines by `profileId` (first-seen order), then adds any scout
 * that appears only in the credit summaries. The first line mentioning a
 * scout supplies its campaign and initial display name (a later line with a
 * non-null name upgrades a null name).
 */
/** Upgrades a null sellerName on an existing accumulator when a non-null name arrives. */
function upgradeSellerName(existing: ScoutAccumulator, sellerName: string | null): void {
  if (existing.sellerName === null && sellerName !== null) {
    existing.sellerName = sellerName;
  }
}

/** Appends a line to an existing scout, upgrading a null sellerName from a later line. */
function mergeScoutLine(existing: ScoutAccumulator, line: UnitCampaignOrderLineInput): void {
  existing.lines.push(line);
  upgradeSellerName(existing, line.sellerName);
}

/** Groups order lines by profileId (first-seen order), keeping each scout's lines. */
function collectScoutsFromLines(orderLines: UnitCampaignOrderLineInput[]): Map<string, ScoutAccumulator> {
  const scouts = new Map<string, ScoutAccumulator>();
  for (const line of orderLines) {
    const existing = scouts.get(line.profileId);
    if (existing === undefined) {
      scouts.set(line.profileId, {
        profileId: line.profileId,
        sellerName: line.sellerName,
        campaignId: line.campaignId,
        lines: [line],
      });
    } else {
      mergeScoutLine(existing, line);
    }
  }
  return scouts;
}

/** Adds a scout entry when absent, or upgrades a null sellerName on the existing entry. */
function upsertScoutIdentity(
  scouts: Map<string, ScoutAccumulator>,
  entry: { profileId: string; sellerName: string | null; campaignId: string },
): void {
  const existing = scouts.get(entry.profileId);
  if (existing === undefined) {
    scouts.set(entry.profileId, {
      profileId: entry.profileId,
      sellerName: entry.sellerName,
      campaignId: entry.campaignId,
      lines: [],
    });
  } else {
    upgradeSellerName(existing, entry.sellerName);
  }
}

function collectScouts(
  orderLines: UnitCampaignOrderLineInput[],
  creditSummaries: ScoutCreditSummaryInput[],
  roster: UnitCampaignRosterMemberInput[],
): ScoutAccumulator[] {
  const scouts = collectScoutsFromLines(orderLines);
  for (const summary of creditSummaries) {
    upsertScoutIdentity(scouts, summary);
  }
  for (const member of roster) {
    upsertScoutIdentity(scouts, member);
  }
  return Array.from(scouts.values());
}

/** Sums one scout's ordered quantity per product name (integer counts). */
function sumQuantityByProduct(lines: UnitCampaignOrderLineInput[]): Record<string, number> {
  const quantities = new Map<string, number>();
  for (const line of lines) {
    quantities.set(line.productName, (quantities.get(line.productName) ?? 0) + line.quantity);
  }
  return Object.fromEntries(quantities);
}

/** One scout's summary row: individual orders, approved credit, and their combination. */
function buildScoutRow(accumulator: ScoutAccumulator, creditSummaries: ScoutCreditSummaryInput[]): SellerScoutRow {
  const approvedCents = creditSummaries
    .filter((summary) => summary.profileId === accumulator.profileId)
    .reduce((total, summary) => total + summary.approvedAmountCents, 0);
  const orderIds = new Set(accumulator.lines.map((line) => line.orderId));
  const individualSalesCents = accumulator.lines.reduce((total, line) => total + line.subtotalCents, 0);
  const individualQuantity = accumulator.lines.reduce((total, line) => total + line.quantity, 0);
  return {
    profileId: accumulator.profileId,
    sellerName: accumulator.sellerName ?? '',
    campaignId: accumulator.campaignId,
    individualOrderCount: orderIds.size,
    individualQuantity,
    individualSalesCents,
    showAndSellApprovedCents: approvedCents,
    combinedTotalCents: individualSalesCents + approvedCents,
    productQuantities: sumQuantityByProduct(accumulator.lines),
  };
}

/** One order line as a detail row. */
function buildOrderDetailRow(line: UnitCampaignOrderLineInput): SellerOrderDetailRow {
  return {
    orderId: line.orderId,
    sellerName: line.sellerName ?? '',
    orderDate: line.orderDate,
    productName: line.productName,
    quantity: line.quantity,
    fulfilledQuantity: line.fulfilledQuantity,
    pricePerUnitCents: line.pricePerUnitCents,
    subtotalCents: line.subtotalCents,
  };
}

/** Cross-scout totals: individual sales, approved credit, grand total, orders, lines. */
function buildTotals(orderLines: UnitCampaignOrderLineInput[], creditSummaries: ScoutCreditSummaryInput[]): SellerReportTotals {
  const totalIndividualSalesCents = orderLines.reduce((total, line) => total + line.subtotalCents, 0);
  const totalShowAndSellCents = creditSummaries.reduce((total, summary) => total + summary.approvedAmountCents, 0);
  return {
    totalIndividualSalesCents,
    totalShowAndSellCents,
    grandTotalCents: totalIndividualSalesCents + totalShowAndSellCents,
    totalOrders: new Set(orderLines.map((line) => line.orderId)).size,
    totalLines: orderLines.length,
  };
}

/** Renders one scout's per-product quantities as `Name: qty` pairs, sorted by name. */
function renderProductQuantities(quantities: Record<string, number>): string {
  const names = Object.keys(quantities).sort();
  return names.map((name) => `${name}: ${quantities[name]}`).join(', ');
}

/** One scout row as a CSV/XLSX row: money cells render through `formatCents`. */
function scoutSummaryRow(row: SellerScoutRow): (string | number)[] {
  return [
    row.sellerName,
    row.campaignId,
    row.individualOrderCount,
    row.individualQuantity,
    formatCents(row.individualSalesCents),
    formatCents(row.showAndSellApprovedCents),
    formatCents(row.combinedTotalCents),
    renderProductQuantities(row.productQuantities),
  ];
}

/** One order detail row as a CSV/XLSX row. */
function orderDetailRow(row: SellerOrderDetailRow): (string | number)[] {
  return [
    row.orderId,
    row.sellerName,
    row.orderDate,
    row.productName,
    row.quantity,
    row.fulfilledQuantity,
    formatCents(row.pricePerUnitCents),
    formatCents(row.subtotalCents),
  ];
}

/** The totals sheet as metric/value rows. */
function totalsRows(totals: SellerReportTotals): (string | number)[][] {
  return [
    ['Individual Sales', formatCents(totals.totalIndividualSalesCents)],
    ['Show & Sell Approved', formatCents(totals.totalShowAndSellCents)],
    ['Grand Total', formatCents(totals.grandTotalCents)],
    ['Orders', totals.totalOrders],
    ['Order Lines', totals.totalLines],
  ];
}

/**
 * Builds the seller report: per-scout rows (union of order-line scouts and
 * credit-summary scouts), order-line detail rows, cross-scout totals, the
 * two CSV tables, and the workbook sheets.
 */
export function buildSellerReport(dataset: UnitCampaignDatasetInput, orderLines: UnitCampaignOrderLineInput[]): SellerReport {
  const scouts = collectScouts(orderLines, dataset.creditSummaries, dataset.roster ?? []).map((accumulator) =>
    buildScoutRow(accumulator, dataset.creditSummaries),
  );
  const orderDetails = orderLines.map(buildOrderDetailRow);
  const totals = buildTotals(orderLines, dataset.creditSummaries);
  const summaryTable: ReportTable = { headers: SUMMARY_HEADERS, rows: scouts.map(scoutSummaryRow) };
  const orderDetailsTable: ReportTable = { headers: ORDER_DETAILS_HEADERS, rows: orderDetails.map(orderDetailRow) };
  const sheets: WorkbookSheet[] = [
    { name: 'Seller Summary', headers: summaryTable.headers, rows: summaryTable.rows },
    { name: 'Order Details', headers: orderDetailsTable.headers, rows: orderDetailsTable.rows },
    { name: 'Seller Totals', headers: TOTALS_HEADERS, rows: totalsRows(totals) },
  ];
  return { scouts, orderDetails, totals, summaryTable, orderDetailsTable, sheets };
}
