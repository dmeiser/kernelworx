/**
 * The shared artifact step (checklist §7.4.3).
 *
 * These are the four claims the work order names about the last step of a report:
 * the file gets a **local name**, the download is **local** (no server URL, no
 * network at all once the data is on the page), the browser's **object URLs and
 * print contexts are cleaned up**, and a **cancel actually stops the file** rather
 * than only the spinner. Every assertion reads what the browser was handed — the
 * anchor's `download` attribute, its `href` scheme, the URLs created and revoked,
 * the frames left in the document — not the calls that led there.
 */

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
import { xlsxFileName } from './reportXlsx';
import { calendarFileName, IcsBuildError } from './reportIcs';
import { PrintDocumentError } from './printDocuments';
import { assembleReport, type ReportColumn, type ReportEnvelope, type ReportHeader } from './reportModel';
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

/** A screen that can offer every control. */
function source(overrides: Partial<ReportArtifactSource> = {}): ReportArtifactSource {
  return {
    report,
    printHtml: () => '<!doctype html><html><head><title>Sales sheet</title></head><body><p>Sales</p></body></html>',
    calendarEvents: () => [INVITE],
    ...overrides,
  };
}

/** One download the browser was handed: its name and the scheme it was served from. */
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
  /** A page with no network at all: the data already arrived, or it did not. */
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
    // The receipt keeps the printer's classification: a browser that will not open a
    // frame is worth clicking again, and turning it into a cancel would tell the reader
    // they stopped something they did not.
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

    // A print has no file of its own, so nothing here may stay addressable: no blob
    // URL, and no printable document attached to the application afterwards.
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
    // The download path checked its cancel; the print path handed the signal to the
    // printer and could only notice afterwards. The frame load is where a Stop still
    // means no dialog.
    const abort = new AbortController();
    const running = writeReportArtifact({ kind: 'print', header: header(), source: source(), signal: abort.signal });
    abort.abort();

    await expect(running).rejects.toBeInstanceOf(ReportArtifactCancelledError);
    expect(document.querySelectorAll('iframe')).toHaveLength(0);
  });

  it('drops a workbook that finished building after the reader cancelled', async () => {
    const abort = new AbortController();
    const running = writeReportArtifact({ kind: 'xlsx', header: header(), source: source(), signal: abort.signal });
    // The cancel lands while the spreadsheet library is still being loaded.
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
    expect(artifactErrorMessage(new Error('The workbook could not be written.'))).toBe(
      'The workbook could not be written.',
    );
    expect(artifactErrorRetryable(new Error('anything else'))).toBe(true);
    // A cancel is the reader's own act, and the same click is what they usually want
    // next: the control says "The download was cancelled." and stays enabled. The advice
    // beside a non-retryable failure is for a failure the same click cannot fix.
    expect(artifactErrorRetryable(new ReportArtifactCancelledError())).toBe(true);
    // A browser that refused to open a frame is worth clicking again; a screen that has
    // no printable sheet at all is a wiring fault, and only that one is refused.
    expect(artifactErrorRetryable(new PrintDocumentError('frame', 'The browser would not open a print frame.'))).toBe(true);
    expect(artifactErrorRetryable(new ReportArtifactUnavailableError('This screen has no printable sheet.'))).toBe(false);
    expect(artifactErrorMessage(new ReportArtifactCancelledError())).toBe('The download was cancelled.');
    // A throwable this module never meant to produce gets a reader-facing sentence, not
    // the object's own repr: `[object Object]` is not something an operator can act on.
    expect(artifactErrorMessage('a writer that threw a string')).toBe('The report could not be generated.');
  });
});
