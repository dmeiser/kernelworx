/**
 * The campaign Orders report: one campaign's orders as a screen table, a CSV and a
 * workbook (delivery checklist §8.2.4).
 *
 * This is the migrated half of `ReportsPage`. The page used to read one page of
 * `listOrdersByCampaign` and hand that page to `downloadAsCSV`/`downloadAsXLSX`, so
 * a campaign with more orders than one page answered a shorter table and a shorter
 * file than the campaign holds — silently. The dataset now comes from the shared
 * loader (`reportLoader`), which walks every page or fails visibly, and the file
 * bytes come from here, so the screen, the CSV and the workbook are three renderings
 * of one assembly instead of three copies of the same arithmetic.
 *
 * What the migration must not change is the file a volunteer already has, so every
 * formatting rule below is the rule the shipped writer used, carried over unchanged:
 *
 * - the columns are `Name`, `Phone`, `Address`, one column per product name sorted
 *   across the whole campaign, then `Total`;
 * - the phone is the digits reprinted as `(XXX) XXX-XXXX`, and anything that is not
 *   10 or 11 digits is printed as it was read;
 * - the address is one line: street, then `city state zip`;
 * - a product nobody ordered on that order is an empty cell in the file and `-` on
 *   the screen;
 * - the money cell is the dollars the legacy schema carries — a number in the file,
 *   `$X.XX` on the screen — and it is converted from the integer cents the load
 *   holds here, once, at the row boundary;
 * - the sheet is `Orders`, and the download is `campaign-<campaignId>.csv` /
 *   `.xlsx`, named from the campaign id in the URL, which is what the page named it
 *   from before.
 *
 * The file's text cells are neutralized against spreadsheet formula injection
 * (`sanitizeReportValue`); the screen prints the text as it was read, because React
 * escapes what it renders.
 */

import { formatCurrency, formatPhoneNumber } from './api-utils';
import { SHARED_CAMPAIGN_EXPORT_MANIFEST } from './sharedCampaignReportManifest';
import { downloadBlob, sanitizeReportValue } from './reportExport';
import {
  assertReportDimensionsWithinBudget,
  measureReportDimensions,
  type ReportBudgetResult,
  type ReportBudgetSurface,
} from './reportModel';
import { keyedTotals, type SharedCampaignAddress, type SharedCampaignOrder } from './sharedCampaignReportLoader';
import { sharedCampaignDollars } from './sharedCampaignUnitSummary';

/** The sheet name the campaign workbook has always had. */
export const CAMPAIGN_ORDER_SHEET: string = SHARED_CAMPAIGN_EXPORT_MANIFEST.sheetName;

/** The column labels before the product columns, as both surfaces print them. */
export const CAMPAIGN_ORDER_LEADING: readonly string[] = SHARED_CAMPAIGN_EXPORT_MANIFEST.leadingColumns;

/** The campaign order labels for one surface's column list. */
function campaignOrderLabels(productNames: readonly string[]): string[] {
  return [...CAMPAIGN_ORDER_LEADING, ...productNames, ...SHARED_CAMPAIGN_EXPORT_MANIFEST.trailingColumns];
}

/** The download name, from the campaign id as the URL carried it. */
export function campaignOrderFileName(campaignId: string, extension: 'csv' | 'xlsx'): string {
  return `${SHARED_CAMPAIGN_EXPORT_MANIFEST.filePrefix}${campaignId}.${extension}`;
}

/**
 * A phone as the file writes it: reprinted when it is a US number, otherwise left
 * exactly as the Order recorded it.
 */
export function formatCampaignReportPhone(phone?: string | null): string {
  if (!phone) return '';
  const digits = phone.replace(/\D/g, '');
  const ten = digits.length === 11 ? digits.slice(-10) : digits;
  if (ten.length !== 10) return phone;
  return `(${ten.slice(0, 3)}) ${ten.slice(3, 6)}-${ten.slice(6)}`;
}

/** An address as the file writes it: one line, street then city/state/zip. */
export function formatCampaignReportAddress(address?: SharedCampaignAddress | null): string {
  if (!address) return '';
  const cityStateZip = [address.city, address.state, address.zipCode].filter(Boolean).join(' ');
  return [address.street, cityStateZip].filter(Boolean).join(', ');
}

