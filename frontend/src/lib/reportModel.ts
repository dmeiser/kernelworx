import { centsLabel } from './finalization';
import type { ReportScope } from './reportValidation';

export type ReportCellKind = 'id' | 'text' | 'qty' | 'cents' | 'instant' | 'bool';

export type ReportCellValue = string | number | boolean | null;

export type ReportRowData = Readonly<Record<string, ReportCellValue>>;

export interface ReportColumn {
  key: string;
  label: string;
  kind: ReportCellKind;
  format?: (value: ReportCellValue) => string;
}

export interface ReportTotal {
  key: string;
  label: string;
  kind: ReportCellKind;
  value: ReportCellValue;
}

export interface ReportHeader {
  report: string;
  scope: ReportScope;
  filters: readonly string[];
  generatedAt: string;
  sourceVersions: Readonly<Record<string, number>>;
  finalizationId?: string;
}

// Single source of truth for serialized header rows, shared by the CSV/XLSX
// serializers (reportCsv.ts / reportXlsx.ts) and the budget measurement below.
export const REPORT_HEADER_FIELDS: readonly (readonly [string, (header: ReportHeader) => string])[] = [
  ['Report', (header) => header.report],
  ['Finalization', (header) => header.finalizationId ?? ''],
  ['Generated at', (header) => header.generatedAt],
  ['Filters', (header) => header.filters.join('; ')],
];

export const REPORT_SCOPE_FIELDS: readonly (readonly [string, keyof ReportHeader['scope']])[] = [
  ['Unit', 'unitId'],
  ['Unit Campaign', 'unitCampaignId'],
  ['Campaign', 'campaignId'],
  ['Profile', 'profileId'],
  ['Show & Sell', 'showAndSellId'],
];

export function formatReportScope(header: ReportHeader): string {
  const parts: string[] = [];
  for (const [label, key] of REPORT_SCOPE_FIELDS) {
    const value = header.scope[key];
    if (value) parts.push(`${label} ${value}`);
  }
  return parts.join(' · ');
}

export interface ReportTable {
  columns: readonly ReportColumn[];
  rows: readonly ReportRowData[];
  totals: readonly ReportTotal[];
}

export interface ReportTableOf<R extends ReportRowData> extends Omit<ReportTable, 'rows'> {
  rows: readonly R[];
}

export interface ReportEnvelope {
  header: ReportHeader;
  table: ReportTable;
}

export interface ReportTableSection {
  caption: string;
  table: ReportTable;
}

export interface ReportDataset {
  header: ReportHeader;
  tables: readonly ReportTableSection[];
}

export function datasetTables(subject: ReportEnvelope | ReportDataset): readonly ReportTableSection[] {
  return 'table' in subject ? [{ caption: '', table: subject.table }] : subject.tables;
}

export function assertWholeCents(value: number, label: string): number {
  if (!Number.isInteger(value)) {
    throw new TypeError(`${label} must be whole cents; ${String(value)} is not.`);
  }
  return value;
}

export function sumCents(values: readonly number[], label: string): number {
  let total = 0;
  for (const value of values) total += assertWholeCents(value, label);
  return total;
}

export function sumQty(values: readonly number[]): number {
  return values.reduce((total, value) => total + value, 0);
}

export function remainingQuantity(row: { originalQty: number; fulfilledQty: number; cancelledQty: number }): number {
  return Math.max(0, row.originalQty - row.fulfilledQty - row.cancelledQty);
}

export function coverageOf(remainingQty: number, reservedQty: number): { coveredQty: number; uncoveredQty: number } {
  const remaining = Math.max(0, remainingQty);
  const covered = Math.min(Math.max(0, reservedQty), remaining);
  return { coveredQty: covered, uncoveredQty: remaining - covered };
}

export function isQuantityRowOpen(remainingQty: number, reservedQty: number): boolean {
  return remainingQty !== 0 || Math.max(0, reservedQty) !== 0;
}

export class ReportScopeError extends Error {
  readonly subject: string;
  constructor(subject: string, message: string) {
    super(message);
    this.name = 'ReportScopeError';
    this.subject = subject;
  }
}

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

