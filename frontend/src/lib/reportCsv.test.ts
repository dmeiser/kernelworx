/**
 * Shared CSV writer tests (checklist §7.3.1).
 *
 * The named checks are injection neutralization, Unicode, separator handling,
 * the blank report, scoped file names, the total line, and object-URL cleanup.
 * Every assertion reads the bytes the writer produced — a spreadsheet would read
 * the same bytes — rather than the call that started the download.
 */

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { everyFieldQuoted, parseCsvText, splitBlocks } from '../../tests/csvReader';
import { buildCsv, csvCell, csvFileName, downloadCsv } from './reportCsv';
import {
  assembleReport,
  centsTotal,
  qtyTotal,
  rowTextCells,
  type ReportColumn,
  type ReportEnvelope,
  type ReportHeader,
  type ReportRowData,
} from './reportModel';

const COLUMNS: readonly ReportColumn[] = [
  { key: 'seller', label: 'Seller', kind: 'id' },
  { key: 'note', label: 'Note', kind: 'text' },
  { key: 'salesCents', label: 'Approved sales', kind: 'cents' },
  { key: 'kernels', label: 'Kernels', kind: 'qty' },
  { key: 'closed', label: 'Closed', kind: 'bool' },
];

function header(overrides: Partial<ReportHeader> = {}): ReportHeader {
  return {
    report: 'unit-seller',
    scope: { unitId: 'unit-7', unitCampaignId: 'uc-7' },
    filters: ['since 2026-11-01', 'approved only'],
    generatedAt: '2026-12-16T04:00:00.000Z',
    sourceVersions: { 'balance:uc-7:p-1': 3 },
    ...overrides,
  };
}

function report(
  rows: readonly ReportRowData[],
  columns: readonly ReportColumn[] = COLUMNS,
  head = header(),
): ReportEnvelope {
  const totals = columns.some((column) => column.key === 'salesCents')
    ? [centsTotal(rows, 'salesCents', 'Total sales'), qtyTotal(rows, 'kernels', 'Total kernels')]
    : [];
  return assembleReport(head, { columns, rows, totals });
}

const SAMPLE_ROWS: readonly ReportRowData[] = [
  { seller: 'Ada', note: 'evening shift', salesCents: 2500, kernels: 3, closed: true },
  { seller: 'Bo', note: '', salesCents: 10001, kernels: 4, closed: false },
];

describe('CSV injection neutralization (§7.3.1)', () => {
  it('neutralizes every formula trigger the existing export neutralizes', () => {
    const triggers = ['=1+1', '+1+1', '-2+3', '@SUM(A1)', '\tsneaky', '\rsneaky'];
    for (const value of triggers) {
      expect(csvCell('text', value)).toBe(`'${value}`);
    }
  });

  it('keeps an ordinary value untouched', () => {
    expect(csvCell('text', 'Ada Lovelace')).toBe('Ada Lovelace');
    expect(csvCell('bool', true)).toBe('Yes');
    expect(csvCell('text', null)).toBe('');
  });

  it('carries the marker on a negative money cell, which Excel would otherwise evaluate', () => {
    expect(csvCell('cents', -1)).toBe("'-" + '$0.01');
  });

  it('writes the marker into the file, not just the cell', () => {
    const rows = parseCsvText(
      buildCsv(
        report([
          { seller: 'Ada', note: '=HYPERLINK("http://evil","click")', salesCents: 100, kernels: 1, closed: false },
        ]),
      ),
    );
    const table = splitBlocks(rows)[1];
    expect(table[1][1]).toBe('\'=HYPERLINK("http://evil","click")');
    // The quotes inside the field survived doubling and re-parsing exactly once.
    expect(table[1][1]).toContain('"http://evil"');
  });

  it('neutralizes a column label too, since labels are free text', () => {
    const rows = parseCsvText(buildCsv(report([], [{ key: 'a', label: '=cmd', kind: 'text' }], header())));
    expect(splitBlocks(rows)[1][0][0]).toBe("'=cmd");
  });
});