/** The product columns: every name the campaign sold, sorted. */
export function campaignReportProductNames(orders: readonly SharedCampaignOrder[]): string[] {
  const names = new Set<string>();
  for (const order of orders) {
    for (const line of order.lineItems) names.add(line.productName);
  }
  return [...names].sort();
}

/** One order as the screen and the file both need it. */
export interface CampaignOrderRowView {
  orderId: string;
  customerName: string;
  /** The phone the file writes (`''` when the Order has none). */
  filePhone: string;
  /** The phone the screen prints (`—` when the Order has none). */
  screenPhone: string;
  address: SharedCampaignAddress | null;
  /** The address on one line, as the file writes it. */
  fileAddress: string;
  /** The quantity of each product column, in the table's column order. */
  quantities: number[];
  /** The order's total in dollars, which is the number the file carries. */
  totalDollars: number;
}

/** One campaign's orders assembled once, ready for either surface. */
export interface CampaignOrderTable {
  campaignId: string;
  sheetName: string;
  productNames: string[];
  /** The header as the file writes it: every text cell neutralized. */
  header: (string | number)[];
  /** The labels the screen prints for the same columns — the same words, unescaped by React instead. */
  screenHeader: string[];
  /** The data rows as the file writes them. */
  rows: (string | number)[][];
  /** The same rows for the screen, which prints different zeros and a different empty phone. */
  views: CampaignOrderRowView[];
}

/** The quantities of one order, in the table's column order. */
function quantitiesOf(order: SharedCampaignOrder, productNames: readonly string[]): number[] {
  const totals = keyedTotals(productNames);
  for (const line of order.lineItems) totals[line.productName] = (totals[line.productName] ?? 0) + line.quantity;
  return productNames.map((name) => totals[name]);
}

/** One row as the file writes it: an unsold product is an empty cell. */
function fileRowOf(view: CampaignOrderRowView): (string | number)[] {
  return [
    sanitizeReportValue(view.customerName),
    sanitizeReportValue(view.filePhone),
    sanitizeReportValue(view.fileAddress),
    ...view.quantities.map((quantity) =>
      sanitizeReportValue(quantity === 0 ? SHARED_CAMPAIGN_EXPORT_MANIFEST.workbookZeroQuantity : quantity),
    ),
    view.totalDollars,
  ];
}

/** Assemble one campaign's orders into the report's table. */
export function campaignOrderTable(orders: readonly SharedCampaignOrder[], campaignId: string): CampaignOrderTable {
  const productNames = campaignReportProductNames(orders);
  const views = orders.map((order) => rowViewOf(order, productNames));
  return {
    campaignId,
    sheetName: CAMPAIGN_ORDER_SHEET,
    productNames,
    screenHeader: campaignOrderLabels(productNames),
    header: campaignOrderLabels(productNames).map(sanitizeReportValue),
    rows: views.map(fileRowOf),
    views,
  };
}

/** One order's row view: the two surfaces' phones and the shared quantities. */
function rowViewOf(order: SharedCampaignOrder, productNames: readonly string[]): CampaignOrderRowView {
  return {
    orderId: order.orderId,
    customerName: order.customerName,
    filePhone: formatCampaignReportPhone(order.customerPhone),
    screenPhone: order.customerPhone
      ? formatPhoneNumber(order.customerPhone)
      : SHARED_CAMPAIGN_EXPORT_MANIFEST.screenEmptyPhone,
    address: order.customerAddress,
    fileAddress: formatCampaignReportAddress(order.customerAddress),
    quantities: quantitiesOf(order, productNames),
    totalDollars: sharedCampaignDollars(order.totalCents),
  };
}

/** Every cell is quoted, and an embedded quote is doubled — as the file always was. */
function escapeCsvCell(value: string | number): string {
  return `"${String(value).replace(/"/g, '""')}"`;
}

export function campaignOrderScreenBudget(table: CampaignOrderTable): ReportBudgetResult {
  const columns = table.screenHeader.length;
  return measureReportDimensions({
    tableCount: 1,
    rows: table.views.length,
    columns,
    cells: (table.views.length + 1) * columns,
  });
}

