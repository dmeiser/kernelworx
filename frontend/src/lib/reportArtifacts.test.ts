import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  artifactAvailable,
  artifactErrorMessage,
  artifactErrorRetryable,
  artifactFileName,
  ReportArtifactCancelledError,
  writeReportArtifact,
  type ReportArtifactSource,
} from './reportArtifacts';
import { ReportArtifactUnavailableError } from './reportArtifacts';
import { csvFileName } from './reportCsv';
import { ReportWorkbookError, xlsxFileName } from './reportXlsx';
import { calendarFileName, IcsBuildError } from './reportIcs';
import { PrintDocumentError } from './printDocuments';
import { reportPrintHtml } from './reportPrint';
import {
  assembleReport,
  REPORT_MAX_ROWS,
  ReportBudgetError,
  type ReportColumn,
  type ReportEnvelope,
  type ReportHeader,
} from './reportModel';
import type { GqlCalendarInviteData } from '../types/graphql-generated';

const COLUMNS: readonly ReportColumn[] = [{ key: 'seller', label: 'Seller', kind: 'id' }];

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

function report(): ReportEnvelope {
  return assembleReport(header(), {
    columns: COLUMNS,
    rows: [{ seller: 'Ada' }, { seller: 'Bo' }],
    totals: [],
  });
}

const INVITE: GqlCalendarInviteData = {
  __typename: 'CalendarInviteData',
  unitId: 'UNIT#pack-3149',
  unitDisplayName: 'Pack 3149',
  unitCampaignId: 'UNITCAMP#fall',
  unitCampaignName: 'Fall Popcorn 2026',
  showAndSellId: 'SSE#library',
  slotId: 'SLOT#first',
  profileId: 'PROFILE#avery',
  slotLabel: 'First Sales',
  locationName: 'Library on Main',
  address: null,
  timezone: 'America/Denver',
  slotStartAt: '2026-03-28T15:00:00.000Z',
  slotEndAt: '2026-03-28T16:30:00.000Z',
};

function source(overrides: Partial<ReportArtifactSource> = {}): ReportArtifactSource {
  return {
    report,
    printHtml: () => '<!doctype html><html><head><title>Sales sheet</title></head><body><p>Sales</p></body></html>',
    calendarEvents: () => [INVITE],
    ...overrides,
  };
}

interface Downloaded {
  fileName: string;
  href: string;
}

let downloads: Downloaded[] = [];
let createdUrls: string[] = [];
let revokedUrls: string[] = [];

beforeEach(() => {
  downloads = [];
  createdUrls = [];
  revokedUrls = [];

  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    downloads.push({ fileName: this.download, href: this.href });
  });
  let next = 0;
  vi.spyOn(URL, 'createObjectURL').mockImplementation(() => {
    next += 1;
    const url = `blob:kernelworx-${String(next)}`;
    createdUrls.push(url);
    return url;
  });
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation((url: string) => {
    revokedUrls.push(url);
  });
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('local file names (§7.4.3)', () => {
  it('names each download after the report scope, and Print gets no file name', () => {
    const head = header();
    const from = source();
    expect(artifactFileName('csv', head, from)).toBe(csvFileName(head));
    expect(artifactFileName('xlsx', head, from)).toBe(xlsxFileName(head));
    expect(artifactFileName('ics', head, from)).toBe(calendarFileName([INVITE]));
    expect(artifactFileName('print', head, from)).toBeUndefined();
  });

  it('hands the reader a name that says which report and which day it is', () => {
    const name = artifactFileName('csv', header(), source()) ?? '';
    expect(name).toContain('unit-seller');
    expect(name).toContain('unit-7');
    expect(name).toMatch(/\.csv$/);
  });

  it('offers Print and the calendar only where this screen can build them', () => {
    const bare = { report };
    expect(artifactAvailable('csv', bare)).toBe(true);
    expect(artifactAvailable('print', bare)).toBe(false);
    expect(artifactAvailable('ics', bare)).toBe(false);
    expect(artifactAvailable('print', source())).toBe(true);
    expect(artifactAvailable('ics', source())).toBe(true);
    expect(artifactAvailable('csv', undefined)).toBe(false);
  });
});

