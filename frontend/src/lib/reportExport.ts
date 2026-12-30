/**
 * Report export utilities for generating CSV/XLSX files from order data
 */

import type { ReportAddress, ReportCell, ReportOrder, ReportTableModel } from '../types/reports';

export type { ReportOrder } from '../types/reports';

function splitCurrencyParts(cents: number): { sign: string; whole: string; frac: string } {
  const rounded = Math.round(cents);
  const sign = rounded < 0 ? '-' : '';
  const abs = Math.abs(rounded);
  const rem = abs % 100;
  return {
    sign,
    whole: String((abs - rem) / 100),
    frac: String(rem).padStart(2, '0'),
  };
}

/**
 * Formats integer cents as a fixed two-decimal string without floating-point division.
 */
export function formatCentsDecimal(cents: number): string {
  const { sign, whole, frac } = splitCurrencyParts(cents);
  return `${sign}${whole}.${frac}`;
}

/**
 * Formats integer cents as a USD currency string without floating-point division.
 */
export function formatCents(cents: number): string {
  const { sign, whole, frac } = splitCurrencyParts(cents);
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return `${sign}$${grouped}.${frac}`;
}

export function formatPhone(phone?: string | null): string {
  if (!phone) return '';
  // Remove all non-digit characters
  const digits = phone.replace(/\D/g, '');
  // Format as (XXX) XXX-XXXX for 10 digits (US format)
  if (digits.length === 10) {
    return `(${digits.slice(0, 3)}) ${digits.slice(3, 6)}-${digits.slice(6)}`;
  }
  // Format as (XXX) XXX-XXXX for 11 digits (with 1 country code, just use last 10)
  if (digits.length === 11) {
    const last10 = digits.slice(-10);
    return `(${last10.slice(0, 3)}) ${last10.slice(3, 6)}-${last10.slice(6)}`;
  }
  // Return original if can't format standardly
  return phone;
}

function formatAddress(address?: ReportAddress | null): string {
  if (!address) return '';
  const cityStateZip = [address.city, address.state, address.zipCode].filter(Boolean).join(' ');
  return [address.street, cityStateZip].filter(Boolean).join(', ');
}

function getUniqueProducts(orders: ReportOrder[]): string[] {
  return Array.from(new Set(orders.flatMap((order) => order.lineItems.map((item) => item.productName)))).sort();
}

// Characters that spreadsheet applications interpret as formula triggers.
const FORMULA_TRIGGER_RE = /^[=+\-@\t\r\n]/;

function isFormulaTrigger(text: string): boolean {
  const normalized = text.normalize('NFKC');
  return FORMULA_TRIGGER_RE.test(normalized) || FORMULA_TRIGGER_RE.test(normalized.trimStart());
}

export function sanitizeReportValue(value: string | number): string | number {
  // Force text treatment for cells that would otherwise be interpreted as formulas.
  if (typeof value === 'string' && isFormulaTrigger(value)) {
    return `'${value}`;
  }
  return value;
}

function buildProductQuantityMap(order: ReportOrder): Map<string, number> {
  const quantities = new Map<string, number>();
  for (const item of order.lineItems) {
    quantities.set(item.productName, (quantities.get(item.productName) ?? 0) + item.quantity);
  }
  return quantities;
}

function formatOrderTotal(order: ReportOrder, numeric: boolean): string | number {
  const cents =
    typeof order.totalAmountCents === 'number' ? order.totalAmountCents : Math.round((order.totalAmount ?? 0) * 100);
  const formatted = formatCentsDecimal(cents);
  return numeric ? Number(formatted) : formatted;
}

function prepareReportData(orders: ReportOrder[], numericTotals = false) {
  const allProducts = getUniqueProducts(orders);
  const headers: (string | number)[] = ['Name', 'Phone', 'Address', ...allProducts, 'Total'].map(sanitizeReportValue);

  const rows = [
    headers,
    ...orders.map((order) => {
      const quantities = buildProductQuantityMap(order);
      const productCounts = allProducts.map((product) => quantities.get(product) || '');

      return [
        sanitizeReportValue(order.customerName),
        sanitizeReportValue(formatPhone(order.customerPhone ?? undefined)),
        sanitizeReportValue(formatAddress(order.customerAddress)),
        ...productCounts.map(sanitizeReportValue),
        formatOrderTotal(order, numericTotals),
      ];
    }),
  ];

  return { headers, rows, allProducts };
}

