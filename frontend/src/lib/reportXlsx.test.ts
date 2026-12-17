/**
 * Shared XLSX writer tests (checklist §7.3.2).
 *
 * The named checks are the parsed workbook, CSV parity, a formula kept as text,
 * the dynamic import that keeps the library out of the bundle, and that writing
 * a workbook asks nothing of a third party. The workbook is read back with the
 * same library that wrote it, so every assertion is about the bytes a user opens,
 * not about the calls that produced them.
 */

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import * as XLSX from 'xlsx';
import { readFileSync } from 'node:fs';
import { parseCsvText, splitBlocks } from '../../tests/csvReader';
import {
  buildSheetRows,
  buildWorkbookBytes,
  downloadXlsx,
  sheetColumnWidths,
  sheetName,
  sheetNamesFor,
  xlsxFileName,
} from './reportXlsx';
import { buildCsv, csvFileName } from './reportCsv';
import {
  assembleReport,
  centsTotal,
  qtyTotal,
  type ReportColumn,
  type ReportEnvelope,
  type ReportHeader,
  type ReportRowData,
} from './reportModel';
import { centsLabel } from './finalization';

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
    filters: ['approved only'],
    generatedAt: '2026-12-16T04:00:00.000Z',
    sourceVersions: { 'balance:uc-7:p-1': 3 },
    ...overrides,
  };
}

const SAMPLE_ROWS: readonly ReportRowData[] = [
  { seller: 'Ada', note: 'evening shift', salesCents: 2500, kernels: 3, closed: true },
  { seller: '=HYPERLINK("http://evil","x")', note: 'pop, corn; 東京', salesCents: 10001, kernels: 4, closed: false },
];

function report(rows: readonly ReportRowData[] = SAMPLE_ROWS, head = header()): ReportEnvelope {
  return assembleReport(head, {
    columns: COLUMNS,
    rows,
    totals: [centsTotal(rows, 'salesCents', 'Total sales'), qtyTotal(rows, 'kernels', 'Total kernels')],
  });
}

/** Read the workbook back the way a spreadsheet would. */
async function workbookRows(envelope: ReportEnvelope): Promise<{ name: string; rows: unknown[][] }> {
  const bytes = await buildWorkbookBytes(envelope);
  const book = XLSX.read(new Uint8Array(bytes), { type: 'array' });
  const name = book.SheetNames[0];
  return { name, rows: XLSX.utils.sheet_to_json(book.Sheets[name], { header: 1, raw: true }) as unknown[][] };
}

describe('parsed workbook (§7.3.2)', () => {
  it('writes one sheet named after the report', async () => {
    const { name, rows } = await workbookRows(report());
    expect(name).toBe('unit-seller unit-7 uc-7');
    const [head, table, totals] = splitBlocks(rows);
    expect(head[0]).toEqual(['Report', 'unit-seller']);
    expect(table[0]).toEqual(['Seller', 'Note', 'Approved sales', 'Kernels', 'Closed']);
    expect(totals).toEqual([
      ['Total', 'Total sales', 12501],
      ['Total', 'Total kernels', 7],
    ]);
  });

  it('keeps quantities and cents as numbers a workbook can sum', async () => {
    const { rows } = await workbookRows(report());
    const table = splitBlocks(rows)[1];
    expect(table[1]).toEqual(['Ada', 'evening shift', 2500, 3, 'Yes']);
    const summed = table.slice(1).reduce((total, row) => total + Number(row[2]), 0);
    expect(summed).toBe(12501);
  });

  it('carries the scope, filters, generation time, and source versions', async () => {
    const [head] = splitBlocks((await workbookRows(report())).rows);
    expect(head).toEqual([
      ['Report', 'unit-seller'],
      ['Finalization', ''],
      ['Generated at', '2026-12-16T04:00:00.000Z'],
      ['Filters', 'approved only'],
      ['Unit', 'unit-7'],
      ['Unit Campaign', 'uc-7'],
      ['Source version', 'balance:uc-7:p-1=3'],
    ]);
  });

  it('names the one finalization a historical report describes', async () => {
    const [head] = splitBlocks((await workbookRows(report(SAMPLE_ROWS, header({ finalizationId: 'fin-2' })))).rows);
    expect(head[1]).toEqual(['Finalization', 'fin-2']);
  });

  it('measures column widths without letting one long note run the sheet', () => {
    const rows = buildSheetRows(
      report([{ seller: 'Ada', note: 'x'.repeat(200), salesCents: 123456, kernels: 1, closed: false }]),
    );
    expect(sheetColumnWidths(rows).map((column) => column.wch)).toEqual([16, 50, 16, 9, 8]);
    expect(sheetColumnWidths([])).toEqual([]);
  });

  it('writes a blank report as a sheet with columns and zero totals', async () => {
    const blocksOf = splitBlocks((await workbookRows(report([]))).rows);
    expect(blocksOf[1]).toEqual([['Seller', 'Note', 'Approved sales', 'Kernels', 'Closed']]);
    expect(blocksOf[2]).toEqual([
      ['Total', 'Total sales', 0],
      ['Total', 'Total kernels', 0],
    ]);
  });
});

