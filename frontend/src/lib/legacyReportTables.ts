/**
 * Legacy Seller Report and Order Details assembly (delivery checklist §8.2.2,
 * §8.2.3).
 *
 * Both of these have shipped as workbooks for years, so their contract is the
 * file a volunteer already has: the header labels and their order, the sheet name,
 * the download name, where the totals row sits, and what an empty quantity cell
 * looks like. Getting those wrong is not a cosmetic miss — it is a different file
 * than the one the unit has been reconciling against.
 *
 * So each report is assembled once into a table — header, rows, totals row — and
 * the screen, the workbook, and the tests all read that one table. That is what
 * makes "the screen and the file agree" a structural fact rather than a hope:
 * there is no second copy of the arithmetic to drift. The one deliberate
 * difference between the two renderings is the empty cell: a workbook writes an
 * empty cell for a quantity the seller did not sell (a number column that reads
 * 0 everywhere is harder to scan), and the screen writes a dash, which is what
 * the table of orders on the page has always shown.
 *
 * Money is in the dollars the legacy workbook carries — converted from the
 * integer cents the load holds exactly once, at the row boundary — and text is
 * neutralized by the same `sanitizeReportValue` the existing exports use, so a
 * scout or customer name that begins with `=` reaches a cell as text instead of
 * as a formula.
 */

import { sanitizeReportValue } from './reportExport';
import { keyedTotals } from './legacyReportLoader';
import {
  grandProductTotals,
  legacyDollars,
  legacyProductNames,
  sellerItemCount,
  sellerProductTotals,
  type LegacyUnitSummary,
} from './legacyUnitSummary';

/** A cell of a legacy report: text, or a number that stays a number in a workbook. */
export type LegacyCell = string | number;

/** One legacy report as rows: the same rows feed the screen and the workbook. */
export interface LegacyReportTable {
  sheetName: string;
  fileName: string;
  header: LegacyCell[];
  rows: LegacyCell[][];
  totalsRow: LegacyCell[];
}

/** The sheet name of each legacy report, as the files have always been named. */
export const LEGACY_SELLER_SHEET = 'Seller Report';
export const LEGACY_ORDER_SHEET = 'Order Details';

/** The download name, built from the report's own scope exactly as the page built it. */
export function legacyReportFileName(summary: LegacyUnitSummary, suffix: string): string {
  return `${summary.unitType}_${summary.unitNumber}_${summary.campaignName}_${summary.campaignYear}_${suffix}.xlsx`;
}

/** Text as a workbook or screen cell: neutralized, never a formula. */
function textCell(value: string): string {
  return String(sanitizeReportValue(value));
}

/**
 * The Seller Report: one row per seller, one column per product in the unit, then
 * the seller's item count and sales, with the unit's grand totals underneath.
 *
 * Row order is the report's seller order (sales first), and the product columns
 * are the unit's product names sorted, which is how the workbook has always laid
 * itself out — a seller who sold none of a product still gets that column, at zero.
 */
export function legacySellerReportTable(summary: LegacyUnitSummary): LegacyReportTable {
  const productNames = legacyProductNames(summary);
  const header: LegacyCell[] = ['Scout Name', ...productNames, 'Total Items', 'Total Sales'].map(textCell);
  const rows = summary.sellers.map((seller) => sellerReportRow(seller, productNames));
  return {
    sheetName: LEGACY_SELLER_SHEET,
    fileName: legacyReportFileName(summary, 'Seller_Report'),
    header,
    rows,
    totalsRow: sellerTotalsRow(summary, productNames),
  };
}

/** One seller's row: name, per-product quantities, item count, sales in dollars. */
function sellerReportRow(seller: LegacyUnitSummary['sellers'][number], productNames: readonly string[]): LegacyCell[] {
  const { totals, totalItems } = sellerProductTotals(seller, productNames);
  return [
    textCell(seller.sellerName),
    ...productNames.map((name) => totals[name]),
    totalItems,
    legacyDollars(seller.totalSalesCents),
  ];
}

/** The grand-total row: every product of the unit, every item, every dollar. */
function sellerTotalsRow(summary: LegacyUnitSummary, productNames: readonly string[]): LegacyCell[] {
  const { totals, totalItems } = grandProductTotals(summary, productNames);
  return [
    textCell('Total'),
    ...productNames.map((name) => totals[name]),
    totalItems,
    legacyDollars(summary.totalSalesCents),
  ];
}

/** One order of the Order Details view, with the seller's name carried onto the row. */
export interface LegacyOrderRowView {
  orderId: string;
  profileId: string;
  sellerName: string;
  customerName: string;
  orderDate: string;
  totalCents: number;
  quantities: Record<string, number>;
}

