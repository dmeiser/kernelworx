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

export function formatCentsDecimal(cents: number): string {
  const { sign, whole, frac } = splitCurrencyParts(cents);
  return `${sign}${whole}.${frac}`;
}

export function formatCents(cents: number): string {
  const { sign, whole, frac } = splitCurrencyParts(cents);
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return `${sign}$${grouped}.${frac}`;
}

export function formatPhone(phone?: string | null): string {
  if (!phone) return '';
  const digits = phone.replace(/\D/g, '');
  if (digits.length === 10) {
    return `(${digits.slice(0, 3)}) ${digits.slice(3, 6)}-${digits.slice(6)}`;
  }
  if (digits.length === 11) {
    const last10 = digits.slice(-10);
    return `(${last10.slice(0, 3)}) ${last10.slice(3, 6)}-${last10.slice(6)}`;
  }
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

const FORMULA_TRIGGER_RE = /^[=+\-@\t\r\n]/;
const CANONICAL_NEGATIVE_CURRENCY_RE = /^-\$[0-9,]+\.[0-9]{2}$/;

function isFormulaTrigger(text: string): boolean {
  const normalized = text.normalize('NFKC');
  if (CANONICAL_NEGATIVE_CURRENCY_RE.test(normalized)) return false;
  return FORMULA_TRIGGER_RE.test(normalized) || FORMULA_TRIGGER_RE.test(normalized.trimStart());
}

export function sanitizeReportValue(value: string | number): string | number {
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
  return `"${String(value).replace(/"/g, '""')}"`;
}

export function downloadBlob(blob: Blob, fileName: string): void {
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

export function withExtension(fileName: string, ext: string): string {
  return fileName.toLowerCase().endsWith(ext.toLowerCase()) ? fileName : `${fileName}${ext}`;
}

function autoSizeColumns(rows: Array<Array<string | number>>): Array<{ wch: number }> {
  const colCount = rows.reduce((max, row) => Math.max(max, row.length), 0);
  return Array.from({ length: colCount }, (_, idx) => {
    const maxLength = rows.reduce((max, row) => Math.max(max, String(row[idx] ?? '').length), 0);
    return { wch: Math.min(maxLength + 2, 50) };
  });
}

export function downloadAsCSV(orders: ReportOrder[], campaignId: string): void {
  const { rows } = prepareReportData(orders);
  const csv = rows.map((row) => row.map(escapeCsvCell).join(',')).join('\n');
  downloadBlob(new Blob([csv], { type: 'text/csv;charset=utf-8;' }), `campaign-${campaignId}.csv`);
}

export async function downloadAsXLSX(
  orders: ReportOrder[],
  campaignId: string,
  shouldWrite?: () => boolean,
): Promise<void> {
  // Dynamically import xlsx only when requested so it stays out of the initial bundle.
  const XLSX = await import('xlsx');
  if (shouldWrite && !shouldWrite()) return;

  const { rows } = prepareReportData(orders, true);

  const ws = XLSX.utils.aoa_to_sheet(rows);
  // The community xlsx build does not persist cell styles, so header styling is omitted.
  ws['!cols'] = autoSizeColumns(rows);

  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(wb, ws, 'Orders');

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

function cleanSheetBase(raw: string): string {
  const stripped = Array.from(raw)
    .filter((ch) => !'\\/?*[]:'.includes(ch))
    .join('')
    .replace(/^[\s']+|[\s']+$/g, '')
    .slice(0, 31)
    .replace(/[\s']+$/g, '');
  return stripped || 'Sheet';
}

function uniqueSheetName(raw: string, usedLowerNames: Set<string>): string {
  const base = cleanSheetBase(raw);
  let candidate = base;
  let suffix = 2;
  while (usedLowerNames.has(candidate.toLowerCase())) {
    const tag = ` (${suffix})`;
    candidate = `${base.slice(0, 31 - tag.length)}${tag}`;
    suffix += 1;
  }
  usedLowerNames.add(candidate.toLowerCase());
  return candidate;
}

export async function downloadTablesAsXLSX(
  tables: ReportTableModel[],
  fileName: string,
  shouldWrite?: () => boolean,
): Promise<void> {
  // Dynamically import xlsx only when requested so it stays out of the initial bundle.
  const XLSX = await import('xlsx');
  if (shouldWrite && !shouldWrite()) return;
  const wb = XLSX.utils.book_new();
  const usedLowerNames = new Set<string>();
  tables.forEach((table) => {
    const rows = tableToRows(table);
    const ws = XLSX.utils.aoa_to_sheet(rows);
    ws['!cols'] = autoSizeColumns(rows);
    const sheetName = uniqueSheetName(table.sheetName ?? table.title, usedLowerNames);
    XLSX.utils.book_append_sheet(wb, ws, sheetName);
  });
  XLSX.writeFile(wb, withExtension(fileName, '.xlsx'));
}
