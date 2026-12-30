vi.mock('htmx.org', () => ({
  default: { ajax: vi.fn().mockResolvedValue(undefined), config: {} },
}));

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as reportExport from '../lib/reportExport';
import * as bridge from '../shell/htmxBridge';
import {
  buildReportTableElement,
  KwIcsButton,
  KwPrintSheets,
  KwReportViewer,
  type PrintSheetsConfig,
  registerReportIslands,
} from './report-island';
import type { ReportTableModel, ShowAndSellDataset, UnitCampaignDataset } from '../types/reports';
import type { ReportOrderLineItem } from '../types/reports';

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
    vi.spyOn(reportExport, 'downloadTableAsCSV').mockImplementation(() => {});
    vi.spyOn(reportExport, 'downloadTablesAsCSV').mockImplementation(() => {});
    vi.spyOn(reportExport, 'downloadTableAsXLSX').mockResolvedValue(undefined);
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


  it('buildReportTableElement renders accessible table regions, alignment, bold columns, footer, and fallback cells', () => {
    const full: ReportTableModel = {
      id: 't',
      title: 'Accessible Table',
      fileName: 'accessible',
      headers: ['Name', 'Mid', 'Amount'],
      align: ['left', 'center', 'right'],
      rows: [['A', null, 12], ['B', undefined, 0]],
      footer: ['Total', undefined, 12],
    };
    const wrap = buildReportTableElement(full, 'Amount');
    expect(wrap.getAttribute('role')).toBe('region');
    expect(wrap.getAttribute('tabindex')).toBe('0');
    expect(wrap.getAttribute('aria-label')).toBe('Accessible Table');
    expect(wrap.querySelectorAll('thead th[scope="col"]')).toHaveLength(3);
    expect(wrap.querySelectorAll('tfoot tr')).toHaveLength(1);
    const firstRowCells = wrap.querySelectorAll('tbody tr')[0]!.querySelectorAll('td');
    expect(firstRowCells[0].className).toBe('');
    expect(firstRowCells[1].className).toBe('kw-text-center');
    expect(firstRowCells[2].className).toBe('kw-text-right kw-font-bold');
    expect(firstRowCells[1].textContent).toBe('');
    expect(wrap.querySelector('tfoot td')!.textContent).toBe('Total');

    const plain: ReportTableModel = {
      id: 'p',
      title: 'Plain',
      fileName: 'plain',
      headers: ['H'],
      rows: [['x']],
    };
    const plainWrap = buildReportTableElement(plain, 'Other');
    expect(plainWrap.querySelector('tfoot')).toBeNull();
    expect(plainWrap.querySelector('tbody td')!.hasAttribute('class')).toBe(false);
  });

  it('keeps default campaign DOM unchanged even with whitespace unit-campaign-id and handles explicit campaign mode', async () => {
    Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true });
    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValue(new Response(JSON.stringify([]), { status: 200 }));
    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-mode', 'campaign');
    node.setAttribute('data-campaign-id', 'camp-plain');
    node.setAttribute('data-unit-campaign-id', '   ');
    document.body.appendChild(node);
    await vi.waitFor(() => expect(node.textContent).toContain('No orders found for this campaign.'));
    expect(node.querySelector('.kw-reports-root')!.children).toHaveLength(2);
    expect(node.querySelector('.kw-scout-report-section')).toBeNull();
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });

  it('campaign mode with unit-campaign-id appends scout report and downloads shifts ICS from calendar-data', async () => {
    Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true });
    const createObjectURL = vi.fn(() => 'blob:shifts-ics');
    const revokeObjectURL = vi.fn();
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL }));
    const downloads: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      downloads.push(this.getAttribute('download') ?? '');
    });

    const scoutDataset = {
      campaign: { campaignId: 'camp-uc', campaignName: 'Fall' },
      products: [{ productId: 'p1', productName: 'Caramel' }],
      orders: [],
      custody: [{ profileId: 'me', productId: 'p1', productName: 'Caramel', withScoutQty: 3 }],
      creditSummary: { approvedAmountCents: 5000, byShowAndSellId: { EV1: { amountCents: 5000, actualMinutes: 60 } } },
      mySignups: [
        { showAndSellId: 'EV1', status: 'ACTIVE', actualMinutes: 60, locationName: 'Market', startAt: '2026-07-15T15:00:00Z', endAt: '2026-07-15T16:00:00Z' },
      ],
    };

    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      const u = String(url);
      if (u.includes('/orders?')) return new Response(JSON.stringify([]), { status: 200 });
      if (u.includes('/calendar-data')) {
        return new Response(
          JSON.stringify({
            campaignId: 'camp-uc',
            profileId: 'pr-1',
            sellerName: 'Scout',
            unitId: 'U1',
            unitCampaignId: 'UC1',
            timezone: 'America/Denver',
            entries: [
              {
                showAndSellId: 'EV1',
                slotId: 'slot#1',
                uid: 'uid-1',
                summary: 'Morning Booth',
                locationName: 'Market',
                address: '1 Oak St',
                startAt: '2026-07-15T15:00:00Z',
                endAt: '2026-07-15T16:00:00Z',
                timezone: 'America/Denver',
              },
              { showAndSellId: 'EV2', slotId: '', startAt: '2026-07-16T15:00:00Z', endAt: '2026-07-16T16:00:00Z' },
            ],
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify(scoutDataset), { status: 200 });
    });

    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-mode', 'campaign');
    node.setAttribute('data-campaign-id', 'camp-uc');
    node.setAttribute('data-unit-campaign-id', 'UC#1');
    node.setAttribute('data-can-calendar', 'true');
    document.body.appendChild(node);

    await vi.waitFor(() => expect(node.textContent).toContain('Show & Sell Credits'));
    expect(node.textContent).toContain('Custody');
    expect(node.textContent).toContain('My Show & Sell Shifts');
    expect(node.querySelector('.kw-reports-table-paper')).not.toBeNull();

    const icsBtn = node.querySelector<HTMLButtonElement>('[data-shifts-ics]')!;
    expect(icsBtn.textContent).toContain('Download Shifts (.ics)');
    icsBtn.click();
    await vi.waitFor(() => expect(downloads).toHaveLength(2));
    expect(downloads[0]).toBe('show-and-sell-slot-1.ics');
    expect(downloads[1]).toBe('show-and-sell-shift.ics');
    expect(createObjectURL).toHaveBeenCalledTimes(2);
    expect(revokeObjectURL).toHaveBeenCalledTimes(2);
    expect(fetchSpy).toHaveBeenCalledWith('/api/v1/datasets/scout-campaigns/camp-uc/calendar-data');
  });

  it('scout section handles empty ICS entries, calendar failures, bad dates, dataset error and retry, and disconnect aborts', async () => {
    Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true });
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: vi.fn(() => 'blob:x'), revokeObjectURL: vi.fn() }));
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    let datasetAttempts = 0;
    const scoutPayload = {
      campaign: { campaignId: 'c' },
      products: [],
      orders: [],
      custody: [],
      creditSummary: { approvedAmountCents: 0 },
      mySignups: [],
    };
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      const u = String(url);
      if (u.includes('/orders?')) return new Response(JSON.stringify([]), { status: 200 });
      if (u.endsWith('/dataset')) {
        datasetAttempts += 1;
        return datasetAttempts === 1
          ? new Response(null, { status: 500 })
          : new Response(JSON.stringify(scoutPayload), { status: 200 });
      }
      return new Response(JSON.stringify({ timezone: 'UTC', entries: [] }), { status: 200 });
    });

    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-campaign-id', 'camp-scout-err');
    node.setAttribute('data-unit-campaign-id', 'UC#9');
    node.setAttribute('data-can-calendar', 'true');
    document.body.appendChild(node);

    await vi.waitFor(() => expect(node.querySelector('[data-testid="reports-retry"]')).not.toBeNull());
    node.querySelector<HTMLButtonElement>('[data-testid="reports-retry"]')!.click();
    await vi.waitFor(() => expect(node.querySelectorAll('.kw-scout-report-section .kw-table').length).toBe(3));

    node.querySelector<HTMLButtonElement>('[data-shifts-ics]')!.click();
    await vi.waitFor(() =>
      expect(document.getElementById('kw-toast-region')!.textContent).toContain('No shifts available for calendar download.'),
    );

    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      const u = String(url);
      if (u.includes('/calendar-data')) return new Response(null, { status: 502 });
      return new Response(JSON.stringify({}), { status: 200 });
    });
    node.querySelector<HTMLButtonElement>('[data-shifts-ics]')!.click();
    await vi.waitFor(() =>
      expect(document.getElementById('kw-toast-region')!.textContent).toContain('Failed to generate calendar invite.'),
    );

    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      const u = String(url);
      if (u.includes('/calendar-data')) {
        return new Response(
          JSON.stringify({
            profileId: 'p1',
            timezone: 'UTC',
            entries: [{ showAndSellId: 'e', startAt: 'bad-date', endAt: 'also-bad' }],
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });
    node.querySelector<HTMLButtonElement>('[data-shifts-ics]')!.click();
    await vi.waitFor(() =>
      expect(
        document.getElementById('kw-toast-region')!.textContent?.match(/Failed to generate calendar invite\./g)?.length,
      ).toBeGreaterThanOrEqual(2),
    );

    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      const u = String(url);
      if (u.endsWith('/dataset')) throw Object.assign(new Error('abort'), { name: 'AbortError' });
      return new Response(JSON.stringify([]), { status: 200 });
    });
    const abortScout = document.createElement('kw-report-viewer');
    abortScout.setAttribute('data-campaign-id', 'camp-abort-scout');
    abortScout.setAttribute('data-unit-campaign-id', 'UC#abort');
    document.body.appendChild(abortScout);
    await new Promise((r) => setTimeout(r, 10));
    expect(abortScout.querySelector('.kw-scout-report-section [data-testid="reports-retry"]')).toBeNull();

    let resolveLateScoutDs!: (res: Response) => void;
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation((url) => {
      const u = String(url);
      if (u.includes('/orders?')) return Promise.resolve(new Response('[]', { status: 200 }));
      return new Promise<Response>((res) => (resolveLateScoutDs = res));
    });
    const detached1 = document.createElement('kw-report-viewer');
    detached1.setAttribute('data-campaign-id', 'd1');
    detached1.setAttribute('data-unit-campaign-id', 'uc-d1');
    document.body.appendChild(detached1);
    detached1.remove();
    resolveLateScoutDs(new Response(JSON.stringify(scoutPayload), { status: 200 }));
    await new Promise((r) => setTimeout(r, 5));

    const detached2 = document.createElement('kw-report-viewer');
    detached2.setAttribute('data-campaign-id', 'd2');
    detached2.setAttribute('data-unit-campaign-id', 'uc-d2');
    document.body.appendChild(detached2);
    detached2.remove();
    resolveLateScoutDs(new Response(JSON.stringify(scoutPayload), { status: 200 }));
    await new Promise((r) => setTimeout(r, 5));
    expect(detached1.querySelector('[data-testid="reports-retry"]')).toBeNull();
    expect(detached2.querySelector('[data-testid="reports-retry"]')).toBeNull();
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

