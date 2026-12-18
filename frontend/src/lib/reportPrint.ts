/**
 * A report as a printable sheet (checklist §7.4.1, BROWSER §6).
 *
 * Native print is one of the four controls, and what it opens has to be the report
 * the screen is showing — the same rows, the same totals, the same scope and
 * generated-at line — not a re-arrangement the print path invented. So this builds
 * the document out of the assembler's own `ReportTable`s and formats every cell
 * through `formatCell`, exactly as the screen and the CSV do.
 *
 * The sheet carries every section of the report. A screen whose CSV holds one
 * table (the writers take one envelope) still prints all of them, which is why the
 * sections are passed in rather than read back out of a single envelope.
 *
 * Nothing here is dynamic: no script, no remote asset, no layout that depends on
 * screen width. A print sheet is paper.
 */

import { REPORT_SCOPE_FIELDS } from './reportCsv';
import { formatCell, type ReportEnvelope, type ReportHeader, type ReportTable } from './reportModel';

/** One named table of a printed report. */
export interface ReportPrintSection {
  caption: string;
  table: ReportTable;
}

const ESCAPES: Readonly<Record<string, string>> = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' };

function escapeHtml(value: string): string {
  return value.replace(/[&<>"]/g, (character) => ESCAPES[character] ?? character);
}

/** The scope line, in the same words the CSV header writes. */
function scopeLine(header: ReportHeader): string {
  const parts: string[] = [];
  for (const [label, key] of REPORT_SCOPE_FIELDS) {
    const value = header.scope[key];
    if (value) parts.push(`${label} ${value}`);
  }
  return parts.join(' · ');
}

/** The header block: what this sheet is, what it was filtered by, and what it was assembled from. */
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

/** One table, with its caption and its totals as a tfoot of the same columns. */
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
            // The word that says this row is the totals and not another Scout's line:
            // the screen and the CSV both speak it, and a foot of bare numbers under
            // unlabelled columns is the one thing a reader cannot recover on paper.
            if (total !== undefined) return `<td>${escapeHtml(formatCell(total.kind, total.value))}</td>`;
            return `<td>${columnIndex === 0 ? 'Total' : ''}</td>`;
          })
          .join('')}</tr></tfoot>`;
  const heading = section.caption === '' ? '' : `<h2 id="${sectionId}">${escapeHtml(section.caption)}</h2>`;
  const named = section.caption === '' ? '' : ` aria-labelledby="${sectionId}"`;
  return `<section>${heading}<table${named}><thead><tr>${head}</tr></thead><tbody>${body}</tbody>${foot}</table></section>`;
}

/** The whole print document for one assembled report. */
export function reportPrintHtml(
  title: string,
  envelope: ReportEnvelope,
  sections: readonly ReportPrintSection[],
): string {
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
