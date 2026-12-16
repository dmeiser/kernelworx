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
  forgedCursorFetcher,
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

  it('reads a workbook back to the same three blocks, values and types as the CSV', async () => {
    const report = awkwardReport();
    const workbook = splitBlocks(await parseWorkbookRows(await buildWorkbookBytes(report)));
    const csv = splitBlocks(parseCsvText(buildCsv(report)));
    const money = COLUMNS.findIndex((column) => column.kind === 'cents');
    const quantity = COLUMNS.findIndex((column) => column.kind === 'qty');

    // The header claim, the table, the totals — a workbook that drops the totals block is
    // the same report saying one fewer thing than the CSV.
    expect(workbook, 'the workbook carries the CSV blocks').toHaveLength(csv.length);
    expect(workbook.map((block) => block.length)).toEqual(csv.map((block) => block.length));

    csv[0].forEach((row, index) => {
      row.forEach((cell, column) => expect(workbook[0][index][column], `header ${cell}`).toBe(cell));
    });

    // Table block: the labels match, and money and quantity keep the type the file stores.
    // Coercing here would let a cents cell that shipped as text pass as a number.
    csv[1].forEach((row, index) => {
      row.forEach((cell, column) => {
        const stored = workbook[1][index][column];
        if (index === 0) {
          expect(stored, `label ${cell}`).toBe(cell);
        } else if (column === money) {
          expect(typeof stored, 'cents travel as a number the spreadsheet can add').toBe('number');
          expect(stored).toBe(centsOfLabel(cell));
        } else if (column === quantity) {
          expect(typeof stored, 'a quantity travels as a number').toBe('number');
          expect(stored).toBe(Number(cell));
        } else {
          expect(stored).toBe(cell);
        }
      });
    });

    report.table.totals.forEach((total, index) => {
      expect([workbook[2][index][0], workbook[2][index][1]]).toEqual(['Total', csv[2][index][1]]);
      const stored = workbook[2][index][2];
      expect(typeof stored, `${total.kind} totals travel as numbers`).toBe('number');
      expect(stored).toBe(total.kind === 'cents' ? centsOfLabel(String(csv[2][index][2])) : Number(csv[2][index][2]));
    });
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
    expect([spring.values.DTSTART, spring.values.DTEND]).toEqual(['20260308T083000Z', '20260308T103000Z']);
    expect([fall.values.DTSTART, fall.values.DTEND]).toEqual(['20261101T070000Z', '20261101T090000Z']);
    expect(file.octets).toBeLessThan(65536);

    // The fixture has to be the boundary it claims: each slot opens on one offset and
    // closes on the other, so a writer that dropped the offset, or the `Z`, lands the
    // Scout an hour out instead of passing unnoticed.
    expect(denverOffsetAt('2026-03-08T08:30:00.000Z')).not.toBe(denverOffsetAt('2026-03-08T10:30:00.000Z'));
    expect(denverOffsetAt('2026-11-01T07:00:00.000Z')).not.toBe(denverOffsetAt('2026-11-01T09:00:00.000Z'));

    // The UID is the entry's identity: the same signup rebuilds to the same UID.
    const rebuilt = parseIcs(
      buildCalendar([invite('slot-dst-spring', '2026-03-08T08:30:00.000Z', '2026-03-08T10:30:00.000Z', 'Spring Fixture')], generatedAt),
    );
    expect(rebuilt.events[0].values.UID).toBe(spring.values.UID);
    expect(rebuilt.events[0].values.DTSTAMP).toBe('20261116T040000Z');
  });

  it('refuses a walk whose continuation cursor no page issued (§7.1.1)', async () => {
    // The loader certifies a walk by the cursors it was given. A fetcher that answers a
    // cursor it never issued can stop the walk early and still call it complete: `p1`
    // skips a row, `p999` answers an empty terminal page. Neither may come back complete.
    for (const forge of [
      (first: string) => `p${Number(first.slice(1)) - 1}`,
      (first: string) => `p${Number(first.slice(1)) + 1}`,
      () => 'p999',
      (first: string) => `0${first}`,
    ]) {
      const error = await loadReportDataset(forgedCursorFetcher(adminOrderLines(4), forge), {
        limit: 2,
        identity: (row) => String(row.lineItemId),
        retry: { attempts: 1 },
      }).catch((seen: unknown) => seen);
      expect(error, 'a forged continuation never certifies a dataset').toBeInstanceOf(ReportLoadError);
      expect((error as ReportLoadError).failure).toBe('failed-page');
    }
  });

  it('refuses a calendar whose outer component never closes', () => {
    // The writer always wraps the file in BEGIN/END VCALENDAR. A capture cut off at the
    // last entry would otherwise parse as a shorter, well-formed calendar.
    const full = buildCalendar(denverDstInvites(), new Date('2026-11-16T04:00:00.000Z'));
    expect(() => parseIcs(full.slice(0, full.lastIndexOf('END:VCALENDAR')))).toThrow('VCALENDAR with no matching END');
    // The same file, complete, still parses.
    expect(parseIcs(full).events).toHaveLength(2);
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
    // The body is the image bytes, not the text of a data URL: `printQr` re-encodes
    // whatever `arrayBuffer()` hands it, so text here embeds base64-of-base64 and the
    // sheet's image never equals the fixture.
    const served = new Uint8Array(await ok.arrayBuffer());
    expect([...served]).toEqual([...bytes]);
    expect((await qrImageResponder('expired')('https://example.invalid/qr')).status).toBe(404);
    expect((await qrImageResponder('denied')('https://example.invalid/qr')).status).toBe(403);
    await expect(qrImageResponder('offline')('https://example.invalid/qr')).rejects.toBeInstanceOf(TypeError);
  });
});

