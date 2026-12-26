import { csvFileName } from './reportCsv';
import {
  assertReportWithinBudget,
  datasetTables,
  REPORT_HEADER_FIELDS,
  REPORT_SCOPE_FIELDS,
  ReportBudgetError,
  rowSheetCells,
  type ReportBudgetResult,
  sheetCellValue,
  type ReportColumn,
  type ReportEnvelope,
  type ReportDataset,
  type ReportTableSection,
  type ReportHeader,
  type ReportRowData,
  type ReportTotal,
} from './reportModel';
import { downloadBlob, sanitizeReportValue, xlsxBlob, xlsxColumnWidths } from './reportExport';

const MAX_SHEET_NAME = 31;

const SHEET_NAME_UNSAFE_RE = /[:\\/?*[\]]+/g;

const FALLBACK_SHEET_NAME = 'Report';

const MIN_COLUMN_WIDTH = 8;

export interface XlsxSheetInput {
  name: string;
  rows: readonly (readonly (string | number)[])[];
  columnWidths?: { wch: number }[];
}

export class ReportWorkbookError extends Error {
  readonly stage: 'import' | 'write' | 'oversize';
  readonly budget?: ReportBudgetResult;
  constructor(stage: 'import' | 'write' | 'oversize', message: string, budget?: ReportBudgetResult) {
    super(message);
    this.name = 'ReportWorkbookError';
    this.stage = stage;
    this.budget = budget;
  }
}

type SheetRow = readonly (string | number)[];

function sheetText(value: string): string {
  return String(sanitizeReportValue(value));
}

function headerRows(header: ReportHeader): SheetRow[] {
  const scopeRows = REPORT_SCOPE_FIELDS.filter(([, key]) => header.scope[key] !== undefined).map(([label, key]) => [
    label,
    sheetText(String(header.scope[key])),
  ]);
  const versionRows = Object.entries(header.sourceVersions).map(([source, version]) => [
    'Source version',
    sheetText(`${source}=${String(version)}`),
  ]);
  return [
    ...REPORT_HEADER_FIELDS.map(([label, read]) => [label, sheetText(read(header))]),
    ...scopeRows,
    ...versionRows,
  ];
}

function tableRows(columns: readonly ReportColumn[], rows: readonly ReportRowData[]): SheetRow[] {
  return [
    columns.map((column) => sheetText(column.label)),
    ...rows.map((row) => rowSheetCells(columns, row).map(sheetValue)),
  ];
}

function sheetValue(value: string | number): string | number {
  return typeof value === 'number' ? value : sheetText(value);
}

function totalRows(totals: readonly ReportTotal[]): SheetRow[] {
  return totals.map((total) => ['Total', sheetText(total.label), sanitizeReportValue(sheetTotalValue(total))]);
}

function sheetTotalValue(total: ReportTotal): string | number {
  return sheetCellValue(total.kind, total.value);
}

function assertWithinWorkbookBudget(subject: ReportEnvelope | ReportDataset): void {
  try {
    assertReportWithinBudget(subject, 'workbook');
  } catch (error) {
    if (error instanceof ReportBudgetError) {
      throw new ReportWorkbookError('oversize', error.message, error.budget);
    }
    throw error;
  }
}

export function buildSheetRows(report: ReportEnvelope): SheetRow[] {
  assertWithinWorkbookBudget(report);
  return sectionSheetRows(report.header, { caption: '', table: report.table });
}

function sectionSheetRows(header: ReportHeader, section: ReportTableSection): SheetRow[] {
  const { columns, rows, totals } = section.table;
  const captionRows: SheetRow[] = section.caption === '' ? [] : [[sheetText(section.caption)], []];
  return [
    ...headerRows(header),
    [],
    ...captionRows,
    ...tableRows(columns, rows),
    ...(totals.length > 0 ? [[], ...totalRows(totals)] : []),
  ];
}

function sheetNamePart(value: string): string {
  return value.replace(SHEET_NAME_UNSAFE_RE, ' ').replace(/\s+/g, ' ').trim();
}

function cutTo(value: string, room: number): string {
  if (value.length <= room) return value;
  return value
    .slice(0, room)
    .replace(/\s\S*$/, '')
    .trim();
}

function scopePart(header: ReportHeader): string {
  return REPORT_SCOPE_FIELDS.map(([, key]) => sheetNamePart(header.scope[key] ?? ''))
    .filter((part) => part !== '')
    .join(' ');
}