export function assertSameOrigin(
  actual: string | null | undefined,
  expected: string,
  subject: string,
  origin = 'Unit Campaign',
): void {
  const message = scopeMismatchMessage(actual, expected, subject, origin);
  if (message !== null) throw new ReportScopeError(subject, message);
}

export interface DeduplicationResult<T> {
  unique: { row: T; key: string }[];
  duplicates: number;
  unidentified: number;
}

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

export function formatCell(kind: ReportCellKind, value: ReportCellValue): string {
  if (value === null) return '';
  if (kind === 'cents') return centsLabel(assertWholeCents(Number(value), 'A money cell'));
  if (kind === 'bool') return value === true ? 'Yes' : 'No';
  return String(value);
}

export function formatColumnCell(column: Pick<ReportColumn, 'kind' | 'format'>, value: ReportCellValue): string {
  if (column.format) return column.format(value);
  return formatCell(column.kind, value);
}

export function sheetCellValue(kind: ReportCellKind, value: ReportCellValue): string | number {
  if (value === null) return '';
  if (kind === 'cents') return assertWholeCents(Number(value), 'A money cell');
  if (kind === 'qty') return Number(value);
  return formatCell(kind, value);
}

export function rowTextCells(columns: readonly ReportColumn[], row: ReportRowData): string[] {
  return columns.map((column) => formatColumnCell(column, row[column.key] ?? null));
}

export function rowSheetCells(columns: readonly ReportColumn[], row: ReportRowData): (string | number)[] {
  return columns.map((column) => {
    const value = row[column.key] ?? null;
    if (column.format) return column.format(value);
    return sheetCellValue(column.kind, value);
  });
}

export function totalTextCells(columns: readonly ReportColumn[], totals: readonly ReportTotal[]): string[] {
  const byKey = new Map(totals.map((total) => [total.key, total]));
  return columns.map((column) => {
    const total = byKey.get(column.key);
    return total ? formatCell(total.kind, total.value) : '';
  });
}

export function filterRows<R extends ReportRowData>(rows: readonly R[], keep: (row: R) => boolean): R[] {
  return rows.filter(keep);
}

export function stableSortRows<R>(rows: readonly R[], compare: (a: R, b: R) => number): R[] {
  const decorated = rows.map((row, index) => ({ row, index }));
  decorated.sort((a, b) => compare(a.row, b.row) || a.index - b.index);
  return decorated.map((entry) => entry.row);
}

export function columnLabel(columns: readonly ReportColumn[], key: string): string {
  return columns.find((column) => column.key === key)?.label ?? key;
}

export function compareText(a: ReportCellValue, b: ReportCellValue): number {
  return orderOrAbsent(a, b, () => direction(String(a), String(b)));
}

export function compareNumber(a: ReportCellValue, b: ReportCellValue): number {
  return orderOrAbsent(a, b, () => direction(Number(a), Number(b)));
}

function orderOrAbsent(a: ReportCellValue, b: ReportCellValue, whenPresent: () => number): number {
  if (a === b) return 0;
  if (a === null) return 1;
  if (b === null) return -1;
  return whenPresent();
}

function direction(left: string | number, right: string | number): number {
  if (left === right) return 0;
  return left < right ? -1 : 1;
}

export function centsTotal(rows: readonly ReportRowData[], key: string, label: string): ReportTotal {
  const value = sumCents(
    rows.map((row) => Number(row[key] ?? 0)),
    label,
  );
  return { key, label, kind: 'cents', value };
}

export function qtyTotal(rows: readonly ReportRowData[], key: string, label: string): ReportTotal {
  const value = rows.reduce((total, row) => total + Number(row[key] ?? 0), 0);
  return { key, label, kind: 'qty', value };
}

export function assembleReport(header: ReportHeader, table: ReportTable): ReportEnvelope {
  return { header, table };
}