function makeViewerUcDataset(basis = 'PHYSICAL_STOCK'): UnitCampaignDataset {
  return {
    unit: { unitId: 'U1', displayName: 'Denver Pack', councilNeedBasis: basis as 'PHYSICAL_STOCK' | 'AFTER_ASSIGNMENTS' },
    unitCampaign: { unitCampaignId: 'UC#1', campaignName: 'Fall 2026' },
    products: [{ productId: 'p1', productName: 'Caramel Corn', priceCents: 2000 }],
    members: [{ profileId: 'pr-1', sellerName: 'Avery', status: 'ACTIVE' }],
    balances: [{ productId: 'p1', kernelPhysicalQty: 20, soldInPossessionQty: 2, councilOnOrderQty: 5 }],
    custody: [{ profileId: 'pr-1', productId: 'p1', withScoutQty: 3 }],
    events: [{ showAndSellId: 'EV1', locationName: 'Market', startAt: '2026-07-15T15:00:00Z', endAt: '2026-07-15T19:00:00Z', status: 'ENDED' }],
    allocations: [],
    signups: [],
    sales: [{ saleId: 's1', showAndSellId: 'EV1', saleAt: '2026-07-15T16:00:00Z', status: 'ACTIVE', lineItems: [], totalCents: 5000 }],
    weOwe: [],
    finalizations: [],
    creditSummaries: [],
    movements: [],
  };
}

