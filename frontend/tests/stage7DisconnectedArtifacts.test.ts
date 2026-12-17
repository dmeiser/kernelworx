/**
 * Stage 7 §7.5.4 — the artifact paths with the application's network taken away.
 *
 * §7.5.4 names five situations and one condition: no-sales print data, offline QR
 * rendering, a non-admin participant's ICS, arbitrary durations, and DST transitions,
 * all "after disconnecting application network access". The condition is what makes
 * this suite different from the unit tests of each writer: here the network is cut
 * first, every request is counted, and each claim is made against bytes that came
 * back through the browser's own download path. A writer that quietly reached for
 * the network would leave a request count behind it.
 *
 * The cut is installed rather than simulated by omission: `fetch` is replaced with a
 * counting stub that throws, and `navigator.onLine` is set false, which is the flag
 * the QR path reads before it decides to fetch anything at all.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { assembleInventoryReport, type InventoryReportInput } from '../src/lib/inventoryReport';
import { csvFileName, downloadCsv } from '../src/lib/reportCsv';
import { downloadXlsx, xlsxFileName } from '../src/lib/reportXlsx';
import { buildCalendar, calendarFileName, downloadInvite, inviteFileName, icsUtc } from '../src/lib/reportIcs';
import { buildPaymentHelpHtml, buildSalesSheetHtml, printDocument, type PrintCatalogProduct, type PrintPaymentMethod } from '../src/lib/printDocuments';
import { attachQrImages, describeQrLoad, type QrDownloadAnswer, type QrDownloadReader, type QrPaymentMethodRef } from '../src/lib/printQr';
import type { GqlCalendarInviteData } from '../src/types/graphql-generated';
import type { ReportDataset, ReportHeader } from '../src/lib/reportModel';
import { parseIcs, parsePrintHtml } from './reportFixtures/artifactReaders';
import { denverDstInvites, FIXTURE_SCOPE, FIXTURE_SCOUTS, invite, noSalesEvent, QR_IMAGE_DATA_URL, qrImageResponder } from './reportFixtures/datasets';

const NOW = new Date('2026-12-16T04:00:00.000Z');

const HEADER: Omit<ReportHeader, 'report' | 'scope'> = {
  generatedAt: NOW.toISOString(),
  filters: [],
  sourceVersions: { 'balance:uc-fixture:PROD#quarter': 1 },
};

const CATALOG: PrintCatalogProduct[] = [
  { productId: 'PROD#caramel', productName: 'Caramel Quart', priceCents: 600 },
  { productId: 'PROD#kettle', productName: 'Kettle Corn', priceCents: 450 },
  { productId: 'PROD#sample', productName: 'Sampler Cup', priceCents: 0 },
];

function qrMethod(overrides: Partial<QrPaymentMethodRef> = {}): QrPaymentMethodRef {
  return { paymentMethodId: 'PM#qr-fixture', unitId: FIXTURE_SCOPE.unitId, displayName: 'QR Pay', qrCodeS3Key: 'qr/PM#qr-fixture.png', ...overrides };
}

function namedMethod(displayName: string): PrintPaymentMethod {
  return { paymentMethodId: `PM#${displayName}`, displayName, qr: null };
}

/** A read that answers a live pre-signed link, or answers the way a refusal does. */
function liveRead(outcome: 'live' | 'expired' | 'refused' | 'transport' = 'live'): QrDownloadReader {
  return async (): Promise<QrDownloadAnswer | null> => {
    if (outcome === 'refused') return null;
    if (outcome === 'transport') throw new TypeError('Failed to fetch');
    if (outcome === 'expired') return { downloadUrl: 'https://example.invalid/qr.png', expiresAt: '2026-12-16T03:00:00.000Z' };
    return { downloadUrl: 'https://example.invalid/qr.png', expiresAt: '2026-12-16T04:10:00.000Z' };
  };
}

// ---------------------------------------------------------------------------
// The dataset, the download seam, and the network cut.
// ---------------------------------------------------------------------------

const inventoryInput: InventoryReportInput = {
  unitCampaignId: FIXTURE_SCOPE.unitCampaignId,
  balances: [{ unitCampaignId: FIXTURE_SCOPE.unitCampaignId, productId: 'PROD#quarter', kernelPhysicalQty: 24, councilOnOrderQty: 6 }],
  custody: [{ unitCampaignId: FIXTURE_SCOPE.unitCampaignId, productId: 'PROD#quarter', profileId: FIXTURE_SCOUTS[0].profileId, withScoutQty: 4 }],
  allocations: [],
  obligations: [],
  orderLines: [],
};

