/**
 * Self-tests for the §7.4.7 reporting fixtures and parsers.
 *
 * A fixture nothing proves works is a claim, and a parser used by only one suite is
 * that suite's opinion about a file format. So this file walks every fixture through
 * the loader and the writers it exists to feed, and reads every artifact back with
 * the shared reader. If a fixture stops meaning what its name says, or a reader stops
 * reading what the writer writes, this suite goes red before the §7.4.1-3 UI suites
 * inherit the mistake.
 *
 * The hygiene half of the work order — committed fixtures carry no real customer data
 * or credentials — is checked against the repository by
 * `tests/unit/reportFixtureHygiene.test.ts`, which runs in the `guards` job.
 */

import { describe, expect, it } from 'vitest';
import { buildCsv } from '../../src/lib/reportCsv';
import { buildWorkbookBytes } from '../../src/lib/reportXlsx';
import { buildCalendar } from '../../src/lib/reportIcs';
import { buildSalesSheetHtml } from '../../src/lib/printDocuments';
import { loadReportDataset, ReportLoadError } from '../../src/lib/reportLoader';
import { collectVersions, ReportValidationError, type VersionSource } from '../../src/lib/reportValidation';
import {
  centsTotal,
  qtyTotal,
  type ReportColumn,
  type ReportEnvelope,
  type ReportHeader,
  type ReportRowData,
} from '../../src/lib/reportModel';
import {
  adminOrderLines,
  councilNeedsAllocations,
  denverDstInvites,
  forbiddenPageFetcher,
  FORMULA_INJECTION_VALUES,
  invite,
  missingCursorFetcher,
  noSalesEvent,
  pagedFetcher,
  participantCreditRows,
  participantOrderLines,
  pendingAllocationRows,
  QR_IMAGE_DATA_URL,
  qrImageResponder,
  repeatingPageFetcher,
  UNICODE_VALUES,
  versionMismatchOrderLines,
} from './datasets';
import {
  everyFieldQuoted,
  parseCsvText,
  parseIcs,
  parsePrintHtml,
  parseWorkbookRows,
  splitBlocks,
  unfoldIcs,
  unescapeIcs,
} from './artifactReaders';

const COLUMNS: readonly ReportColumn[] = [
  { key: 'seller', label: 'Seller', kind: 'id' },
  { key: 'note', label: 'Note', kind: 'text' },
  { key: 'salesCents', label: 'Approved sales', kind: 'cents' },
  { key: 'kernels', label: 'Kernels', kind: 'qty' },
];

const HEADER: ReportHeader = {
  report: 'unit-seller',
  scope: { unitId: 'UNIT#pack-3149-fixture', unitCampaignId: 'UNITCAMP#fall-2026-fixture' },
  filters: ['approved only'],
  generatedAt: '2026-11-16T04:00:00.000Z',
  sourceVersions: { 'balance:UNITCAMP#fall-2026-fixture:PRODUCT#quart-fixture': 3 },
};

/** The awkward-value report: every injection trigger and Unicode shape, one row each. */
function awkwardReport(): ReportEnvelope {
  const rows: ReportRowData[] = [...FORMULA_INJECTION_VALUES, ...UNICODE_VALUES].map((value, index) => ({
    seller: `Scout ${String(index)} Fixture`,
    note: value,
    salesCents: 1000 + index,
    kernels: index,
  }));
  return {
    header: HEADER,
    table: {
      columns: COLUMNS,
      rows,
      totals: [centsTotal(rows, 'salesCents', 'Total sales'), qtyTotal(rows, 'kernels', 'Total kernels')],
    },
  };
}

/** The `Note` column of a parsed report's table block. */
function notesOf(rows: string[][]): string[] {
  const table = splitBlocks(rows)[1] ?? [];
  return table.slice(1).map((row) => row[1] ?? '');
}

/** A money cell's label back to whole cents — the inverse of `centsLabel`. */
function centsOfLabel(label: string): number {
  const negative = label.startsWith('-');
  const digits = label.replace(/[^0-9.]/g, '');
  const [dollars, cents = '00'] = digits.split('.');
  const magnitude = Number(dollars) * 100 + Number(cents.padEnd(2, '0').slice(0, 2));
  return negative ? -magnitude : magnitude;
}

/** Fields a participant projection must never answer. */
const BUYER_FIELDS = ['customerName', 'customerPhone', 'customerAddress', 'paymentMethod'] as const;
const ADMIN_CREDIT_FIELDS = ['finalizationId', 'allocationId', 'baseAmountCents', 'roundingCreditCents'] as const;
const ADMIN_PREVIEW_FIELDS = ['wholePoolCents', 'cashPreview', 'returnLines'] as const;

