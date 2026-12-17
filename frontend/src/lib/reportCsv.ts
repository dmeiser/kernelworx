/**
 * The shared CSV writer (checklist §7.3.1, BROWSER_REPORTING_ARCHITECTURE §6.1).
 *
 * Every report this application exports is assembled once (§7.2) and then handed
 * to a writer. This is the writer for `.csv`, and it inherits three rules from the
 * module it replaces rather than restating them:
 *
 * - **Sanitization is the existing one.** `sanitizeReportValue` from
 *   `reportExport.ts` is what the campaign export has always used to neutralize a
 *   value that a spreadsheet would evaluate (`=`, `+`, `-`, `@`, a tab, a
 *   carriage return). Quoting a field does *not* stop Excel from evaluating it,
 *   so quoting is never the defense — the text marker is.
 * - **Money is whole cents until the last line.** A `cents` column is written as
 *   the same `$12.34` the screen prints, produced from whole cents by the model's
 *   one formatter. The file never carries a float.
 * - **The file never leaves the browser.** It is built here, handed over through
 *   an object URL, and that URL is revoked on the same tick — no third-party
 *   conversion service, and no blob address left alive in the tab afterwards.
 *
 * The layout is three blocks, each parseable on its own: the header block the
 * report's claim about itself (scope, filters, generation time, source and
 * finalization versions — BROWSER §5), the table block, and one line per total.
 * Field text is aligned with the screen cell-for-cell; totals are aligned with
 * the same formatted value the screen shows under its column.
 */

import { downloadBlob, sanitizeReportValue } from './reportExport';
import {
  datasetTables,
  formatCell,
  rowTextCells,
  type ReportCellKind,
  type ReportCellValue,
  type ReportColumn,
  type ReportDataset,
  type ReportEnvelope,
  type ReportHeader,
  type ReportRowData,
  type ReportTotal,
} from './reportModel';

/** RFC 4180 line break. A report opened in Excel on Windows must not be one long row. */
const CSV_NEWLINE = '\r\n';

/**
 * A byte-order mark, so a spreadsheet reads the file as UTF-8.
 *
 * Without it Excel guesses a local codepage and every accented Scout name, the
 * degree sign in a product label, and every CJK location arrive mangled.
 */
const CSV_BOM = '\uFEFF';

/** The characters a file-name segment may keep; everything else becomes a dash.

A dot is not kept: `..` is not a label, it is a path element, and a Unit Campaign name is
free text the browser never chose. The only dot in the result is the extension we append.
*/
const FILE_NAME_UNSAFE_RE = /[^A-Za-z0-9_-]+/g;

/** A file name is a label, not a container: a hostile id must not sprawl across it. */
const MAX_FILE_NAME_SEGMENT = 64;

/** The ceiling on the assembled name, not just on each segment inside it. */
const MAX_FILE_NAME_TOTAL = 180;

/** What a file name collapses to when its scope and report name hold nothing usable. */
const FALLBACK_FILE_NAME = 'report';

/** The label block every CSV carries before the table, in print order. */
export const REPORT_HEADER_FIELDS: readonly (readonly [string, (header: ReportHeader) => string])[] = [
  ['Report', (header) => header.report],
  ['Finalization', (header) => header.finalizationId ?? ''],
  ['Generated at', (header) => header.generatedAt],
  ['Filters', (header) => header.filters.join('; ')],
];

/** The scope block: which Unit, Campaign, Profile or event the rows were proven inside. */
export const REPORT_SCOPE_FIELDS: readonly (readonly [string, keyof ReportHeader['scope']])[] = [
  ['Unit', 'unitId'],
  ['Unit Campaign', 'unitCampaignId'],
  ['Campaign', 'campaignId'],
  ['Profile', 'profileId'],
  ['Show & Sell', 'showAndSellId'],
];

/**
 * One cell as CSV text.
 *
 * The text is exactly the screen cell's text (`formatCell`), then neutralized.
 * A money cell that renders as `-$0.01` therefore carries the text marker in the
 * file — Excel would otherwise evaluate it — while the number behind it is the
 * same whole cents the workbook writes.
 */
export function csvCell(kind: ReportCellKind, value: ReportCellValue): string {
  return sanitizeText(formatCell(kind, value));
}

/** The existing neutralization, applied to text the report did not invent. */
function sanitizeText(value: string): string {
  return String(sanitizeReportValue(value));
}

/** Quote one field: embedded quotes double, and the whole field is quoted. */
function quoteField(value: string): string {
  return `"${value.replace(/"/g, '""')}"`;
}

/** One CSV line from already-neutralized field text. */
function csvLine(fields: readonly string[]): string {
  return fields.map(quoteField).join(',');
}