const inventory = assembleInventoryReport(inventoryInput, HEADER);

const dataset: ReportDataset = {
  header: inventory.header,
  tables: [{ caption: 'Product inventory', table: inventory.table }],
};

interface Captured {
  fileName: string;
  blob: Blob;
}

let captured: Captured[] = [];
let handedOver: Blob[] = [];

beforeEach(() => {
  captured = [];
  handedOver = [];
  vi.spyOn(URL, 'createObjectURL').mockImplementation((blob: Blob | MediaSource) => {
    handedOver.push(blob as Blob);
    return `blob:kernelworx-disconnected-${String(handedOver.length)}`;
  });
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    captured.push({ fileName: this.download, blob: handedOver[captured.length] });
  });
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  setOnline(true);
});

interface Cut {
  calls: number;
}

function setOnline(value: boolean): void {
  Object.defineProperty(globalThis.navigator, 'onLine', { value, configurable: true });
}

/** Take the network away: every request is counted, and none of them succeeds. */
function disconnect(): Cut {
  const cut: Cut = { calls: 0 };
  const stub = (async () => {
    cut.calls += 1;
    throw new TypeError('Failed to fetch');
  }) as unknown as typeof fetch;
  vi.stubGlobal('fetch', stub);
  setOnline(false);
  return cut;
}

function readBlob(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error);
    reader.readAsText(blob);
  });
}

/** The UTC instant form the writer puts in DTSTART and DTEND. */
function icsToInstant(stamp: string): number {
  const parts = /^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z$/.exec(stamp);
  if (parts === null) throw new Error(`not a UTC ICS instant: ${stamp}`);
  return Date.UTC(Number(parts[1]), Number(parts[2]) - 1, Number(parts[3]), Number(parts[4]), Number(parts[5]), Number(parts[6]));
}

/** How long a written VEVENT really runs, read out of the file. */
function elapsedMinutes(event: { properties: Record<string, string> }): number {
  return (icsToInstant(event.properties.DTEND) - icsToInstant(event.properties.DTSTART)) / 60000;
}

/** The bytes a data URL carries, which is what a printed QR has to be made of. */
function bytesOfDataUrl(dataUrl: string): Uint8Array {
  const payload = dataUrl.split(',')[1] ?? '';
  const decoded = atob(payload);
  const bytes = new Uint8Array(decoded.length);
  for (let index = 0; index < decoded.length; index += 1) bytes[index] = decoded.charCodeAt(index);
  return bytes;
}

/** The fixture image's own bytes, which the printed sheet has to reproduce exactly. */
function fixtureQrBytes(): Uint8Array {
  return bytesOfDataUrl(QR_IMAGE_DATA_URL);
}

// ---------------------------------------------------------------------------

describe('the artifacts leave the browser with no network to ask (§7.5.4)', () => {
  it('the cut is real: a request throws and is counted', async () => {
    const cut = disconnect();
    await expect(fetch('https://example.invalid/report.csv')).rejects.toBeInstanceOf(TypeError);
    expect(cut.calls).toBe(1);
    expect(globalThis.navigator.onLine).toBe(false);
  });

  it('writes the CSV, the workbook, and the calendar with zero requests', async () => {
    const invites = denverDstInvites();
    const cut = disconnect();
    downloadCsv(dataset);
    await downloadXlsx(dataset);
    downloadInvite(calendarFileName(invites), buildCalendar(invites));

    expect(cut.calls, 'a report built from loaded data asks for nothing').toBe(0);
    expect(captured.map((file) => file.fileName)).toEqual([csvFileName(dataset.header), xlsxFileName(dataset.header), calendarFileName(invites)]);
    const csv = await readBlob(captured[0].blob);
    expect(csv).toContain('Kernel physical on hand');
    expect(await readBlob(captured[2].blob)).toContain('BEGIN:VCALENDAR');
    expect(URL.createObjectURL).toHaveBeenCalledTimes(3);
    expect(URL.revokeObjectURL).toHaveBeenCalledTimes(3);
  });

  it('prints a sheet with no network and leaves no frame attached afterwards', async () => {
    const cut = disconnect();
    await printDocument(buildSalesSheetHtml(noSalesEvent(), CATALOG, [], { generatedAt: NOW }));
    expect(cut.calls).toBe(0);
    expect(document.querySelectorAll('iframe')).toHaveLength(0);
  });

  it('refuses an empty calendar selection without reaching for the network', () => {
    const cut = disconnect();
    expect(() => buildCalendar([])).toThrow(/no selected signup/);
    expect(cut.calls).toBe(0);
  });

  it('a download handed to the browser leaves no addressable object behind', async () => {
    const cut = disconnect();
    downloadCsv(dataset);
    const revoked = vi.mocked(URL.revokeObjectURL).mock.calls.flat();
    const created = vi.mocked(URL.createObjectURL).mock.results.map((result) => result.value);
    expect(created).toHaveLength(1);
    expect(revoked).toEqual(created);
    expect(cut.calls).toBe(0);
  });
});