function expectNoFields(row: object, names: readonly string[]): void {
  for (const name of names) expect(row).not.toHaveProperty(name);
}

describe('the dataset fixtures walk through the loader (§7.1.1, §7.4.7)', () => {
  it('a multi-page current dataset walks every row exactly once', async () => {
    const dataset = await loadReportDataset(pagedFetcher(adminOrderLines(120)), {
      identity: (row) => String(row.lineItemId),
      scope: { expected: 'UNITCAMP#fall-2026-fixture', actual: (row) => row.unitCampaignId ?? null },
    });
    expect(dataset.complete).toBe(true);
    expect(dataset.pages).toBe(3);
    expect(dataset.rows).toHaveLength(120);
    expect(new Set(dataset.rows.map((row) => row.lineItemId)).size).toBe(120);
  });

  it('a forbidden page stops the walk instead of publishing the prefix', async () => {
    const error = await loadReportDataset(forbiddenPageFetcher(adminOrderLines(120), 1), {
      limit: 50,
      retry: { attempts: 1 },
    }).catch((seen: unknown) => seen);
    expect(error).toBeInstanceOf(ReportLoadError);
    expect((error as ReportLoadError).failure).toBe('failed-page');
  });

  it('a page that promises more but names no cursor is a failure, not an end', async () => {
    const error = await loadReportDataset(missingCursorFetcher(adminOrderLines(10), 10)).catch((seen: unknown) => seen);
    expect(error).toBeInstanceOf(ReportLoadError);
    expect((error as ReportLoadError).failure).toBe('no-cursor');
  });

  it('a page that repeats itself is refused as a duplicate row', async () => {
    const error = await loadReportDataset(repeatingPageFetcher(adminOrderLines(4), 4), {
      identity: (row) => String(row.lineItemId),
    }).catch((seen: unknown) => seen);
    expect(error).toBeInstanceOf(ReportLoadError);
    expect((error as ReportLoadError).failure).toBe('duplicate-row');
  });

  it('the participant projections carry no buyer contact and no administrative fact', () => {
    for (const row of participantOrderLines(4)) expectNoFields(row, BUYER_FIELDS);
    for (const row of participantCreditRows()) {
      expectNoFields(row, ADMIN_CREDIT_FIELDS);
      expect(row.creditState).toBe('APPROVED');
    }
    for (const row of pendingAllocationRows()) expectNoFields(row, ADMIN_PREVIEW_FIELDS);
  });

  it('the Council Needs fixture is the Stage 6 4/8 shape, summed by nobody but the browser', () => {
    expect(councilNeedsAllocations().map((row) => [row.allocatedQty, row.remainingQty])).toEqual([
      [4, 4],
      [4, 4],
    ]);
  });

  it('a version-mismatched dataset trips the validation pass a report waits on', () => {
    const source: VersionSource<{ orderId: string; fulfillmentVersion: number }> = {
      sourceId: (row) => row.orderId,
      version: (row) => row.fulfillmentVersion,
    };
    expect(() => collectVersions(versionMismatchOrderLines([3, 4]), source)).toThrow(ReportValidationError);
    expect(collectVersions(versionMismatchOrderLines([3, 3]), source)).toEqual({
      'ORDER#line-000-fixture': 3,
    });
  });
});