function escapeCsvCell(value: string | number): string {
  const str = String(value);
  // Escape embedded double-quotes by doubling them, then wrap the whole cell in quotes.
  return `"${str.replace(/"/g, '""')}"`;
}

function downloadBlob(blob: Blob, fileName: string): void {
  const link = document.createElement('a');
  const url = URL.createObjectURL(blob);

  link.setAttribute('href', url);
  link.setAttribute('download', fileName);
  link.hidden = true;

  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}

function withExtension(fileName: string, ext: string): string {
  return fileName.toLowerCase().endsWith(ext) ? fileName : `${fileName}${ext}`;
}

export function downloadAsCSV(orders: ReportOrder[], campaignId: string): void {
  const { rows } = prepareReportData(orders);
  const csv = rows.map((row) => row.map(escapeCsvCell).join(',')).join('\n');
  downloadBlob(new Blob([csv], { type: 'text/csv;charset=utf-8;' }), `campaign-${campaignId}.csv`);
}

export async function downloadAsXLSX(orders: ReportOrder[], campaignId: string): Promise<void> {
  const { rows } = prepareReportData(orders, true);

  // Dynamically import xlsx only when XLSX export is requested so it is not
  // pulled into the main application bundle.
  const XLSX = await import('xlsx');

  // Create workbook
  const ws = XLSX.utils.aoa_to_sheet(rows);

  // Note: the community build of xlsx does not persist cell styles, so header styling is omitted.

  // Auto-size columns
  const colWidths = rows[0].map((_value: string | number, idx: number) => {
    let maxLength = String(rows[0][idx] || '').length;
    for (let i = 1; i < rows.length; i++) {
      const cellValue = String(rows[i][idx] || '');
      maxLength = Math.max(maxLength, cellValue.length);
    }
    return { wch: Math.min(maxLength + 2, 50) };
  });
  ws['!cols'] = colWidths;

  // Create workbook and add sheet
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(wb, ws, 'Orders');

  // Download
  XLSX.writeFile(wb, `campaign-${campaignId}.xlsx`);
}

function sanitizeCell(cell: ReportCell): string | number {
  return sanitizeReportValue(cell ?? '');
}

function tableToRows(table: ReportTableModel): Array<Array<string | number>> {
  const rows: Array<Array<string | number>> = [
    table.headers.map(sanitizeCell),
    ...table.rows.map((row) => row.map(sanitizeCell)),
  ];
  if (table.footer) rows.push(table.footer.map(sanitizeCell));
  return rows;
}

export function buildCsvFromTable(table: ReportTableModel): string {
  return tableToRows(table)
    .map((row) => row.map(escapeCsvCell).join(','))
    .join('\n');
}

export function downloadTableAsCSV(table: ReportTableModel): void {
  const csv = buildCsvFromTable(table);
  downloadBlob(new Blob([csv], { type: 'text/csv;charset=utf-8;' }), withExtension(table.fileName, '.csv'));
}

export function downloadTablesAsCSV(tables: ReportTableModel[], fileName: string): void {
  const csv = tables.map((table) => buildCsvFromTable(table)).join('\n\n');
  downloadBlob(new Blob([csv], { type: 'text/csv;charset=utf-8;' }), withExtension(fileName, '.csv'));
}

function safeSheetName(raw: string): string {
  const cleaned = Array.from(raw)
    .filter((ch) => !'\\/?*[]:'.includes(ch))
    .join('')
    .trim()
    .slice(0, 31);
  return cleaned || 'Sheet';
}

export async function downloadTableAsXLSX(tables: ReportTableModel[], fileName: string): Promise<void> {
  const XLSX = await import('xlsx');
  const wb = XLSX.utils.book_new();
  tables.forEach((table) => {
    const ws = XLSX.utils.aoa_to_sheet(tableToRows(table));
    XLSX.utils.book_append_sheet(wb, ws, safeSheetName(table.sheetName ?? table.title));
  });
  XLSX.writeFile(wb, withExtension(fileName, '.xlsx'));
}