describe('an event that has sold nothing still prints (§7.5.4)', () => {
  const html = () => buildSalesSheetHtml(noSalesEvent(), CATALOG, [namedMethod('Cash'), namedMethod('Check')], { generatedAt: NOW });

  it('names the event, the place, and the zone it was printed in', () => {
    disconnect();
    const document = parsePrintHtml(html());
    const values = [...document.querySelectorAll('.identification dd')].map((node) => String(node.textContent));
    const event = noSalesEvent();
    expect(values).toContain(event.locationName);
    expect(values).toContain(event.address ?? '');
    expect(values.some((value) => value.includes(event.timezone))).toBe(true);
    expect(values.some((value) => value.includes(event.unitCampaignName))).toBe(true);
    expect(String(document.querySelector('p.ids')?.textContent)).toContain(event.showAndSellId);
  });

  it('prints the catalog prices and not one invented sale', () => {
    const cut = disconnect();
    const document = parsePrintHtml(html());
    const prices = [...document.querySelectorAll('table caption')]
      .filter((caption) => caption.textContent === 'Current catalog prices')
      .flatMap(() => [...document.querySelectorAll('tbody tr th')].map((cell) => String(cell.textContent)));
    for (const product of CATALOG) expect(prices).toContain(product.productName);
    const fillCells = document.querySelectorAll('tbody td.fill');
    expect(fillCells).toHaveLength(12 * 8); // twelve blank sale lines, eight writable cells each
    expect([...fillCells].some((cell) => String(cell.textContent) !== '')).toBe(false);
    expect(document.querySelectorAll('tbody td.blank').length).toBe((CATALOG.length + 1) * 2);
    expect(cut.calls).toBe(0);
  });

  it('says what We Owe means at this event, and prints no payment claim', () => {
    const cut = disconnect();
    const document = parsePrintHtml(html());
    expect([...document.querySelectorAll('p.note')].some((note) => String(note.textContent).includes('We Owe is offered'))).toBe(true);
    const help = parsePrintHtml(buildPaymentHelpHtml(noSalesEvent(), [namedMethod('Cash')], { generatedAt: NOW }));
    expect(help.querySelectorAll('img')).toHaveLength(0);
    expect([...help.querySelectorAll('p.note')].some((note) => String(note.textContent).includes('No QR code'))).toBe(true);
    expect(cut.calls).toBe(0);
  });

  it('prints the same sheet twice as the same bytes, so a second copy cannot differ', () => {
    disconnect();
    expect(html()).toBe(html());
    expect(buildPaymentHelpHtml(noSalesEvent(), [namedMethod('Cash')], { generatedAt: NOW })).toBe(
      buildPaymentHelpHtml(noSalesEvent(), [namedMethod('Cash')], { generatedAt: NOW }),
    );
  });

  it('tells a Kernel with no payment methods listed to use Other, with no network and no QR', () => {
    const cut = disconnect();
    const document = parsePrintHtml(buildSalesSheetHtml(noSalesEvent(), [], [], { generatedAt: NOW }));
    expect([...document.querySelectorAll('p.note')].some((note) => String(note.textContent).includes('no payment methods listed'))).toBe(true);
    expect([...document.querySelectorAll('p.note')].some((note) => String(note.textContent).includes('nothing to sell on paper'))).toBe(true);
    expect(document.querySelector('h2')?.parentElement).not.toBeNull();
    expect([...document.querySelectorAll('h2, h3')].map((node) => String(node.textContent))).toContain('Payment');
    expect(document.querySelectorAll('.rules')).toHaveLength(5); // three under Other, two in the entry footer
    expect(cut.calls).toBe(0);
  });
});

