import { assertReportDimensionsWithinBudget, type ReportDimensions } from './reportModel';
import { sanitizeReportValue } from './reportExport';
import { writeXlsxWorkbook } from './reportXlsx';
import { keyedTotals } from './sharedCampaignReportLoader';
import {
  SHARED_CAMPAIGN_ORDER_DETAILS_MANIFEST,
  SHARED_CAMPAIGN_SELLER_REPORT_MANIFEST,
  sharedCampaignSummaryFileName,
} from './sharedCampaignReportManifest';
import {
  grandProductTotals,
  sharedCampaignDollars,
  sharedCampaignProductNames,
  sellerItemCount,
  sellerProductTotals,
  type SharedCampaignUnitSummary,
} from './sharedCampaignUnitSummary';

export type SharedCampaignReportCell = string | number;

export type SharedCampaignReportSurface = 'screen' | 'workbook';

export interface SharedCampaignReportTable {
  sheetName: string;
  fileName: string;
  workbookHeader: SharedCampaignReportCell[];
  screenHeader: SharedCampaignReportCell[];
  rows: SharedCampaignReportCell[][];
  totalsRow: SharedCampaignReportCell[];
  quantityColumns: readonly number[];
  zeroCells?: Record<SharedCampaignReportSurface, SharedCampaignReportCell>;
}

export interface SharedCampaignRenderedTable {
  sheetName: string;
  fileName: string;
  header: SharedCampaignReportCell[];
  rows: SharedCampaignReportCell[][];
  totalsRow: SharedCampaignReportCell[];
}

const ORDER_DETAILS_LEADING = SHARED_CAMPAIGN_ORDER_DETAILS_MANIFEST.leadingColumns;

export const SHARED_CAMPAIGN_SELLER_SHEET: string = SHARED_CAMPAIGN_SELLER_REPORT_MANIFEST.sheetName;
export const SHARED_CAMPAIGN_ORDER_SHEET: string = SHARED_CAMPAIGN_ORDER_DETAILS_MANIFEST.sheetName;

export function sharedCampaignReportFileName(summary: SharedCampaignUnitSummary, suffix: string): string {
  return sharedCampaignSummaryFileName(summary, suffix);
}

// Deliberate asymmetry: the workbook blanks only exact zero, the screen dashes any non-positive cell; negatives are not rejected upstream.
function isUnsoldQuantity(cell: SharedCampaignReportCell, surface: SharedCampaignReportSurface): boolean {
  if (typeof cell !== 'number') return false;
  return surface === 'screen' ? cell <= 0 : cell === 0;
}

export function sharedCampaignRenderedTable(table: SharedCampaignReportTable, surface: SharedCampaignReportSurface): SharedCampaignRenderedTable {
  const header = surface === 'workbook' ? table.workbookHeader : table.screenHeader;
  const quantityColumns = new Set(table.quantityColumns);
  const line = (cells: SharedCampaignReportCell[]): SharedCampaignReportCell[] =>
    cells.map((cell, column) => cellForSurface(cell, surface, table.zeroCells, quantityColumns.has(column)));
  return {
    sheetName: table.sheetName,
    fileName: table.fileName,
    header: line(header),
    rows: table.rows.map(line),
    // The footer keeps its zeros as numbers on both surfaces, as both shipped
    // builders write them.
    totalsRow: table.totalsRow.map((cell) => cellForSurface(cell, surface, table.zeroCells, false)),
  };
}

function cellForSurface(
  cell: SharedCampaignReportCell,
  surface: SharedCampaignReportSurface,
  zeroCells: Record<SharedCampaignReportSurface, SharedCampaignReportCell> | undefined,
  isQuantity: boolean,
): SharedCampaignReportCell {
  if (isQuantity && zeroCells && isUnsoldQuantity(cell, surface)) return zeroCells[surface];
  return neutralizeWorkbookCell(cell, surface);
}

function neutralizeWorkbookCell(cell: SharedCampaignReportCell, surface: SharedCampaignReportSurface): SharedCampaignReportCell {
  // Only the workbook neutralizes: React escapes what it renders.
  return surface === 'workbook' && typeof cell === 'string' ? String(sanitizeReportValue(cell)) : cell;
}

