/**
 * The shared XLSX writer (checklist §7.3.2, BROWSER_REPORTING_ARCHITECTURE §6.1).
 *
 * Same assembled report (§7.2), same three blocks as the CSV — the report's claim
 * about itself, the table, one line per total — with two differences a workbook
 * needs and a text file cannot have:
 *
 * - **Numbers stay numbers.** A quantity cell is a number and a money cell is its
 *   whole-cent integer, so the workbook can sum a column. `reportModel`'s
 *   `rowSheetCells` is the only place those values are chosen, and the CSV writes
 *   the same figures as display text, which is why the two files reconcile
 *   instead of agreeing by luck.
 * - **`xlsx` is imported only when a workbook is asked for.** A top-level import
 *   would put the parser in the entry bundle of every page, including the ones
 *   that never export anything (BROWSER §7: "Spreadsheet libraries remain
 *   dynamically imported only when XLSX output is requested"). The dependency is
 *   pinned to one tarball in `frontend/package.json`, so what ships is that
 *   version and nothing fetched at runtime.
 *
 * Nothing leaves the browser: the workbook bytes are written here, handed over as
 * an object URL, and the URL is revoked on the same tick. A workbook is built in
 * two steps that can each fail — loading the library and serializing the sheet —
 * and a failure is reported as itself, with no half-written download offered as
 * a success.
 */

import { csvFileName, REPORT_HEADER_FIELDS, REPORT_SCOPE_FIELDS } from './reportCsv';
import {
  datasetTables,
  rowSheetCells,
  sheetCellValue,
  type ReportColumn,
  type ReportEnvelope,
  type ReportDataset,
  type ReportTableSection,
  type ReportHeader,
  type ReportRowData,
  type ReportTotal,
} from './reportModel';
import { downloadBlob, sanitizeReportValue } from './reportExport';

/** Excel's own limit on a sheet name. */
const MAX_SHEET_NAME = 31;

/** Characters Excel refuses in a sheet name. */
const SHEET_NAME_UNSAFE_RE = /[:\\/?*[\]]+/g;

/** A sheet name Excel cannot reject: never empty, never over its limit. */
const FALLBACK_SHEET_NAME = 'Report';

/** How wide a column may grow before the writer stops measuring it. */
const MAX_COLUMN_WIDTH = 50;

/** What a workbook step that did not produce a file means. */
export class ReportWorkbookError extends Error {
  readonly stage: 'import' | 'write';
  constructor(stage: 'import' | 'write', message: string) {
    super(message);
    this.name = 'ReportWorkbookError';
    this.stage = stage;
  }
}

/** One sheet row of already-prepared cell values. */
type SheetRow = readonly (string | number)[];

/** The text of a sheet cell: neutralized exactly as the CSV neutralizes it. */
function sheetText(value: string): string {
  return String(sanitizeReportValue(value));
}

/** The header block: `label, value`, one claim per row. */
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

/** The table block: labels, then the same rows the screen prints, with numbers kept numeric. */
function tableRows(columns: readonly ReportColumn[], rows: readonly ReportRowData[]): SheetRow[] {
  return [
    columns.map((column) => sheetText(column.label)),
    ...rows.map((row) => rowSheetCells(columns, row).map(sheetValue)),
  ];
}

/** A workbook cell: text is neutralized as the CSV neutralizes it, numbers stay numbers. */
function sheetValue(value: string | number): string | number {
  return typeof value === 'number' ? value : sheetText(value);
}

/**
 * The totals block: `Total, label, value`.
 *
 * A numeric total is the workbook number — whole cents for money — which is the
 * figure the CSV prints as `$125.00`. One total object feeds both, so the two
 * files cannot report two different sums for one report.
 */
function totalRows(totals: readonly ReportTotal[]): SheetRow[] {
  return totals.map((total) => ['Total', sheetText(total.label), sanitizeReportValue(sheetTotalValue(total))]);
}

/**
 * The workbook value for a total, honoring its column kind.
 *
 * An absent value prints as nothing, which is the rule `formatCell` already
 * applies to an absent row cell — a total that names no figure is not a zero,
 * and inventing one here is how a report starts agreeing with itself.
 */
/**
 * A total as a spreadsheet value, through the model's one cell formatter.
 *
 * A total re-implemented here is a parity break waiting to happen: `formatCell` says
 * `Yes`/`No` for a boolean and refuses a fractional cent, and the CSV line the screen
 * shows comes from it. Anything narrower in the workbook means the two files disagree
 * on the same figure.
 */
function sheetTotalValue(total: ReportTotal): string | number {
  return sheetCellValue(total.kind, total.value);
}

/** Every row of the sheet, in block order. */
export function buildSheetRows(report: ReportEnvelope): SheetRow[] {
  return sectionSheetRows(report.header, { caption: '', table: report.table });
}

/** One table's rows on its own sheet, captioned when the workbook carries several. */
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

/** One part of a sheet name, reduced to what Excel accepts and a tab can show. */
function sheetNamePart(value: string): string {
  return value.replace(SHEET_NAME_UNSAFE_RE, ' ').replace(/\s+/g, ' ').trim();
}

/** A part cut to the room that is left, without leaving half a word on the tab. */
function cutTo(value: string, room: number): string {
  if (value.length <= room) return value;
  return value
    .slice(0, room)
    .replace(/\s\S*$/, '')
    .trim();
}

/** The scope the rows were proven inside, as one tab-sized identifier. */
function scopePart(header: ReportHeader): string {
  return REPORT_SCOPE_FIELDS.map(([, key]) => sheetNamePart(header.scope[key] ?? ''))
    .filter((part) => part !== '')
    .join(' ');
}

