import { formatCurrency, formatPhoneNumber } from './api-utils';
import { SHARED_CAMPAIGN_EXPORT_MANIFEST } from './sharedCampaignReportManifest';
import { downloadBlob, quoteCsvCell, sanitizeReportValue, xlsxBlob, xlsxColumnWidths } from './reportExport';
import { writeXlsxWorkbook } from './reportXlsx';
import {
  assertReportDimensionsWithinBudget,
  measureReportDimensions,
  type ReportBudgetResult,
  type ReportBudgetSurface,
} from './reportModel';
import { keyedTotals, type SharedCampaignAddress, type SharedCampaignOrder } from './sharedCampaignReportLoader';
import { sharedCampaignDollars } from './sharedCampaignUnitSummary';

export const CAMPAIGN_ORDER_SHEET: string = SHARED_CAMPAIGN_EXPORT_MANIFEST.sheetName;

export const CAMPAIGN_ORDER_LEADING: readonly string[] = SHARED_CAMPAIGN_EXPORT_MANIFEST.leadingColumns;

function campaignOrderLabels(productNames: readonly string[]): string[] {
  return [...CAMPAIGN_ORDER_LEADING, ...productNames, ...SHARED_CAMPAIGN_EXPORT_MANIFEST.trailingColumns];
}

export function campaignOrderFileName(campaignId: string, extension: 'csv' | 'xlsx'): string {
  return `${SHARED_CAMPAIGN_EXPORT_MANIFEST.filePrefix}${campaignId}.${extension}`;
}

export function formatCampaignReportPhone(phone?: string | null): string {
  if (!phone) return '';
  const digits = phone.replace(/\D/g, '');
  const ten = digits.length === 11 ? digits.slice(-10) : digits;
  if (ten.length !== 10) return phone;
  return `(${ten.slice(0, 3)}) ${ten.slice(3, 6)}-${ten.slice(6)}`;
}

export function formatCampaignReportAddress(address?: SharedCampaignAddress | null): string {
  if (!address) return '';
  const cityStateZip = [address.city, address.state, address.zipCode].filter(Boolean).join(' ');
  return [address.street, cityStateZip].filter(Boolean).join(', ');
}

export function campaignReportProductNames(orders: readonly SharedCampaignOrder[]): string[] {
  const names = new Set<string>();
  for (const order of orders) {
    for (const line of order.lineItems) names.add(line.productName);
  }
  return [...names].sort();
}

export interface CampaignOrderRowView {
  orderId: string;
  customerName: string;
  filePhone: string;
  screenPhone: string;
  address: SharedCampaignAddress | null;
  fileAddress: string;
  quantities: number[];
  totalDollars: number;
}

export interface CampaignOrderTable {
  campaignId: string;
  sheetName: string;
  productNames: string[];
  header: (string | number)[];
  screenHeader: string[];
  rows: (string | number)[][];
  views: CampaignOrderRowView[];
}

function quantitiesOf(order: SharedCampaignOrder, productNames: readonly string[]): number[] {
  const totals = keyedTotals(productNames);
  for (const line of order.lineItems) totals[line.productName] = (totals[line.productName] ?? 0) + line.quantity;
  return productNames.map((name) => totals[name]);
}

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
  return [table.header, ...table.rows].map((row) => row.map(quoteCsvCell).join(',')).join('\n');
}

export function campaignOrderCsvText(orders: readonly SharedCampaignOrder[], campaignId: string): string {
  return campaignOrderTableCsvText(campaignOrderTable(orders, campaignId));
}

export async function campaignOrderTableWorkbookBytes(table: CampaignOrderTable): Promise<ArrayBuffer> {
  assertCampaignOrderWithinBudget(table, 'workbook');
  const rows = [table.header, ...table.rows];
  return await writeXlsxWorkbook([{ name: table.sheetName, rows, columnWidths: xlsxColumnWidths(rows) }]);
}

export async function campaignOrderWorkbookBytes(orders: readonly SharedCampaignOrder[], campaignId: string): Promise<ArrayBuffer> {
  return campaignOrderTableWorkbookBytes(campaignOrderTable(orders, campaignId));
}

export function downloadCampaignOrderTableCsv(table: CampaignOrderTable): void {
  const blob = new Blob([campaignOrderTableCsvText(table)], { type: 'text/csv;charset=utf-8;' });
  downloadBlob(blob, campaignOrderFileName(table.campaignId, 'csv'));
}

export function downloadCampaignOrderCsv(orders: readonly SharedCampaignOrder[], campaignId: string): void {
  downloadCampaignOrderTableCsv(campaignOrderTable(orders, campaignId));
}

export async function downloadCampaignOrderTableWorkbook(table: CampaignOrderTable): Promise<void> {
  const bytes = await campaignOrderTableWorkbookBytes(table);
  downloadBlob(xlsxBlob(bytes), campaignOrderFileName(table.campaignId, 'xlsx'));
}

export async function downloadCampaignOrderWorkbook(orders: readonly SharedCampaignOrder[], campaignId: string): Promise<void> {
  await downloadCampaignOrderTableWorkbook(campaignOrderTable(orders, campaignId));
}

export function campaignOrderScreenQuantity(quantity: number): string | number {
  return quantity > 0 ? quantity : SHARED_CAMPAIGN_EXPORT_MANIFEST.screenZeroQuantity;
}

export function campaignOrderScreenTotal(totalDollars: number): string {
  return formatCurrency(totalDollars);
}