describe('the QR picture survives the signal going away (§7.5.4)', () => {
  it('carries the bytes fetched while there was signal, and prints them after it is gone', async () => {
    const fetched = await attachQrImages(liveRead(), FIXTURE_SCOPE.unitId, [qrMethod()], { now: NOW, fetchImage: qrImageResponder('ok') });
    expect(fetched.results[0].reason).toBe('embedded');

    const cut = disconnect();
    const html = buildPaymentHelpHtml(noSalesEvent(), fetched.methods, { generatedAt: NOW });
    const document = parsePrintHtml(html);
    const images = document.querySelectorAll('img');
    expect(images).toHaveLength(1);
    const src = String(images[0].getAttribute('src'));
    expect(src.startsWith('data:image/png;base64,')).toBe(true);
    expect([...bytesOfDataUrl(src)]).toEqual([...fixtureQrBytes()]);
    expect(bytesOfDataUrl(src)[0]).toBe(0x89);
    expect(html).not.toContain('https://');
    expect(cut.calls).toBe(0);
  });

  it('offline, fetches nothing at all and prints everything else', async () => {
    const cut = disconnect();
    const fetchImage = vi.fn(qrImageResponder('ok'));
    const snapshot = await attachQrImages(liveRead(), FIXTURE_SCOPE.unitId, [qrMethod(), qrMethod({ paymentMethodId: 'PM#second', displayName: 'Second QR' })], { now: NOW, fetchImage });

    expect(snapshot.results.map((result) => result.reason)).toEqual(['offline', 'offline']);
    expect(snapshot.methods.map((method) => method.qr)).toEqual([null, null]);
    expect(fetchImage).not.toHaveBeenCalled();
    expect(cut.calls, 'the offline gate runs before any transport').toBe(0);

    const document = parsePrintHtml(buildPaymentHelpHtml(noSalesEvent(), snapshot.methods, { generatedAt: NOW }));
    expect([...document.querySelectorAll('h3')].map((node) => String(node.textContent))).toEqual(['QR Pay', 'Second QR']);
    const missing = [...document.querySelectorAll('p.note')].filter((note) => String(note.textContent).includes('No QR code'));
    expect(missing).toHaveLength(2);
    expect(describeQrLoad('offline')).toContain('still prints');
  });

  it('keeps an expired link, a refused read, and a dropped transport apart', async () => {
    const fetchImage = vi.fn(qrImageResponder('ok'));
    const expired = await attachQrImages(liveRead('expired'), FIXTURE_SCOPE.unitId, [qrMethod()], { now: NOW, online: true, fetchImage });
    const refused = await attachQrImages(liveRead('refused'), FIXTURE_SCOPE.unitId, [qrMethod()], { now: NOW, online: true, fetchImage });
    const transport = await attachQrImages(liveRead('transport'), FIXTURE_SCOPE.unitId, [qrMethod()], { now: NOW, online: true, fetchImage });
    const unreachable = await attachQrImages(liveRead(), FIXTURE_SCOPE.unitId, [qrMethod()], { now: NOW, online: true, fetchImage: vi.fn(async () => { throw new TypeError('Failed to fetch'); }) });
    const wrongUnit = await attachQrImages(liveRead(), FIXTURE_SCOPE.unitId, [qrMethod({ unitId: 'uc-other-fixture' })], { now: NOW, online: true, fetchImage });
    const noImage = await attachQrImages(liveRead(), FIXTURE_SCOPE.unitId, [qrMethod({ qrCodeS3Key: null })], { now: NOW, online: true, fetchImage });

    expect(expired.results[0].reason).toBe('expired');
    expect(refused.results[0].reason).toBe('denied');
    expect(transport.results[0].reason).toBe('unreachable');
    expect(unreachable.results[0].reason).toBe('unreachable');
    expect(wrongUnit.results[0].reason).toBe('wrong-unit');
    expect(noImage.results[0].reason).toBe('no-image');
    expect(fetchImage).not.toHaveBeenCalled();
  });

  it('an offline sheet leaks no object address and no short-lived URL', async () => {
    const cut = disconnect();
    const snapshot = await attachQrImages(liveRead(), FIXTURE_SCOPE.unitId, [qrMethod()], { now: NOW, fetchImage: vi.fn(qrImageResponder('ok')) });
    const html = buildPaymentHelpHtml(noSalesEvent(), snapshot.methods, { generatedAt: NOW });
    expect(html).not.toContain('blob:');
    expect(html).not.toContain('http');
    expect(cut.calls).toBe(0);
  });
});

