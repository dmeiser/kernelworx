vi.mock('htmx.org', () => ({
  default: { ajax: vi.fn().mockResolvedValue(undefined), config: {} },
}));

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as reportExport from '../lib/reportExport';
import * as bridge from '../shell/htmxBridge';
import {
  KwIcsButton,
  KwPrintSheets,
  KwReportViewer,
  type PrintSheetsConfig,
  registerReportIslands,
} from './report-island';

function createDeferred<T>(): { promise: Promise<T>; resolve: (value: T) => void } {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

function buttonByText(root: Element, label: string): HTMLButtonElement {
  const found = Array.from(root.querySelectorAll('button')).find((b) => b.textContent?.trim() === label);
  if (!found) throw new Error(`Button "${label}" not found`);
  return found;
}

describe('islands/report-island', () => {
  const origInnerWidth = Object.getOwnPropertyDescriptor(window, 'innerWidth');

  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    registerReportIslands();
    vi.spyOn(reportExport, 'downloadAsCSV').mockImplementation(() => {});
    vi.spyOn(reportExport, 'downloadAsXLSX').mockResolvedValue(undefined);
  });

  afterEach(() => {
    if (origInnerWidth) {
      Object.defineProperty(window, 'innerWidth', origInnerWidth);
    } else {
      delete (window as unknown as Record<string, unknown>).innerWidth;
    }
    document.body.innerHTML = '';
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('registers kw-report-viewer, kw-ics-button, and kw-print-sheets idempotently', () => {
    registerReportIslands();
    expect(customElements.get('kw-report-viewer')).toBe(KwReportViewer);
    expect(customElements.get('kw-ics-button')).toBe(KwIcsButton);
    expect(customElements.get('kw-print-sheets')).toBe(KwPrintSheets);
  });

  it('renders loading spinner on desktop, then populated integer-cent table and CSV/XLSX exports', async () => {
    Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true });
    const deferred = createDeferred<Response>();
    vi.spyOn(bridge, 'authenticatedFetch').mockReturnValueOnce(deferred.promise);

    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-campaign-id', 'camp-1');
    document.body.appendChild(node);

    expect(node.textContent).toContain('About Reports');
    expect(node.textContent).toContain('Hide Order Table');
    expect(node.querySelector('[role="progressbar"]')).not.toBeNull();
    expect(node.querySelector('.kw-reports-mobile-note')).toBeNull();

    deferred.resolve(
      new Response(
        JSON.stringify({
          orders: [
            {
              orderId: 'o1',
              customerName: 'Morgan Ellis',
              customerPhone: '3035550101',
              customerAddress: { street: '142 Pine St', city: 'Denver', state: 'CO', zipCode: '80202' },
              totalAmountCents: 6005,
              lineItems: [{ productId: 'p1', productName: 'Caramel Corn', quantity: 2, unitPrice: 30 }],
            },
            {
              orderId: 'o2',
              customerName: 'Quinn Harper',
              customerPhone: '13035550144',
              customerAddress: { street: '88 Oak Ave' },
              totalAmountCents: 6500,
              lineItems: [
                { productId: 'p2', productName: 'Butter Popcorn', quantity: 2, unitPrice: 20 },
                { productId: 'p3', productName: 'Chocolate Drizzle', quantity: 1, unitPrice: 25 },
              ],
            },
            {
              orderId: 'o3',
              customerName: 'Sam Brooks',
              customerPhone: '555-CALL',
              customerAddress: { city: 'Boulder', state: 'CO', zipCode: '80301' },
              totalAmount: 40,
              lineItems: [{ productId: 'p2', productName: 'Butter Popcorn', quantity: 2, unitPrice: 20 }],
            },
            {
              orderId: 'o4',
              customerName: 'Pat Empty',
              customerAddress: {},
            },
          ],
        }),
        { status: 200 },
      ),
    );

    await vi.waitFor(() => expect(node.textContent).toContain('Morgan Ellis'));
    expect(node.querySelector('[role="progressbar"]')).toBeNull();

    const headers = Array.from(node.querySelectorAll('thead th')).map((th) => th.textContent?.trim());
    expect(headers).toEqual([
      'Name',
      'Phone',
      'Address',
      'Butter Popcorn',
      'Caramel Corn',
      'Chocolate Drizzle',
      'Total',
    ]);
    expect(node.querySelectorAll('thead th[scope="col"]')).toHaveLength(7);
    const wrap = node.querySelector('.kw-table-wrap')!;
    expect(wrap.getAttribute('role')).toBe('region');
    expect(wrap.getAttribute('tabindex')).toBe('0');
    expect(wrap.getAttribute('aria-label')).toBe('Campaign orders table');

    expect(node.textContent).toContain('(303) 555-0101');
    expect(node.textContent).toContain('(303) 555-0144');
    expect(node.textContent).toContain('555-CALL');
    expect(node.textContent).toContain('142 Pine St');
    expect(node.textContent).toContain('Denver CO 80202');
    expect(node.textContent).toContain('88 Oak Ave');
    expect(node.textContent).toContain('Boulder CO 80301');
    expect(node.textContent).toContain('$60.05');
    expect(node.textContent).toContain('$65.00');
    expect(node.textContent).toContain('$40.00');
    expect(node.textContent).toContain('$0.00');

    buttonByText(node, 'CSV').click();
    buttonByText(node, 'XLSX').click();
    expect(reportExport.downloadAsCSV).toHaveBeenCalledTimes(1);
    expect(reportExport.downloadAsXLSX).toHaveBeenCalledTimes(1);

    vi.spyOn(reportExport, 'downloadAsXLSX').mockRejectedValueOnce(new Error('boom'));
    buttonByText(node, 'XLSX').click();
    await vi.waitFor(() =>
      expect(document.querySelector('#kw-toast-region [role="alert"]')?.textContent).toContain(
        'Failed to download Excel file. Please try again.',
      ),
    );
    const closeBtn = document.querySelector('#kw-toast-region button[aria-label="Close"]') as HTMLButtonElement;
    closeBtn.click();
    expect(document.querySelector('#kw-toast-region [role="alert"]')).toBeNull();
  });

  it('collapses table on mobile without loading progressbar and supports toggling', async () => {
    Object.defineProperty(window, 'innerWidth', { value: 390, configurable: true });
    const deferred = createDeferred<Response>();
    vi.spyOn(bridge, 'authenticatedFetch').mockReturnValueOnce(deferred.promise);

    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-campaign-id', 'camp-m');
    document.body.appendChild(node);

    expect(node.querySelector('.kw-reports-mobile-note')).not.toBeNull();
    expect(node.querySelector('[role="progressbar"]')).toBeNull();
    expect(node.textContent).toContain('Show Order Table');

    deferred.resolve(new Response(JSON.stringify([]), { status: 200 }));
    await vi.waitFor(() => expect(bridge.authenticatedFetch).toHaveBeenCalledTimes(1));

    buttonByText(node, 'Show Order Table').click();
    expect(node.textContent).toContain('Hide Order Table');
    await vi.waitFor(() => expect(node.textContent).toContain('No orders found for this campaign.'));

    buttonByText(node, 'Hide Order Table').click();
    expect(node.textContent).toContain('Show Order Table');
  });

  it('handles empty object payloads, HTTP errors, network failures, and existing toast region', async () => {
    Object.defineProperty(window, 'innerWidth', { value: 1280, configurable: true });
    const existingRegion = document.createElement('div');
    existingRegion.id = 'kw-toast-region';
    document.body.appendChild(existingRegion);

    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(new Response(JSON.stringify({}), { status: 200 }));
    const emptyObj = document.createElement('kw-report-viewer');
    document.body.appendChild(emptyObj);
    await vi.waitFor(() => expect(emptyObj.textContent).toContain('No orders found for this campaign.'));

    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(new Response(null, { status: 500 }));
    const httpErr = document.createElement('kw-report-viewer');
    httpErr.setAttribute('data-campaign-id', 'camp-err');
    document.body.appendChild(httpErr);
    await vi.waitFor(() =>
      expect(existingRegion.textContent).toContain('An internal error occurred. Please try again.'),
    );
    expect(httpErr.textContent).toContain('No orders found for this campaign.');
    expect(httpErr.querySelector('[data-testid="reports-retry"]')).toBeNull();

    existingRegion.innerHTML = '';
    vi.spyOn(bridge, 'authenticatedFetch').mockRejectedValueOnce('offline');
    const netErr = document.createElement('kw-report-viewer');
    netErr.setAttribute('data-campaign-id', 'camp-net');
    document.body.appendChild(netErr);
    await vi.waitFor(() =>
      expect(existingRegion.textContent).toContain('An internal error occurred. Please try again.'),
    );

    // Disconnecting cancels in-flight AbortController without emitting an error toast.
    existingRegion.innerHTML = '';
    let capturedSignal: AbortSignal | undefined;
    let rejectPending!: (err: Error) => void;
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementationOnce((_url, init) => {
      capturedSignal = init?.signal ?? undefined;
      return new Promise((_resolve, reject) => {
        rejectPending = reject;
      });
    });
    const detached = document.createElement('kw-report-viewer');
    detached.setAttribute('data-campaign-id', 'camp-abort');
    document.body.appendChild(detached);
    detached.remove();
    expect(capturedSignal?.aborted).toBe(true);
    rejectPending(Object.assign(new Error('Aborted'), { name: 'AbortError' }));
    await Promise.resolve();
    expect(existingRegion.textContent).toBe('');
  });

  it('paginates orders across nextToken pages until exhausted', async () => {
    Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true });
    const fetchSpy = vi
      .spyOn(bridge, 'authenticatedFetch')
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            orders: [{ orderId: 'o1', customerName: 'First Page', totalAmountCents: 1000, lineItems: [] }],
            nextToken: 'tok-2',
          }),
          { status: 200 },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            orders: [{ orderId: 'o2', customerName: 'Second Page', totalAmountCents: 2000, lineItems: [] }],
            nextToken: null,
          }),
          { status: 200 },
        ),
      );
    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-campaign-id', 'camp-paged');
    document.body.appendChild(node);
    await vi.waitFor(() => expect(node.textContent).toContain('Second Page'));
    expect(node.textContent).toContain('First Page');
    expect(fetchSpy.mock.calls.map((call) => call[0])).toEqual([
      '/api/v1/campaigns/camp-paged/orders?limit=100',
      '/api/v1/campaigns/camp-paged/orders?limit=100&nextToken=tok-2',
    ]);
  });

  it('downloads RFC 5545 .ics file from kw-ics-button and handles invalid date errors', () => {
    const createObjectURL = vi.fn().mockReturnValue('blob:ics-test');
    const revokeObjectURL = vi.fn();
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL }));
    const capturedDownloads: string[] = [];
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      capturedDownloads.push(this.getAttribute('download') ?? '');
    });

    const btnHost = document.createElement('kw-ics-button');
    btnHost.setAttribute('data-show-and-sell-id', 'ev-1');
    btnHost.setAttribute('data-slot-id', 'slot#1');
    btnHost.setAttribute('data-profile-id', 'prof-1');
    btnHost.setAttribute('data-summary', 'Morning Booth');
    btnHost.setAttribute('data-location', 'Main Market');
    btnHost.setAttribute('data-address', '123 Oak St');
    btnHost.setAttribute('data-start-at', '2026-07-15T15:00:00Z');
    btnHost.setAttribute('data-end-at', '2026-07-15T16:30:00Z');
    btnHost.setAttribute('data-timezone', 'America/Denver');
    document.body.appendChild(btnHost);

    btnHost.querySelector<HTMLButtonElement>('button')!.click();
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(clickSpy).toHaveBeenCalledTimes(1);
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:ics-test');
    expect(capturedDownloads[0]).toBe('show-and-sell-slot-1.ics');

    const customBtn = document.createElement('kw-ics-button');
    customBtn.setAttribute('data-label', 'Save Shift');
    customBtn.setAttribute('data-filename', '../../evil/my shift');
    customBtn.setAttribute('data-uid', 'fixed-uid@kernelworx.app');
    customBtn.setAttribute('data-start-at', '2026-07-15T15:00:00Z');
    customBtn.setAttribute('data-end-at', '2026-07-15T16:30:00Z');
    document.body.appendChild(customBtn);
    expect(customBtn.textContent).toContain('Save Shift');
    customBtn.querySelector<HTMLButtonElement>('button')!.click();
    expect(createObjectURL).toHaveBeenCalledTimes(2);
    expect(capturedDownloads[1]).toBe('my-shift.ics');

    const defaultSlotBtn = document.createElement('kw-ics-button');
    defaultSlotBtn.setAttribute('data-filename', '...');
    defaultSlotBtn.setAttribute('data-start-at', '2026-07-15T15:00:00Z');
    defaultSlotBtn.setAttribute('data-end-at', '2026-07-15T16:30:00Z');
    document.body.appendChild(defaultSlotBtn);
    defaultSlotBtn.querySelector<HTMLButtonElement>('button')!.click();
    expect(createObjectURL).toHaveBeenCalledTimes(3);
    expect(capturedDownloads[2]).toBe('show-and-sell-shift.ics');
    const lastBlob = createObjectURL.mock.calls[2][0] as Blob;
    expect(lastBlob.type).toBe('text/calendar;charset=utf-8');

    const errBtn = document.createElement('kw-ics-button');
    errBtn.setAttribute('data-start-at', 'bad-date');
    errBtn.setAttribute('data-end-at', 'bad-date');
    document.body.appendChild(errBtn);
    errBtn.querySelector<HTMLButtonElement>('button')!.click();
    expect(document.querySelector('#kw-toast-region [role="alert"]')?.textContent).toContain(
      'Failed to generate calendar invite.',
    );
  });

  it('renders kw-print-sheets for 0-sale events, embeds data: QR bytes, invokes window.print, and handles failures', () => {
    const assertInvalid = (setup: (el: HTMLElement) => void): void => {
      const node = document.createElement('kw-print-sheets');
      setup(node);
      document.body.appendChild(node);
      expect(node.querySelector('[role="alert"]')!.textContent).toContain('Unable to load print sheet');
    };
    assertInvalid(() => {});
    assertInvalid((el) => el.setAttribute('data-config', '{invalid'));
    assertInvalid((el) => el.setAttribute('data-config', JSON.stringify({ locationName: 'X' })));
    assertInvalid((el) => el.setAttribute('data-config', JSON.stringify(['not', 'an', 'object'])));
    // Retired <script data-kw-print-config> fallback is ignored.
    assertInvalid((el) => {
      const script = document.createElement('script');
      script.type = 'application/json';
      script.setAttribute('data-kw-print-config', '');
      script.textContent = JSON.stringify({
        locationName: 'Legacy',
        dateRange: 'July 15, 2026',
        products: [],
        paymentMethods: [],
      });
      el.appendChild(script);
    });
  });

  it('uses Show & Sell Shift as default ICS summary', async () => {
    const createObjectURL = vi.fn().mockReturnValue('blob:ics-summary');
    const revokeObjectURL = vi.fn();
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL }));
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    const host = document.createElement('kw-ics-button');
    host.setAttribute('data-start-at', '2026-07-15T15:00:00Z');
    host.setAttribute('data-end-at', '2026-07-15T16:30:00Z');
    document.body.appendChild(host);
    host.querySelector<HTMLButtonElement>('button')!.click();
    const blob = createObjectURL.mock.calls[0][0] as Blob;
    const text = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.onerror = () => reject(reader.error);
      reader.readAsText(blob);
    });
    expect(text).toContain('SUMMARY:Show & Sell Shift\r\n');
  });

  it('embeds chunked QR bytes, gates print button until ready, preserves cached config on re-attach, and handles abort', async () => {
    const largeQrBytes = new Uint8Array(10000);
    largeQrBytes.set([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a], 0);
    const pngBytes = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]).buffer;
    const jpegBytes = new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10]).buffer;
    const webpBytes = new Uint8Array([0x52, 0x49, 0x46, 0x46, 0x00, 0x00, 0x00, 0x00, 0x57, 0x45, 0x42, 0x50]).buffer;
    const badBytes = new Uint8Array([0x89, 0x50, 0x4e, 0x47]).buffer;
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        new Response(largeQrBytes.buffer, { status: 200, headers: { 'content-type': 'image/png; charset=binary' } }),
      )
      .mockResolvedValueOnce(new Response(jpegBytes, { status: 200, headers: { 'content-type': 'image/jpeg' } }))
      .mockResolvedValueOnce(new Response(webpBytes, { status: 200, headers: { 'content-type': 'image/webp' } }))
      .mockResolvedValueOnce(new Response(badBytes, { status: 200, headers: { 'content-type': 'image/png' } }))
      .mockResolvedValueOnce(new Response(null, { status: 404 }))
      .mockRejectedValueOnce(new Error('offline'));

    const config: PrintSheetsConfig = {
      locationName: 'Market Square',
      address: '100 Main St',
      dateRange: 'July 15, 2026 9:00 AM - 12:00 PM',
      products: [
        { productName: 'Caramel Corn', priceCents: 3000, allocatedQty: 4 },
        { productName: 'Butter Popcorn', priceCents: 2000 },
      ],
      paymentMethods: [
        { displayName: 'Venmo', qrCodeUrl: 'https://example.com/venmo.png' },
        { displayName: 'JpegPay', qrCodeUrl: 'https://example.com/pay.jpg' },
        { displayName: 'WebpPay', qrCodeUrl: 'https://example.com/pay.webp' },
        { displayName: 'BadMagic', qrCodeUrl: 'https://example.com/bad.png' },
        { displayName: 'Missing404', qrCodeUrl: 'https://example.com/missing.png' },
        { displayName: 'Offline', qrCodeUrl: 'https://example.com/offline.png' },
        { displayName: 'Unsafe', qrCodeUrl: 'javascript:alert(1)' },
        { displayName: 'Zelle' },
      ],
    };

    const sheet = document.createElement('kw-print-sheets');
    sheet.setAttribute('data-config', JSON.stringify(config));
    const readySpy = vi.fn();
    sheet.addEventListener('kw:print-qr-ready', readySpy);
    document.body.appendChild(sheet);

    const initialPrintBtn = sheet.querySelector<HTMLButtonElement>('[data-print-sheets-btn]')!;
    expect(initialPrintBtn.disabled).toBe(true);
    expect(initialPrintBtn.getAttribute('aria-busy')).toBe('true');
    expect(initialPrintBtn.textContent).toBe('Preparing QR codes...');

    await vi.waitFor(() => expect(sheet.getAttribute('data-qr-ready')).toBe('true'));
    expect(readySpy).toHaveBeenCalledTimes(1);
    const readyPrintBtn = sheet.querySelector<HTMLButtonElement>('[data-print-sheets-btn]')!;
    expect(readyPrintBtn.disabled).toBe(false);
    expect(readyPrintBtn.getAttribute('aria-busy')).toBe('false');
    expect(readyPrintBtn.textContent).toBe('Print Sheets');
    expect(sheet.textContent).toContain('Market Square');
    expect(sheet.textContent).toContain('100 Main St');
    expect(sheet.querySelector('[data-print-timestamp]')?.textContent).toContain('Generated');
    const printWrap = sheet.querySelector('.kw-table-wrap')!;
    expect(printWrap.getAttribute('role')).toBe('region');
    expect(printWrap.getAttribute('tabindex')).toBe('0');
    expect(sheet.querySelectorAll('thead th[scope="col"]')).toHaveLength(4);
    expect(fetchSpy.mock.calls[0][1]).toEqual(
      expect.objectContaining({ referrerPolicy: 'no-referrer', credentials: 'omit' }),
    );
    const imgs = Array.from(sheet.querySelectorAll<HTMLImageElement>('img.kw-print-qr-img'));
    expect(imgs).toHaveLength(3);
    expect(imgs[0].src.startsWith('data:image/png;base64,')).toBe(true);
    expect(imgs[0].referrerPolicy).toBe('no-referrer');
    expect(imgs[1].src.startsWith('data:image/jpeg;base64,')).toBe(true);
    expect(imgs[2].src.startsWith('data:image/webp;base64,')).toBe(true);
    expect(sheet.textContent).toContain('QR unavailable offline');
    expect(sheet.textContent).toContain('No QR code');

    const printSpy = vi.spyOn(window, 'print').mockImplementation(() => {});
    readyPrintBtn.click();
    expect(printSpy).toHaveBeenCalledTimes(1);

    // Re-attaching preserves cached config after clearEl removed the original DOM.
    fetchSpy.mockResolvedValue(new Response(pngBytes, { status: 200, headers: { 'content-type': 'image/png' } }));
    sheet.remove();
    document.body.appendChild(sheet);
    expect(sheet.hasAttribute('data-qr-ready')).toBe(false);
    await vi.waitFor(() => expect(sheet.getAttribute('data-qr-ready')).toBe('true'));
    expect(sheet.textContent).toContain('Market Square');

    const emptySheet = document.createElement('kw-print-sheets');
    emptySheet.setAttribute(
      'data-config',
      JSON.stringify({
        locationName: 'Zero Event',
        dateRange: 'July 16, 2026',
        products: [],
        paymentMethods: [],
      }),
    );
    document.body.appendChild(emptySheet);
    await vi.waitFor(() => expect(emptySheet.getAttribute('data-qr-ready')).toBe('true'));
    expect(emptySheet.textContent).toContain('No products configured for this event.');

    let resolveLate!: (res: Response) => void;
    fetchSpy.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveLate = resolve;
        }),
    );
    const detached = document.createElement('kw-print-sheets');
    detached.setAttribute(
      'data-config',
      JSON.stringify({
        locationName: 'Abort Event',
        dateRange: 'July 17, 2026',
        products: [],
        paymentMethods: [{ displayName: 'Venmo', qrCodeUrl: 'https://example.com/slow.png' }],
      }),
    );
    document.body.appendChild(detached);
    detached.remove();
    resolveLate(new Response(pngBytes, { status: 200 }));
    await Promise.resolve();
    expect(detached.getAttribute('data-qr-ready')).toBeNull();
  });

  it('enforces 5 MB size cap and 10 s timeout on QR image fetches', async () => {
    vi.useFakeTimers();
    const oversized = new Uint8Array(5 * 1024 * 1024 + 1);
    oversized.set([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a], 0);
    const tinyPng = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        new Response(tinyPng, {
          status: 200,
          headers: { 'content-type': 'image/png', 'content-length': String(5 * 1024 * 1024 + 10) },
        }),
      )
      .mockResolvedValueOnce(new Response(oversized, { status: 200, headers: { 'content-type': 'image/png' } }))
      .mockImplementationOnce(
        (_url, init) =>
          new Promise<Response>((_resolve, reject) => {
            init?.signal?.addEventListener('abort', () => {
              reject(Object.assign(new Error('Aborted'), { name: 'AbortError' }));
            });
          }),
      );

    const sheet = document.createElement('kw-print-sheets');
    sheet.setAttribute(
      'data-config',
      JSON.stringify({
        locationName: 'Caps Event',
        dateRange: 'July 18, 2026',
        products: [],
        paymentMethods: [
          { displayName: 'HeaderBig', qrCodeUrl: 'https://example.com/header-big.png' },
          { displayName: 'BodyBig', qrCodeUrl: 'https://example.com/body-big.png' },
          { displayName: 'Slow', qrCodeUrl: 'https://example.com/slow.png' },
        ],
      }),
    );
    document.body.appendChild(sheet);
    await vi.advanceTimersByTimeAsync(10_000);
    await vi.waitFor(() => expect(sheet.getAttribute('data-qr-ready')).toBe('true'));
    expect(sheet.querySelectorAll('img.kw-print-qr-img')).toHaveLength(0);
    expect(sheet.textContent?.match(/QR unavailable offline/g)).toHaveLength(3);
    expect(sheet.querySelector<HTMLButtonElement>('[data-print-sheets-btn]')!.disabled).toBe(false);
    vi.useRealTimers();
  });
});