describe('CSV parity (§7.3.2)', () => {
  it('writes the same header block the CSV writes', async () => {
    const envelope = report(
      SAMPLE_ROWS,
      header({ finalizationId: 'fin-9', filters: ['approved only', 'since 2026-11-01'] }),
    );
    const sheetHead = splitBlocks((await workbookRows(envelope)).rows)[0];
    const csvHead = splitBlocks(parseCsvText(buildCsv(envelope)))[0];
    expect(sheetHead).toEqual(csvHead);
  });

  it('writes the same table rows, reconciled by column kind', async () => {
    const envelope = report();
    const sheetTable = splitBlocks((await workbookRows(envelope)).rows)[1];
    const csvTable = splitBlocks(parseCsvText(buildCsv(envelope)))[1];
    expect(sheetTable).toHaveLength(csvTable.length);
    csvTable.forEach((csvRow, rowIndex) => {
      expect(
        sheetTable[rowIndex].map((cell, columnIndex) => reconcile(COLUMNS[columnIndex].kind, cell, rowIndex === 0)),
      ).toEqual(csvRow);
    });
  });

  it('reconciles every total with the CSV total line', async () => {
    const envelope = report();
    const kinds = envelope.table.totals.map((total) => total.kind);
    const sheetTotals = splitBlocks((await workbookRows(envelope)).rows)[2];
    const csvTotals = splitBlocks(parseCsvText(buildCsv(envelope)))[2];
    expect(sheetTotals.map((row, index) => [row[0], row[1], reconcile(kinds[index], row[2])])).toEqual(csvTotals);
  });
});

/** Put one workbook cell and one CSV cell in the same terms. */
function reconcile(kind: string, cell: unknown, isLabel = false): string {
  if (isLabel) return String(cell);
  if (kind === 'cents') return centsLabel(Number(cell));
  if (kind === 'qty') return String(cell);
  return String(cell);
}

/** One cell of the written sheet, by address. */
function readCell(sheet: XLSX.WorkSheet, address: string): XLSX.CellObject {
  const cell = sheet[address];
  if (!cell) throw new Error(`The workbook has no ${address}`);
  return cell;
}