export function sharedCampaignSellerReportTable(summary: SharedCampaignUnitSummary): SharedCampaignReportTable {
  const productNames = sharedCampaignProductNames(summary);
  const labels = (first: string): SharedCampaignReportCell[] => [first, ...productNames, ...SHARED_CAMPAIGN_SELLER_REPORT_MANIFEST.trailingColumns];
  const rows = summary.sellers.map((seller) => sellerReportRow(seller, productNames));
  return {
    sheetName: SHARED_CAMPAIGN_SELLER_SHEET,
    fileName: sharedCampaignReportFileName(summary, SHARED_CAMPAIGN_SELLER_REPORT_MANIFEST.fileSuffix),
    workbookHeader: labels(SHARED_CAMPAIGN_SELLER_REPORT_MANIFEST.workbookFirstColumn),
    screenHeader: labels(SHARED_CAMPAIGN_SELLER_REPORT_MANIFEST.screenFirstColumn),
    rows,
    totalsRow: sellerTotalsRow(summary, productNames),
    // Both shipped renderings print an unsold product as 0 here, so there is
    // no per-surface zero replacement.
    quantityColumns: [],
  };
}

function cellsForColumns<T extends string>(columns: readonly T[], values: Record<T, SharedCampaignReportCell>): SharedCampaignReportCell[] {
  return columns.map((label) => values[label]);
}

function sellerTrailingCells(totalItems: number, salesCents: number): SharedCampaignReportCell[] {
  return cellsForColumns(SHARED_CAMPAIGN_SELLER_REPORT_MANIFEST.trailingColumns, {
    'Total Items': totalItems,
    'Total Sales': sharedCampaignDollars(salesCents),
  });
}

function sellerReportRow(seller: SharedCampaignUnitSummary['sellers'][number], productNames: readonly string[]): SharedCampaignReportCell[] {
  const { totals, totalItems } = sellerProductTotals(seller, productNames);
  return [
    seller.sellerName,
    ...productNames.map((name) => totals[name]),
    ...sellerTrailingCells(totalItems, seller.totalSalesCents),
  ];
}

function sellerTotalsRow(summary: SharedCampaignUnitSummary, productNames: readonly string[]): SharedCampaignReportCell[] {
  const { totals, totalItems } = grandProductTotals(summary, productNames);
  return [
    'Total',
    ...productNames.map((name) => totals[name]),
    ...sellerTrailingCells(totalItems, summary.totalSalesCents),
  ];
}

export interface SharedCampaignOrderRowView {
  orderId: string;
  profileId: string;
  sellerName: string;
  customerName: string;
  orderDate: string;
  totalCents: number;
  quantities: Record<string, number>;
}

export interface SharedCampaignOrderRowFilter {
  profileId?: string;
  productName?: string;
}

export function sharedCampaignOrderRows(summary: SharedCampaignUnitSummary, filter: SharedCampaignOrderRowFilter = {}): SharedCampaignOrderRowView[] {
  return summary.sellers
    .filter((seller) => filter.profileId === undefined || seller.profileId === filter.profileId)
    .flatMap((seller) =>
      seller.orders
        .filter((order) => orderHasProduct(order.lineItems, filter.productName))
        .map((order) => ({
          orderId: order.orderId,
          profileId: seller.profileId,
          sellerName: seller.sellerName,
          customerName: order.customerName,
          orderDate: order.orderDate,
          totalCents: order.totalCents,
          quantities: quantitiesOf(order.lineItems),
        })),
    );
}

function orderHasProduct(
  lineItems: readonly { productName: string }[],
  productName: string | undefined,
): boolean {
  if (productName === undefined) return true;
  return lineItems.some((line) => line.productName === productName);
}

function quantitiesOf(lineItems: readonly { productName: string; quantity: number }[]): Record<string, number> {
  const quantities = keyedTotals([]);
  for (const line of lineItems) quantities[line.productName] = (quantities[line.productName] ?? 0) + line.quantity;
  return quantities;
}