function assertCampaignOrderWithinBudget(
  table: CampaignOrderTable,
  surface: Extract<ReportBudgetSurface, 'csv' | 'workbook'>,
): void {
  const columns = table.header.length;
  assertReportDimensionsWithinBudget(
    { tableCount: 1, rows: table.rows.length + 1, columns, cells: (table.rows.length + 1) * columns },
    surface,
  );
}

export function campaignOrderTableCsvText(table: CampaignOrderTable): string {
  assertCampaignOrderWithinBudget(table, 'csv');
  return [table.header, ...table.rows].map((row) => row.map(escapeCsvCell).join(',')).join('\n');
}

/** The CSV text of one campaign's orders, header row first. */
export function campaignOrderCsvText(orders: readonly SharedCampaignOrder[], campaignId: string): string {
  return campaignOrderTableCsvText(campaignOrderTable(orders, campaignId));
}

/** Column widths the workbook has always used: the widest cell plus two, capped at 50. */
function columnWidths(rows: readonly (readonly (string | number)[])[]): { wch: number }[] {
  return rows[0].map((_value, index) => {
    let maxLength = String(rows[0][index] ?? '').length;
    for (let row = 1; row < rows.length; row += 1) {
      maxLength = Math.max(maxLength, String(rows[row][index] ?? '').length);
    }
    return { wch: Math.min(maxLength + 2, 50) };
  });
}

export async function campaignOrderTableWorkbookBytes(table: CampaignOrderTable): Promise<ArrayBuffer> {
  assertCampaignOrderWithinBudget(table, 'workbook');
  // Imported only when a workbook is asked for, so the parser stays out of the
  // bundle of every page that never exports.
  const XLSX = await import('xlsx');
  const workbook = XLSX.utils.book_new();
  const sheet = XLSX.utils.aoa_to_sheet([table.header, ...table.rows]);
  sheet['!cols'] = columnWidths([table.header, ...table.rows]);
  XLSX.utils.book_append_sheet(workbook, sheet, table.sheetName);
  // SheetJS answers `type: 'array'` with an ArrayBuffer, which is what a `Blob` part
  // and the workbook reader both want.
  return XLSX.write(workbook, { type: 'array', bookType: 'xlsx' }) as ArrayBuffer;
}

/** The workbook bytes for one campaign's orders, sheet `Orders`. */
export async function campaignOrderWorkbookBytes(orders: readonly SharedCampaignOrder[], campaignId: string): Promise<ArrayBuffer> {
  return campaignOrderTableWorkbookBytes(campaignOrderTable(orders, campaignId));
}

export function downloadCampaignOrderTableCsv(table: CampaignOrderTable): void {
  const blob = new Blob([campaignOrderTableCsvText(table)], { type: 'text/csv;charset=utf-8;' });
  downloadBlob(blob, campaignOrderFileName(table.campaignId, 'csv'));
}

/** Hand the CSV to the browser as a download. */
export function downloadCampaignOrderCsv(orders: readonly SharedCampaignOrder[], campaignId: string): void {
  downloadCampaignOrderTableCsv(campaignOrderTable(orders, campaignId));
}

export async function downloadCampaignOrderTableWorkbook(table: CampaignOrderTable): Promise<void> {
  const bytes = await campaignOrderTableWorkbookBytes(table);
  const blob = new Blob([bytes], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
  downloadBlob(blob, campaignOrderFileName(table.campaignId, 'xlsx'));
}

/** Hand the workbook to the browser as a download. */
export async function downloadCampaignOrderWorkbook(orders: readonly SharedCampaignOrder[], campaignId: string): Promise<void> {
  await downloadCampaignOrderTableWorkbook(campaignOrderTable(orders, campaignId));
}

/** The screen's quantity cell: a dash for anything that is not a sold count. */
export function campaignOrderScreenQuantity(quantity: number): string | number {
  return quantity > 0 ? quantity : SHARED_CAMPAIGN_EXPORT_MANIFEST.screenZeroQuantity;
}

/** The screen's money cell. */
export function campaignOrderScreenTotal(totalDollars: number): string {
  return formatCurrency(totalDollars);
}