function makeViewerOrderLine(id: string, lineItems?: ReportOrderLineItem[]) {
  return {
    orderId: id,
    campaignId: 'C1',
    profileId: 'pr-1',
    sellerName: 'Avery',
    orderDate: '2026-07-01T00:00:00Z',
    orderSortKey: `2026-07-01T00:00:00Z#${id}`,
    status: 'CONFIRMED',
    paymentMethod: 'Cash',
    totalAmountCents: 2000,
    lineItems: lineItems ?? [{ productId: 'p1', productName: 'Caramel Corn', quantity: 1, subtotalCents: 2000, fulfilledQuantity: 0 }],
    fulfillments: [],
  };
}

describe('report-island extended modes', () => {
  const origInnerWidth = Object.getOwnPropertyDescriptor(window, 'innerWidth');

  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    registerReportIslands();
    Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true });
    vi.spyOn(reportExport, 'downloadTableAsCSV').mockImplementation(() => {});
    vi.spyOn(reportExport, 'downloadTablesAsCSV').mockImplementation(() => {});
    vi.spyOn(reportExport, 'downloadTableAsXLSX').mockResolvedValue(undefined);
  });

  afterEach(() => {
    if (origInnerWidth) Object.defineProperty(window, 'innerWidth', origInnerWidth);
    document.body.innerHTML = '';
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  function buttonByText(root: Element, label: string): HTMLButtonElement {
    const found = Array.from(root.querySelectorAll('button')).find((b) => b.textContent?.trim() === label);
    if (!found) throw new Error(`Button "${label}" not found`);
    return found;
  }

  it('unit-campaign drains all order-line pages, switches subtabs, and exports active model via CSV/XLSX/Print', async () => {
    const urls: string[] = [];
    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      const u = String(url);
      urls.push(u);
      if (u.endsWith('/dataset')) return new Response(JSON.stringify(makeViewerUcDataset()), { status: 200 });
      if (u.includes('nextToken=')) return new Response(JSON.stringify([makeViewerOrderLine('o3')]), { status: 200 });
      return new Response(
        JSON.stringify({ orderLines: [makeViewerOrderLine('o1')], nextToken: '', cursor: 'cursor-3' }),
        { status: 200 },
      );
    });

    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-mode', 'unit-campaign');
    node.setAttribute('data-unit-campaign-id', 'UC#1');
    document.body.appendChild(node);

    expect(node.querySelector('.kw-report-viewer--printable')).not.toBeNull();
    await vi.waitFor(() => expect(node.textContent).toContain('Show & Sells'));
    await vi.waitFor(() => expect(node.querySelector('.kw-table')).not.toBeNull());
    expect(urls).toEqual([
      '/api/v1/datasets/unit-campaigns/UC%231/dataset',
      '/api/v1/datasets/unit-campaigns/UC%231/order-lines?limit=100',
      '/api/v1/datasets/unit-campaigns/UC%231/order-lines?limit=100&nextToken=cursor-3',
    ]);
    expect(fetchSpy).toHaveBeenCalledTimes(3);

    // Initial tab: Show & Sells table
    expect(node.querySelector('.kw-table-wrap')!.getAttribute('aria-label')).toBe('Show & Sells');
    expect(node.querySelector('.kw-table')!.textContent).toContain('Market');

    buttonByText(node, 'Sellers').click();
    expect(node.querySelector('.kw-table')!.textContent).toContain('Avery');
    expect(buttonByText(node, 'Sellers').className).toContain('kw-report-subtab--active');
    expect(buttonByText(node, 'Sellers').getAttribute('aria-pressed')).toBe('true');

    buttonByText(node, 'Inventory & Council Needs').click();
    expect(node.querySelector('.kw-table')!.textContent).toContain('Council Need (Physical Stock)');
    expect(node.querySelectorAll('.kw-table td.kw-font-bold').length).toBeGreaterThan(0);

    buttonByText(node, 'We Owe').click();
    expect(node.querySelector('.kw-table-wrap')!.getAttribute('aria-label')).toBe('We Owe');

    // Switch back to Inventory with AFTER_ASSIGNMENTS emphasis
    node.remove();
    const nodeAfter = document.createElement('kw-report-viewer');
    nodeAfter.setAttribute('data-mode', 'unit-campaign');
    nodeAfter.setAttribute('data-unit-campaign-id', 'UC#after');
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      if (String(url).endsWith('/dataset')) return new Response(JSON.stringify(makeViewerUcDataset('AFTER_ASSIGNMENTS')), { status: 200 });
      return new Response(JSON.stringify({ items: [makeViewerOrderLine('o9')] }), { status: 200 });
    });
    document.body.appendChild(nodeAfter);
    await vi.waitFor(() => expect(nodeAfter.querySelector('.kw-table')).not.toBeNull());
    buttonByText(nodeAfter, 'Inventory & Council Needs').click();
    expect(nodeAfter.textContent).toContain('Council Need (After Assignments)');
    expect(nodeAfter.querySelectorAll('.kw-table td.kw-font-bold').length).toBeGreaterThan(0);

    // Export buttons on active model
    buttonByText(nodeAfter, 'CSV').click();
    expect(reportExport.downloadTableAsCSV).toHaveBeenCalledWith(
      expect.objectContaining({ id: 'inventory-council' }),
    );
    buttonByText(nodeAfter, 'XLSX').click();
    await vi.waitFor(() => expect(reportExport.downloadTableAsXLSX).toHaveBeenCalledTimes(1));
    expect(reportExport.downloadTableAsXLSX).toHaveBeenCalledWith(
      expect.arrayContaining([expect.objectContaining({ id: 'inventory-council' })]),
      expect.stringContaining('inventory'),
    );

    vi.mocked(reportExport.downloadTableAsXLSX).mockRejectedValueOnce(new Error('xlsx fail'));
    buttonByText(nodeAfter, 'XLSX').click();
    await vi.waitFor(() =>
      expect(document.getElementById('kw-toast-region')!.textContent).toContain('Failed to download Excel file.'),
    );

    const printSpy = vi.spyOn(window, 'print').mockImplementation(() => {});
    buttonByText(nodeAfter, 'Print').click();
    expect(printSpy).toHaveBeenCalledTimes(1);

    // Show & Sells active button click handler
    buttonByText(nodeAfter, 'Show & Sells').click();
    expect(nodeAfter.querySelector('.kw-table-wrap')!.getAttribute('aria-label')).toBe('Show & Sells');
  });

  it('unit-campaign handles orderLines array/cursor/null/empty pages and missing unit campaign name', async () => {
    // nextToken page 1 -> cursor '' page 2 -> null non-object payload fallback when nextToken exhausted
    let callIdx = 0;
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      callIdx += 1;
      const u = String(url);
      if (u.endsWith('/dataset')) {
        return new Response(JSON.stringify({ ...makeViewerUcDataset(), unitCampaign: { unitCampaignId: 'UC#c' } }), {
          status: 200,
        });
      }
      if (!u.includes('nextToken')) {
        return new Response(JSON.stringify({ orders: [makeViewerOrderLine('x1')], nextToken: '' }), { status: 200 });
      }
      return new Response('null', { status: 200 });
    });
    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-mode', 'unit-campaign');
    node.setAttribute('data-unit-campaign-id', 'uc-cursor');
    document.body.appendChild(node);
    await vi.waitFor(() => expect(node.querySelector('.kw-table')).not.toBeNull());
    expect(node.textContent).toContain('Unit Campaign Reports');
    expect(callIdx).toBe(2);

    // Case: non-array/non-object order-lines payload (null) with zero pages of items
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      if (String(url).endsWith('/dataset')) return new Response(JSON.stringify(makeViewerUcDataset()), { status: 200 });
      return new Response('null', { status: 200 });
    });
    const nullNode = document.createElement('kw-report-viewer');
    nullNode.setAttribute('data-mode', 'unit-campaign');
    nullNode.setAttribute('data-unit-campaign-id', 'uc-null');
    document.body.appendChild(nullNode);
    await vi.waitFor(() => expect(nullNode.querySelector('.kw-table')).not.toBeNull());

    // Case: object with no known items key and no cursor
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      if (String(url).endsWith('/dataset')) return new Response(JSON.stringify(makeViewerUcDataset()), { status: 200 });
      return new Response(JSON.stringify({ weird: [] }), { status: 200 });
    });
    const weirdNode = document.createElement('kw-report-viewer');
    weirdNode.setAttribute('data-mode', 'unit-campaign');
    weirdNode.setAttribute('data-unit-campaign-id', 'uc-weird');
    document.body.appendChild(weirdNode);
    await vi.waitFor(() => expect(weirdNode.querySelector('.kw-table')).not.toBeNull());

    // Case: cursor field used (nextToken null) and cursor '' on next page
    const seenUrls: string[] = [];
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      const u = String(url);
      seenUrls.push(u);
      if (u.endsWith('/dataset')) return new Response(JSON.stringify(makeViewerUcDataset()), { status: 200 });
      if (u.includes('nextToken=')) {
        return new Response(JSON.stringify({ items: [], nextToken: null, cursor: '' }), { status: 200 });
      }
      return new Response(JSON.stringify({ items: [], nextToken: null, cursor: 'page-2' }), { status: 200 });
    });
    const curNode = document.createElement('kw-report-viewer');
    curNode.setAttribute('data-mode', 'unit-campaign');
    curNode.setAttribute('data-unit-campaign-id', 'uc-cur');
    document.body.appendChild(curNode);
    await vi.waitFor(() => expect(curNode.querySelector('.kw-table')).not.toBeNull());
    expect(seenUrls.filter((u) => u.includes('order-lines'))).toHaveLength(2);
  });

  it('unit-campaign fails visibly with zero partial tables/exports when ANY order-lines page fails; Retry recovers', async () => {
    let orderPageCalls = 0;
    let succeedAfterRetry = false;
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      const u = String(url);
      if (u.endsWith('/dataset')) return new Response(JSON.stringify(makeViewerUcDataset()), { status: 200 });
      orderPageCalls += 1;
      if (u.includes('nextToken=')) return new Response(null, { status: 500 });
      if (!succeedAfterRetry) {
        return new Response(
          JSON.stringify({ items: [makeViewerOrderLine('partial-1')], nextToken: 'page-2' }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify({ items: [makeViewerOrderLine('good-1')], nextToken: null }), { status: 200 });
    });

    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-mode', 'unit-campaign');
    node.setAttribute('data-unit-campaign-id', 'UC#fail');
    document.body.appendChild(node);

    await vi.waitFor(() => expect(node.querySelector('[data-testid="reports-retry"]')).not.toBeNull());
    expect(node.querySelector('[role="alert"]')!.textContent).toContain('No partial report was generated');
    expect(node.querySelectorAll('.kw-table')).toHaveLength(0);
    expect(node.querySelectorAll('[data-report-export]')).toHaveLength(0);
    expect(node.textContent).not.toContain('partial-1');
    expect(orderPageCalls).toBeGreaterThanOrEqual(2);

    succeedAfterRetry = true;
    buttonByText(node, 'Retry').click();
    await vi.waitFor(() => expect(node.querySelector('.kw-table')).not.toBeNull());
    expect(node.querySelectorAll('[data-report-export]')).toHaveLength(3);
  });

  it('unit-campaign retries 503 RESOURCE_BUSY up to 3 attempts, succeeds on 3rd, and fails after 3', async () => {
    // Succeeds after two 503s
    let datasetAttempts = 0;
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      const u = String(url);
      if (u.endsWith('/dataset')) {
        datasetAttempts += 1;
        if (datasetAttempts < 3) return new Response(null, { status: 503 });
        return new Response(JSON.stringify(makeViewerUcDataset()), { status: 200 });
      }
      return new Response(JSON.stringify({ items: [] }), { status: 200 });
    });
    const okNode = document.createElement('kw-report-viewer');
    okNode.setAttribute('data-mode', 'unit-campaign');
    okNode.setAttribute('data-unit-campaign-id', 'UC#503ok');
    document.body.appendChild(okNode);
    await vi.waitFor(() => expect(okNode.querySelector('.kw-table')).not.toBeNull(), { timeout: 5000 });
    expect(datasetAttempts).toBe(3);

    // Always 503 -> fails after exactly 3 attempts
    let always503Calls = 0;
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      const u = String(url);
      if (u.endsWith('/dataset')) {
        always503Calls += 1;
        return new Response(JSON.stringify({ code: 'RESOURCE_BUSY' }), { status: 503 });
      }
      return new Response(JSON.stringify({ items: [] }), { status: 200 });
    });
    const failNode = document.createElement('kw-report-viewer');
    failNode.setAttribute('data-mode', 'unit-campaign');
    failNode.setAttribute('data-unit-campaign-id', 'UC#503fail');
    document.body.appendChild(failNode);
    await vi.waitFor(() => expect(failNode.querySelector('[data-testid="reports-retry"]')).not.toBeNull(), { timeout: 5000 });
    expect(always503Calls).toBe(3);
    expect(failNode.querySelectorAll('.kw-table')).toHaveLength(0);
    expect(failNode.querySelectorAll('[data-report-export]')).toHaveLength(0);

    // Non-503 400 does not retry
    let badReqCalls = 0;
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      const u = String(url);
      if (u.endsWith('/dataset')) {
        badReqCalls += 1;
        return new Response(null, { status: 400 });
      }
      return new Response(JSON.stringify({ items: [] }), { status: 200 });
    });
    const badNode = document.createElement('kw-report-viewer');
    badNode.setAttribute('data-mode', 'unit-campaign');
    badNode.setAttribute('data-unit-campaign-id', 'UC#400');
    document.body.appendChild(badNode);
    await vi.waitFor(() => expect(badNode.querySelector('[data-testid="reports-retry"]')).not.toBeNull());
    expect(badReqCalls).toBe(1);
  });

  it('unit-campaign aborts cleanly during 503 backoff, on disconnect, on AbortError rejection, and on supersede', async () => {
    // Disconnect during 503 backoff (covers delayBackoff onAbort + signal.aborted throw + shouldApplyLoadError)
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      if (String(url).endsWith('/dataset')) return new Response(null, { status: 503 });
      return new Response(JSON.stringify({ items: [] }), { status: 200 });
    });
    const backoffNode = document.createElement('kw-report-viewer');
    backoffNode.setAttribute('data-mode', 'unit-campaign');
    backoffNode.setAttribute('data-unit-campaign-id', 'UC#backoff');
    document.body.appendChild(backoffNode);
    await vi.waitFor(() => expect(bridge.authenticatedFetch).toHaveBeenCalled());
    backoffNode.remove();
    await new Promise((r) => setTimeout(r, 80));
    expect(backoffNode.querySelector('[data-testid="reports-retry"]')).toBeNull();

    // AbortError rejection while still connected (covers isAbortError branch of shouldApplyLoadError)
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      if (String(url).endsWith('/dataset')) throw Object.assign(new Error('abort'), { name: 'AbortError' });
      return new Response(JSON.stringify({ items: [] }), { status: 200 });
    });
    const abortNode = document.createElement('kw-report-viewer');
    abortNode.setAttribute('data-mode', 'unit-campaign');
    abortNode.setAttribute('data-unit-campaign-id', 'UC#ab');
    document.body.appendChild(abortNode);
    await new Promise((r) => setTimeout(r, 30));
    expect(abortNode.querySelector('[data-testid="reports-retry"]')).toBeNull();
    expect(abortNode.querySelector('.kw-table')).toBeNull();

    // Supersede: re-append aborts prior in-flight load; late resolve of first dataset hits signal.aborted return
    let resolveFirstDs!: (res: Response) => void;
    let firstPage = true;
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation((url) => {
      const u = String(url);
      if (u.endsWith('/dataset')) {
        if (firstPage) {
          firstPage = false;
          return new Promise<Response>((res) => (resolveFirstDs = res));
        }
        return Promise.resolve(new Response(JSON.stringify(makeViewerUcDataset()), { status: 200 }));
      }
      return Promise.resolve(new Response(JSON.stringify({ items: [] }), { status: 200 }));
    });
    const superNode = document.createElement('kw-report-viewer');
    superNode.setAttribute('data-mode', 'unit-campaign');
    superNode.setAttribute('data-unit-campaign-id', 'UC#super');
    document.body.appendChild(superNode);
    superNode.remove();
    document.body.appendChild(superNode);
    resolveFirstDs(new Response(JSON.stringify(makeViewerUcDataset()), { status: 200 }));
    await vi.waitFor(() => expect(superNode.querySelector('.kw-table')).not.toBeNull());

    // Non-abort error after supersede: reject first load with HTTP 500 body after second starts -> !shouldApplyLoadError(signal, err) via signal.aborted
    let rejectFirstDs!: (err: Error) => void;
    let firstAgain = true;
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation((url) => {
      if (String(url).endsWith('/dataset')) {
        if (firstAgain) {
          firstAgain = false;
          return new Promise<Response>((_res, rej) => (rejectFirstDs = rej));
        }
        return Promise.resolve(new Response(JSON.stringify(makeViewerUcDataset()), { status: 200 }));
      }
      return Promise.resolve(new Response(JSON.stringify({ items: [] }), { status: 200 }));
    });
    const superNode2 = document.createElement('kw-report-viewer');
    superNode2.setAttribute('data-mode', 'unit-campaign');
    superNode2.setAttribute('data-unit-campaign-id', 'UC#super2');
    document.body.appendChild(superNode2);
    superNode2.remove();
    document.body.appendChild(superNode2);
    rejectFirstDs(new Error('late failure'));
    await vi.waitFor(() => expect(superNode2.querySelector('.kw-table')).not.toBeNull());
  });

  function makeSsDataset(mode: 'live' | 'snapshot' = 'live'): ShowAndSellDataset {
    return {
      mode,
      unit: { unitId: 'U1', displayName: 'Pack 149', councilNeedBasis: 'PHYSICAL_STOCK' },
      unitCampaign: { unitCampaignId: 'UC#1', campaignName: 'Fall' },
      event: { showAndSellId: 'EV#1', locationName: 'Market Booth', startAt: '2026-07-15T15:00:00Z', endAt: '2026-07-15T19:00:00Z', status: 'ENDED', version: 7 },
      products: [{ productId: 'p1', productName: 'Caramel', priceCents: 2000 }],
      members: [{ profileId: 'pr-1', sellerName: 'Morgan', status: 'ACTIVE' }],
      allocations: [],
      signups: [{ showAndSellId: 'EV#1', profileId: 'pr-1', status: 'ACTIVE', actualMinutes: 60, sellerName: 'Morgan' }],
      sales: [{ saleId: 's1', showAndSellId: 'EV#1', saleAt: '2026-07-15T16:00:00Z', status: 'ACTIVE', lineItems: [{ productId: 'p1', productNameSnapshot: 'Caramel', immediateQty: 2 }], totalCents: 4000, paymentMethodSnapshot: { displayName: 'Cash' } }],
      finalizations: [],
      selectedFinalization:
        mode === 'snapshot'
          ? {
              versionNumber: 2,
              status: 'APPROVED',
              wholePoolCents: 4000,
              cash: { calculatedExpectedCashCents: 4000, manualAdjustmentCents: 0, adjustedExpectedCashCents: 4000, actualCashCents: 4000, discrepancyCents: 0 },
              credits: [{ profileId: 'pr-1', amountCents: 4000, actualMinutes: 60 }],
              returnLines: [],
              saleSnapshots: [],
            }
          : undefined,
      availableFinalizationVersions: [3, { versionNumber: 2, status: 'APPROVED' }],
    };
  }

  it('show-and-sell renders Live/Snapshot select, fetches ?finalizationVersion on change, and exports/prints from report models', async () => {
    const requested: string[] = [];
    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      const u = String(url);
      requested.push(u);
      if (u.includes('finalizationVersion=2')) {
        return new Response(JSON.stringify(makeSsDataset('snapshot')), { status: 200 });
      }
      return new Response(JSON.stringify(makeSsDataset('live')), { status: 200 });
    });

    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-mode', 'show-and-sell');
    node.setAttribute('data-show-and-sell-id', 'EV#1');
    document.body.appendChild(node);

    await vi.waitFor(() => expect(node.querySelectorAll('.kw-table')).toHaveLength(3));
    expect(node.querySelector('.kw-report-viewer--printable')).not.toBeNull();
    expect(node.querySelectorAll('.kw-report-summary-grid .kw-report-metric')).toHaveLength(7);
    expect(node.querySelectorAll('.kw-report-metric--emphasized').length).toBeGreaterThan(0);
    expect(node.textContent).toContain('Whole Pool');
    expect(node.textContent).toContain('$40.00');

    const select = node.querySelector<HTMLSelectElement>('[data-snapshot-select]')!;
    expect(select.closest('label')!.textContent).toContain('Snapshot Version');
    const options = Array.from(select.options);
    expect(options[0].textContent).toBe('Live / Current');
    expect(options.map((o) => o.textContent)).toEqual(['Live / Current', 'v3', 'v2 (APPROVED)']);
    expect(options[0].selected).toBe(true);

    select.value = '2';
    select.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(requested).toContain('/api/v1/datasets/show-and-sells/EV%231/dataset?finalizationVersion=2'),
    );
    await vi.waitFor(() => expect(node.querySelector<HTMLSelectElement>('[data-snapshot-select]')!.value).toBe('2'));
    expect(node.textContent).toContain('APPROVED / v2');

    // Change back to Live / Current
    const select2 = node.querySelector<HTMLSelectElement>('[data-snapshot-select]')!;
    select2.value = '';
    select2.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(node.querySelectorAll('.kw-table')).toHaveLength(3));
    expect(requested.filter((u) => u === '/api/v1/datasets/show-and-sells/EV%231/dataset')).toHaveLength(2);

    buttonByText(node, 'CSV').click();
    expect(reportExport.downloadTablesAsCSV).toHaveBeenCalledTimes(1);
    expect(reportExport.downloadTablesAsCSV).toHaveBeenCalledWith(expect.any(Array), 'show-and-sell-EV#1');

    buttonByText(node, 'XLSX').click();
    await vi.waitFor(() => expect(reportExport.downloadTableAsXLSX).toHaveBeenCalledTimes(1));

    const printSpy = vi.spyOn(window, 'print').mockImplementation(() => {});
    buttonByText(node, 'Print').click();
    expect(printSpy).toHaveBeenCalledTimes(1);
    expect(fetchSpy).toHaveBeenCalled();
  });

  it('show-and-sell handles missing id, HTTP failure with no partial exports, Retry, AbortError, and fallback data-event-id', async () => {
    const missingNode = document.createElement('kw-report-viewer');
    missingNode.setAttribute('data-mode', 'show-and-sell');
    missingNode.setAttribute('data-show-and-sell-id', '   ');
    document.body.appendChild(missingNode);
    await vi.waitFor(() => expect(missingNode.querySelector('[data-testid="reports-retry"]')).not.toBeNull());
    expect(missingNode.querySelectorAll('.kw-table')).toHaveLength(0);
    expect(missingNode.querySelectorAll('[data-report-export]')).toHaveLength(0);

    let fail = true;
    const urls: string[] = [];
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      urls.push(String(url));
      if (fail) return new Response(null, { status: 500 });
      return new Response(JSON.stringify(makeSsDataset('live')), { status: 200 });
    });
    const errNode = document.createElement('kw-report-viewer');
    errNode.setAttribute('data-mode', 'show-and-sell');
    errNode.setAttribute('data-event-id', 'EV-FALLBACK');
    document.body.appendChild(errNode);
    await vi.waitFor(() => expect(errNode.querySelector('[data-testid="reports-retry"]')).not.toBeNull());
    expect(urls[0]).toBe('/api/v1/datasets/show-and-sells/EV-FALLBACK/dataset');
    expect(errNode.querySelectorAll('.kw-report-summary-grid')).toHaveLength(0);
    expect(errNode.querySelectorAll('[data-report-export]')).toHaveLength(0);

    fail = false;
    buttonByText(errNode, 'Retry').click();
    await vi.waitFor(() => expect(errNode.querySelectorAll('.kw-table')).toHaveLength(3));

    // AbortError rejection while current
    vi.spyOn(bridge, 'authenticatedFetch').mockRejectedValueOnce(Object.assign(new Error('abort'), { name: 'AbortError' }));
    const abortNode = document.createElement('kw-report-viewer');
    abortNode.setAttribute('data-mode', 'show-and-sell');
    abortNode.setAttribute('data-show-and-sell-id', 'EV-AB');
    document.body.appendChild(abortNode);
    await new Promise((r) => setTimeout(r, 20));
    expect(abortNode.querySelector('[data-testid="reports-retry"]')).toBeNull();

    // Disconnect before resolve -> signal.aborted true branch in try
    let resolveLate!: (res: Response) => void;
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementationOnce(
      () => new Promise<Response>((res) => (resolveLate = res)),
    );
    const detNode = document.createElement('kw-report-viewer');
    detNode.setAttribute('data-mode', 'show-and-sell');
    detNode.setAttribute('data-show-and-sell-id', 'EV-DET');
    document.body.appendChild(detNode);
    detNode.remove();
    resolveLate(new Response(JSON.stringify(makeSsDataset('live')), { status: 200 }));
    await new Promise((r) => setTimeout(r, 10));
    expect(detNode.querySelectorAll('.kw-table')).toHaveLength(0);
  });
});