/**
 * Interactive browser report budgets.
 *
 * Each rendered MUI TableCell mounts a DOM cell node with styles, attributes, and text,
 * and CSV/print/SheetJS serialize the full report synchronously on the main thread. A
 * 10,000-row × 15-column report mounts 150,000 body cells (plus header/total rows),
 * stalling the tab. 5,000 rows / 100 columns / 50,000 cells (including header and total
 * rows) keeps normal unit and campaign reports comfortably usable while refusing unbounded
 * datasets with narrower-filter guidance instead of silently truncating rows
 * (BROWSER_REPORTING_ARCHITECTURE.md §7).
 */
export const REPORT_MAX_ROWS = 5_000;
// Width limit applies to the widest single table (max across tables); the cells limit bounds the total.
export const REPORT_MAX_COLUMNS = 100;
export const REPORT_MAX_CELLS = 50_000;
export const REPORT_NARROWING_GUIDANCE = 'Narrow the available filters or reduce the selected scope, then try again.';

export type ReportBudgetLimit = 'rows' | 'columns' | 'cells';
export type ReportBudgetSurface = 'table' | 'workbook' | 'csv' | 'print';

export interface ReportBudgetResult {
  tableCount: number;
  rows: number;
  columns: number;
  cells: number;
  exceeded: boolean;
  reasons: readonly ReportBudgetLimit[];
}

export class ReportBudgetError extends Error {
  readonly budget: ReportBudgetResult;
  constructor(budget: ReportBudgetResult, message: string) {
    super(message);
    this.name = 'ReportBudgetError';
    this.budget = budget;
  }
}

function tableCellCount(table: ReportTable, surface: ReportBudgetSurface): number {
  const columns = table.columns.length;
  if (surface === 'csv' || surface === 'workbook') {
    // Serialized forms emit one 3-cell row per total, not a full-width footer row.
    return table.rows.length * columns + columns + table.totals.length * 3;
  }
  const footerRows = table.totals.length > 0 ? 1 : 0;
  return (table.rows.length + 1 + footerRows) * columns;
}

function evaluateBudget(
  tableCount: number,
  rows: number,
  columns: number,
  cells: number,
): ReportBudgetResult {
  const reasons: ReportBudgetLimit[] = [];
  if (rows > REPORT_MAX_ROWS) reasons.push('rows');
  if (columns > REPORT_MAX_COLUMNS) reasons.push('columns');
  if (cells > REPORT_MAX_CELLS) reasons.push('cells');
  return { tableCount, rows, columns, cells, exceeded: reasons.length > 0, reasons };
}

export function measureReportTable(table: ReportTable): ReportBudgetResult {
  const rows = table.rows.length;
  const columns = table.columns.length;
  return evaluateBudget(1, rows, columns, tableCellCount(table, 'table'));
}

function headerRowCount(header: ReportHeader): number {
  const scopeRows = REPORT_SCOPE_FIELDS.filter(([, key]) => header.scope[key] !== undefined).length;
  return REPORT_HEADER_FIELDS.length + scopeRows + Object.keys(header.sourceVersions).length;
}

function isSerializedSurface(surface: ReportBudgetSurface): boolean {
  return surface === 'csv' || surface === 'workbook';
}

function surfaceHeaderRows(
  header: ReportHeader,
  tableCount: number,
  surface: ReportBudgetSurface,
): number {
  // Only serialized header blocks count: CSV emits them once, XLSX repeats them per
  // sheet. Screen/print render no per-source-version rows (print shows one count line).
  if (surface === 'csv') return headerRowCount(header);
  if (surface === 'workbook') return headerRowCount(header) * tableCount;
  return 0;
}

function workbookOverheadRows(section: ReportTableSection): number {
  return 1 + (section.caption === '' ? 0 : 2) + (section.table.totals.length > 0 ? 1 : 0);
}

function serializedOverheadRows(
  section: ReportTableSection,
  surface: ReportBudgetSurface,
  tableCount: number,
): number {
  let overhead = 1 + section.table.totals.length;
  if (surface === 'workbook') overhead += workbookOverheadRows(section);
  if (surface === 'csv' && tableCount > 1 && section.caption !== '') overhead += 1;
  return overhead;
}

