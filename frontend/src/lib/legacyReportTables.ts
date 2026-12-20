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

export type LegacyCell = string | number;

export type LegacyReportSurface = 'screen' | 'workbook';

export interface LegacyReportTable {
  sheetName: string;
  fileName: string;
  workbookHeader: LegacyCell[];
  screenHeader: LegacyCell[];
  rows: LegacyCell[][];
  totalsRow: LegacyCell[];
  quantityColumns: readonly number[];
}

export interface LegacyRenderedTable {
  sheetName: string;
  fileName: string;
  header: LegacyCell[];
  rows: LegacyCell[][];
  totalsRow: LegacyCell[];
}

const ORDER_DETAILS_LEADING = ['Scout', 'Customer'];

export const LEGACY_SELLER_SHEET = 'Seller Report';
export const LEGACY_ORDER_SHEET = 'Order Details';

export function legacyReportFileName(summary: LegacyUnitSummary, suffix: string): string {
  return `${summary.unitType}_${summary.unitNumber}_${summary.campaignName}_${summary.campaignYear}_${suffix}.xlsx`;
}

const ZERO_QUANTITY: Record<LegacyReportSurface, LegacyCell> = { workbook: '', screen: '-' };

function isUnsoldQuantity(cell: LegacyCell, surface: LegacyReportSurface): boolean {
  if (typeof cell !== 'number') return false;
  return surface === 'screen' ? cell <= 0 : cell === 0;
}

export function legacyRenderedTable(table: LegacyReportTable, surface: LegacyReportSurface): LegacyRenderedTable {
  const header = surface === 'workbook' ? table.workbookHeader : table.screenHeader;
  const line = (cells: LegacyCell[]): LegacyCell[] =>
    cells.map((cell, column) => cellForSurface(cell, surface, table.quantityColumns.includes(column)));
  return {
    sheetName: table.sheetName,
    fileName: table.fileName,
    header: line(header),
    rows: table.rows.map(line),
    totalsRow: table.totalsRow.map((cell) => cellForSurface(cell, surface, false)),
  };
}

function cellForSurface(cell: LegacyCell, surface: LegacyReportSurface, isQuantity: boolean): LegacyCell {
  if (isQuantity && isUnsoldQuantity(cell, surface)) return ZERO_QUANTITY[surface];
  return surface === 'workbook' && typeof cell === 'string' ? String(sanitizeReportValue(cell)) : cell;
}

export function legacySellerReportTable(summary: LegacyUnitSummary): LegacyReportTable {
  const productNames = legacyProductNames(summary);
  const labels = (first: string): LegacyCell[] => [first, ...productNames, 'Total Items', 'Total Sales'];
  const rows = summary.sellers.map((seller) => sellerReportRow(seller, productNames));
  return {
    sheetName: LEGACY_SELLER_SHEET,
    fileName: legacyReportFileName(summary, 'Seller_Report'),
    workbookHeader: labels('Scout Name'),
    screenHeader: labels('Scout'),
    rows,
    totalsRow: sellerTotalsRow(summary, productNames),
    quantityColumns: [],
  };
}

function sellerReportRow(seller: LegacyUnitSummary['sellers'][number], productNames: readonly string[]): LegacyCell[] {
  const { totals, totalItems } = sellerProductTotals(seller, productNames);
  return [
    seller.sellerName,
    ...productNames.map((name) => totals[name]),
    totalItems,
    legacyDollars(seller.totalSalesCents),
  ];
}

function sellerTotalsRow(summary: LegacyUnitSummary, productNames: readonly string[]): LegacyCell[] {
  const { totals, totalItems } = grandProductTotals(summary, productNames);
  return ['Total', ...productNames.map((name) => totals[name]), totalItems, legacyDollars(summary.totalSalesCents)];
}

export interface LegacyOrderRowView {
  orderId: string;
  profileId: string;
  sellerName: string;
  customerName: string;
  orderDate: string;
  totalCents: number;
  quantities: Record<string, number>;
}

export interface LegacyOrderRowFilter {
  profileId?: string;
  productName?: string;
}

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

function orderHasProduct(lineItems: readonly { productName: string }[], productName: string | undefined): boolean {
  if (productName === undefined) return true;
  return lineItems.some((line) => line.productName === productName);
}

function quantitiesOf(lineItems: readonly { productName: string; quantity: number }[]): Record<string, number> {
  const quantities = keyedTotals([]);
  for (const line of lineItems) quantities[line.productName] = (quantities[line.productName] ?? 0) + line.quantity;
  return quantities;
}

export function legacyOrderDetailsTable(
  summary: LegacyUnitSummary,
  filter: LegacyOrderRowFilter = {},
): LegacyReportTable {
  const productNames = legacyProductNames(summary);
  const rows = legacyOrderRows(summary, filter);
  const labels: LegacyCell[] = [...ORDER_DETAILS_LEADING, ...productNames, 'Total'];
  return {
    sheetName: LEGACY_ORDER_SHEET,
    fileName: legacyReportFileName(summary, 'Order_Details'),
    workbookHeader: labels,
    screenHeader: labels,
    rows: rows.map((row) => orderDetailsRow(row, productNames)),
    totalsRow: orderDetailsTotals(rows, productNames),
    quantityColumns: productNames.map((_name, index) => ORDER_DETAILS_LEADING.length + index),
  };
}

function orderDetailsRow(row: LegacyOrderRowView, productNames: readonly string[]): LegacyCell[] {
  return [
    row.sellerName,
    row.customerName,
    ...productNames.map((name) => row.quantities[name] ?? 0),
    legacyDollars(row.totalCents),
  ];
}

function orderDetailsTotals(rows: readonly LegacyOrderRowView[], productNames: readonly string[]): LegacyCell[] {
  const totals = keyedTotals(productNames);
  let salesCents = 0;
  for (const row of rows) {
    salesCents += row.totalCents;
    for (const [name, quantity] of Object.entries(row.quantities)) {
      totals[name] += quantity;
    }
  }
  return ['Total', '', ...productNames.map((name) => totals[name]), legacyDollars(salesCents)];
}

export function legacyOrderTableItemCount(summary: LegacyUnitSummary): number {
  return summary.sellers.reduce((sum, seller) => sum + sellerItemCount(seller), 0);
}

export async function writeLegacyWorkbook(facts: LegacyReportTable): Promise<Uint8Array> {
  const table = legacyRenderedTable(facts, 'workbook');
  const XLSX = await import('xlsx');
  const workbook = XLSX.utils.book_new();
  const sheet = XLSX.utils.aoa_to_sheet([table.header, ...table.rows, table.totalsRow]);
  XLSX.utils.book_append_sheet(workbook, sheet, table.sheetName);
  return new Uint8Array(XLSX.write(workbook, { type: 'array', bookType: 'xlsx' }));
}