describe('a Scout who is not an Admin downloads their own calendar (§7.5.4)', () => {
  const ownProfile = FIXTURE_SCOUTS[0].profileId;
  const otherProfile = FIXTURE_SCOUTS[1].profileId;

  function ownInvites(): GqlCalendarInviteData[] {
    return [
      invite('slot-door-morning', '2026-06-01T13:00:00.000Z', '2026-06-01T13:45:00.000Z', 'Morning door'),
      invite('slot-door-evening', '2026-06-01T18:00:00.000Z', '2026-06-01T20:30:00.000Z', 'Evening door'),
    ];
  }

  it('hands over only this Scout’s slots, with the other Scout’s slot nowhere in the file', async () => {
    const other = invite('slot-other-scout', '2026-06-01T13:00:00.000Z', '2026-06-01T14:00:00.000Z', 'Afternoon door', { profileId: otherProfile });
    const selected = ownInvites();
    expect(selected.every((entry) => entry.profileId === ownProfile)).toBe(true);
    const cut = disconnect();
    downloadInvite(calendarFileName(selected), buildCalendar(selected, NOW));

    const text = await readBlob(captured[0].blob);
    const parsed = parseIcs(text);
    expect(parsed.events).toHaveLength(2);
    expect(text).not.toContain(other.slotId);
    expect(text).not.toContain(other.profileId);
    expect([...text.matchAll(/UID:(.+)/g)].map((match) => String(match[1]))).toHaveLength(2);
    expect(cut.calls, 'a calendar download asks the network for nothing').toBe(0);
  });

  it('carries no sale, money, or buyer figure, because a participant projection has none', async () => {
    const cut = disconnect();
    const selected = ownInvites();
    downloadInvite(inviteFileName(selected[0]), buildCalendar([selected[0]], NOW));
    const text = await readBlob(captured[0].blob);
    for (const forbidden of ['BUYER', 'TOTAL', 'Cents', '$', 'Subtotal']) expect(text).not.toContain(forbidden);
    expect(cut.calls).toBe(0);
  });

  it('writes 45, 137, and 1440-minute slots, and one across midnight, at their own length', async () => {
    const slots = [
      invite('slot-45', '2026-06-01T13:00:00.000Z', '2026-06-01T13:45:00.000Z', 'Forty-five'),
      invite('slot-137', '2026-06-01T13:00:00.000Z', '2026-06-01T15:17:00.000Z', 'One thirty-seven'),
      invite('slot-1440', '2026-06-01T13:00:00.000Z', '2026-06-02T13:00:00.000Z', 'A day'),
      invite('slot-overnight', '2026-11-06T23:00:00.000Z', '2026-11-07T03:30:00.000Z', 'Overnight'),
    ];
    const cut = disconnect();
    downloadInvite(calendarFileName(slots), buildCalendar(slots, NOW));
    const parsed = parseIcs(await readBlob(captured[0].blob));
    expect(parsed.events.map(elapsedMinutes)).toEqual([45, 137, 1440, 270]);
    expect(parsed.events[3].properties.DTSTART).toBe(icsUtc('2026-11-06T23:00:00.000Z'));
    expect(parsed.events[3].properties.DTEND).toBe(icsUtc('2026-11-07T03:30:00.000Z'));
    expect(cut.calls).toBe(0);
  });

  it('keeps a slot across the daylight-saving boundary at its real length, and the repeated hour apart', async () => {
    const boundary = [
      ...denverDstInvites(),
      invite('slot-repeat-first', '2026-11-01T07:00:00.000Z', '2026-11-01T08:00:00.000Z', 'First hour repeat'),
      invite('slot-repeat-second', '2026-11-01T08:00:00.000Z', '2026-11-01T09:00:00.000Z', 'Second hour repeat'),
    ];
    const cut = disconnect();
    downloadInvite(calendarFileName(boundary), buildCalendar(boundary, NOW));
    const parsed = parseIcs(await readBlob(captured[0].blob));

    expect(parsed.events.map((event) => event.properties.DTSTART)).toEqual([
      '20260308T083000Z',
      '20261101T070000Z',
      '20261101T070000Z',
      '20261101T080000Z',
    ]);
    expect(parsed.events.map(elapsedMinutes)).toEqual([120, 120, 60, 60]);
    expect(new Set(parsed.events.map((event) => event.properties.UID)).size).toBe(4);
    expect(cut.calls).toBe(0);
  });

  it('names the place when the signup carries no street address, and never prints the word null', async () => {
    const noAddress = invite('slot-no-address', '2026-06-01T13:00:00.000Z', '2026-06-01T14:00:00.000Z', 'Door', { address: null });
    const cut = disconnect();
    downloadInvite(inviteFileName(noAddress), buildCalendar([noAddress], NOW));
    const text = await readBlob(captured[0].blob);
    expect(parseIcs(text).events[0].values.LOCATION).toBe('Library on Main');
    expect(text).not.toContain('null');
    expect(cut.calls).toBe(0);
  });
});
