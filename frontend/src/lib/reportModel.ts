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
 *   with ties broken by the identity the caller names;
 * - a row is refused when it names an origin other than the scope the report
 *   answers for, and the fold-and-count of a duplicated read is one shared
 *   operation rather than one per assembler, because two assemblers that fold
 *   differently print two totals from one dataset.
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

/**
 * A table whose rows are one assembler's own row type.
 *
 * The contract a writer reads is `ReportTable`; an assembler still names the row it
 * computed, so a caller reading a figure off its own result reads a number rather
 * than a cell value it would have to narrow again.
 */
export interface ReportTableOf<R extends ReportRowData> extends Omit<ReportTable, 'rows'> {
  rows: readonly R[];
}

/** One assembled report: its header over its table. The only shape a writer reads. */
export interface ReportEnvelope {
  header: ReportHeader;
  table: ReportTable;
}

/** One named table of a report that carries more than one. */
export interface ReportTableSection {
  caption: string;
  table: ReportTable;
}

/**
 * What a file writer is handed when a report has more than one table.
 *
 * A screen shows every table the assembler produced. A file that carries only the
 * first of them is a different dataset from the one the reader was shown, and the
 * reader reconciling a workbook against the screen finds rows missing without being
 * told which table never arrived. A one-table report keeps writing exactly the shape
 * it always wrote: no caption line, one sheet.
 */
export interface ReportDataset {
  header: ReportHeader;
  tables: readonly ReportTableSection[];
}

/** Either shape, as the tables a writer has to produce. */
export function datasetTables(subject: ReportEnvelope | ReportDataset): readonly ReportTableSection[] {
  return 'table' in subject ? [{ caption: '', table: subject.table }] : subject.tables;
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

/** The sum of quantity figures. Quantities are counted, not money, so no cent check applies. */
export function sumQty(values: readonly number[]): number {
  return values.reduce((total, value) => total + value, 0);
}

/**
 * What one quantity row still owes: ordered, less fulfilled, less taken back.
 *
 * This is the arithmetic every report that counts a debt shares — the We Owe lines
 * and the inventory position both answer it for the same obligation, and one copy
 * is the only way the two can never print two different remainders for one row.
 * A read that crossed a write can answer a reservation larger than the remainder,
 * which is why the floor is zero.
 */
export function remainingQuantity(row: { originalQty: number; fulfilledQty: number; cancelledQty: number }): number {
  return Math.max(0, row.originalQty - row.fulfilledQty - row.cancelledQty);
}

/**
 * How much of a remainder stock is held against, and how much nothing is promised to.
 *
 * Held stock cannot cover more than the row still owes, so coverage is capped at
 * the remainder and `coveredQty + uncoveredQty` always equals it.
 */
export function coverageOf(remainingQty: number, reservedQty: number): { coveredQty: number; uncoveredQty: number } {
  const remaining = Math.max(0, remainingQty);
  const covered = Math.min(Math.max(0, reservedQty), remaining);
  return { coveredQty: covered, uncoveredQty: remaining - covered };
}

/**
 * Whether a quantity row is still open, from its quantities alone.
 *
 * Nothing remaining is not enough on its own: a quantity still held against the row
 * is a reservation that has to be fulfilled or released first. The stored status is
 * a separate field that can lag the quantities by a write, so a report that counted
 * by the stored word and a report that counted by the numbers would disagree on one
 * row — every report counts by the numbers.
 */
export function isQuantityRowOpen(remainingQty: number, reservedQty: number): boolean {
  return remainingQty !== 0 || Math.max(0, reservedQty) !== 0;
}

/**
 * A row that does not belong to the report answering for it.
 *
 * Every raw fact carries the origin it was taken under — its Unit Campaign, its
 * event, the finalization version that froze it — and a report stamps one scope on
 * its header. A row naming any other origin is not this report's row: summing it
 * would move money or stock between two Units, or print one version's rows beside
 * another version's.
 */
export class ReportScopeError extends Error {
  readonly subject: string;
  constructor(subject: string, message: string) {
    super(message);
    this.name = 'ReportScopeError';
    this.subject = subject;
  }
}

/** The refusal a row deserves for naming another origin, or `null` when it names this one. */
export function scopeMismatchMessage(
  actual: string | null | undefined,
  expected: string,
  subject: string,
  origin = 'Unit Campaign',
): string | null {
  if (actual === null || actual === undefined) {
    return `${subject} names no originating ${origin}, so this report may not claim it.`;
  }
  if (actual !== expected) {
    return `${subject} belongs to ${origin} ${actual}, not ${expected}.`;
  }
  return null;
}

/** Refuse a row whose own origin is not the scope this report answers for. */
export function assertSameOrigin(
  actual: string | null | undefined,
  expected: string,
  subject: string,
  origin = 'Unit Campaign',
): void {
  const message = scopeMismatchMessage(actual, expected, subject, origin);
  if (message !== null) throw new ReportScopeError(subject, message);
}

/** What one pass of identity deduplication removed and what it could not judge. */
export interface DeduplicationResult<T> {
  unique: { row: T; key: string }[];
  duplicates: number;
  unidentified: number;
}

/**
 * Fold the rows a second read answered again, and count what happened.
 *
 * A row folds only when `foldable` says it carries a stable identity of its own:
 * a row written before stable ids names no identity, and folding two real rows
 * that happen to look alike is as damaging as counting one row twice. Rows that
 * cannot be judged are passed through and counted, so the report says how many of
 * its figures rest on an identity it could not check.
 */
export function dedupeByKey<T>(
  rows: readonly { row: T; key: string }[],
  foldable: (row: T) => boolean,
): DeduplicationResult<T> {
  const seen = new Set<string>();
  const unique: { row: T; key: string }[] = [];
  let duplicates = 0;
  let unidentified = 0;
  for (const entry of rows) {
    if (!foldable(entry.row)) {
      unidentified += 1;
      unique.push(entry);
      continue;
    }
    if (seen.has(entry.key)) {
      duplicates += 1;
      continue;
    }
    seen.add(entry.key);
    unique.push(entry);
  }
  return { unique, duplicates, unidentified };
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