describe('a fixture that stops being the case it names goes red here (§7.4.7)', () => {
  it('serves exactly the pages it promises before refusing one', async () => {
    // A test that pins the prefix a stopped walk holds has to be able to name its
    // length, so `afterPages` counts the pages that arrive.
    const fetcher = forbiddenPageFetcher(adminOrderLines(120), 2);
    await expect(fetcher(null, 50)).resolves.toMatchObject({ items: { length: 50 } });
    await expect(fetcher('p50', 50)).resolves.toMatchObject({ items: { length: 50 } });
    await expect(fetcher('p100', 50)).rejects.toThrow('not authorized');
  });

  it('refuses a cursor it never issued instead of answering an empty last page', async () => {
    // `[]` with no next cursor is a complete dataset to the loader: a mangled cursor
    // would end the walk over a prefix and call it the report. What is checked is whether
    // this fetcher issued the cursor — `''` and `'p'` coerce to page 0, and `p999` answers
    // an empty terminal page, so a shape rule alone lets both through.
    for (const cursor of ['not-a-cursor', 'p-1', '', 'p', 'p01', 'x5', 'q50', 'p999']) {
      const fetcher = pagedFetcher(adminOrderLines(4));
      await fetcher(null, 2); // the honest first page, which issues `p2`
      await expect(fetcher(cursor, 2)).rejects.toThrow('unexpected cursor');
    }
    const walked = pagedFetcher(adminOrderLines(4));
    await expect(walked(null, 2)).resolves.toMatchObject({ items: { length: 2 } });
    await expect(walked('p2', 2)).resolves.toMatchObject({ items: { length: 2 } });
  });

  it('refuses a truncated calendar rather than parsing a smaller one', () => {
    const full = buildCalendar(denverDstInvites(), new Date('2026-11-16T04:00:00.000Z'));
    const cut = full.slice(0, full.lastIndexOf('END:VEVENT'));
    expect(() => parseIcs(cut)).toThrow('BEGIN:VEVENT with no END:VEVENT');
  });

  it('keeps a nested component inside itself', () => {
    // An alarm carries its own DESCRIPTION; read as event properties it would
    // overwrite the entry the Scout reads.
    const text = [
      'BEGIN:VCALENDAR',
      'VERSION:2.0',
      'BEGIN:VEVENT',
      'UID:nested-fixture',
      'DESCRIPTION:The slot',
      'BEGIN:VALARM',
      'TRIGGER:-PT15M',
      'DESCRIPTION:an alarm',
      'END:VALARM',
      'END:VEVENT',
      'END:VCALENDAR',
    ].join('\r\n');
    const event = parseIcs(text).events[0];
    expect(event.values.DESCRIPTION).toBe('The slot');
    expect(event.properties).not.toHaveProperty('TRIGGER');
    expect(event.properties).not.toHaveProperty('BEGIN');
    expect(event.properties).not.toHaveProperty('END');
  });

  it('reads component names case-insensitively, as RFC 5545 §3.1 requires', () => {
    // `begin:valarm` is the same boundary as `BEGIN:VALARM`. A reader that matched only
    // the upper-case spelling would treat the alarm's DESCRIPTION as the event's own.
    const lowerCaseAlarm = [
      'BEGIN:VEVENT',
      'UID:case-fixture',
      'DESCRIPTION:The slot',
      'begin:valarm',
      'TRIGGER:-PT15M',
      'DESCRIPTION:an alarm',
      'end:valarm',
      'END:VEVENT',
    ].join('\r\n');
    const event = parseIcs(lowerCaseAlarm).events[0];
    expect(event.values.DESCRIPTION).toBe('The slot');
    expect(event.properties).not.toHaveProperty('TRIGGER');

    const mixedCaseEntry = [
      'BEGIN:VCALENDAR',
      'VERSION:2.0',
      'begin:vevent',
      'UID:mixed-fixture',
      'SUMMARY:Pack fixture',
      'end:VEVENT',
      'END:VCALENDAR',
    ].join('\r\n');
    const mixed = parseIcs(mixedCaseEntry);
    expect(mixed.events).toHaveLength(1);
    expect(mixed.events[0].values.UID).toBe('mixed-fixture');
    expect(mixed.properties).not.toHaveProperty('UID');
  });

  it('refuses an unbalanced component instead of a shortened event', () => {
    // A stray END, or a BEGIN whose END is missing, would otherwise drop every
    // property after it and leave an event that looks well formed but is partial.
    const strayEnd = [
      'BEGIN:VEVENT',
      'UID:stray-fixture',
      'END:VALARM',
      'DESCRIPTION:The slot',
      'END:VEVENT',
    ].join('\r\n');
    expect(() => parseIcs(strayEnd)).toThrow('END:VALARM with no matching BEGIN inside VEVENT');

    const unclosed = [
      'BEGIN:VEVENT',
      'UID:unclosed-fixture',
      'SUMMARY:Pack fixture',
      'BEGIN:VALARM',
      'TRIGGER:-PT15M',
      'END:VEVENT',
    ].join('\r\n');
    expect(() => parseIcs(unclosed)).toThrow('VALARM with no matching END');

    // A component closed by the wrong partner is unbalanced too.
    const mismatched = ['BEGIN:VEVENT', 'UID:mismatch-fixture', 'BEGIN:VALARM', 'END:VTODO', 'END:VEVENT'].join('\r\n');
    expect(() => parseIcs(mismatched)).toThrow('END:VTODO with no matching BEGIN inside VEVENT');

    // A nameless pair balances against itself and would swallow what it wraps.
    const nameless = ['BEGIN:VEVENT', 'UID:nameless-fixture', 'BEGIN:', 'DESCRIPTION:swallowed', 'END:', 'END:VEVENT'].join('\r\n');
    expect(() => parseIcs(nameless)).toThrow('malformed .ics: BEGIN: with no component name');

    // The refusal names the line the file actually wrote, not its upper-case form.
    const mixedMismatch = ['BEGIN:VEVENT', 'UID:mixed-mismatch', 'begin:valarm', 'end:vtodo', 'END:VEVENT'].join('\r\n');
    expect(() => parseIcs(mixedMismatch)).toThrow('malformed .ics: end:vtodo with no matching BEGIN inside VEVENT');
    const lowerUnclosed = ['BEGIN:VEVENT', 'UID:lower-unclosed', 'begin:valarm', 'TRIGGER:-PT15M', 'END:VEVENT'].join('\r\n');
    expect(() => parseIcs(lowerUnclosed)).toThrow('malformed .ics: begin:valarm with no matching END');
  });

  it('unfolds a calendar whose line breaks are LF only', () => {
    // A committed fixture can reach the reader carrying LF alone, and a continuation
    // that is not unfolded has no `:` in it, so the reader would drop it in silence.
    const text = 'BEGIN:VEVENT\nDESCRIPTION:Line one fold\n ed\nEND:VEVENT';
    expect(unfoldIcs(text)).toContain('DESCRIPTION:Line one folded');
    expect(parseIcs(text).events[0].values.DESCRIPTION).toBe('Line one folded');
  });

  it('orders the order-line dataset newest first, and keeps one Order consistent', () => {
    const rows = adminOrderLines(3);
    expect(rows.map((row) => row.orderDate)).toEqual([
      '2026-11-14T18:00:00.000Z',
      '2026-11-14T17:59:00.000Z',
      '2026-11-14T17:58:00.000Z',
    ]);

    const stale = versionMismatchOrderLines([3, 4]);
    expect(stale.map((row) => row.fulfillmentVersion)).toEqual([3, 4]);
    expect(new Set(stale.map((row) => row.orderId))).toEqual(new Set(['ORDER#line-000-fixture']));
    expect(new Set(stale.map((row) => row.orderTotalCents))).toEqual(new Set([600]));
    expect(new Set(stale.map((row) => row.customerName))).toHaveLength(1);
  });
});

/** The offset `America/Denver` applies at that instant, as a calendar app would print it. */
function denverOffsetAt(stamp: string): string {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: 'America/Denver',
    timeZoneName: 'shortOffset',
  }).formatToParts(new Date(stamp));
  return parts.find((part) => part.type === 'timeZoneName')?.value ?? '';
}