describe('CSV quoting (§7.3.1)', () => {
  it('quotes every field of every record, which is what the reader relies on', () => {
    const lines = buildCsv(report(SAMPLE_ROWS))
      .replace(/^\uFEFF/, '')
      .split(/\r\n(?=(?:[^"]*"[^"]*")*[^"]*$)/);
    expect(lines.filter((line) => line !== '').every(everyFieldQuoted)).toBe(true);
  });

  it('keeps a comma inside one field, where counting separators would count fields wrong', () => {
    const rows = parseCsvText(
      buildCsv(
        report([{ seller: 'Ada', note: 'evening shift, then home', salesCents: 250, kernels: 1, closed: true }]),
      ),
    );
    expect(splitBlocks(rows)[1][1][1]).toBe('evening shift, then home');
    const records = buildCsv(
      report([{ seller: 'Ada', note: 'evening, home', salesCents: 250, kernels: 1, closed: true }]),
    )
      .replace(/^\uFEFF/, '')
      .split(/\r\n(?=(?:[^"]*"[^"]*")*[^"]*$)/);
    const row = records.find((record) => record.includes('evening, home')) ?? '';
    expect(row).not.toBe('');
    // Five quoted fields, six commas — counting separators calls this row unquoted,
    // which is exactly the row the quoting exists for.
    expect((row.match(/,/g) ?? []).length).toBe(5);
    expect(everyFieldQuoted(row)).toBe(true);
  });
});

describe('CSV Unicode and separators (§7.3.1)', () => {
  it('carries a byte-order mark so a spreadsheet reads UTF-8', () => {
    expect(buildCsv(report(SAMPLE_ROWS)).startsWith('\uFEFF')).toBe(true);
  });

  it('round-trips accented, CJK, and emoji text unchanged', () => {
    const note = 'José — 東京 🍿 °C';
    const rows = parseCsvText(buildCsv(report([{ seller: 'Zoë', note, salesCents: 1, kernels: 1, closed: false }])));
    const table = splitBlocks(rows)[1];
    expect(table[1][0]).toBe('Zoë');
    expect(table[1][1]).toBe(note);
  });

  it('keeps commas, semicolons, tabs and newlines inside one field', () => {
    const note = 'pop, corn; salty\tbig\nbulk';
    const rows = parseCsvText(buildCsv(report([{ seller: 'A,B', note, salesCents: 1, kernels: 1, closed: false }])));
    const table = splitBlocks(rows)[1];
    expect(table[1][0]).toBe('A,B');
    expect(table[1][1]).toBe(note);
    expect(table[1]).toHaveLength(COLUMNS.length);
  });

  it('uses CRLF between records', () => {
    const text = buildCsv(report(SAMPLE_ROWS));
    expect(text).toContain('\r\n');
    expect(text).not.toMatch(/[^\r]\n[^\r]/);
  });
});

describe('CSV layout: header, table, totals (§7.3.1)', () => {
  it('states the scope, filters, generation time, and source versions', () => {
    const [head] = splitBlocks(parseCsvText(buildCsv(report(SAMPLE_ROWS))));
    expect(head).toEqual([
      ['Report', 'unit-seller'],
      ['Finalization', ''],
      ['Generated at', '2026-12-16T04:00:00.000Z'],
      ['Filters', 'since 2026-11-01; approved only'],
      ['Unit', 'unit-7'],
      ['Unit Campaign', 'uc-7'],
      ['Source version', 'balance:uc-7:p-1=3'],
    ]);
  });

  it('names the one finalization a historical report describes', () => {
    const [head] = splitBlocks(
      parseCsvText(buildCsv(report(SAMPLE_ROWS, COLUMNS, header({ finalizationId: 'fin-3' })))),
    );
    expect(head[1]).toEqual(['Finalization', 'fin-3']);
  });

  it('prints the table with the same text cells the screen prints', () => {
    const table = splitBlocks(parseCsvText(buildCsv(report(SAMPLE_ROWS))))[1];
    expect(table[0]).toEqual(['Seller', 'Note', 'Approved sales', 'Kernels', 'Closed']);
    const expected = SAMPLE_ROWS.map((row) => rowTextCells(COLUMNS, row));
    expect(table.slice(1)).toEqual(expected);
    expect(table[1]).toEqual(['Ada', 'evening shift', '$25.00', '3', 'Yes']);
  });

  it('writes each total with the value the screen shows under its column', () => {
    const [, , totals] = splitBlocks(parseCsvText(buildCsv(report(SAMPLE_ROWS))));
    expect(totals).toEqual([
      ['Total', 'Total sales', '$125.01'],
      ['Total', 'Total kernels', '7'],
    ]);
  });

  it('keeps money as the display of whole cents, never a float', () => {
    const table = splitBlocks(
      parseCsvText(buildCsv(report([{ seller: 'Ada', note: '', salesCents: 10001, kernels: 1, closed: false }]))),
    )[1];
    expect(table[1][2]).toBe('$100.01');
  });
});

describe('CSV blank report (§7.3.1)', () => {
  it('still writes the header, the columns, and the zero totals', () => {
    const blocksOf = splitBlocks(parseCsvText(buildCsv(report([]))));
    expect(blocksOf[1]).toEqual([['Seller', 'Note', 'Approved sales', 'Kernels', 'Closed']]);
    expect(blocksOf[2]).toEqual([
      ['Total', 'Total sales', '$0.00'],
      ['Total', 'Total kernels', '0'],
    ]);
  });

  it('writes a file with columns when the table has no totals at all', () => {
    const blocksOf = splitBlocks(
      parseCsvText(buildCsv(report([{ a: 'only' }], [{ key: 'a', label: 'A', kind: 'text' }]))),
    );
    expect(blocksOf).toHaveLength(2);
    expect(blocksOf[1][1]).toEqual(['only']);
  });
});

describe('CSV scoped file names (§7.3.1)', () => {
  it('names the report, its scope, and the day it was generated', () => {
    expect(csvFileName(header())).toBe('unit-seller-unit-7-uc-7-2026-12-16.csv');
  });

  it('reduces a free-text id to safe characters', () => {
    const name = csvFileName(
      header({
        report: '../../etc/passwd',
        scope: { unitCampaignId: 'Pop "Corn", LLC/../x' },
        generatedAt: 'not-a-date',
      }),
    );
    expect(name).toBe('etc-passwd-Pop-Corn-LLC-x.csv');
    expect(name).not.toContain('/');
    expect(name).not.toContain('"');
    expect(name).not.toContain('\n');
  });

  it('drops a date it cannot read and falls back when nothing is nameable', () => {
    expect(csvFileName(header({ generatedAt: 'yesterday' }))).toBe('unit-seller-unit-7-uc-7.csv');
    expect(csvFileName(header({ report: '???', scope: {}, generatedAt: 'yesterday' }))).toBe('report.csv');
  });

  it('bounds the assembled name, not only each segment inside it', () => {
    const name = csvFileName(
      header({
        report: 'r'.repeat(64),
        scope: {
          unitId: 'u'.repeat(64),
          unitCampaignId: 'c'.repeat(64),
          campaignId: 'a'.repeat(64),
          profileId: 'p'.repeat(64),
          showAndSellId: 's'.repeat(64),
        },
        generatedAt: '2026-12-16T04:00:00.000Z',
      }),
    );
    // Six capped segments still assemble past what a filesystem accepts, and the
    // browser then truncates whatever falls off the end — the date, or the extension.
    expect(name.length).toBeLessThanOrEqual(184);
    expect(name.endsWith('.csv')).toBe(true);
    expect(name).not.toMatch(/-\.csv$/);
  });

  it('bounds a runaway scope value', () => {
    expect(csvFileName(header({ scope: { unitId: 'x'.repeat(500) } }))).toBe(
      `unit-seller-${'x'.repeat(64)}-2026-12-16.csv`,
    );
  });
});

describe('CSV download and object-URL cleanup (§7.3.1)', () => {
  let createSpy: ReturnType<typeof vi.spyOn>;
  let revokeSpy: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    createSpy = vi.spyOn(URL, 'createObjectURL');
    revokeSpy = vi.spyOn(URL, 'revokeObjectURL');
  });

  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('revokes the object URL after the click', () => {
    downloadCsv(report(SAMPLE_ROWS));
    expect(createSpy).toHaveBeenCalledTimes(1);
    expect(revokeSpy).toHaveBeenCalledTimes(1);
    expect(revokeSpy.mock.calls[0][0]).toBe(createSpy.mock.results[0].value);
    expect(document.querySelectorAll('a')).toHaveLength(0);
  });

  it('revokes the object URL even when the click throws', () => {
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {
      throw new Error('download blocked');
    });
    expect(() => downloadCsv(report(SAMPLE_ROWS))).toThrow('download blocked');
    expect(revokeSpy).toHaveBeenCalledTimes(1);
    expect(document.querySelectorAll('a')).toHaveLength(0);
  });

  it('names the download after the report unless the caller names it', () => {
    const clicked: HTMLAnchorElement[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push(this);
    });
    downloadCsv(report(SAMPLE_ROWS));
    downloadCsv(report(SAMPLE_ROWS), 'seller-november.csv');
    expect(clicked.map((anchor) => anchor.download)).toEqual([
      'unit-seller-unit-7-uc-7-2026-12-16.csv',
      'seller-november.csv',
    ]);
  });

  it('serves a text/csv blob and nothing else', () => {
    const blobs: Blob[] = [];
    createSpy.mockImplementation((input: Blob | MediaSource) => {
      blobs.push(input as Blob);
      return 'blob:kernelworx/csv';
    });
    downloadCsv(report(SAMPLE_ROWS));
    expect(blobs).toHaveLength(1);
    expect(blobs[0].type).toBe('text/csv;charset=utf-8');
    expect(blobs[0].size).toBeGreaterThan(0);
  });
});

/**
 * A report whose screen shows several tables writes every one of them (§7.4.2).
 *
 * The download exists so a reader can add the rows up themselves. A file that held
 * only the screen's leading table is a smaller dataset than the one the reader was
 * shown, and the difference surfaces only as someone's arithmetic disagreeing with
 * the screen — so the file names each table it carries.
 */
describe('CSV of a report with several tables (§7.4.2)', () => {
  const custodyTable = assembleReport(header(), {
    columns: [
      { key: 'seller', label: 'Seller', kind: 'id' },
      { key: 'custodyCents', label: 'Custody', kind: 'cents' },
    ],
    rows: [{ seller: 'Ada', custodyCents: 500 }],
    totals: [centsTotal([{ custodyCents: 500 }], 'custodyCents', 'Total custody')],
  });

  it('writes every table, captioned, with its own rows and totals', () => {
    const rows = parseCsvText(
      buildCsv({
        header: header(),
        tables: [
          { caption: 'Sellers', table: report(SAMPLE_ROWS).table },
          { caption: 'Custody', table: custodyTable.table },
        ],
      }),
    );
    const texts = rows.map((row) => row.join('|'));

    expect(texts).toContain('Table|Sellers');
    expect(texts).toContain('Table|Custody');
    expect(texts).toContain('Seller|Note|Approved sales|Kernels|Closed');
    expect(texts).toContain('Seller|Custody');
    expect(texts.filter((line) => line.startsWith('Ada|')).length).toBe(2);
    expect(texts).toContain('Total|Total sales|$125.01');
    expect(texts).toContain('Total|Total kernels|7');
    expect(texts).toContain('Total|Total custody|$5.00');
  });

  it('names only the tables that carry a caption, and writes the rest in screen order', () => {
    const rows = parseCsvText(
      buildCsv({
        header: header(),
        tables: [
          { caption: 'Sellers', table: report(SAMPLE_ROWS).table },
          { caption: '', table: custodyTable.table },
        ],
      }),
    );
    const texts = rows.map((row) => row.join('|'));
    expect(texts.filter((line) => line.startsWith('Table|'))).toEqual(['Table|Sellers']);
    expect(texts).toContain('Seller|Custody');
  });

  it('leaves a one-table file exactly as it was, with no caption line', () => {
    const envelope = report(SAMPLE_ROWS);
    expect(buildCsv(envelope)).toBe(
      buildCsv({ header: envelope.header, tables: [{ caption: '', table: envelope.table }] }),
    );
    expect(buildCsv(envelope)).not.toContain('"Table"');
  });
});
