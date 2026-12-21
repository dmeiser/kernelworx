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
import { LEGACY_CAMPAIGN_EXPORT_MANIFEST } from './legacyParityManifest';
import { downloadBlob, sanitizeReportValue } from './reportExport';
import {
  assertReportWithinBudget,
  type ReportBudgetSurface,
  type ReportDataset,
} from './reportModel';
import { keyedTotals, type LegacyAddress, type LegacyOrder } from './legacyReportLoader';
import { legacyDollars } from './legacyUnitSummary';

/** The sheet name the campaign workbook has always had. */
export const CAMPAIGN_ORDER_SHEET: string = LEGACY_CAMPAIGN_EXPORT_MANIFEST.sheetName;

/** The column labels before the product columns, as both surfaces print them. */
export const CAMPAIGN_ORDER_LEADING: readonly string[] = LEGACY_CAMPAIGN_EXPORT_MANIFEST.leadingColumns;

/** The campaign order labels for one surface's column list. */
function campaignOrderLabels(productNames: readonly string[]): string[] {
  return [...CAMPAIGN_ORDER_LEADING, ...productNames, ...LEGACY_CAMPAIGN_EXPORT_MANIFEST.trailingColumns];
}

/** The download name, from the campaign id as the URL carried it. */
export function campaignOrderFileName(campaignId: string, extension: 'csv' | 'xlsx'): string {
  return `${LEGACY_CAMPAIGN_EXPORT_MANIFEST.filePrefix}${campaignId}.${extension}`;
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
export function formatCampaignReportAddress(address?: LegacyAddress | null): string {
  if (!address) return '';
  const cityStateZip = [address.city, address.state, address.zipCode].filter(Boolean).join(' ');
  return [address.street, cityStateZip].filter(Boolean).join(', ');
}

/** The product columns: every name the campaign sold, sorted. */
export function campaignReportProductNames(orders: readonly LegacyOrder[]): string[] {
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
  address: LegacyAddress | null;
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
function quantitiesOf(order: LegacyOrder, productNames: readonly string[]): number[] {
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
      sanitizeReportValue(quantity === 0 ? LEGACY_CAMPAIGN_EXPORT_MANIFEST.workbookZeroQuantity : quantity),
    ),
    view.totalDollars,
  ];
}

/** Assemble one campaign's orders into the report's table. */
export function campaignOrderTable(orders: readonly LegacyOrder[], campaignId: string): CampaignOrderTable {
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
function rowViewOf(order: LegacyOrder, productNames: readonly string[]): CampaignOrderRowView {
  return {
    orderId: order.orderId,
    customerName: order.customerName,
    filePhone: formatCampaignReportPhone(order.customerPhone),
    screenPhone: order.customerPhone
      ? formatPhoneNumber(order.customerPhone)
      : LEGACY_CAMPAIGN_EXPORT_MANIFEST.screenEmptyPhone,
    address: order.customerAddress,
    fileAddress: formatCampaignReportAddress(order.customerAddress),
    quantities: quantitiesOf(order, productNames),
    totalDollars: legacyDollars(order.totalCents),
  };
}

/** Every cell is quoted, and an embedded quote is doubled — as the file always was. */
function escapeCsvCell(value: string | number): string {
  return `"${String(value).replace(/"/g, '""')}"`;
}

function assertCampaignOrderWithinBudget(
  table: CampaignOrderTable,
  campaignId: string,
  surface: Extract<ReportBudgetSurface, 'csv' | 'workbook'>,
): void {
  const columns = table.screenHeader.map((label, index) => ({
    key: `col${String(index)}`,
    label,
    kind: 'text' as const,
  }));
  const subject: ReportDataset = {
    header: {
      report: 'campaign-orders',
      scope: { campaignId },
      filters: [],
      generatedAt: '1970-01-01T00:00:00.000Z',
      sourceVersions: {},
    },
    tables: [
      {
        caption: '',
        table: {
          columns,
          rows: table.rows.map((row) => Object.fromEntries(row.map((cell, index) => [`col${String(index)}`, cell]))),
          totals: [],
        },
      },
    ],
  };
  assertReportWithinBudget(subject, surface);
}

/** The CSV text of one campaign's orders, header row first. */
export function campaignOrderCsvText(orders: readonly LegacyOrder[], campaignId: string): string {
  const table = campaignOrderTable(orders, campaignId);
  assertCampaignOrderWithinBudget(table, campaignId, 'csv');
  return [table.header, ...table.rows].map((row) => row.map(escapeCsvCell).join(',')).join('\n');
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

/** The workbook bytes for one campaign's orders, sheet `Orders`. */
export async function campaignOrderWorkbookBytes(orders: readonly LegacyOrder[], campaignId: string): Promise<ArrayBuffer> {
  const table = campaignOrderTable(orders, campaignId);
  assertCampaignOrderWithinBudget(table, campaignId, 'workbook');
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

/** Hand the CSV to the browser as a download. */
export function downloadCampaignOrderCsv(orders: readonly LegacyOrder[], campaignId: string): void {
  const blob = new Blob([campaignOrderCsvText(orders, campaignId)], { type: 'text/csv;charset=utf-8;' });
  downloadBlob(blob, campaignOrderFileName(campaignId, 'csv'));
}

/** Hand the workbook to the browser as a download. */
export async function downloadCampaignOrderWorkbook(orders: readonly LegacyOrder[], campaignId: string): Promise<void> {
  const bytes = await campaignOrderWorkbookBytes(orders, campaignId);
  const blob = new Blob([bytes], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
  downloadBlob(blob, campaignOrderFileName(campaignId, 'xlsx'));
}

/** The screen's quantity cell: a dash for anything that is not a sold count. */
export function campaignOrderScreenQuantity(quantity: number): string | number {
  return quantity > 0 ? quantity : LEGACY_CAMPAIGN_EXPORT_MANIFEST.screenZeroQuantity;
}

/** The screen's money cell. */
export function campaignOrderScreenTotal(totalDollars: number): string {
  return formatCurrency(totalDollars);
}
