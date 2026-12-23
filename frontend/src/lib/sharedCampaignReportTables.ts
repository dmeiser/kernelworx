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

/** A cell of a legacy report: text, or a number that stays a number in a workbook. */
export type SharedCampaignReportCell = string | number;

/** The surface a legacy report is being shown on. */
export type SharedCampaignReportSurface = 'screen' | 'workbook';

/**
 * One legacy report as assembled — the facts, before either surface renders them.
 *
 * The text here is raw: neutralizing it is the workbook's job, and a screen that
 * saw neutralized text would show a name the volunteer never typed.
 */
export interface SharedCampaignReportTable {
  sheetName: string;
  fileName: string;
  /** The column labels the workbook carries. */
  workbookHeader: SharedCampaignReportCell[];
  /** The labels the screen carries for the same columns; the shipped page names them differently. */
  screenHeader: SharedCampaignReportCell[];
  rows: SharedCampaignReportCell[][];
  totalsRow: SharedCampaignReportCell[];
  /** Which columns hold sold quantities: a zero there is written differently per surface. */
  quantityColumns: readonly number[];
  /** How this report writes a zero quantity on each surface, when its manifest differs by surface. */
  zeroCells?: Record<SharedCampaignReportSurface, SharedCampaignReportCell>;
}

/** One surface's rendering: the header and cells that surface prints. */
export interface SharedCampaignRenderedTable {
  sheetName: string;
  fileName: string;
  header: SharedCampaignReportCell[];
  rows: SharedCampaignReportCell[][];
  totalsRow: SharedCampaignReportCell[];
}

/** The Order Details columns that come before the product columns. */
const ORDER_DETAILS_LEADING = SHARED_CAMPAIGN_ORDER_DETAILS_MANIFEST.leadingColumns;

/** The sheet name of each legacy report, as the files have always been named. */
export const SHARED_CAMPAIGN_SELLER_SHEET: string = SHARED_CAMPAIGN_SELLER_REPORT_MANIFEST.sheetName;
export const SHARED_CAMPAIGN_ORDER_SHEET: string = SHARED_CAMPAIGN_ORDER_DETAILS_MANIFEST.sheetName;

/** The download name, built from the report's own scope exactly as the page built it. */
export function sharedCampaignReportFileName(summary: SharedCampaignUnitSummary, suffix: string): string {
  return sharedCampaignSummaryFileName(summary, suffix);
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
function isUnsoldQuantity(cell: SharedCampaignReportCell, surface: SharedCampaignReportSurface): boolean {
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

/**
 * The Seller Report: one row per seller, one column per product in the unit, then
 * the seller's item count and sales, with the unit's grand totals underneath.
 *
 * Row order is the report's seller order (sales first), and the product columns
 * are the unit's product names sorted, which is how the workbook has always laid
 * itself out — a seller who sold none of a product still gets that column, at zero.
 */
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

/** Bind cells to manifest columns by name, so reordering moves values with their headers. */
function cellsForColumns<T extends string>(columns: readonly T[], values: Record<T, SharedCampaignReportCell>): SharedCampaignReportCell[] {
  return columns.map((label) => values[label]);
}

/** The trailing cells for a Seller Report row, in the manifest's trailing column order. */
function sellerTrailingCells(totalItems: number, salesCents: number): SharedCampaignReportCell[] {
  return cellsForColumns(SHARED_CAMPAIGN_SELLER_REPORT_MANIFEST.trailingColumns, {
    'Total Items': totalItems,
    'Total Sales': sharedCampaignDollars(salesCents),
  });
}

/** One seller's row: name, per-product quantities, then the manifest's trailing columns. */
function sellerReportRow(seller: SharedCampaignUnitSummary['sellers'][number], productNames: readonly string[]): SharedCampaignReportCell[] {
  const { totals, totalItems } = sellerProductTotals(seller, productNames);
  return [
    seller.sellerName,
    ...productNames.map((name) => totals[name]),
    ...sellerTrailingCells(totalItems, seller.totalSalesCents),
  ];
}

/** The grand-total row: every product of the unit, then the manifest's trailing totals. */
function sellerTotalsRow(summary: SharedCampaignUnitSummary, productNames: readonly string[]): SharedCampaignReportCell[] {
  const { totals, totalItems } = grandProductTotals(summary, productNames);
  return [
    'Total',
    ...productNames.map((name) => totals[name]),
    ...sellerTrailingCells(totalItems, summary.totalSalesCents),
  ];
}

/** One order of the Order Details view, with the seller's name carried onto the row. */
export interface SharedCampaignOrderRowView {
  orderId: string;
  profileId: string;
  sellerName: string;
  customerName: string;
  orderDate: string;
  totalCents: number;
  quantities: Record<string, number>;
}

/** Which orders the Order Details view shows, and in what order. */
export interface SharedCampaignOrderRowFilter {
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
export function sharedCampaignOrderDetailsTable(summary: SharedCampaignUnitSummary, filter: SharedCampaignOrderRowFilter = {}): SharedCampaignReportTable {
  const productNames = sharedCampaignProductNames(summary);
  const rows = sharedCampaignOrderRows(summary, filter);
  // One label list for both surfaces: the file and the page name these columns the
  // same way, and the quantity columns are derived from the same counts, so a
  // column added here cannot quietly move the zeros onto the wrong cells.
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

/** One order's row: the quantities as numbers, and the surface writes the zeros. */
function orderDetailsRow(row: SharedCampaignOrderRowView, productNames: readonly string[]): SharedCampaignReportCell[] {
  return [
    ...cellsForColumns(ORDER_DETAILS_LEADING, { Scout: row.sellerName, Customer: row.customerName }),
    ...productNames.map((name) => row.quantities[name] ?? 0),
    ...cellsForColumns(SHARED_CAMPAIGN_ORDER_DETAILS_MANIFEST.trailingColumns, { Total: sharedCampaignDollars(row.totalCents) }),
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

/** Every item the report sold, which the Order Details footer reconciles to. */
export function sharedCampaignOrderTableItemCount(summary: SharedCampaignUnitSummary): number {
  return summary.sellers.reduce((sum, seller) => sum + sellerItemCount(seller), 0);
}

/**
 * The row, column, and cell footprint of one assembled legacy table: the header
 * row, every data row, and the totals row at full width.
 *
 * Both the screen budget check and `writeSharedCampaignWorkbook` read this directly from
 * `SharedCampaignReportTable` so the UI and export guards share one definition and never
 * allocate a rendered copy via `sharedCampaignRenderedTable` just to refuse it.
 */
export function sharedCampaignReportTableDimensions(facts: SharedCampaignReportTable): ReportDimensions {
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
export async function writeSharedCampaignWorkbook(facts: SharedCampaignReportTable): Promise<Uint8Array<ArrayBuffer>> {
  // Measure before rendering: sharedCampaignRenderedTable duplicates every cell, which is
  // the exact allocation cost this budget exists to avoid on an over-budget dataset.
  assertReportDimensionsWithinBudget(sharedCampaignReportTableDimensions(facts), 'workbook');
  const table = sharedCampaignRenderedTable(facts, 'workbook');
  const XLSX = await import('xlsx');
  const workbook = XLSX.utils.book_new();
  const sheet = XLSX.utils.aoa_to_sheet([table.header, ...table.rows, table.totalsRow]);
  XLSX.utils.book_append_sheet(workbook, sheet, table.sheetName);
  // SheetJS hands back an ArrayBuffer for `type: 'array'`; the download seam and
  // the tests both want bytes a `Uint8Array` can index.
  return new Uint8Array(XLSX.write(workbook, { type: 'array', bookType: 'xlsx' }));
}