/** The tab once a scope exists: the report cut to the room the scope leaves it. */
function scopedSheetName(report: string, scope: string): string {
  const room = MAX_SHEET_NAME - scope.length - 1;
  const head = room < 1 ? '' : cutTo(report, room);
  return head === '' ? cutTo(scope, MAX_SHEET_NAME) : `${head} ${scope}`;
}

/**
 * A sheet name the workbook can actually carry, and one that names its scope.
 *
 * Excel refuses `: \ / ? * [ ]` and anything over 31 characters, and a workbook whose
 * sheet cannot be named is a write failure the user sees. The report name alone is not
 * a tab anyone can tell apart: two Units exporting `unit-seller` get the same tab,
 * which is the same ambiguity the file name carries the scope to avoid. The scope is
 * kept whole and the report is cut to the room that is left, because the scope is the
 * part that distinguishes the two files.
 */
export function sheetName(header: ReportHeader): string {
  const report = sheetNamePart(header.report);
  const scope = scopePart(header);
  if (scope === '') return cutTo(report, MAX_SHEET_NAME) || FALLBACK_SHEET_NAME;
  return scopedSheetName(report, scope);
}

/** The same scoped name the CSV gets, with the workbook extension. */
export function xlsxFileName(header: ReportHeader): string {
  return csvFileName(header).replace(/\.csv$/, '.xlsx');
}

/** Column widths measured on the printed text, capped so one long note cannot span the sheet. */
export function sheetColumnWidths(rows: SheetRow[]): { wch: number }[] {
  if (rows.length === 0) return [];
  const width = rows.reduce((widest, row) => Math.max(widest, row.length), 0);
  const widths: { wch: number }[] = Array.from({ length: width }, () => ({ wch: 8 }));
  for (const row of rows) {
    for (let index = 0; index < width; index += 1) {
      const text = String(row[index] ?? '');
      widths[index].wch = Math.min(Math.max(widths[index].wch, text.length + 2), MAX_COLUMN_WIDTH);
    }
  }
  return widths;
}

/**
 * Loads the pinned spreadsheet library, or says so.
 *
 * The import is dynamic on purpose — see the module header — and a failure here
 * is the library not being there, which is a different answer from "the workbook
 * could not be written".
 */
async function loadWorkbookLibrary(): Promise<typeof import('xlsx')> {
  try {
    return await import('xlsx');
  } catch (error) {
    throw new ReportWorkbookError('import', `The spreadsheet library could not be loaded: ${errorMessage(error)}`);
  }
}

/** The error's own words, or the shape of whatever was thrown. */
function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/**
 * A tab name that does not collide with one already in the workbook.
 *
 * The numbering starts past the name that collided and walks until it lands on a
 * free tab: assuming `Stock 3` is free because this table is the third one is wrong
 * when an earlier caption was already "Stock 3", and Excel answers a duplicate tab
 * name by repairing (or refusing) the workbook — a file the reader cannot open.
 */
function uniqueSheetName(name: string, index: number, taken: Set<string>): string {
  if (!taken.has(name)) {
    taken.add(name);
    return name;
  }
  // The number records which occurrence this is; the walk past it is what keeps the name
  // unique, since an earlier caption may already be "Stock 3" (Excel repairs or refuses a
  // workbook with two tabs of one name).
  for (let next = index + 1; ; next += 1) {
    const suffix = ` ${String(next)}`;
    // The room is cut from the caption before the number is appended, not from the pair
    // after: cutting the pair trims the caption back to the very name that is already
    // taken, and the walk then asks for the same tab forever.
    const candidate = `${cutTo(name, MAX_SHEET_NAME - suffix.length)}${suffix}`;
    if (!taken.has(candidate)) {
      taken.add(candidate);
      return candidate;
    }
  }
}

/**
 * One tab per table, each nameable, none repeated.
 *
 * A workbook with one table keeps the single scoped tab it always had. With several,
 * every table gets its own tab — the scoped name for the first, the caption for the
 * rest — because a workbook that silently holds only the screen's leading table is a
 * smaller dataset than the reader was shown. Two sections can carry the same caption,
 * and Excel refuses two tabs with one name, so a repeat is numbered.
 */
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

/** The workbook bytes for a report, as an array buffer: one sheet per table. */
export async function buildWorkbookBytes(subject: ReportEnvelope | ReportDataset): Promise<ArrayBuffer> {
  const XLSX = await loadWorkbookLibrary();
  const tables = datasetTables(subject);
  const names = sheetNamesFor(subject.header, tables);
  const book = XLSX.utils.book_new();
  try {
    // Appending is inside the wrap on purpose: the library refuses a tab name it
    // cannot take, and that is "the workbook could not be written" in the reader's
    // terms, not a raw library message to show them.
    tables.forEach((section, index) => {
      const rows = sectionSheetRows(subject.header, section);
      const sheet = XLSX.utils.aoa_to_sheet(rows.map((row) => [...row]));
      sheet['!cols'] = sheetColumnWidths(rows);
      XLSX.utils.book_append_sheet(book, sheet, names[index]);
    });
    const bytes = XLSX.write(book, { bookType: 'xlsx', type: 'array' });
    return new Uint8Array(bytes).buffer;
  } catch (error) {
    throw new ReportWorkbookError('write', `The workbook could not be written: ${errorMessage(error)}`);
  }
}

/**
 * Hands the workbook to the browser as a download, and revokes the object URL.
 *
 * The bytes are already complete before the anchor exists, so a click that
 * throws leaves nothing addressable behind; and a failure in the library never
 * reaches the download step at all.
 */
export async function downloadXlsx(
  report: ReportEnvelope | ReportDataset,
  fileName = xlsxFileName(report.header),
): Promise<void> {
  const bytes = await buildWorkbookBytes(report);
  downloadBlob(
    new Blob([bytes], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }),
    fileName,
  );
}