function captionCellCount(section: ReportTableSection, surface: ReportBudgetSurface, tableCount: number): number {
  if (section.caption === '') return 0;
  if (surface === 'csv') return tableCount > 1 ? 2 : 0;
  if (surface === 'workbook') return 1;
  return 0;
}

/**
 * Per-surface row semantics (deliberate): `rows` counts rows the surface actually
 * emits — data rows everywhere, plus serialized header/total rows for csv/workbook.
 * Screen/print render no header or total rows beyond the table footer already in
 * `tableCellCount`, so the same dataset can legitimately report different row
 * counts per surface; the refusal message names the surface via its verb.
 */
export function measureReportDataset(
  subject: ReportEnvelope | ReportDataset,
  surface: ReportBudgetSurface = 'table',
): ReportBudgetResult {
  const tables = datasetTables(subject);
  const headerRows = surfaceHeaderRows(subject.header, tables.length, surface);
  const serialized = isSerializedSurface(surface);
  let rows = headerRows;
  let columns = 0;
  let cells = headerRows * 2;
  for (const section of tables) {
    rows += section.table.rows.length;
    if (serialized) rows += serializedOverheadRows(section, surface, tables.length);
    columns = Math.max(columns, section.table.columns.length);
    cells += tableCellCount(section.table, surface) + captionCellCount(section, surface, tables.length);
  }
  return evaluateBudget(tables.length, rows, columns, cells);
}

export interface ReportDimensions {
  tableCount: number;
  rows: number;
  columns: number;
  cells: number;
}

export function measureReportDimensions(dimensions: ReportDimensions): ReportBudgetResult {
  return evaluateBudget(dimensions.tableCount, dimensions.rows, dimensions.columns, dimensions.cells);
}

export function assertReportDimensionsWithinBudget(
  dimensions: ReportDimensions,
  surface: ReportBudgetSurface,
): void {
  const budget = measureReportDimensions(dimensions);
  if (budget.exceeded) {
    throw new ReportBudgetError(budget, reportBudgetMessage(budget, surface));
  }
}

export function assertReportWithinBudget(
  subject: ReportEnvelope | ReportDataset,
  surface: ReportBudgetSurface,
): ReportBudgetResult {
  const budget = measureReportDataset(subject, surface);
  if (budget.exceeded) {
    throw new ReportBudgetError(budget, reportBudgetMessage(budget, surface));
  }
  return budget;
}

const BUDGET_SURFACE_VERBS: Readonly<Record<ReportBudgetSurface, string>> = {
  table: 'display',
  workbook: 'export as a spreadsheet',
  csv: 'export as CSV',
  print: 'print',
};

function countWord(value: number, singular: string, plural = `${singular}s`): string {
  return `${value.toLocaleString('en-US')} ${value === 1 ? singular : plural}`;
}

function limitDetail(reason: ReportBudgetLimit, budget: ReportBudgetResult): string {
  if (reason === 'cells') {
    return `${countWord(budget.cells, 'cell')} exceed the ${REPORT_MAX_CELLS.toLocaleString('en-US')}-cell limit`;
  }
  if (reason === 'rows') {
    return `${countWord(budget.rows, 'row')} exceed the ${REPORT_MAX_ROWS.toLocaleString('en-US')}-row limit`;
  }
  return `${countWord(budget.columns, 'column')} exceed the ${REPORT_MAX_COLUMNS.toLocaleString('en-US')}-column limit`;
}

function budgetShapeSummary(budget: ReportBudgetResult): string {
  if (budget.tableCount <= 1) {
    return `${countWord(budget.rows, 'row')}, ${countWord(budget.columns, 'column')}`;
  }
  return `${countWord(budget.rows, 'row')} across ${countWord(budget.tableCount, 'table')}; up to ${countWord(budget.columns, 'column')} wide`;
}

export function reportBudgetMessage(budget: ReportBudgetResult, surface: ReportBudgetSurface): string {
  const details = budget.reasons.map((reason) => limitDetail(reason, budget)).join(' and ');
  return (
    `This report is too large to ${BUDGET_SURFACE_VERBS[surface]} (${budgetShapeSummary(budget)}; ${details}). ` +
    REPORT_NARROWING_GUIDANCE
  );
}
