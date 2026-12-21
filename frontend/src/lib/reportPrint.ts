import { REPORT_SCOPE_FIELDS } from './reportCsv';
import {
  formatCell,
  measureReportDataset,
  ReportBudgetError,
  reportBudgetMessage,
  type ReportEnvelope,
  type ReportHeader,
  type ReportTable,
} from './reportModel';

export interface ReportPrintSection {
  caption: string;
  table: ReportTable;
}

const ESCAPES: Readonly<Record<string, string>> = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' };

function escapeHtml(value: string): string {
  return value.replace(/[&<>"]/g, (character) => ESCAPES[character] ?? character);
}

function scopeLine(header: ReportHeader): string {
  const parts: string[] = [];
  for (const [label, key] of REPORT_SCOPE_FIELDS) {
    const value = header.scope[key];
    if (value) parts.push(`${label} ${value}`);
  }
  return parts.join(' · ');
}

function headerHtml(title: string, header: ReportHeader): string {
  const filters = header.filters.length === 0 ? 'none' : header.filters.join(', ');
  const sourceCount = String(Object.keys(header.sourceVersions).length);
  const finalization =
    header.finalizationId === undefined ? '' : `<li>Finalization ${escapeHtml(header.finalizationId)}</li>`;
  return `<header><h1>${escapeHtml(title)}</h1><ul>
<li>Scope ${escapeHtml(scopeLine(header))}</li>
<li>Filters ${escapeHtml(filters)}</li>
<li>Generated ${escapeHtml(header.generatedAt)}</li>
<li>Assembled from ${sourceCount} source records</li>
${finalization}</ul></header>`;
}

function tableHtml(section: ReportPrintSection, index: number): string {
  const sectionId = `section-${String(index + 1)}`;
  const head = section.table.columns.map((column) => `<th scope="col">${escapeHtml(column.label)}</th>`).join('');
  const body = section.table.rows
    .map(
      (row) =>
        `<tr>${section.table.columns.map((column) => `<td>${escapeHtml(formatCell(column.kind, row[column.key] ?? null))}</td>`).join('')}</tr>`,
    )
    .join('');
  const totals = new Map(section.table.totals.map((total) => [total.key, total]));
  const foot =
    section.table.totals.length === 0
      ? ''
      : `<tfoot><tr>${section.table.columns
          .map((column, columnIndex) => {
            const total = totals.get(column.key);
            if (total !== undefined) return `<td>${escapeHtml(formatCell(total.kind, total.value))}</td>`;
            return `<td>${columnIndex === 0 ? 'Total' : ''}</td>`;
          })
          .join('')}</tr></tfoot>`;
  const heading = section.caption === '' ? '' : `<h2 id="${sectionId}">${escapeHtml(section.caption)}</h2>`;
  const named = section.caption === '' ? '' : ` aria-labelledby="${sectionId}"`;
  return `<section>${heading}<table${named}><thead><tr>${head}</tr></thead><tbody>${body}</tbody>${foot}</table></section>`;
}

export function reportPrintHtml(
  title: string,
  envelope: ReportEnvelope,
  sections: readonly ReportPrintSection[],
): string {
  const budget = measureReportDataset({ header: envelope.header, tables: sections }, 'print');
  if (budget.exceeded) {
    throw new ReportBudgetError(budget, reportBudgetMessage(budget, 'print'));
  }
  return [
    '<!doctype html><html lang="en"><head><meta charset="utf-8">',
    `<title>${escapeHtml(title)}</title>`,
    '<style>body{font:12pt/1.4 system-ui;margin:1cm}h1{font-size:16pt;margin:0 0 .2cm}h2{font-size:13pt;margin:.6cm 0 .2cm}',
    'header ul{margin:0;padding-left:1.2cm;color:#444}table{border-collapse:collapse;width:100%}',
    'th,td{border:1px solid #999;padding:.15cm .2cm;text-align:left}tfoot td{font-weight:700}',
    '@page{size:A4 landscape;margin:1cm}</style></head><body>',
    headerHtml(title, envelope.header),
    ...sections.map((section, index) => tableHtml(section, index)),
    '</body></html>',
  ].join('');
}