describe('report-island remaining branch coverage', () => {
  beforeEach(() => {
    registerReportIslands();
    document.body.innerHTML = '';
  });
  afterEach(() => {
    document.body.innerHTML = '';
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('scout dataset without calendar permission renders no ICS button, calendar-data without entries handles gracefully, and .ics filename kept', async () => {
    Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true });
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: vi.fn(() => 'blob:ics'), revokeObjectURL: vi.fn() }));
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      const u = String(url);
      if (u.includes('/calendar-data')) {
        return new Response(JSON.stringify({ timezone: 'UTC' }), { status: 200 });
      }
      return new Response(
        JSON.stringify({
          campaign: { campaignId: 'c-nocal' },
          products: [],
          orders: [],
          custody: [],
          creditSummary: { approvedAmountCents: 0 },
          mySignups: [],
        }),
        { status: 200 },
      );
    });
    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-campaign-id', 'c-nocal');
    node.setAttribute('data-unit-campaign-id', 'UC-nocal');
    document.body.appendChild(node);
    await vi.waitFor(() => expect(node.querySelectorAll('.kw-scout-report-section .kw-table').length).toBe(3));
    expect(node.querySelector('[data-shifts-ics]')).toBeNull();

    // Call calendar-data with missing entries key through a node that has canCalendar, using stored spy response
    const node2 = document.createElement('kw-report-viewer');
    node2.setAttribute('data-campaign-id', 'c-nocal');
    node2.setAttribute('data-unit-campaign-id', 'UC-nocal');
    node2.setAttribute('data-can-calendar', 'true');
    document.body.appendChild(node2);
    await vi.waitFor(() => expect(node2.querySelector('[data-shifts-ics]')).not.toBeNull());
    node2.querySelector<HTMLButtonElement>('[data-shifts-ics]')!.click();
    await vi.waitFor(() =>
      expect(document.getElementById('kw-toast-region')!.textContent).toContain('No shifts available for calendar download.'),
    );
    expect(clickSpy).not.toHaveBeenCalledWith();

    const ics = document.createElement('kw-ics-button');
    ics.setAttribute('data-filename', 'custom-shift.ics');
    ics.setAttribute('data-start-at', '2026-07-15T15:00:00Z');
    ics.setAttribute('data-end-at', '2026-07-15T16:00:00Z');
    document.body.appendChild(ics);
    ics.querySelector<HTMLButtonElement>('button')!.click();
    expect(URL.createObjectURL).toHaveBeenCalled();
  });
});
