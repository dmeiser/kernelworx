/**
 * The shared report model every assembler writes into (checklist §7.2.1,
 * BROWSER_REPORTING_ARCHITECTURE §3 "`Report assembler`" and §5).
 *
 * Five renderers will read one assembled result — the screen, the CSV and XLSX
 * writers, the printable document, and the ICS writer — and a total that differs
 * between them is the failure this module exists to prevent. So the contract is
 * stated once here:
 *
 * - a report is a header (scope, filters in force, generation time, the source
 *   versions it was assembled from, and for a historical report the one
 *   finalization) over a table (columns, rows, totals);
 * - every money figure is whole cents, and assembly refuses a figure that is
 *   not, so a float introduced upstream fails here instead of rounding silently
 *   on screen;
 * - a column carries its kind, and one formatting function turns a cell into the
 *   text every surface shows, while the spreadsheet surface takes the same value
 *   as a number. Screen, CSV, XLSX and print therefore cannot drift: there is
 *   one total object and one cell formatter behind all four;
 * - filtering and stable sorting are the only operations on a row set the model
 *   offers, so the order a report prints is the order its rows were found in,
 *   with ties broken by the identity the caller names.
 *
 * Assemblers (§7.2.2–§7.2.6) are pure functions from validated raw facts to this
 * shape. Nothing here fetches, prints, or downloads: the writers (§7.3) and the
 * screens (§7.4) are its only consumers.
 */

import { centsLabel } from './finalization';
import type { ReportScope } from './reportValidation';

/** What one cell holds; a column without a kind cannot be formatted consistently. */
export type ReportCellKind = 'id' | 'text' | 'qty' | 'cents' | 'instant' | 'bool';

/** One cell's value, before any surface presents it. */
export type ReportCellValue = string | number | boolean | null;

/** One row of an assembled report: the cell value under each column key. */
export type ReportRowData = Readonly<Record<string, ReportCellValue>>;

/** One named column of a report table, with the kind its cells are formatted under. */
export interface ReportColumn {
  key: string;
  label: string;
  kind: ReportCellKind;
}

/** One total, named by the column it totals. */
export interface ReportTotal {
  key: string;
  label: string;
  kind: ReportCellKind;
  value: ReportCellValue;
}

/**
 * The claim every assembled report makes about itself (BROWSER §5): which scope
 * it covers, the filters in force, when it was generated, and the versions of the
 * source records it was assembled from — so a total can be traced back to the
 * records that produced it, and a moved record is visible as a changed version
 * rather than a changed number.
 */
export interface ReportHeader {
  /** The report's own name: `inventory`, `we-owe`, `show-and-sell`, `unit-seller`, `scout`. */
  report: string;
  /** The scope the report was asked under; every row was proven inside it by the validator. */
  scope: ReportScope;
  /** Human labels of the filters in force, as printed on the report. */
  filters: readonly string[];
  /** Generation instant, ISO-8601. */
  generatedAt: string;
  /** Source record identity to version, as the dataset answered them. */
  sourceVersions: Readonly<Record<string, number>>;
  /** The one finalization a historical report describes, when it describes one. */
  finalizationId?: string;
}

/** A table: the columns, the rows in print order, and the totals over them. */
export interface ReportTable {
  columns: readonly ReportColumn[];
  rows: readonly ReportRowData[];
  totals: readonly ReportTotal[];
}

/** One assembled report: its header over its table. The only shape a writer reads. */
export interface ReportEnvelope {
  header: ReportHeader;
  table: ReportTable;
}

/**
 * Whole cents, or a refusal.
 *
 * Money crosses the loader as whole cents and every assembler adds, splits and
 * totals in whole cents. A figure that arrives as a fraction or a NaN is a bug
 * upstream, and the report fails on it here rather than printing a rounded lie.
 */
export function assertWholeCents(value: number, label: string): number {
  if (!Number.isInteger(value)) {
    throw new TypeError(`${label} must be whole cents; ${String(value)} is not.`);
  }
  return value;
}

/** The sum of whole-cent figures, refusing any that is not whole cents. */
export function sumCents(values: readonly number[], label: string): number {
  let total = 0;
  for (const value of values) total += assertWholeCents(value, label);
  return total;
}

/** One cell as text: the screen, the printed page, and the CSV row all show this. */
export function formatCell(kind: ReportCellKind, value: ReportCellValue): string {
  if (value === null) return '';
  if (kind === 'cents') return centsLabel(assertWholeCents(Number(value), 'A money cell'));
  if (kind === 'bool') return value === true ? 'Yes' : 'No';
  return String(value);
}