/** Which orders the Order Details view shows, and in what order. */
export interface LegacyOrderRowFilter {
  /** Restrict to one seller's orders; omitted means every seller in the report. */
  profileId?: string;
  /** Restrict to orders containing one product; omitted means every product. */
  productName?: string;
}

/**
 * The Order Details rows, in the report's own order: sellers first (highest sales
 * first), and that seller's orders in the order the Campaign/Order load read them.
 *
 * The filter is the page's, not the loader's: every row here is already scoped to
 * the unit and limited to what the caller is authorized to read, so narrowing to
 * one seller or one product removes rows, it never reveals them.
 */
export function legacyOrderRows(summary: LegacyUnitSummary, filter: LegacyOrderRowFilter = {}): LegacyOrderRowView[] {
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

/** Whether an order contains a product, or the filter names none. */
function orderHasProduct(
  lineItems: readonly { productName: string }[],
  productName: string | undefined,
): boolean {
  if (productName === undefined) return true;
  return lineItems.some((line) => line.productName === productName);
}

/** The product names of one order summed, which is what a row's product columns hold. */
function quantitiesOf(lineItems: readonly { productName: string; quantity: number }[]): Record<string, number> {
  const quantities = keyedTotals([]);
  for (const line of lineItems) quantities[line.productName] = (quantities[line.productName] ?? 0) + line.quantity;
  return quantities;
}

/** How an absent quantity reads: empty in the workbook, a dash on the screen. */
export interface LegacyOrderTableOptions {
  emptyCell?: string;
}

/**
 * The Order Details table: Scout, Customer, one column per product, the order's
 * total, and the unit's totals row.
 */
export function legacyOrderDetailsTable(
  summary: LegacyUnitSummary,
  options: LegacyOrderTableOptions = {},
  filter: LegacyOrderRowFilter = {},
): LegacyReportTable {
  const productNames = legacyProductNames(summary);
  const rows = legacyOrderRows(summary, filter);
  const emptyCell = options.emptyCell ?? '';
  return {
    sheetName: LEGACY_ORDER_SHEET,
    fileName: legacyReportFileName(summary, 'Order_Details'),
    header: ['Scout', 'Customer', ...productNames, 'Total'].map(textCell),
    rows: rows.map((row) => orderDetailsRow(row, productNames, emptyCell)),
    totalsRow: orderDetailsTotals(rows, productNames),
  };
}

/** One order's row, with the empty quantities written the way this rendering wants them. */
function orderDetailsRow(row: LegacyOrderRowView, productNames: readonly string[], emptyCell: string): LegacyCell[] {
  return [
    textCell(row.sellerName),
    textCell(row.customerName),
    ...productNames.map((name) => {
      const quantity = row.quantities[name] ?? 0;
      return quantity > 0 ? quantity : emptyCell;
    }),
    legacyDollars(row.totalCents),
  ];
}

/**
 * The Order Details totals row, summed over the rows the view shows.
 *
 * Unfiltered that is the whole unit, which is the legacy file's footer. Filtered
 * to one seller or one product, the footer sums the visible rows instead: a row
 * labelled `Total` that holds the filtered quantities in one column and the whole
 * unit's sales in the next is a footer nobody can reconcile, and it is the one
 * place in this report where two scopes could meet unnoticed.
 */
function orderDetailsTotals(rows: readonly LegacyOrderRowView[], productNames: readonly string[]): LegacyCell[] {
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
    textCell('Total'),
    textCell(''),
    ...productNames.map((name) => totals[name]),
    legacyDollars(salesCents),
  ];
}

/** Every item the report sold, which the Order Details footer reconciles to. */
export function legacyOrderTableItemCount(summary: LegacyUnitSummary): number {
  return summary.sellers.reduce((sum, seller) => sum + sellerItemCount(seller), 0);
}

/**
 * The workbook bytes for one legacy table, in the layout the file has always had.
 *
 * `xlsx` is imported only when a workbook is asked for, the same way the shared
 * Stage 7 writer does it, so the parser stays out of the bundle of every page that
 * never exports.
 */
export async function writeLegacyWorkbook(table: LegacyReportTable): Promise<Uint8Array> {
  const XLSX = await import('xlsx');
  const workbook = XLSX.utils.book_new();
  const sheet = XLSX.utils.aoa_to_sheet([table.header, ...table.rows, table.totalsRow]);
  XLSX.utils.book_append_sheet(workbook, sheet, table.sheetName);
  // SheetJS hands back an ArrayBuffer for `type: 'array'`; the download seam and
  // the tests both want bytes a `Uint8Array` can index.
  return new Uint8Array(XLSX.write(workbook, { type: 'array', bookType: 'xlsx' }));
}
