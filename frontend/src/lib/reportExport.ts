/**
 * The shared primitives under the browser report writers.
 *
 * The campaign Orders CSV/XLSX writers moved to `campaignOrderReport`, where the
 * dataset they render is the one the shared loader produced (§8.2.4). What stays here
 * is what more than one writer needs: the formula guard every text cell passes
 * through, and the one download seam that hands bytes to the browser and revokes the
 * object URL.
 */

// Characters that spreadsheet applications interpret as formula triggers (including NFKC equivalents and leading whitespace).
const FORMULA_TRIGGER_RE = /^(?:[\t\r\n]|\s*[=+\-@\u2212])/;

const MAX_XLSX_COLUMN_WIDTH = 50;

const HTML_ESCAPES: Readonly<Record<string, string>> = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
};

export const XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

export function xlsxBlob(bytes: ArrayBuffer | Uint8Array<ArrayBuffer>): Blob {
  return new Blob([bytes], { type: XLSX_MIME });
}

export function quoteCsvCell(value: string | number): string {
  return `"${String(value).replace(/"/g, '""')}"`;
}

export function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (character) => HTML_ESCAPES[character] ?? character);
}

function widenColumnWidths(widths: { wch: number }[], row: readonly (string | number)[]): void {
  for (let index = 0; index < widths.length; index += 1) {
    const text = String(row[index] ?? '');
    widths[index].wch = Math.min(Math.max(widths[index].wch, text.length + 2), MAX_XLSX_COLUMN_WIDTH);
  }
}

export function xlsxColumnWidths(rows: readonly (readonly (string | number)[])[], minWidth = 0): { wch: number }[] {
  if (rows.length === 0) return [];
  const width = rows.reduce((widest, row) => Math.max(widest, row.length), 0);
  const widths: { wch: number }[] = Array.from({ length: width }, () => ({ wch: minWidth }));
  for (const row of rows) widenColumnWidths(widths, row);
  return widths;
}

export function sanitizeReportValue(value: string | number): string | number {
  // Force text treatment for cells that would otherwise be interpreted as formulas.
  if (typeof value === 'string' && FORMULA_TRIGGER_RE.test(value.normalize('NFKC'))) {
    return `'${value}`;
  }
  return value;
}

/**
 * Hands bytes to the browser as a named download and revokes the object URL.
 *
 * The revoke runs in `finally`, and the anchor is removed with it: a click that
 * throws — a blocked download, a detached document — would otherwise leave the
 * whole file addressable by a blob URL for the rest of the tab's life. The shared
 * report writers (`reportCsv`, `reportXlsx`, `reportIcs`) and the campaign Orders
 * writers (`campaignOrderReport`) all route their download through here, so revoke
 * timing has one answer.
 */
export function downloadBlob(blob: Blob, fileName: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = fileName;
  try {
    document.body.append(anchor);
    anchor.click();
  } finally {
    anchor.remove();
    URL.revokeObjectURL(url);
  }
}
