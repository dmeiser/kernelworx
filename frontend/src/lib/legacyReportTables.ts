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
 * So each report is assembled once into a table — labels, rows, totals row — and
 * the screen, the workbook, and the tests all read that one table. That is what
 * makes "the screen and the file agree" a structural fact rather than a hope:
 * there is no second copy of the arithmetic to drift.
 *
 * The two surfaces are not identical though, and the table carries both so neither
 * one is quietly rewritten for the other:
 *
 * - The Seller Report's first column is `Scout Name` in the workbook and `Scout` on
 *   the screen — the shipped page and the shipped file disagree today, and the
 *   migration has to reproduce each of them, not pick a favorite.
 * - Text is neutralized only for the workbook. React escapes what it renders, so a
 *   screen cell is the name as it was read (`=Ada` reads `=Ada`); a workbook cell is
 *   the same name put through `sanitizeReportValue` so it arrives as text instead of
 *   as a formula.
 * - A quantity nobody sold is `0` in the Seller Report on both surfaces, `''` in the
 *   Order Details workbook, and `-` on the Order Details screen — the literals the
 *   existing builders write, asserted against them rather than invented here. The
 *   totals row is not part of that: both shipped footers print `productTotals[x] ||
 *   0`, so an unsold column still sums to a number a reader can add up.
 *
 * Money is in the dollars the legacy workbook carries — converted from the integer
 * cents the load holds exactly once, at the row boundary.
 */

import { assertReportDimensionsWithinBudget, type ReportDimensions } from './reportModel';
import { sanitizeReportValue } from './reportExport';
import { keyedTotals } from './legacyReportLoader';
import {
  LEGACY_ORDER_DETAILS_MANIFEST,
  LEGACY_SELLER_REPORT_MANIFEST,
  legacySummaryFileName,
} from './legacyParityManifest';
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

/** The surface a legacy report is being shown on. */
export type LegacyReportSurface = 'screen' | 'workbook';

/**
 * One legacy report as assembled — the facts, before either surface renders them.
 *
 * The text here is raw: neutralizing it is the workbook's job, and a screen that
 * saw neutralized text would show a name the volunteer never typed.
 */
export interface LegacyReportTable {
  sheetName: string;
  fileName: string;
  /** The column labels the workbook carries. */
  workbookHeader: LegacyCell[];
  /** The labels the screen carries for the same columns; the shipped page names them differently. */
  screenHeader: LegacyCell[];
  rows: LegacyCell[][];
  totalsRow: LegacyCell[];
  /** Which columns hold sold quantities: a zero there is written differently per surface. */
  quantityColumns: readonly number[];
  /** How this report writes a zero quantity on each surface, when its manifest differs by surface. */
  zeroCells?: Record<LegacyReportSurface, LegacyCell>;
}

/** One surface's rendering: the header and cells that surface prints. */
export interface LegacyRenderedTable {
  sheetName: string;
  fileName: string;
  header: LegacyCell[];
  rows: LegacyCell[][];
  totalsRow: LegacyCell[];
}

/** The Order Details columns that come before the product columns. */
const ORDER_DETAILS_LEADING = LEGACY_ORDER_DETAILS_MANIFEST.leadingColumns;

/** The sheet name of each legacy report, as the files have always been named. */
export const LEGACY_SELLER_SHEET: string = LEGACY_SELLER_REPORT_MANIFEST.sheetName;
export const LEGACY_ORDER_SHEET: string = LEGACY_ORDER_DETAILS_MANIFEST.sheetName;

/** The download name, built from the report's own scope exactly as the page built it. */
export function legacyReportFileName(summary: LegacyUnitSummary, suffix: string): string {
  return legacySummaryFileName(summary, suffix);
}

/**
 * Whether a quantity column's value is an unsold one on this surface.
 *
 * The two shipped builders disagree, and both are reproduced here: the workbook
 * empties the cell only for an exact zero (`totalQuantity || ''`), while the screen
 * prints its dash for anything that is not a positive count
 * (`totalQuantity > 0 ? totalQuantity : '-'`). Nothing in the load rejects a
 * negative quantity, so a negative count is a real, if odd, row: the file shows the
 * number and the screen shows the dash, exactly as the page does today.
 */
function isUnsoldQuantity(cell: LegacyCell, surface: LegacyReportSurface): boolean {
  if (typeof cell !== 'number') return false;
  return surface === 'screen' ? cell <= 0 : cell === 0;
}