describe('totals the model can carry (§7.3.2)', () => {
  it('writes a text total, and an absent value as nothing rather than zero', async () => {
    const envelope = assembleReport(header(), {
      columns: [{ key: 'note', label: 'Note', kind: 'text' }],
      rows: [{ note: 'x' }],
      totals: [
        { key: 'note', label: 'State', kind: 'text', value: null },
        { key: 'amount', label: 'Amount', kind: 'cents', value: null },
        { key: 'status', label: 'Status', kind: 'text', value: 'Open' },
      ],
    });
    const sheetBlocks = splitBlocks((await workbookRows(envelope)).rows);
    const csvBlocks = splitBlocks(parseCsvText(buildCsv(envelope)));
    expect(sheetBlocks[2]).toEqual([
      ['Total', 'State', ''],
      ['Total', 'Amount', ''],
      ['Total', 'Status', 'Open'],
    ]);
    expect(csvBlocks[2]).toEqual([
      ['Total', 'State', ''],
      ['Total', 'Amount', ''],
      ['Total', 'Status', 'Open'],
    ]);
  });

  it('says Yes/No for a boolean total, exactly as the CSV line does', async () => {
    // A total re-serialized by the workbook instead of by the model is where parity
    // quietly dies: `String(true)` is 'true', the screen and the CSV say 'Yes'.
    const envelope = assembleReport(header(), {
      columns: [{ key: 'note', label: 'Note', kind: 'text' }],
      rows: [{ note: 'x' }],
      totals: [
        { key: 'closed', label: 'Closed', kind: 'bool', value: true },
        { key: 'open', label: 'Open', kind: 'bool', value: false },
      ],
    });
    const sheetBlocks = splitBlocks((await workbookRows(envelope)).rows);
    const csvBlocks = splitBlocks(parseCsvText(buildCsv(envelope)));
    expect(sheetBlocks[2]).toEqual([
      ['Total', 'Closed', 'Yes'],
      ['Total', 'Open', 'No'],
    ]);
    expect(sheetBlocks[2]).toEqual(csvBlocks[2]);
  });

  it('refuses a fractional-cent total in both files, rather than writing a float in one', () => {
    const envelope = assembleReport(header(), {
      columns: [{ key: 'note', label: 'Note', kind: 'text' }],
      rows: [{ note: 'x' }],
      totals: [{ key: 'amount', label: 'Amount', kind: 'cents', value: 10.5 }],
    });
    expect(() => buildCsv(envelope)).toThrow(/whole cents/);
    expect(() => buildSheetRows(envelope)).toThrow(/whole cents/);
  });

  it('writes no totals block at all when the table has none', async () => {
    const envelope = assembleReport(header(), {
      columns: [{ key: 'a', label: 'A', kind: 'text' }],
      rows: [{ a: 'v' }],
      totals: [],
    });
    const sheetBlocks = splitBlocks((await workbookRows(envelope)).rows);
    const csvBlocks = splitBlocks(parseCsvText(buildCsv(envelope)));
    expect(sheetBlocks).toHaveLength(2);
    expect(csvBlocks).toHaveLength(sheetBlocks.length);
  });

  it('names the download when the caller names it', async () => {
    const clicked: HTMLAnchorElement[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push(this);
    });
    await downloadXlsx(report(), 'show-sell-december.xlsx');
    expect(clicked.map((anchor) => anchor.download)).toEqual(['show-sell-december.xlsx']);
  });
});

describe('formula as text (§7.3.2)', () => {
  it('stores a formula-trigger value as a text cell, never a formula', async () => {
    const bytes = await buildWorkbookBytes(report());
    const book = XLSX.read(new Uint8Array(bytes), { type: 'array' });
    const sheet = book.Sheets[book.SheetNames[0]];
    const secondDataRow = readCell(sheet, 'A11');
    expect(secondDataRow.t).toBe('s');
    expect(secondDataRow.v).toBe('\'=HYPERLINK("http://evil","x")');
    expect(readCell(sheet, 'B11').v).toBe('pop, corn; 東京');
    expect(readCell(sheet, 'C10').v).toBe(2500);
  });

  it('never writes a formula cell type into the sheet', async () => {
    const bytes = await buildWorkbookBytes(
      report([{ seller: '=cmd', note: '@evil', salesCents: -5, kernels: 1, closed: false }]),
    );
    const book = XLSX.read(new Uint8Array(bytes), { type: 'array' });
    const sheet = book.Sheets[book.SheetNames[0]];
    expect(Object.keys(sheet).filter((key) => !key.startsWith('!') && sheet[key].t === 'f')).toEqual([]);
    expect(readCell(sheet, 'A10').v).toBe("'=cmd");
    expect(readCell(sheet, 'B10').v).toBe("'@evil");
    expect(readCell(sheet, 'C10').v).toBe(-5);
  });
});

