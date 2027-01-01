/**
 * Report export utilities for generating CSV/XLSX files from order data.
 *
 * Order money is integer cents (`totalAmountCents`); the exported Total cell
 * renders through `formatCents` so the spreadsheet shows the same dollar
 * amount as the app.
 */

import type { GqlOrder, GqlAddress } from '../types';
import { formatCents } from './money';

/** Minimal order shape needed for report export (structurally satisfied by GqlOrder). */
type ReportOrder = Pick<GqlOrder, 'customerName' | 'customerPhone' | 'customerAddress' | 'lineItems' | 'totalAmountCents'>;

function formatPhone(phone?: string): string {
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

function formatAddress(address?: GqlAddress | null): string {
  if (!address) return '';
  const cityStateZip = [address.city, address.state, address.zipCode].filter(Boolean).join(' ');
  return [address.street, cityStateZip].filter(Boolean).join(', ');
}

function getUniqueProducts(orders: ReportOrder[]): string[] {
  return Array.from(new Set(orders.flatMap((order) => order.lineItems.map((item) => item.productName)))).sort();
}

// Characters that spreadsheet applications interpret as formula triggers:
// ASCII `=`, `+`, `-`, `@`, and the tab/CR/LF control characters, plus the
// fullwidth Unicode look-alike characters `＝` (U+FF1D), `＋` (U+FF0B), `－` (U+FF0D),
// and `＠` (U+FF20) — Excel and LibreOffice treat those as formula triggers
// too, so no cell may start with one of those characters unescaped.
const FORMULA_TRIGGER_RE = /^[=+\-@\t\r\n\uFF1D\uFF0B\uFF0D\uFF20]/;

export function sanitizeReportValue(value: string | number): string | number {
  // Force text treatment for cells that would otherwise be interpreted as formulas.
  if (typeof value === 'string' && FORMULA_TRIGGER_RE.test(value)) {
    return `'${value}`;
  }
  return value;
}

/**
 * The Orders sheet of a report workbook: one row per order and one column
 * per unique product (sorted alphabetically), with the exact Name / Phone /
 * Address / ...products / Total columns the CSV and single-sheet XLSX
 * exports use. Cells are returned RAW on purpose — {@link
 * downloadWorkbookXlsx} runs every header and cell through {@link
 * sanitizeReportValue} exactly once, and a value already carrying the
 * formula-neutralizing leading apostrophe never matches
 * `FORMULA_TRIGGER_RE`, so neutralization can never double-escape.
 */
export function buildOrdersWorkbookSheet(orders: ReportOrder[]): WorkbookSheetInput {
  const allProducts = getUniqueProducts(orders);
  const headers = ['Name', 'Phone', 'Address', ...allProducts, 'Total'];

  const rows = orders.map((order) => {
    // A Map (not a plain object) so a product literally named "toString",
    // "constructor", or "valueOf" can never read an Object.prototype member.
    const quantities = order.lineItems.reduce((acc, item) => {
      acc.set(item.productName, (acc.get(item.productName) ?? 0) + item.quantity);
      return acc;
    }, new Map<string, number>());

    const productCounts = allProducts.map((product) => quantities.get(product) ?? '');

    return [
      order.customerName,
      formatPhone(order.customerPhone ?? undefined),
      formatAddress(order.customerAddress),
      ...productCounts,
      formatCents(order.totalAmountCents),
    ];
  });

  return { name: 'Orders', headers, rows };
}

function prepareReportData(orders: ReportOrder[]) {
  const sheet = buildOrdersWorkbookSheet(orders);
  const headerRow: (string | number)[] = sheet.headers.map(sanitizeReportValue);
  const rows = [headerRow, ...sheet.rows.map((row) => row.map(sanitizeReportValue))];
  return { rows };
}

/**
 * Escapes one cell for CSV: embedded double-quotes are doubled (the CSV
 * escape) and the whole cell is wrapped in double-quotes so commas, quotes,
 * and newlines inside the value cannot split the cell.
 *
 * Formula-trigger neutralization is NOT done here — callers that feed
 * untrusted text in go through {@link buildCsvContent} (or
 * {@link sanitizeReportValue} first), which prefixes a leading apostrophe to
 * any cell that would otherwise be read as a formula.
 */
export function escapeCsvCell(value: string | number): string {
  const str = String(value);
  // Escape embedded double-quotes by doubling them, then wrap the whole cell in quotes.
  return `"${str.replace(/"/g, '""')}"`;
}

/**
 * Builds complete CSV text from a header row and data rows. Every header and
 * every cell is passed through {@link sanitizeReportValue} (formula-trigger
 * neutralization) before {@link escapeCsvCell} wraps it, so the exported file
 * cannot carry a live spreadsheet formula. Rows are joined with `\n` and the
 * document carries no trailing newline, matching {@link downloadAsCSV}.
 */
export function buildCsvContent(headers: string[], rows: (string | number)[][]): string {
  const sanitizedHeaders = headers.map(sanitizeReportValue);
  const sanitizedRows = rows.map((row) => row.map(sanitizeReportValue));
  const allRows = [sanitizedHeaders, ...sanitizedRows];
  return allRows.map((row) => row.map(escapeCsvCell).join(',')).join('\n');
}

/** Triggers the browser's file-download flow for one blob-backed document. */
function triggerBrowserDownload(content: string, filename: string, contentType: string): void {
  const blob = new Blob([content], { type: contentType });
  const link = document.createElement('a');
  const url = URL.createObjectURL(blob);

  link.setAttribute('href', url);
  link.setAttribute('download', filename);
  link.style.visibility = 'hidden';

  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}

const CSV_CONTENT_TYPE = 'text/csv;charset=utf-8;';

/**
 * Downloads a header/rows table as a CSV file named `filename`. Cells are
 * sanitized and escaped exactly like {@link buildCsvContent}; the download
 * mechanics match {@link downloadAsCSV}.
 */
export function downloadTableCsv(headers: string[], rows: (string | number)[][], filename: string): void {
  triggerBrowserDownload(buildCsvContent(headers, rows), filename, CSV_CONTENT_TYPE);
}

// Excel rejects these characters in sheet names, and caps sheet names at 31
// characters; the community build of xlsx throws on either violation.
const INVALID_SHEET_NAME_CHARS_RE = /[:\\/?*[\]]/g;
const EDGE_APOSTROPHES_RE = /^'+|'+$/g;
const MAX_SHEET_NAME_LENGTH = 31;
const FALLBACK_SHEET_NAME = 'Sheet1';

/**
 * Makes one sheet name Excel-safe: strips `: \ / ? * [ ]` (Excel's invalid
 * sheet-name characters) and leading/trailing apostrophes, clamps the result
 * to Excel's 31-character cap, and falls back to `Sheet1` when nothing usable
 * is left.
 */
function sanitizeSheetName(name: string): string {
  const cleaned = name.replace(INVALID_SHEET_NAME_CHARS_RE, '').replace(EDGE_APOSTROPHES_RE, '');
  const clamped = cleaned.slice(0, MAX_SHEET_NAME_LENGTH);
  return clamped === '' ? FALLBACK_SHEET_NAME : clamped;
}

/**
 * Picks an unused sheet name for `base`, suffixing ` (2)`, ` (3)`, ... while
 * keeping the whole name within Excel's 31-character cap and never colliding
 * with any previously assigned name.
 */
function uniqueSheetName(base: string, usedNames: Set<string>): string {
  let candidate = base;
  let suffixNumber = 2;
  while (usedNames.has(candidate)) {
    const suffix = ` (${suffixNumber})`;
    candidate = `${base.slice(0, MAX_SHEET_NAME_LENGTH - suffix.length)}${suffix}`;
    suffixNumber += 1;
  }
  usedNames.add(candidate);
  return candidate;
}

/** One sheet of a workbook export: its name, header row, and data rows. */
export interface WorkbookSheetInput {
  name: string;
  headers: string[];
  rows: (string | number)[][];
}

/**
 * Downloads every sheet as one XLSX workbook named `filename`. `xlsx` is
 * dynamically imported (awaited) so it stays out of the main application
 * bundle; every header and cell is passed through
 * {@link sanitizeReportValue}, and every sheet name is made Excel-safe by
 * {@link sanitizeSheetName} and deduplicated with a numeric suffix so Excel
 * never rejects a workbook for duplicate sheet names.
 */
export async function downloadWorkbookXlsx(sheets: WorkbookSheetInput[], filename: string): Promise<void> {
  const XLSX = await import('xlsx');
  const workbook = XLSX.utils.book_new();
  const usedSheetNames = new Set<string>();

  for (const sheet of sheets) {
    const aoa = [sheet.headers.map(sanitizeReportValue), ...sheet.rows.map((row) => row.map(sanitizeReportValue))];
    const worksheet = XLSX.utils.aoa_to_sheet(aoa);
    const sheetName = uniqueSheetName(sanitizeSheetName(sheet.name), usedSheetNames);
    XLSX.utils.book_append_sheet(workbook, worksheet, sheetName);
  }

  XLSX.writeFile(workbook, filename);
}

export function downloadAsCSV(orders: ReportOrder[], campaignId: string): void {
  const { rows } = prepareReportData(orders);

  // Convert to CSV
  const csv = rows.map((row) => row.map(escapeCsvCell).join(',')).join('\n');

  // Create blob and download
  triggerBrowserDownload(csv, `campaign-${campaignId}.csv`, CSV_CONTENT_TYPE);
}

export async function downloadAsXLSX(orders: ReportOrder[], campaignId: string): Promise<void> {
  const { rows } = prepareReportData(orders);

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