describe('the artifact readers parse what the writers write (§7.5.3)', () => {
  it('reads back a CSV of every injection trigger and Unicode shape', () => {
    const csv = buildCsv(awkwardReport()).replace(/^\uFEFF/, '');
    expect(csv.split('\r\n').every(everyFieldQuoted)).toBe(true);
    const rows = parseCsvText(csv);
    const notes = notesOf(rows);
    expect(notes).toHaveLength(FORMULA_INJECTION_VALUES.length + UNICODE_VALUES.length);
    for (const trigger of FORMULA_INJECTION_VALUES) {
      expect(notes).toContain(`'${trigger}`);
    }
    for (const value of UNICODE_VALUES) {
      expect(notes).toContain(value);
    }
  });

  it('reads a workbook back to the same rows, notes and totals as the CSV', async () => {
    const report = awkwardReport();
    const workbook = splitBlocks(await parseWorkbookRows(await buildWorkbookBytes(report)))[1] ?? [];
    const csvTable = splitBlocks(parseCsvText(buildCsv(report)))[1] ?? [];
    const money = COLUMNS.findIndex((column) => column.kind === 'cents');
    expect(workbook).toHaveLength(csvTable.length);
    csvTable.slice(1).forEach((csvRow, position) => {
      const index = position + 1;
      expect(workbook[index]).toHaveLength(csvRow.length);
      csvRow.forEach((cell, column) => {
        if (column === money) {
          // The workbook keeps the cents as a number the spreadsheet can add, and the
          // CSV keeps the label the screen prints. Parity means the same money.
          expect(Number(workbook[index][column])).toBe(centsOfLabel(cell));
        } else {
          expect(workbook[index][column]).toBe(cell);
        }
      });
    });
    expect(Number(workbook[1]?.[money])).toBe(1000);
  });

  it('unfolds a folded property and undoes the RFC 5545 escapes', () => {
    // The writer folds at an octet budget and splits a word at the seam on purpose. A
    // reader that treats the fold as a line break reports a description the Scout never
    // wrote, and a reader that never unescapes shows them the backslashes.
    const escapedTail = String.raw`\, escapes\\and\nnewline`;
    const value = 'Line one fold' + '\r\n ' + 'ed; with' + escapedTail;
    const text = [
      'BEGIN:VCALENDAR',
      'VERSION:2.0',
      'BEGIN:VEVENT',
      'UID:one-fixture',
      `DESCRIPTION:${value}`,
      'END:VEVENT',
      'END:VCALENDAR',
    ].join('\r\n');
    expect(unfoldIcs(text)).toContain('DESCRIPTION:Line one folded; with' + escapedTail);
    const file = parseIcs(text);
    expect(file.events).toHaveLength(1);
    expect(file.events[0].properties.DESCRIPTION).toBe('Line one folded; with' + escapedTail);
    expect(file.events[0].values.DESCRIPTION).toBe('Line one folded; with, escapes\\and\nnewline');
    expect(unescapeIcs(String.raw`SUMMARY\;A\,B`)).toBe('SUMMARY;A,B');
  });

  it('reads a Denver DST calendar back with its instants and its folded text intact', () => {
    const generatedAt = new Date('2026-11-16T04:00:00.000Z');
    const file = parseIcs(buildCalendar(denverDstInvites(), generatedAt));
    expect(file.properties.VERSION).toBe('2.0');
    expect(file.events).toHaveLength(2);
    const [spring, fall] = file.events;
    expect([spring.values.DTSTART, spring.values.DTEND]).toEqual(['20260308T113000Z', '20260308T133000Z']);
    expect([fall.values.DTSTART, fall.values.DTEND]).toEqual(['20261101T130000Z', '20261101T150000Z']);
    expect(file.octets).toBeLessThan(65536);

    // The UID is the entry's identity: the same signup rebuilds to the same UID.
    const rebuilt = parseIcs(buildCalendar([invite('slot-dst-spring', '2026-03-08T11:30:00.000Z', '2026-03-08T13:30:00.000Z', 'Spring Fixture')], generatedAt));
    expect(rebuilt.events[0].values.UID).toBe(spring.values.UID);
    expect(rebuilt.events[0].values.DTSTAMP).toBe('20261116T040000Z');
  });

  it('reads a no-sales print sheet as a document with its catalog and its blank rows', () => {
    const html = buildSalesSheetHtml(
      noSalesEvent(),
      [{ productId: 'PRODUCT#quart-fixture', productName: 'Quart Jar', priceCents: 600 }],
      [],
      { generatedAt: new Date('2026-11-13T21:04:00.000Z'), blankRows: 12 },
    );
    const document = parsePrintHtml(html);
    const grids = [...document.querySelectorAll('table')];
    const sales = grids.find((grid) => grid.querySelector('caption')?.textContent?.startsWith('Sales'));
    expect(sales, 'the sheet carries its sales grid').toBeDefined();
    expect(sales?.querySelectorAll('tbody tr')).toHaveLength(12);
    expect(document.body.textContent).toContain('Quart Jar');
    expect(document.body.textContent).toContain('Pack 3149 Fixture');
    expect(html).not.toMatch(/https?:\/\//);
  });
});

describe('the QR fixture is an image, and the responder answers like the short-lived URL (§7.3.5)', () => {
  it('carries PNG bytes, and offline, expired and denied arrive the way the edge sends them', async () => {
    const bytes = Uint8Array.from(atob(QR_IMAGE_DATA_URL.split(',')[1]), (character) => character.charCodeAt(0));
    expect([...bytes.slice(0, 8)]).toEqual([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);

    const ok = await qrImageResponder('ok')('https://example.invalid/qr');
    expect(ok.status).toBe(200);
    expect(ok.headers.get('content-type')).toBe('image/png');
    expect((await qrImageResponder('expired')('https://example.invalid/qr')).status).toBe(404);
    expect((await qrImageResponder('denied')('https://example.invalid/qr')).status).toBe(403);
    await expect(qrImageResponder('offline')('https://example.invalid/qr')).rejects.toBeInstanceOf(TypeError);
  });
});