/** The report's own claim about itself, as `Label,value` lines. */
function headerLines(header: ReportHeader): string[] {
  const scopeLines = REPORT_SCOPE_FIELDS.filter(([, key]) => header.scope[key] !== undefined).map(([label, key]) =>
    csvLine([label, sanitizeText(String(header.scope[key]))]),
  );
  const otherLines = REPORT_HEADER_FIELDS.map(([label, read]) => csvLine([label, sanitizeText(read(header))]));
  const versionLines = Object.entries(header.sourceVersions).map(([source, version]) =>
    csvLine(['Source version', sanitizeText(`${source}=${String(version)}`)]),
  );
  return [...otherLines, ...scopeLines, ...versionLines];
}

/** One total as `Total,<label>,<value>` — the value the screen prints under its column. */
function totalLine(total: ReportTotal): string {
  return csvLine(['Total', sanitizeText(total.label), csvCell(total.kind, total.value)]);
}

/** One table of a multi-table report, named so the reader knows which table arrived. */
const CSV_TABLE_LABEL = 'Table';

/** The lines of one table: an optional caption, the labels, then the rows the screen prints. */
function tableBlock(
  columns: readonly ReportColumn[],
  rows: readonly ReportRowData[],
  caption: string,
  nameTable: boolean,
): string[] {
  const lines = nameTable ? [csvLine([CSV_TABLE_LABEL, sanitizeText(caption)])] : [];
  return [
    ...lines,
    csvLine(columns.map((column) => sanitizeText(column.label))),
    ...rows.map((row) => csvLine(rowTextCells(columns, row).map(sanitizeText))),
  ];
}

/**
 * The whole file: header block, blank line, every table with its totals.
 *
 * A report with no rows still writes its columns and its totals, because a blank
 * report is an answer — it says this scope holds nothing — and an empty file is
 * indistinguishable from a download that failed.
 *
 * A multi-table report writes each of its tables, captioned. Which tables a screen
 * showed is which tables the file holds; a file that quietly carried only the first
 * one would be a smaller dataset than the one the reader was shown, and the
 * difference would only surface when someone added up rows in a spreadsheet.
 */
export function buildCsv(subject: ReportEnvelope | ReportDataset): string {
  const tables = datasetTables(subject);
  const nameTables = tables.length > 1;
  const blocks: string[][] = [headerLines(subject.header)];
  for (const section of tables) {
    const { columns, rows, totals } = section.table;
    blocks.push(tableBlock(columns, rows, section.caption, nameTables && section.caption !== ''));
    if (totals.length > 0) blocks.push(totals.map(totalLine));
  }
  return CSV_BOM + blocks.map((block) => block.join(CSV_NEWLINE)).join(CSV_NEWLINE + CSV_NEWLINE) + CSV_NEWLINE;
}

/** One readable, non-escaping segment of a scoped file name. */
function fileNameSegment(value: string): string {
  const cleaned = value
    .replace(FILE_NAME_UNSAFE_RE, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, MAX_FILE_NAME_SEGMENT);
  return cleaned.replace(/-+$/g, '');
}

/** The generation date, as `2026-12-16`, or nothing when the clock is unusable. */
function fileDate(generatedAt: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(generatedAt);
  return match ? match[0] : '';
}

/**
 * A file name scoped to the report it came from.
 *
 * Someone keeps twenty exports from one season, and `report.csv` tells them
 * nothing; the name carries the report, the scope it was asked under, and the
 * day it was generated. Any of those may come from user-entered text — a Unit
 * Campaign name is free text — so every segment is reduced to safe characters
 * and no separator, quote, or path element survives into it.
 */
/**
 * The parts joined into one bounded name.
 *
 * Each segment is capped above, but a report can carry six of them: the assembled name
 * is capped too, or a long campaign name plus five scope ids exceeds what a filesystem
 * accepts and the browser truncates whatever falls off the end — usually the date,
 * sometimes the extension.
 */
function assembledName(parts: readonly string[]): string {
  const joined = parts.filter((part) => part !== '').join('-');
  if (joined === '') return FALLBACK_FILE_NAME;
  // A `fileNameSegment` never begins or ends with a separator, so the slice below
  // cannot leave an empty name; the trailing-hyphen trim is for a slice that cut in
  // the middle of a join.
  return joined.slice(0, MAX_FILE_NAME_TOTAL).replace(/-+$/g, '');
}

export function csvFileName(header: ReportHeader): string {
  const parts = [fileNameSegment(header.report)];
  for (const [, key] of REPORT_SCOPE_FIELDS) {
    const value = header.scope[key];
    if (value !== undefined) parts.push(fileNameSegment(value));
  }
  const date = fileDate(header.generatedAt);
  if (date !== '') parts.push(date);
  return `${assembledName(parts)}.csv`;
}

/**
 * Hands the report to the browser as a download, and revokes the object URL.
 *
 * The revoke runs in `finally`: a click that throws — a blocked pop-in, a
 * detached document — would otherwise leave the whole dataset addressable by a
 * blob URL for the life of the tab.
 */
export function downloadCsv(report: ReportEnvelope | ReportDataset, fileName = csvFileName(report.header)): void {
  downloadBlob(new Blob([buildCsv(report)], { type: 'text/csv;charset=utf-8' }), fileName);
}