/**
 * Render the assembled table for one surface.
 *
 * The workbook neutralizes every text cell — a name beginning with `=` has to reach
 * a spreadsheet as text — and writes an unsold quantity as an empty cell. The screen
 * prints the text it read, because React escapes it, and writes `-`.
 */
export function legacyRenderedTable(table: LegacyReportTable, surface: LegacyReportSurface): LegacyRenderedTable {
  const header = surface === 'workbook' ? table.workbookHeader : table.screenHeader;
  const quantityColumns = new Set(table.quantityColumns);
  const line = (cells: LegacyCell[]): LegacyCell[] =>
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
  cell: LegacyCell,
  surface: LegacyReportSurface,
  zeroCells: Record<LegacyReportSurface, LegacyCell> | undefined,
  isQuantity: boolean,
): LegacyCell {
  if (isQuantity && zeroCells && isUnsoldQuantity(cell, surface)) return zeroCells[surface];
  return neutralizeWorkbookCell(cell, surface);
}

function neutralizeWorkbookCell(cell: LegacyCell, surface: LegacyReportSurface): LegacyCell {
  // Only the workbook neutralizes: React escapes what it renders.
  return surface === 'workbook' && typeof cell === 'string' ? String(sanitizeReportValue(cell)) : cell;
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
  const labels = (first: string): LegacyCell[] => [first, ...productNames, ...LEGACY_SELLER_REPORT_MANIFEST.trailingColumns];
  const rows = summary.sellers.map((seller) => sellerReportRow(seller, productNames));
  return {
    sheetName: LEGACY_SELLER_SHEET,
    fileName: legacyReportFileName(summary, LEGACY_SELLER_REPORT_MANIFEST.fileSuffix),
    workbookHeader: labels(LEGACY_SELLER_REPORT_MANIFEST.workbookFirstColumn),
    screenHeader: labels(LEGACY_SELLER_REPORT_MANIFEST.screenFirstColumn),
    rows,
    totalsRow: sellerTotalsRow(summary, productNames),
    // Both shipped renderings print an unsold product as 0 here, so there is
    // no per-surface zero replacement.
    quantityColumns: [],
  };
}

/** Bind cells to manifest columns by name, so reordering moves values with their headers. */
function cellsForColumns<T extends string>(columns: readonly T[], values: Record<T, LegacyCell>): LegacyCell[] {
  return columns.map((label) => values[label]);
}

/** The trailing cells for a Seller Report row, in the manifest's trailing column order. */
function sellerTrailingCells(totalItems: number, salesCents: number): LegacyCell[] {
  return cellsForColumns(LEGACY_SELLER_REPORT_MANIFEST.trailingColumns, {
    'Total Items': totalItems,
    'Total Sales': legacyDollars(salesCents),
  });
}

/** One seller's row: name, per-product quantities, then the manifest's trailing columns. */
function sellerReportRow(seller: LegacyUnitSummary['sellers'][number], productNames: readonly string[]): LegacyCell[] {
  const { totals, totalItems } = sellerProductTotals(seller, productNames);
  return [
    seller.sellerName,
    ...productNames.map((name) => totals[name]),
    ...sellerTrailingCells(totalItems, seller.totalSalesCents),
  ];
}