export function sharedCampaignOrderDetailsTable(summary: SharedCampaignUnitSummary, filter: SharedCampaignOrderRowFilter = {}): SharedCampaignReportTable {
  const productNames = sharedCampaignProductNames(summary);
  const rows = sharedCampaignOrderRows(summary, filter);
  // Shared label list so adding a column cannot shift zero-quantity indices between surfaces.
  const labels: SharedCampaignReportCell[] = [...ORDER_DETAILS_LEADING, ...productNames, ...SHARED_CAMPAIGN_ORDER_DETAILS_MANIFEST.trailingColumns];
  return {
    sheetName: SHARED_CAMPAIGN_ORDER_SHEET,
    fileName: sharedCampaignReportFileName(summary, SHARED_CAMPAIGN_ORDER_DETAILS_MANIFEST.fileSuffix),
    workbookHeader: labels,
    screenHeader: labels,
    rows: rows.map((row) => orderDetailsRow(row, productNames)),
    totalsRow: orderDetailsTotals(rows, productNames),
    // The product columns: the workbook leaves an unsold one empty, the screen
    // prints a dash, which is what each of the shipped builders writes.
    quantityColumns: productNames.map((_name, index) => ORDER_DETAILS_LEADING.length + index),
    zeroCells: {
      workbook: SHARED_CAMPAIGN_ORDER_DETAILS_MANIFEST.workbookZeroQuantity,
      screen: SHARED_CAMPAIGN_ORDER_DETAILS_MANIFEST.screenZeroQuantity,
    },
  };
}

function orderDetailsRow(row: SharedCampaignOrderRowView, productNames: readonly string[]): SharedCampaignReportCell[] {
  return [
    ...cellsForColumns(ORDER_DETAILS_LEADING, { Scout: row.sellerName, Customer: row.customerName }),
    ...productNames.map((name) => row.quantities[name] ?? 0),
    ...cellsForColumns(SHARED_CAMPAIGN_ORDER_DETAILS_MANIFEST.trailingColumns, { Total: sharedCampaignDollars(row.totalCents) }),
  ];
}

function orderDetailsTotals(rows: readonly SharedCampaignOrderRowView[], productNames: readonly string[]): SharedCampaignReportCell[] {
  const totals = keyedTotals(productNames);
  let salesCents = 0;
  for (const row of rows) {
    salesCents += row.totalCents;
    // Every product a visible row holds is a column of this table, and the
    // accumulator is null-prototype, so each key already holds a number.
    for (const [name, quantity] of Object.entries(row.quantities)) {
      totals[name] += quantity;
    }
  }
  return [
    ...cellsForColumns(ORDER_DETAILS_LEADING, { Scout: 'Total', Customer: '' }),
    ...productNames.map((name) => totals[name]),
    ...cellsForColumns(SHARED_CAMPAIGN_ORDER_DETAILS_MANIFEST.trailingColumns, { Total: sharedCampaignDollars(salesCents) }),
  ];
}

export function sharedCampaignOrderTableItemCount(summary: SharedCampaignUnitSummary): number {
  return summary.sellers.reduce((sum, seller) => sum + sellerItemCount(seller), 0);
}

export function sharedCampaignReportTableDimensions(facts: SharedCampaignReportTable): ReportDimensions {
  const columns = facts.workbookHeader.length;
  const rows = facts.rows.length + 2;
  return { tableCount: 1, rows, columns, cells: rows * columns };
}

export async function writeSharedCampaignWorkbook(facts: SharedCampaignReportTable): Promise<Uint8Array<ArrayBuffer>> {
  // Measure before rendering: sharedCampaignRenderedTable duplicates every cell, which is
  // the exact allocation cost this budget exists to avoid on an over-budget dataset.
  assertReportDimensionsWithinBudget(sharedCampaignReportTableDimensions(facts), 'workbook');
  const table = sharedCampaignRenderedTable(facts, 'workbook');
  const bytes = await writeXlsxWorkbook([
    { name: table.sheetName, rows: [table.header, ...table.rows, table.totalsRow] },
  ]);
  return new Uint8Array(bytes);
}