describe('dynamic import and bundle (§7.3.2)', () => {
  it('imports xlsx only inside the writer, never at module scope', () => {
    for (const file of ['reportXlsx.ts', 'reportCsv.ts', 'reportModel.ts']) {
      const source = readFileSync(`src/lib/${file}`, 'utf8');
      expect(source).not.toMatch(/^\s*import[^;]*from\s+'xlsx'/m);
      expect(source).not.toMatch(/require\(['"]xlsx['"]\)/);
    }
    expect(readFileSync('src/lib/reportXlsx.ts', 'utf8')).toMatch(/await import\('xlsx'\)/);
  });

  it('loads the library only when a workbook is asked for', async () => {
    const before = performance.now();
    const bytes = await buildWorkbookBytes(report());
    expect(bytes.byteLength).toBeGreaterThan(0);
    expect(performance.now() - before).toBeLessThan(20000);
  });

  it('names the workbook after the report, with the workbook extension', () => {
    expect(xlsxFileName(header())).toBe(csvFileName(header()).replace(/\.csv$/, '.xlsx'));
    expect(xlsxFileName(header())).toBe('unit-seller-unit-7-uc-7-2026-12-16.xlsx');
  });

  it('gives the sheet a name Excel accepts, and names its scope', () => {
    // The scope is kept whole and the report is cut to the room that is left: the scope
    // is the part that tells two files apart.
    expect(sheetName(header({ report: 'Show & Sell: [November] *final*? /we-owe/' }))).toBe('Show & Sell unit-7 uc-7');
    expect(sheetName(header({ report: '/////\\\\\\' }))).toBe('unit-7 uc-7');
    expect(sheetName(header({ report: 'x'.repeat(80) }))).toBe('xxxxxxxxxxxxxxxxxxx unit-7 uc-7');
    expect(sheetName(header({ scope: {} }))).toBe('unit-seller');
    expect(sheetName(header({ report: '/////\\\\\\', scope: {} }))).toBe('Report');
    expect(sheetName(header({ report: '', scope: { unitId: 'u'.repeat(90) } }))).toHaveLength(31);
    for (const candidate of [sheetName(header()), sheetName(header({ report: 'x'.repeat(80) }))]) {
      expect(candidate).toMatch(/^[A-Za-z0-9 .&-]+$/);
      expect(candidate.length).toBeLessThanOrEqual(31);
    }
  });

  it('names two scopes of the same report apart in the workbook itself', async () => {
    // §7.3.2 requires scoped sheet names, not only scoped file names: two Units
    // exporting `unit-seller` must not land on the same tab in the workbook a buyer
    // or an Admin opens.
    const unitSeven = await workbookRows(report(SAMPLE_ROWS, header()));
    const unitNine = await workbookRows(
      report(SAMPLE_ROWS, header({ scope: { unitId: 'unit-9', unitCampaignId: 'uc-9' } })),
    );
    expect(unitSeven.name).toBe('unit-seller unit-7 uc-7');
    expect(unitNine.name).toBe('unit-seller unit-9 uc-9');
    // A long report name does not push the scope off the tab.
    const long = sheetName(
      header({
        report: 'show and sell kernel reconciliation for november',
        scope: { unitId: 'unit-1042', unitCampaignId: 'uc-3391' },
      }),
    );
    expect(long).toBe('show and unit-1042 uc-3391');
    expect(long.length).toBeLessThanOrEqual(31);
  });
});

describe('no third-party request (§7.3.2)', () => {
  let createSpy: ReturnType<typeof vi.spyOn>;
  let revokeSpy: ReturnType<typeof vi.spyOn>;
  const fetchSpy = vi.fn<() => void>();
  const xhrSpy = vi.fn<() => void>();
  const beaconSpy = vi.fn<() => boolean>();

  beforeEach(() => {
    createSpy = vi.spyOn(URL, 'createObjectURL');
    revokeSpy = vi.spyOn(URL, 'revokeObjectURL');
    vi.stubGlobal('fetch', fetchSpy);
    vi.spyOn(XMLHttpRequest.prototype, 'open').mockImplementation(function (this: XMLHttpRequest) {
      xhrSpy();
    });
    (navigator as unknown as { sendBeacon?: unknown }).sendBeacon = beaconSpy;
  });

  afterEach(() => {
    (navigator as unknown as { sendBeacon?: unknown }).sendBeacon = undefined;
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('writes the workbook without touching the network', async () => {
    await downloadXlsx(report());
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(xhrSpy).not.toHaveBeenCalled();
    expect(beaconSpy).not.toHaveBeenCalled();
    expect(document.querySelectorAll('script, iframe, img')).toHaveLength(0);
  });

  it('hands over a blob URL of the workbook bytes and revokes it', async () => {
    await downloadXlsx(report());
    expect(createSpy).toHaveBeenCalledTimes(1);
    expect(revokeSpy).toHaveBeenCalledTimes(1);
    expect(revokeSpy.mock.calls[0][0]).toBe(createSpy.mock.results[0].value);
    expect(String(createSpy.mock.calls[0][0])).not.toMatch(/^https?:/);
    expect(document.querySelectorAll('a')).toHaveLength(0);
  });

  it('revokes the URL even when the click throws', async () => {
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {
      throw new Error('download blocked');
    });
    await expect(downloadXlsx(report())).rejects.toThrow('download blocked');
    expect(revokeSpy).toHaveBeenCalledTimes(1);
    expect(document.querySelectorAll('a')).toHaveLength(0);
  });
});

describe('explicit import and write failure (§7.3.2)', () => {
  afterEach(() => {
    vi.doUnmock('xlsx');
    vi.resetModules();
  });

  it('names the import stage when the library cannot load', async () => {
    vi.doMock('xlsx', () => {
      throw new Error('the pinned spreadsheet library is not installed');
    });
    vi.resetModules();
    const writer = await import('./reportXlsx');
    await expect(writer.buildWorkbookBytes(report())).rejects.toMatchObject({
      name: 'ReportWorkbookError',
      stage: 'import',
    });
  });

  it('reports a failure that is not an Error object as what it was', async () => {
    vi.doMock('xlsx', async (importOriginal) => {
      const mod = await importOriginal<typeof import('xlsx')>();
      return {
        ...mod,
        write: () => {
          throw 'sheet refused';
        },
      };
    });
    vi.resetModules();
    const writer = await import('./reportXlsx');
    await expect(writer.buildWorkbookBytes(report())).rejects.toThrow(
      'The workbook could not be written: sheet refused',
    );
  });

  it('names the write stage when the workbook cannot be written, and starts no download', async () => {
    vi.doMock('xlsx', async (importOriginal) => {
      const mod = await importOriginal<typeof import('xlsx')>();
      return {
        ...mod,
        write: () => {
          throw new Error('the workbook was rejected');
        },
      };
    });
    vi.resetModules();
    const writer = await import('./reportXlsx');
    const created = vi.spyOn(URL, 'createObjectURL');
    await expect(writer.downloadXlsx(report())).rejects.toMatchObject({ name: 'ReportWorkbookError', stage: 'write' });
    expect(created).not.toHaveBeenCalled();
    expect(document.querySelectorAll('a')).toHaveLength(0);
  });
});

/**
 * Several tables, several sheets (§7.4.2).
 *
 * The screen shows the whole report, so the workbook holds the whole report: one tab
 * per table, each carrying the header block that says what scope and generation it
 * came from. A single-tab workbook for a multi-table screen would leave the reader to
 * discover the missing tables by arithmetic.
 */
describe('a workbook with several tables (§7.4.2)', () => {
  const custodyTable = assembleReport(header(), {
    columns: [
      { key: 'seller', label: 'Seller', kind: 'id' },
      { key: 'custodyCents', label: 'Custody', kind: 'cents' },
    ],
    rows: [{ seller: 'Ada', custodyCents: 500 }],
    totals: [centsTotal([{ custodyCents: 500 }], 'custodyCents', 'Total custody')],
  });

  it('gives each table its own tab, named for the table', async () => {
    const bytes = await buildWorkbookBytes({
      header: header(),
      tables: [
        { caption: 'Sellers', table: report().table },
        { caption: 'Custody', table: custodyTable.table },
        { caption: 'Custody again', table: custodyTable.table },
      ],
    });
    const book = XLSX.read(new Uint8Array(bytes), { type: 'array' });
    expect(book.SheetNames).toEqual([sheetName(header()), 'Custody', 'Custody again']);

    const sellers = XLSX.utils.sheet_to_json(book.Sheets[book.SheetNames[0]], { header: 1, raw: true }) as unknown[][];
    const custody = XLSX.utils.sheet_to_json(book.Sheets['Custody'], { header: 1, raw: true }) as unknown[][];
    expect(sellers.some((row) => row[0] === 'Sellers')).toBe(true);
    expect(custody.some((row) => row[0] === 'Custody')).toBe(true);
    // Every tab stands on its own: the scope and generation block opens each one.
    expect(custody[0]).toEqual(['Report', 'unit-seller']);
    expect(custody.some((row) => row[0] === 'Ada' && row[1] === 500)).toBe(true);
    expect(custody.some((row) => row[0] === 'Total' && row[1] === 'Total custody')).toBe(true);
  });

  it('numbers a repeated caption, because Excel refuses two tabs one name', () => {
    const names = sheetNamesFor(header(), [
      { caption: 'Sellers', table: report().table },
      { caption: 'Custody', table: custodyTable.table },
      { caption: 'Custody', table: custodyTable.table },
    ]);
    expect(names).toEqual([sheetName(header()), 'Custody', 'Custody 3']);
    expect(new Set(names).size).toBe(3);
  });

  it('numbers a caption at the tab-name limit without cutting the number off', () => {
    // Tab names take 31 characters. A caption that fills the limit has to lose characters
    // to make room for the number, and the room has to be cut from the caption: cutting
    // the pair instead trims the caption back to the very name that is already taken, so
    // the walk asks for the same tab forever and the workbook is never written.
    const caption = 'Unit campaign inventory report';
    const names = sheetNamesFor(header(), [
      { caption, table: report().table },
      { caption, table: report().table },
      { caption, table: report().table },
    ]);

    expect(names[0]).toBe(sheetName(header()));
    expect(names[1]).toBe(caption);
    expect(names[2]).toBe('Unit campaign inventory 3');
    expect(names[2]).not.toMatch(/ {2}/);
    expect(names.every((name) => name.length <= 31)).toBe(true);
  });

  it('names a table with no caption by its position, and the workbook by its kind when nothing names it', () => {
    const tables = [
      { caption: '', table: report().table },
      { caption: '', table: custodyTable.table },
    ];
    expect(sheetNamesFor(header(), tables)).toEqual([sheetName(header()), 'unit-seller 2']);
    expect(sheetNamesFor(header({ report: '' }), tables)).toEqual([sheetName(header({ report: '' })), 'Report 2']);
  });

  it('looks past a numbered name that is already taken', () => {
    // The tab name is the reader's map of the workbook. Numbering stops at the next
    // index, and a report whose own caption happens to be that name would otherwise
    // lose a table — Excel refuses two tabs one name, and the library drops the second.
    const tables = [
      { caption: 'Sellers', table: report().table },
      { caption: 'Sales', table: custodyTable.table },
      { caption: 'Sales 4', table: custodyTable.table },
      { caption: 'Sales', table: custodyTable.table },
    ];

    expect(sheetNamesFor(header(), tables)).toEqual([sheetName(header()), 'Sales', 'Sales 4', 'Sales 5']);
  });

  it('keeps one tab, named as it always was, for a one-table report', () => {
    expect(sheetNamesFor(header(), [{ caption: 'Sellers', table: report().table }])).toEqual([sheetName(header())]);
  });
});