/** The grand-total row: every product of the unit, then the manifest's trailing totals. */
function sellerTotalsRow(summary: LegacyUnitSummary, productNames: readonly string[]): LegacyCell[] {
  const { totals, totalItems } = grandProductTotals(summary, productNames);
  return [
    'Total',
    ...productNames.map((name) => totals[name]),
    ...sellerTrailingCells(totalItems, summary.totalSalesCents),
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
 * That is the whole order contract, and it is narrower than the legacy file's on
 * purpose. The endpoint walks its `unitCampaignKey-index` and inherits whatever
 * order that index answered, which a browser assembling parallel per-profile and
 * per-campaign reads cannot reproduce. What it can promise — and what the tests pin
 * — is the order the reads answered: a profile's campaigns by `campaignId`, and a
 * campaign's orders in the order that read returned them. A seller with campaigns in
 * more than one season of the same unit is the case that shows it.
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

/**
 * The Order Details table: Scout, Customer, one column per product, the order's
 * total, and the totals row for the rows the view shows.
 */
export function legacyOrderDetailsTable(summary: LegacyUnitSummary, filter: LegacyOrderRowFilter = {}): LegacyReportTable {
  const productNames = legacyProductNames(summary);
  const rows = legacyOrderRows(summary, filter);
  // One label list for both surfaces: the file and the page name these columns the
  // same way, and the quantity columns are derived from the same counts, so a
  // column added here cannot quietly move the zeros onto the wrong cells.
  const labels: LegacyCell[] = [...ORDER_DETAILS_LEADING, ...productNames, ...LEGACY_ORDER_DETAILS_MANIFEST.trailingColumns];
  return {
    sheetName: LEGACY_ORDER_SHEET,
    fileName: legacyReportFileName(summary, LEGACY_ORDER_DETAILS_MANIFEST.fileSuffix),
    workbookHeader: labels,
    screenHeader: labels,
    rows: rows.map((row) => orderDetailsRow(row, productNames)),
    totalsRow: orderDetailsTotals(rows, productNames),
    // The product columns: the workbook leaves an unsold one empty, the screen
    // prints a dash, which is what each of the shipped builders writes.
    quantityColumns: productNames.map((_name, index) => ORDER_DETAILS_LEADING.length + index),
    zeroCells: {
      workbook: LEGACY_ORDER_DETAILS_MANIFEST.workbookZeroQuantity,
      screen: LEGACY_ORDER_DETAILS_MANIFEST.screenZeroQuantity,
    },
  };
}

/** One order's row: the quantities as numbers, and the surface writes the zeros. */
function orderDetailsRow(row: LegacyOrderRowView, productNames: readonly string[]): LegacyCell[] {
  return [
    ...cellsForColumns(ORDER_DETAILS_LEADING, { Scout: row.sellerName, Customer: row.customerName }),
    ...productNames.map((name) => row.quantities[name] ?? 0),
    ...cellsForColumns(LEGACY_ORDER_DETAILS_MANIFEST.trailingColumns, { Total: legacyDollars(row.totalCents) }),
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
    ...cellsForColumns(ORDER_DETAILS_LEADING, { Scout: 'Total', Customer: '' }),
    ...productNames.map((name) => totals[name]),
    ...cellsForColumns(LEGACY_ORDER_DETAILS_MANIFEST.trailingColumns, { Total: legacyDollars(salesCents) }),
  ];
}

/** Every item the report sold, which the Order Details footer reconciles to. */
export function legacyOrderTableItemCount(summary: LegacyUnitSummary): number {
  return summary.sellers.reduce((sum, seller) => sum + sellerItemCount(seller), 0);
}

/**
 * The row, column, and cell footprint of one assembled legacy table: the header
 * row, every data row, and the totals row at full width.
 *
 * Both the screen budget check and `writeLegacyWorkbook` read this directly from
 * `LegacyReportTable` so the UI and export guards share one definition and never
 * allocate a rendered copy via `legacyRenderedTable` just to refuse it.
 */
export function legacyReportTableDimensions(facts: LegacyReportTable): ReportDimensions {
  const columns = facts.workbookHeader.length;
  const rows = facts.rows.length + 2;
  return { tableCount: 1, rows, columns, cells: rows * columns };
}

/**
 * The workbook bytes for one legacy table, in the layout the file has always had
 * — which means the workbook rendering of the table, neutralized text and all.
 *
 * `xlsx` is imported only when a workbook is asked for, the same way the shared
 * Stage 7 writer does it, so the parser stays out of the bundle of every page that
 * never exports.
 */
export async function writeLegacyWorkbook(facts: LegacyReportTable): Promise<Uint8Array<ArrayBuffer>> {
  // Measure before rendering: legacyRenderedTable duplicates every cell, which is
  // the exact allocation cost this budget exists to avoid on an over-budget dataset.
  assertReportDimensionsWithinBudget(legacyReportTableDimensions(facts), 'workbook');
  const table = legacyRenderedTable(facts, 'workbook');
  const XLSX = await import('xlsx');
  const workbook = XLSX.utils.book_new();
  const sheet = XLSX.utils.aoa_to_sheet([table.header, ...table.rows, table.totalsRow]);
  XLSX.utils.book_append_sheet(workbook, sheet, table.sheetName);
  // SheetJS hands back an ArrayBuffer for `type: 'array'`; the download seam and
  // the tests both want bytes a `Uint8Array` can index.
  return new Uint8Array(XLSX.write(workbook, { type: 'array', bookType: 'xlsx' }));
}