describe('the write path is local — offline after load, authorized network only (§7.4.3)', () => {
  function offline(): void {
    const fetchSpy = vi.fn(() => Promise.reject(new Error('offline')));
    Object.defineProperty(window, 'fetch', { configurable: true, writable: true, value: fetchSpy });
    Object.defineProperty(window.navigator, 'onLine', { configurable: true, value: false });
    vi.spyOn(XMLHttpRequest.prototype, 'open').mockImplementation(() => {
      throw new Error('a report download must not open a request');
    });
  }

  it('writes CSV, the workbook, and the calendar with no network in the write path', async () => {
    offline();
    const head = header();
    const from = source();

    const csv = await writeReportArtifact({ kind: 'csv', header: head, source: from });
    const xlsx = await writeReportArtifact({ kind: 'xlsx', header: head, source: from });
    const ics = await writeReportArtifact({ kind: 'ics', header: head, source: from });

    expect(csv.fileName).toBe(csvFileName(head));
    expect(xlsx.fileName).toBe(xlsxFileName(head));
    expect(ics.fileName).toBe(calendarFileName([INVITE]));
    expect(downloads.map((file) => file.fileName)).toEqual([csv.fileName, xlsx.fileName, ics.fileName]);
  });

  it('never hands the browser a server URL, and opens no request of its own', async () => {
    const fetchSpy = vi.fn(() => Promise.reject(new Error('offline')));
    Object.defineProperty(window, 'fetch', { configurable: true, writable: true, value: fetchSpy });
    const opened = vi.spyOn(XMLHttpRequest.prototype, 'open').mockImplementation(() => {
      throw new Error('a report download must not open a request');
    });
    const openSpy = vi.spyOn(window, 'open');

    await writeReportArtifact({ kind: 'csv', header: header(), source: source() });
    await writeReportArtifact({ kind: 'ics', header: header(), source: source() });

    expect(fetchSpy).not.toHaveBeenCalled();
    expect(openSpy).not.toHaveBeenCalled();
    expect(opened).not.toHaveBeenCalled();
    for (const file of downloads) {
      expect(file.href.startsWith('blob:')).toBe(true);
    }
  });
});

describe('object URLs are cleaned up (§7.4.3)', () => {
  it('revokes exactly the URL it created, once per download', async () => {
    await writeReportArtifact({ kind: 'csv', header: header(), source: source() });

    expect(createdUrls).toHaveLength(1);
    expect(revokedUrls).toEqual(createdUrls);
  });

  it('revokes even when the click itself throws — a blocked download leaves nothing addressable', async () => {
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {
      throw new Error('download blocked');
    });

    await expect(writeReportArtifact({ kind: 'csv', header: header(), source: source() })).rejects.toThrow(
      'download blocked',
    );
    expect(revokedUrls).toEqual(createdUrls);
  });

  it('hands a print the browser refused back as the printer’s own failure', async () => {
    const frame = vi.spyOn(HTMLIFrameElement.prototype, 'contentWindow', 'get').mockReturnValue(null as never);

    const failure = await writeReportArtifact({ kind: 'print', header: header(), source: source() }).then(
      () => null,
      (error: unknown) => error as Error,
    );
    frame.mockRestore();

    expect(failure).not.toBeNull();
    expect(failure).not.toBeInstanceOf(ReportArtifactCancelledError);
    expect(failure?.message).toContain('frame');
  });

  it('prints without attaching a frame or minting an object URL that outlives it', async () => {
    const receipt = await writeReportArtifact({ kind: 'print', header: header(), source: source() });

    expect(receipt.fileName).toBeNull();
    expect(document.querySelectorAll('iframe')).toHaveLength(0);
    expect(createdUrls).toHaveLength(0);
  });
});

describe('cancel stops the file, not just the spinner (§7.4.3)', () => {
  it('writes nothing when the reader cancelled before the click landed', async () => {
    const abort = new AbortController();
    abort.abort();

    await expect(
      writeReportArtifact({ kind: 'csv', header: header(), source: source(), signal: abort.signal }),
    ).rejects.toBeInstanceOf(ReportArtifactCancelledError);
    expect(downloads).toHaveLength(0);
    expect(createdUrls).toHaveLength(0);
  });

  it('stops a print the reader cancelled while its frame was loading', async () => {
    const abort = new AbortController();
    const running = writeReportArtifact({ kind: 'print', header: header(), source: source(), signal: abort.signal });
    abort.abort();

    await expect(running).rejects.toBeInstanceOf(ReportArtifactCancelledError);
    expect(document.querySelectorAll('iframe')).toHaveLength(0);
  });

  it('drops a workbook that finished building after the reader cancelled', async () => {
    const abort = new AbortController();
    const running = writeReportArtifact({ kind: 'xlsx', header: header(), source: source(), signal: abort.signal });
    abort.abort();

    await expect(running).rejects.toBeInstanceOf(ReportArtifactCancelledError);
    expect(downloads).toHaveLength(0);
  });
});