function scopedSheetName(report: string, scope: string): string {
  const room = MAX_SHEET_NAME - scope.length - 1;
  const head = room < 1 ? '' : cutTo(report, room);
  return head === '' ? cutTo(scope, MAX_SHEET_NAME) : `${head} ${scope}`;
}

export function sheetName(header: ReportHeader): string {
  const report = sheetNamePart(header.report);
  const scope = scopePart(header);
  if (scope === '') return cutTo(report, MAX_SHEET_NAME) || FALLBACK_SHEET_NAME;
  return scopedSheetName(report, scope);
}

export function xlsxFileName(header: ReportHeader): string {
  return csvFileName(header).replace(/\.csv$/, '.xlsx');
}

export function sheetColumnWidths(rows: SheetRow[]): { wch: number }[] {
  return xlsxColumnWidths(rows, MIN_COLUMN_WIDTH);
}

export async function loadXlsxLibrary(): Promise<typeof import('xlsx')> {
  return await import('xlsx');
}

export function buildXlsxArrayBuffer(
  XLSX: typeof import('xlsx'),
  sheets: readonly XlsxSheetInput[],
): ArrayBuffer {
  const book = XLSX.utils.book_new();
  for (const { name, rows, columnWidths } of sheets) {
    const sheet = XLSX.utils.aoa_to_sheet(rows.map((row) => [...row]));
    if (columnWidths !== undefined) sheet['!cols'] = columnWidths;
    XLSX.utils.book_append_sheet(book, sheet, name);
  }
  const bytes = XLSX.write(book, { bookType: 'xlsx', type: 'array' });
  return new Uint8Array(bytes).buffer;
}

export async function writeXlsxWorkbook(sheets: readonly XlsxSheetInput[]): Promise<ArrayBuffer> {
  const XLSX = await loadXlsxLibrary();
  return buildXlsxArrayBuffer(XLSX, sheets);
}

async function loadWorkbookLibrary(): Promise<typeof import('xlsx')> {
  try {
    return await loadXlsxLibrary();
  } catch (error) {
    throw new ReportWorkbookError('import', `The spreadsheet library could not be loaded: ${errorMessage(error)}`);
  }
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function uniqueSheetName(name: string, index: number, taken: Set<string>): string {
  if (!taken.has(name)) {
    taken.add(name);
    return name;
  }
  for (let next = index + 1; ; next += 1) {
    const suffix = ` ${String(next)}`;
    const candidate = `${cutTo(name, MAX_SHEET_NAME - suffix.length)}${suffix}`;
    if (!taken.has(candidate)) {
      taken.add(candidate);
      return candidate;
    }
  }
}

export function sheetNamesFor(header: ReportHeader, tables: readonly ReportTableSection[]): string[] {
  if (tables.length <= 1) return [sheetName(header)];
  const base = cutTo(sheetNamePart(header.report), MAX_SHEET_NAME) || FALLBACK_SHEET_NAME;
  const taken = new Set<string>();
  return tables.map((section, index) =>
    uniqueSheetName(
      index === 0
        ? sheetName(header)
        : cutTo(sheetNamePart(section.caption), MAX_SHEET_NAME) ||
            cutTo(`${base} ${String(index + 1)}`, MAX_SHEET_NAME),
      index,
      taken,
    ),
  );
}

export async function buildWorkbookBytes(subject: ReportEnvelope | ReportDataset): Promise<ArrayBuffer> {
  assertWithinWorkbookBudget(subject);
  const XLSX = await loadWorkbookLibrary();
  const tables = datasetTables(subject);
  const names = sheetNamesFor(subject.header, tables);
  try {
    const sheets = tables.map((section, index) => {
      const rows = sectionSheetRows(subject.header, section);
      return { name: names[index], rows, columnWidths: sheetColumnWidths(rows) };
    });
    return buildXlsxArrayBuffer(XLSX, sheets);
  } catch (error) {
    throw new ReportWorkbookError('write', `The workbook could not be written: ${errorMessage(error)}`);
  }
}

export async function downloadXlsx(
  report: ReportEnvelope | ReportDataset,
  fileName = xlsxFileName(report.header),
): Promise<void> {
  const bytes = await buildWorkbookBytes(report);
  downloadBlob(xlsxBlob(bytes), fileName);
}