/**
 * One cell as the spreadsheet writer writes it: numbers stay numbers, so a
 * workbook can sum a column, and text is the same string the screen shows.
 */
export function sheetCellValue(kind: ReportCellKind, value: ReportCellValue): string | number {
  if (value === null) return '';
  if (kind === 'cents') return assertWholeCents(Number(value), 'A money cell');
  if (kind === 'qty') return Number(value);
  return formatCell(kind, value);
}

/** The cells of one row as text lines, in column order. */
export function rowTextCells(columns: readonly ReportColumn[], row: ReportRowData): string[] {
  return columns.map((column) => formatCell(column.kind, row[column.key] ?? null));
}

/** The cells of one row as spreadsheet values, in column order. */
export function rowSheetCells(columns: readonly ReportColumn[], row: ReportRowData): (string | number)[] {
  return columns.map((column) => sheetCellValue(column.kind, row[column.key] ?? null));
}

/** A total line as text, in the table's column order where the totals name one. */
export function totalTextCells(columns: readonly ReportColumn[], totals: readonly ReportTotal[]): string[] {
  const byKey = new Map(totals.map((total) => [total.key, total]));
  return columns.map((column) => {
    const total = byKey.get(column.key);
    return total ? formatCell(total.kind, total.value) : '';
  });
}

/**
 * The rows that survive a named filter, in their original order.
 *
 * A filter is one predicate stated here and applied once, before assembly, so
 * the screen and every file built from the result exclude exactly the same rows.
 */
export function filterRows<R extends ReportRowData>(rows: readonly R[], keep: (row: R) => boolean): R[] {
  return rows.filter(keep);
}

/**
 * Rows in the order `compare` names, ties keeping the order they were read in.
 *
 * Stability is decorated rather than trusted to the engine's sort, so a re-read
 * of the same facts prints the same report; and the input array is never mutated,
 * because a caller still holds the dataset it validated.
 */
export function stableSortRows<R>(rows: readonly R[], compare: (a: R, b: R) => number): R[] {
  const decorated = rows.map((row, index) => ({ row, index }));
  decorated.sort((a, b) => compare(a.row, b.row) || a.index - b.index);
  return decorated.map((entry) => entry.row);
}

/** One report's name for a column, falling back to the key itself. */
export function columnLabel(columns: readonly ReportColumn[], key: string): string {
  return columns.find((column) => column.key === key)?.label ?? key;
}

/** Lexicographic order over the text a key names; absent values sort last. */
export function compareText(a: ReportCellValue, b: ReportCellValue): number {
  return orderOrAbsent(a, b, () => direction(String(a), String(b)));
}

/** Numeric order over the number a key names; absent values sort last. */
export function compareNumber(a: ReportCellValue, b: ReportCellValue): number {
  return orderOrAbsent(a, b, () => direction(Number(a), Number(b)));
}

/** Absent values sort last, identical values tie, and otherwise `whenPresent` decides. */
function orderOrAbsent(a: ReportCellValue, b: ReportCellValue, whenPresent: () => number): number {
  if (a === b) return 0;
  if (a === null) return 1;
  if (b === null) return -1;
  return whenPresent();
}

/** -1, 0, or 1 for an ascending comparison of two present values. */
function direction(left: string | number, right: string | number): number {
  if (left === right) return 0;
  return left < right ? -1 : 1;
}

/**
 * A total over whole-cent rows, under `key`.
 *
 * The totals are computed from the rows the report prints, never beside them, so
 * a filter applied to the rows is a filter applied to the total.
 */
export function centsTotal(rows: readonly ReportRowData[], key: string, label: string): ReportTotal {
  const value = sumCents(
    rows.map((row) => Number(row[key] ?? 0)),
    label,
  );
  return { key, label, kind: 'cents', value };
}

/** A total over quantity rows, under `key`. */
export function qtyTotal(rows: readonly ReportRowData[], key: string, label: string): ReportTotal {
  const value = rows.reduce((total, row) => total + Number(row[key] ?? 0), 0);
  return { key, label, kind: 'qty', value };
}

/** Assemble a header over a table into the one envelope every surface reads. */
export function assembleReport(header: ReportHeader, table: ReportTable): ReportEnvelope {
  return { header, table };
}