describe('one error sentence per failure (§7.4.3)', () => {
  it('refuses a calendar with nothing selected, and says so', async () => {
    const from = source({ calendarEvents: () => [] });

    await expect(writeReportArtifact({ kind: 'ics', header: header(), source: from })).rejects.toBeInstanceOf(
      IcsBuildError,
    );
    expect(downloads).toHaveLength(0);
  });

  it('refuses a control this screen cannot build, and names the control', async () => {
    const bare = { report };

    await expect(writeReportArtifact({ kind: 'print', header: header(), source: bare })).rejects.toThrow(
      'This screen has no printable sheet.',
    );
    await expect(writeReportArtifact({ kind: 'ics', header: header(), source: bare })).rejects.toThrow(
      'This screen has no selected signup to invite.',
    );
    expect(downloads).toHaveLength(0);
  });

  it('maps a writer failure to its own words, and marks the ones a retry cannot fix', () => {
    const oversize = new IcsBuildError(
      'oversize',
      'These invites would make an over-large file. Fewer slots at a time.',
    );

    expect(artifactErrorMessage(oversize)).toBe('These invites would make an over-large file. Fewer slots at a time.');
    expect(artifactErrorRetryable(oversize)).toBe(false);
    expect(artifactErrorRetryable(new ReportWorkbookError('oversize', 'Too large. Narrow your filters.'))).toBe(false);
    expect(artifactErrorRetryable(new ReportWorkbookError('write', 'Write failed.'))).toBe(true);
    expect(
      artifactErrorRetryable(
        new ReportBudgetError(
          { tableCount: 1, rows: REPORT_MAX_ROWS + 1, columns: 1, cells: REPORT_MAX_ROWS + 2, exceeded: true, reasons: ['rows'] },
          'Too large.',
        ),
      ),
    ).toBe(false);
    expect(artifactErrorMessage(new Error('The workbook could not be written.'))).toBe(
      'The workbook could not be written.',
    );
    expect(artifactErrorRetryable(new Error('anything else'))).toBe(true);
    expect(artifactErrorRetryable(new ReportArtifactCancelledError())).toBe(true);
    expect(artifactErrorRetryable(new PrintDocumentError('frame', 'The browser would not open a print frame.'))).toBe(
      true,
    );
    expect(artifactErrorRetryable(new ReportArtifactUnavailableError('This screen has no printable sheet.'))).toBe(
      false,
    );
    expect(artifactErrorMessage(new ReportArtifactCancelledError())).toBe('The download was cancelled.');
    expect(artifactErrorMessage('a writer that threw a string')).toBe('The report could not be generated.');
  });

  it('refuses oversized CSV and print artifacts before generating output', async () => {
    const oversized = assembleReport(header(), {
      columns: COLUMNS,
      rows: Array.from({ length: REPORT_MAX_ROWS + 1 }, () => ({ seller: 'Ada' })),
      totals: [],
    });
    const from = source({ report: () => oversized });

    await expect(writeReportArtifact({ kind: 'csv', header: header(), source: from })).rejects.toBeInstanceOf(
      ReportBudgetError,
    );
    await expect(writeReportArtifact({ kind: 'print', header: header(), source: from })).rejects.toBeInstanceOf(
      ReportBudgetError,
    );
    expect(downloads).toHaveLength(0);
    expect(document.querySelectorAll('iframe')).toHaveLength(0);
  });

  it('refuses print HTML built from a different oversize dataset than report()', async () => {
    const oversized = assembleReport(header(), {
      columns: COLUMNS,
      rows: Array.from({ length: REPORT_MAX_ROWS + 1 }, () => ({ seller: 'Ada' })),
      totals: [],
    });
    const from = source({
      printHtml: () => reportPrintHtml('Unit seller', oversized, [{ caption: '', table: oversized.table }]),
    });

    await expect(writeReportArtifact({ kind: 'print', header: header(), source: from })).rejects.toBeInstanceOf(
      ReportBudgetError,
    );
    expect(document.querySelectorAll('iframe')).toHaveLength(0);
  });
});
