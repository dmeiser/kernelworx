import { downloadBlob, sanitizeReportValue } from './reportExport';
import {
  datasetTables,
  formatCell,
  measureReportDataset,
  ReportBudgetError,
  reportBudgetMessage,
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

const CSV_NEWLINE = '\r\n';

const CSV_BOM = '\uFEFF';

const FILE_NAME_UNSAFE_RE = /[^A-Za-z0-9_-]+/g;

const MAX_FILE_NAME_SEGMENT = 64;

const MAX_FILE_NAME_TOTAL = 180;

const FALLBACK_FILE_NAME = 'report';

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

export function csvCell(kind: ReportCellKind, value: ReportCellValue): string {
  return sanitizeText(formatCell(kind, value));
}

function sanitizeText(value: string): string {
  return String(sanitizeReportValue(value));
}

function quoteField(value: string): string {
  return `"${value.replace(/"/g, '""')}"`;
}

function csvLine(fields: readonly string[]): string {
  return fields.map(quoteField).join(',');
}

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

function totalLine(total: ReportTotal): string {
  return csvLine(['Total', sanitizeText(total.label), csvCell(total.kind, total.value)]);
}

const CSV_TABLE_LABEL = 'Table';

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

export function buildCsv(subject: ReportEnvelope | ReportDataset): string {
  const budget = measureReportDataset(subject, 'csv');
  if (budget.exceeded) {
    throw new ReportBudgetError(budget, reportBudgetMessage(budget, 'csv'));
  }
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

function fileNameSegment(value: string): string {
  const cleaned = value
    .replace(FILE_NAME_UNSAFE_RE, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, MAX_FILE_NAME_SEGMENT);
  return cleaned.replace(/-+$/g, '');
}

function fileDate(generatedAt: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(generatedAt);
  return match ? match[0] : '';
}

function assembledName(parts: readonly string[]): string {
  const joined = parts.filter((part) => part !== '').join('-');
  if (joined === '') return FALLBACK_FILE_NAME;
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

export function downloadCsv(report: ReportEnvelope | ReportDataset, fileName = csvFileName(report.header)): void {
  downloadBlob(new Blob([buildCsv(report)], { type: 'text/csv;charset=utf-8' }), fileName);
}
