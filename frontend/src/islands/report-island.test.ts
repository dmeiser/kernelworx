vi.mock('htmx.org', () => ({
  default: { ajax: vi.fn().mockResolvedValue(undefined), config: {} },
}));

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as reportExport from '../lib/reportExport';
import * as bridge from '../shell/htmxBridge';
import {
  buildReportTableElement,
  buildScoutShiftsSection,
  tableSection,
  KwIcsButton,
  KwPrintSheets,
  KwReportViewer,
  type PrintSheetsConfig,
  registerReportIslands,
} from './report-island';
import type {
  ReportTableModel,
  ScoutCampaignDataset,
  ShowAndSellDataset,
  UnitCampaignDataset,
} from '../types/reports';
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
    vi.spyOn(reportExport, 'downloadTablesAsXLSX').mockResolvedValue(undefined);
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
    expect(httpErr.querySelector('[data-testid="reports-retry"]')).toBeNull();

    existingRegion.innerHTML = '';
    vi.spyOn(bridge, 'authenticatedFetch').mockRejectedValueOnce('offline');
    const netErr = document.createElement('kw-report-viewer');
    netErr.setAttribute('data-campaign-id', 'camp-net');
    document.body.appendChild(netErr);
    await vi.waitFor(() =>
      expect(existingRegion.textContent).toContain('An internal error occurred. Please try again.'),
    );
    expect(netErr.querySelector('[data-testid="reports-retry"]')).toBeNull();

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
    expect(capturedDownloads[0]).toBe('show-and-sell-main-market-2026-07-15.ics');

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
    expect(capturedDownloads[2]).toBe('show-and-sell-event-2026-07-15.ics');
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
      rows: [
        ['A', null, 12],
        ['B', undefined, 0],
      ],
      footer: ['Total', undefined, 12],
    };
    const wrap = buildReportTableElement(full, 'Amount');
    expect(wrap.getAttribute('role')).toBe('region');
    expect(wrap.getAttribute('tabindex')).toBe('0');
    expect(wrap.getAttribute('aria-label')).toBe('Accessible Table');
    expect(wrap.querySelectorAll('thead th[scope="col"]')).toHaveLength(3);
    expect(wrap.querySelectorAll('tfoot tr')).toHaveLength(1);
    const tableEl = wrap.querySelector('table')!;
    expect(Array.from(tableEl.children).map((s) => s.tagName)).toEqual(['THEAD', 'TBODY', 'TFOOT']);
    const footerRow = wrap.querySelector('tfoot tr')!;
    expect(footerRow.classList.contains('kw-report-summary-row')).toBe(true);
    const footerCells = footerRow.querySelectorAll('td');
    expect(footerCells[0].classList.contains('kw-report-footer-title')).toBe(true);
    expect(footerCells[1].classList.contains('kw-report-footer-empty')).toBe(true);
    expect(footerCells[2].classList.contains('kw-report-footer-title')).toBe(false);
    expect(footerCells[2].classList.contains('kw-report-footer-empty')).toBe(false);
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
    expect(plainWrap.querySelector('table')!.className).toBe('kw-table kw-table--stack-mobile');
    expect(plainWrap.querySelector('tbody td')!.getAttribute('data-label')).toBe('H');
    expect(firstRowCells[2].getAttribute('data-label')).toBe('Amount');
    expect(wrap.querySelector('tfoot td')!.getAttribute('data-label')).toBe('Name');

    const wideTable: ReportTableModel = {
      id: 'w',
      title: 'Wide Table',
      fileName: 'wide',
      headers: Array.from({ length: 9 }, (_, i) => `Col ${i + 1}`),
      rows: [Array.from({ length: 9 }, (_, i) => i)],
      emptyNote: 'Nothing wide here.',
    };
    const wideWrap = buildReportTableElement(wideTable);
    expect(wideWrap.classList.contains('kw-table-wrap--wide')).toBe(true);
    expect(wideWrap.querySelector('table')!.classList.contains('kw-table--sticky-first')).toBe(true);
    expect(wideWrap.querySelector('table')!.classList.contains('kw-table--stack-mobile')).toBe(true);
    expect(wideWrap.querySelector('td')!.getAttribute('data-label')).toBe('Col 1');

    const wideSec = tableSection(wideTable, '', false);
    expect(wideSec.querySelector('.kw-wide-table-hint')?.textContent).toBe(
      'Scroll horizontally to view all columns',
    );
    const headerBtn = document.createElement('button');
    headerBtn.type = 'button';
    headerBtn.textContent = 'Export Section';
    const sectionWithActions = tableSection(plain, '', false, headerBtn);
    const sectionHeaderRow = sectionWithActions.firstElementChild as HTMLElement;
    expect(sectionHeaderRow.classList.contains('kw-row')).toBe(true);
    expect(sectionHeaderRow.classList.contains('kw-row--between')).toBe(true);
    expect(sectionHeaderRow.querySelector('h6')!.textContent).toBe('Plain');
    expect(sectionHeaderRow.querySelector('button')).toBe(headerBtn);
    const narrowEmptyCustom = tableSection({ ...plain, rows: [], emptyNote: 'Custom empty note' }, '', true);
    expect(narrowEmptyCustom.querySelector('.kw-report-empty-note')!.textContent).toBe('Custom empty note');
    const narrowEmptyDefault = tableSection({ ...plain, rows: [] }, '', true);
    expect(narrowEmptyDefault.querySelector('.kw-report-empty-note')!.textContent).toBe(
      'No entries to display for this section.',
    );
    expect(narrowEmptyDefault.querySelector('.kw-wide-table-hint')).toBeNull();

    const baseReport = {
      summary: [],
      individualSalesTable: plain,
      approvedCreditsTable: plain,
      pendingHoursTable: plain,
      custodyTable: plain,
      csvTables: [],
      xlsxTables: [],
      fileName: 'f',
    };
    const customShifts = buildScoutShiftsSection({
      ...baseReport,
      shiftsTable: { ...plain, title: 'Shifts', emptyNote: 'No Show & Sell shifts signed up yet.' },
      shiftRows: [],
    });
    expect(customShifts.querySelector('.kw-report-empty-note')!.textContent).toBe(
      'No Show & Sell shifts signed up yet.',
    );
    const defaultShifts = buildScoutShiftsSection({
      ...baseReport,
      shiftsTable: { ...plain, title: 'Shifts' },
      shiftRows: [],
    });
    expect(defaultShifts.querySelector('.kw-report-empty-note')!.textContent).toBe(
      'No entries to display for this section.',
    );

    const renderedShifts = buildScoutShiftsSection({
      ...baseReport,
      shiftsTable: { ...plain, title: 'Shifts', headers: ['Event', 'Shift', 'Status', 'Confirmed Min'] },
      shiftRows: [
        { cells: ['Booth', 'Morning', 'Active', 30], icsAttrs: null },
        { cells: ['Booth 2', 'Afternoon', 'Cancelled', 0], icsAttrs: null },
        { cells: ['Booth 3', '', 'Removed', 10], icsAttrs: { 'data-label': 'Download .ics' } },
      ],
    });
    expect(renderedShifts.querySelector('table')!.classList.contains('kw-table--stack-mobile')).toBe(true);
    expect(renderedShifts.querySelector('.kw-status-chip--active')!.textContent).toBe('Active');
    expect(renderedShifts.querySelector('.kw-status-chip--cancelled')!.textContent).toBe('Cancelled');
    expect(renderedShifts.querySelector('.kw-status-chip--default')!.textContent).toBe('Removed');
    const bodyCells = renderedShifts.querySelectorAll('tbody tr')[0]!.querySelectorAll('td');
    expect(Array.from(bodyCells).map((td) => td.getAttribute('data-label'))).toEqual([
      'Event',
      'Shift',
      'Status',
      'Confirmed Min',
      'Calendar',
    ]);
  });

  it('keeps default campaign DOM unchanged even with whitespace unit-campaign-id and handles explicit campaign mode', async () => {
    Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true });
    const fetchSpy = vi
      .spyOn(bridge, 'authenticatedFetch')
      .mockResolvedValue(new Response(JSON.stringify([]), { status: 200 }));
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
        {
          showAndSellId: 'EV1',
          status: 'ACTIVE',
          actualMinutes: 60,
          locationName: 'Market',
          startAt: '2026-07-15T15:00:00Z',
          endAt: '2026-07-15T16:00:00Z',
        },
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
    await vi.waitFor(() => expect(downloads).toHaveLength(1));
    expect(downloads[0]).toBe('show-and-sell-shifts.ics');
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(revokeObjectURL).toHaveBeenCalledTimes(1);
    const icsBlob = (createObjectURL.mock.calls as unknown as Array<[Blob]>)[0]![0];
    const icsText = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.onerror = () => reject(reader.error);
      reader.readAsText(icsBlob);
    });
    const flatIcs = icsText.replace(/\r\n /g, '');
    expect(flatIcs.match(/BEGIN:VEVENT/g)).toHaveLength(2);
    expect(flatIcs).toContain('SUMMARY:Morning Booth');
    expect(flatIcs).toContain('Show & Sell Shift');
    expect(fetchSpy).toHaveBeenCalledWith(
      '/api/v1/datasets/scout-campaigns/camp-uc/calendar-data',
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
    expect(fetchSpy).toHaveBeenCalledWith(
      '/api/v1/datasets/scout-campaigns/camp-uc/dataset?includeOrders=false',
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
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
      if (u.includes('/dataset?')) {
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
    await vi.waitFor(() => expect(node.querySelectorAll('.kw-scout-report-section .kw-report-table-section').length).toBe(4));

    node.querySelector<HTMLButtonElement>('[data-testid="download-scout-csv"]')!.click();
    node.querySelector<HTMLButtonElement>('[data-testid="download-scout-xlsx"]')!.click();
    await vi.waitFor(() => expect(reportExport.downloadTablesAsXLSX).toHaveBeenCalled());

    node.querySelector<HTMLButtonElement>('[data-shifts-ics]')!.click();
    await vi.waitFor(() =>
      expect(document.getElementById('kw-toast-region')!.textContent).toContain(
        'No shifts available for calendar download.',
      ),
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
      if (u.includes('/dataset?')) throw Object.assign(new Error('abort'), { name: 'AbortError' });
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
        { displayName: 'Venmo', qrCodeUrl: 'https://bucket.s3.us-east-1.amazonaws.com/venmo.png' },
        { displayName: 'JpegPay', qrCodeUrl: 'https://bucket.s3.us-east-1.amazonaws.com/pay.jpg' },
        { displayName: 'WebpPay', qrCodeUrl: 'https://bucket.s3.us-east-1.amazonaws.com/pay.webp' },
        { displayName: 'BadMagic', qrCodeUrl: 'https://bucket.s3.us-east-1.amazonaws.com/bad.png' },
        { displayName: 'Missing404', qrCodeUrl: 'https://bucket.s3.us-east-1.amazonaws.com/missing.png' },
        { displayName: 'Offline', qrCodeUrl: 'https://bucket.s3.us-east-1.amazonaws.com/offline.png' },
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
    expect(printWrap.querySelectorAll('thead th[scope="col"]')).toHaveLength(4);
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
        paymentMethods: [{ displayName: 'Venmo', qrCodeUrl: 'https://bucket.s3.us-east-1.amazonaws.com/slow.png' }],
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
          { displayName: 'HeaderBig', qrCodeUrl: 'https://bucket.s3.us-east-1.amazonaws.com/header-big.png' },
          { displayName: 'BodyBig', qrCodeUrl: 'https://bucket.s3.us-east-1.amazonaws.com/body-big.png' },
          { displayName: 'Slow', qrCodeUrl: 'https://bucket.s3.us-east-1.amazonaws.com/slow.png' },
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
    unit: {
      unitId: 'U1',
      displayName: 'Denver Pack',
      councilNeedBasis: basis as 'PHYSICAL_STOCK' | 'AFTER_ASSIGNMENTS',
    },
    unitCampaign: { unitCampaignId: 'UC#1', campaignName: 'Fall 2026' },
    products: [{ productId: 'p1', productName: 'Caramel Corn', priceCents: 2000 }],
    members: [{ profileId: 'pr-1', sellerName: 'Avery', status: 'ACTIVE' }],
    balances: [{ productId: 'p1', kernelPhysicalQty: 20, soldInPossessionQty: 2, councilOnOrderQty: 5 }],
    custody: [{ profileId: 'pr-1', productId: 'p1', withScoutQty: 3 }],
    events: [
      {
        showAndSellId: 'EV1',
        locationName: 'Market',
        startAt: '2026-07-15T15:00:00Z',
        endAt: '2026-07-15T19:00:00Z',
        status: 'ENDED',
      },
    ],
    allocations: [],
    signups: [],
    sales: [
      {
        saleId: 's1',
        showAndSellId: 'EV1',
        saleAt: '2026-07-15T16:00:00Z',
        status: 'ACTIVE',
        lineItems: [],
        totalCents: 5000,
      },
    ],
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
    lineItems: lineItems ?? [
      { productId: 'p1', productName: 'Caramel Corn', quantity: 1, subtotalCents: 2000, fulfilledQuantity: 0 },
    ],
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
    vi.spyOn(reportExport, 'downloadTablesAsXLSX').mockResolvedValue(undefined);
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
    await vi.waitFor(() => expect(node.querySelector('.kw-table')).not.toBeNull());
    expect(urls).toEqual([
      '/api/v1/datasets/unit-campaigns/UC%231/dataset',
      '/api/v1/datasets/unit-campaigns/UC%231/order-lines?limit=100',
      '/api/v1/datasets/unit-campaigns/UC%231/order-lines?limit=100&nextToken=cursor-3',
    ]);
    expect(fetchSpy).toHaveBeenCalledTimes(3);

    // We Owe tab opt-in hidden when no obligations and no weOweEnabled events.
    expect(node.querySelector('[data-testid="unit-report-tab-we-owe"]')).toBeNull();

    // Initial tab: Show & Sell table
    expect(node.querySelector('.kw-table-wrap')!.getAttribute('aria-label')).toBe('Show & Sell');
    expect(node.querySelector('.kw-table')!.textContent).toContain('Market');

    node.querySelector<HTMLButtonElement>('[data-testid="unit-report-tab-seller"]')!.click();
    expect(node.querySelector('.kw-table')!.textContent).toContain('Avery');
    const sellerTab = node.querySelector<HTMLButtonElement>('[data-testid="unit-report-tab-seller"]')!;
    expect(sellerTab.className).toContain('kw-report-subtab--active');
    expect(sellerTab.getAttribute('aria-pressed')).toBe('true');

    node.querySelector<HTMLButtonElement>('[data-testid="unit-report-tab-inventory"]')!.click();
    expect(node.querySelector('.kw-table')!.textContent).toContain('Council Need (Physical Stock)');
    expect(node.querySelectorAll('.kw-table td.kw-font-bold').length).toBeGreaterThan(0);

    // Switch to AFTER_ASSIGNMENTS basis and Inventory emphasis
    node.remove();
    const nodeAfter = document.createElement('kw-report-viewer');
    nodeAfter.setAttribute('data-mode', 'unit-campaign');
    nodeAfter.setAttribute('data-unit-campaign-id', 'UC#after');
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      if (String(url).endsWith('/dataset'))
        return new Response(JSON.stringify(makeViewerUcDataset('AFTER_ASSIGNMENTS')), { status: 200 });
      return new Response(JSON.stringify({ items: [makeViewerOrderLine('o9')] }), { status: 200 });
    });
    document.body.appendChild(nodeAfter);
    await vi.waitFor(() => expect(nodeAfter.querySelector('.kw-table')).not.toBeNull());
    nodeAfter.querySelector<HTMLButtonElement>('[data-testid="unit-report-tab-inventory"]')!.click();
    expect(nodeAfter.textContent).toContain('Council Need (After Assignments)');
    expect(nodeAfter.querySelectorAll('.kw-table td.kw-font-bold').length).toBeGreaterThan(0);

    // Export buttons on active model
    nodeAfter.querySelector<HTMLButtonElement>('[data-testid="download-inventory-csv"]')!.click();
    expect(reportExport.downloadTableAsCSV).toHaveBeenCalledWith(
      expect.objectContaining({ id: 'unit-inventory-council-csv' }),
    );
    nodeAfter.querySelector<HTMLButtonElement>('[data-testid="download-inventory-xlsx"]')!.click();
    await vi.waitFor(() => expect(reportExport.downloadTablesAsXLSX).toHaveBeenCalledTimes(1));
    expect(reportExport.downloadTablesAsXLSX).toHaveBeenCalledWith(
      expect.arrayContaining([expect.objectContaining({ id: 'unit-inventory-council' })]),
      expect.stringContaining('inventory'),
      expect.any(Function),
    );

    vi.mocked(reportExport.downloadTablesAsXLSX).mockRejectedValueOnce(new Error('xlsx fail'));
    nodeAfter.querySelector<HTMLButtonElement>('[data-testid="download-inventory-xlsx"]')!.click();
    await vi.waitFor(() =>
      expect(document.getElementById('kw-toast-region')!.textContent).toContain('Failed to download Excel file.'),
    );

    nodeAfter.querySelector<HTMLButtonElement>('[data-testid="unit-report-tab-show-sell"]')!.click();
    expect(nodeAfter.querySelector('.kw-table-wrap')!.getAttribute('aria-label')).toBe('Show & Sell');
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
    expect(node.textContent).toContain('Unit Campaign');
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
        return new Response(JSON.stringify({ items: [makeViewerOrderLine('partial-1')], nextToken: 'page-2' }), {
          status: 200,
        });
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
    expect(node.querySelector('[data-testid="download-show-sell-csv"]')).toBeNull();
    expect(node.textContent).not.toContain('partial-1');
    expect(orderPageCalls).toBeGreaterThanOrEqual(2);

    succeedAfterRetry = true;
    buttonByText(node, 'Retry').click();
    await vi.waitFor(() => expect(node.querySelector('.kw-table')).not.toBeNull());
    expect(node.querySelector('[data-testid="download-show-sell-csv"]')).not.toBeNull();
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
    await vi.waitFor(() => expect(failNode.querySelector('[data-testid="reports-retry"]')).not.toBeNull(), {
      timeout: 5000,
    });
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
      event: {
        showAndSellId: 'EV#1',
        locationName: 'Market Booth',
        startAt: '2026-07-15T15:00:00Z',
        endAt: '2026-07-15T19:00:00Z',
        status: 'ENDED',
        version: 7,
      },
      products: [{ productId: 'p1', productName: 'Caramel', priceCents: 2000 }],
      members: [{ profileId: 'pr-1', sellerName: 'Morgan', status: 'ACTIVE' }],
      allocations: [],
      signups: [
        { showAndSellId: 'EV#1', profileId: 'pr-1', status: 'ACTIVE', actualMinutes: 60, sellerName: 'Morgan' },
      ],
      sales: [
        {
          saleId: 's1',
          showAndSellId: 'EV#1',
          saleAt: '2026-07-15T16:00:00Z',
          status: 'ACTIVE',
          lineItems: [{ productId: 'p1', productNameSnapshot: 'Caramel', immediateQty: 2 }],
          totalCents: 4000,
          paymentMethodSnapshot: { displayName: 'Cash' },
        },
      ],
      finalizations: [],
      selectedFinalization:
        mode === 'snapshot'
          ? {
              versionNumber: 2,
              status: 'APPROVED',
              wholePoolCents: 4000,
              cash: {
                calculatedExpectedCashCents: 4000,
                manualAdjustmentCents: 0,
                adjustedExpectedCashCents: 4000,
                actualCashCents: 4000,
                discrepancyCents: 0,
              },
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
    expect(options.map((o) => o.textContent)).toEqual(['Live / Current', 'v3', 'v2 (Approved)']);
    expect(options[0].selected).toBe(true);

    select.value = '2';
    select.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(requested).toContain('/api/v1/datasets/show-and-sells/EV%231/dataset?finalizationVersion=2'),
    );
    await vi.waitFor(() => expect(node.querySelector<HTMLSelectElement>('[data-snapshot-select]')!.value).toBe('2'));
    expect(node.textContent).toContain('Approved (Snapshot v2)');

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
    await vi.waitFor(() => expect(reportExport.downloadTablesAsXLSX).toHaveBeenCalledTimes(1));

    const printSpy = vi.spyOn(window, 'print').mockImplementation(() => {});
    buttonByText(node, 'Print').click();
    expect(printSpy).toHaveBeenCalledTimes(1);
    expect(fetchSpy).toHaveBeenCalled();

    // Direct /report/v/2 load forwards data-finalization-version on the first request and populates available versions.
    requested.length = 0;
    const pinnedNode = document.createElement('kw-report-viewer');
    pinnedNode.setAttribute('data-mode', 'show-and-sell');
    pinnedNode.setAttribute('data-show-and-sell-id', 'EV#1');
    pinnedNode.setAttribute('data-finalization-version', '2');
    document.body.appendChild(pinnedNode);
    await vi.waitFor(() =>
      expect(requested).toContain('/api/v1/datasets/show-and-sells/EV%231/dataset?finalizationVersion=2'),
    );
    await vi.waitFor(() =>
      expect(pinnedNode.querySelector<HTMLSelectElement>('[data-snapshot-select]')!.value).toBe('2'),
    );
    expect(pinnedNode.querySelectorAll('[data-snapshot-select] option')).toHaveLength(3);
    pinnedNode.remove();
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
    vi.spyOn(bridge, 'authenticatedFetch').mockRejectedValueOnce(
      Object.assign(new Error('abort'), { name: 'AbortError' }),
    );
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
    await vi.waitFor(() => expect(node.querySelectorAll('.kw-scout-report-section .kw-report-table-section').length).toBe(4));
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
      expect(document.getElementById('kw-toast-region')!.textContent).toContain(
        'No shifts available for calendar download.',
      ),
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

describe('report-island round 2 hardening', () => {
  const origInnerWidth = Object.getOwnPropertyDescriptor(window, 'innerWidth');

  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    registerReportIslands();
    Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true });
    vi.spyOn(reportExport, 'downloadAsCSV').mockImplementation(() => {});
    vi.spyOn(reportExport, 'downloadAsXLSX').mockResolvedValue(undefined);
    vi.spyOn(reportExport, 'downloadTableAsCSV').mockImplementation(() => {});
    vi.spyOn(reportExport, 'downloadTablesAsCSV').mockImplementation(() => {});
    vi.spyOn(reportExport, 'downloadTablesAsXLSX').mockResolvedValue(undefined);
  });

  afterEach(() => {
    if (origInnerWidth) Object.defineProperty(window, 'innerWidth', origInnerWidth);
    document.body.innerHTML = '';
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  function readBlobText(blob: Blob): Promise<string> {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.onerror = () => reject(reader.error);
      reader.readAsText(blob);
    });
  }

  function sampleScoutPayload(creditSummary: unknown) {
    return {
      campaign: { campaignId: 'camp-1', campaignName: 'Fall' },
      products: [{ productId: 'p1', productName: 'Caramel', priceCents: 1000 }],
      orders: [],
      custody: [{ profileId: 'me', productId: 'p1', productName: 'Caramel', withScoutQty: 3 }],
      creditSummary,
      mySignups: [
        {
          showAndSellId: 'EV1',
          slotId: 'slot-1',
          status: 'ACTIVE',
          actualMinutes: 45,
          locationName: 'Park Tent',
          startAt: '2026-07-15T15:00:00Z',
          endAt: '2026-07-15T15:45:00Z',
        },
      ],
    };
  }

  it('renders custody, shifts, and Download Shifts ICS when creditSummary is null and retries scout 503', async () => {
    const createObjectURL = vi.fn(() => 'blob:null-cs-ics');
    const revokeObjectURL = vi.fn();
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL }));
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    let scoutAttempts = 0;
    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      const u = String(url);
      if (u.includes('/orders?')) return new Response('[]', { status: 200 });
      if (u.includes('/dataset?')) {
        scoutAttempts += 1;
        if (scoutAttempts === 1) return new Response('busy', { status: 503 });
        return new Response(JSON.stringify(sampleScoutPayload(null)), { status: 200 });
      }
      return new Response(
        JSON.stringify({
          campaignId: 'camp-1',
          profileId: 'me',
          timezone: 'UTC',
          entries: [
            {
              showAndSellId: 'EV1',
              slotId: 'slot-1',
              summary: 'Morning Shift',
              startAt: '2026-07-15T15:00:00Z',
              endAt: '2026-07-15T16:00:00Z',
              timezone: 'UTC',
            },
          ],
        }),
        { status: 200 },
      );
    });

    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-campaign-id', 'camp-1');
    node.setAttribute('data-unit-campaign-id', 'UC1');
    node.setAttribute('data-can-calendar', 'true');
    document.body.appendChild(node);

    await vi.waitFor(() => expect(node.querySelectorAll('.kw-scout-report-section .kw-report-table-section')).toHaveLength(4));
    expect(scoutAttempts).toBe(2);
    expect(node.textContent).toContain('Caramel');
    expect(node.textContent).toContain('Park Tent');
    const icsBtn = node.querySelector<HTMLButtonElement>('[data-shifts-ics]')!;
    expect(icsBtn.textContent).toContain('Download Shifts (.ics)');

    icsBtn.click();
    await vi.waitFor(() => expect(createObjectURL).toHaveBeenCalledTimes(1));
    const icsText = await readBlobText((createObjectURL.mock.calls as unknown as Array<[Blob]>)[0]![0]);
    expect(icsText.match(/BEGIN:VEVENT/g)).toHaveLength(1);
    expect(icsText).toContain('SUMMARY:Morning Shift');
    expect(clickSpy).toHaveBeenCalledTimes(1);
    expect(fetchSpy.mock.calls.some((call) => String(call[0]).includes('includeOrders=false'))).toBe(true);
  });

  it('aborts superseded scout requests and ignores stale epoch or late scout resolutions', async () => {
    let epoch = 10;
    vi.spyOn(bridge, 'getAuthEpoch').mockImplementation(() => epoch);
    const pending: Array<{ url: string; resolve: (r: Response) => void; signal?: AbortSignal }> = [];
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation((url, init) => {
      const u = String(url);
      if (u.includes('/orders?')) return Promise.resolve(new Response('[]', { status: 200 }));
      return new Promise<Response>((resolve) => {
        pending.push({ url: u, resolve, signal: init?.signal ?? undefined });
      });
    });

    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-campaign-id', 'camp-epoch');
    node.setAttribute('data-unit-campaign-id', 'UC-epoch');
    document.body.appendChild(node);

    await vi.waitFor(() => expect(pending.length).toBeGreaterThanOrEqual(1));
    const firstSignal = pending[0]!.signal!;
    const reload = (node as unknown as { loadScoutDataset(): Promise<void> }).loadScoutDataset();
    const supersedeReload = (node as unknown as { loadScoutDataset(): Promise<void> }).loadScoutDataset();
    expect(firstSignal.aborted).toBe(true);
    expect(pending).toHaveLength(3);

    epoch = 11;
    pending[1]!.resolve(new Response(JSON.stringify(sampleScoutPayload(null)), { status: 200 }));
    pending[2]!.resolve(
      new Response(
        JSON.stringify(
          sampleScoutPayload({
            approvedAmountCents: 100,
            byShowAndSellId: { E9: { amountCents: 100, locationName: 'Epoch Booth' } },
          }),
        ),
        { status: 200 },
      ),
    );
    await Promise.all([reload, supersedeReload]);
    expect(node.textContent).not.toContain('Epoch Booth');

    pending[0]!.resolve(
      new Response(
        JSON.stringify(
          sampleScoutPayload({
            approvedAmountCents: 100,
            byShowAndSellId: { E8: { amountCents: 100, locationName: 'Aborted Booth' } },
          }),
        ),
        { status: 200 },
      ),
    );
    await new Promise((r) => setTimeout(r, 10));
    expect(node.textContent).not.toContain('Aborted Booth');
    expect(node.textContent).not.toContain('Epoch Booth');
  });

  it('stops repeated order nextToken and order-line cursor cycles after each token is seen once', async () => {
    let orderCalls = 0;
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      const u = String(url);
      if (u.includes('/orders?')) {
        orderCalls += 1;
        return new Response(
          JSON.stringify({
            orders: [{ customerName: `Buyer ${orderCalls}`, lineItems: [], totalAmountCents: 100 }],
            nextToken: 'loop-token',
          }),
          { status: 200 },
        );
      }
      return new Response('[]', { status: 200 });
    });
    const orderNode = document.createElement('kw-report-viewer');
    orderNode.setAttribute('data-campaign-id', 'camp-loop');
    document.body.appendChild(orderNode);
    await vi.waitFor(() => expect(orderNode.textContent).toContain('Buyer 2'));
    expect(orderCalls).toBe(2);
    expect(orderNode.textContent).toContain('Buyer 1');
    orderNode.remove();

    let lineCalls = 0;
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      const u = String(url);
      if (u.endsWith('/dataset')) {
        return new Response(
          JSON.stringify({
            unit: { unitId: 'U1', displayName: 'Pack', councilNeedBasis: 'PHYSICAL_STOCK' },
            unitCampaign: { unitCampaignId: 'UC1' },
            products: [],
            members: [],
            balances: [],
            custody: [],
            events: [],
            allocations: [],
            signups: [],
            sales: [],
            weOwe: [],
            finalizations: [],
            creditSummaries: [],
            movements: [],
          }),
          { status: 200 },
        );
      }
      lineCalls += 1;
      return new Response(JSON.stringify({ items: [makeViewerOrderLine(`l${lineCalls}`)], nextToken: 'same-cursor' }), {
        status: 200,
      });
    });
    const ucNode = document.createElement('kw-report-viewer');
    ucNode.setAttribute('data-mode', 'unit-campaign');
    ucNode.setAttribute('data-unit-campaign-id', 'UC-loop');
    document.body.appendChild(ucNode);
    await vi.waitFor(() => expect(ucNode.querySelector('.kw-report-empty-note')).not.toBeNull());
    expect(lineCalls).toBe(2);
  });

  it('retries 503 on orders, renders inline error + Retry on persistent failure, and recovers on Retry', async () => {
    let failOrders = true;
    let orderCalls = 0;
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      if (String(url).includes('/api/v1/datasets/scout-campaigns/')) {
        return new Response(
          JSON.stringify({
            campaign: { campaignId: 'camp-503-orders', profileId: 'p1', campaignName: 'Fall', campaignYear: 2026 },
            products: [],
            orders: [],
            custody: [],
            creditSummary: null,
            mySignups: [],
          }),
          { status: 200 },
        );
      }
      orderCalls += 1;
      if (failOrders) return new Response('busy', { status: 503 });
      return new Response(
        JSON.stringify({ orders: [{ customerName: 'Recovered Buyer', lineItems: [], totalAmountCents: 500 }] }),
        { status: 200 },
      );
    });
    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-campaign-id', 'camp-503-orders');
    node.setAttribute('data-unit-campaign-id', 'UC#retry');
    document.body.appendChild(node);

    await vi.waitFor(() => expect(node.textContent).toContain('Unable to load orders for this campaign.'), {
      timeout: 5000,
    });
    expect(orderCalls).toBe(3);
    expect(node.textContent).not.toContain('No orders found for this campaign.');

    failOrders = false;
    buttonByText(node, 'Retry').click();
    await vi.waitFor(() => expect(node.textContent).toContain('Recovered Buyer'));
    expect(node.textContent).not.toContain('Unable to load orders for this campaign.');
  });

  it('keeps fresh live availableFinalizationVersions and live per-version statuses on cached snapshots', async () => {
    const liveDs = {
      mode: 'live',
      unit: { unitId: 'U1', displayName: 'Pack', councilNeedBasis: 'PHYSICAL_STOCK' },
      unitCampaign: { unitCampaignId: 'UC1', campaignName: 'Fall' },
      event: {
        showAndSellId: 'EV1',
        locationName: 'Booth',
        startAt: '2026-07-15T15:00:00Z',
        endAt: '2026-07-15T19:00:00Z',
        status: 'REOPENED',
        version: 8,
      },
      products: [],
      members: [],
      sales: [],
      signups: [],
      allocations: [],
      finalizations: [],
      availableFinalizationVersions: [
        { versionNumber: 2, status: 'SUSPENDED' },
        { versionNumber: 1, status: 'APPROVED' },
      ],
    };
    const snapshotDs = {
      mode: 'snapshot',
      finalizationVersion: 2,
      unit: liveDs.unit,
      unitCampaign: liveDs.unitCampaign,
      event: { ...liveDs.event, status: 'FINALIZED' },
      products: [],
      members: [],
      selectedFinalization: {
        versionNumber: 2,
        status: 'APPROVED',
        wholePoolCents: 0,
        credits: [],
        returnLines: [],
        saleSnapshots: [],
      },
      availableFinalizationVersions: [{ versionNumber: 2, status: 'APPROVED' }],
    };
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(
      async (url) =>
        new Response(JSON.stringify(String(url).includes('finalizationVersion=2') ? snapshotDs : liveDs), {
          status: 200,
        }),
    );

    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-mode', 'show-and-sell');
    node.setAttribute('data-show-and-sell-id', 'EV1');
    document.body.appendChild(node);

    await vi.waitFor(() =>
      expect(node.querySelectorAll('.kw-report-empty-note').length).toBe(3),
    );
    expect(node.querySelectorAll('.kw-h6').length).toBe(3);
    expect(node.querySelectorAll('.kw-callout--info')).toHaveLength(0);
    const select1 = node.querySelector<HTMLSelectElement>('[data-snapshot-select]')!;
    expect(Array.from(select1.options).map((o) => o.textContent)).toEqual([
      'Live / Current',
      'v2 (Suspended)',
      'v1 (Approved)',
    ]);

    select1.value = '2';
    select1.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(node.querySelector<HTMLSelectElement>('[data-snapshot-select]')!.value).toBe('2'));
    const select2 = node.querySelector<HTMLSelectElement>('[data-snapshot-select]')!;
    expect(Array.from(select2.options).map((o) => o.textContent)).toEqual([
      'Live / Current',
      'v2 (Suspended)',
      'v1 (Approved)',
    ]);
  });

  it('falls back to dataset versions when live list is empty and covers CSV click after disconnect', async () => {
    const emptyLive = {
      mode: 'live',
      unit: { unitId: 'U1', displayName: 'Pack', councilNeedBasis: 'PHYSICAL_STOCK' },
      unitCampaign: { unitCampaignId: 'UC1' },
      event: { showAndSellId: 'EV2', locationName: 'Booth', startAt: 's', endAt: 'e', status: 'ACTIVE' },
      products: [],
      members: [],
      sales: [{ saleId: 's1', saleAt: 't', status: 'ACTIVE', lineItems: [], totalCents: 1000 }],
      signups: [],
      allocations: [],
      finalizations: [],
      availableFinalizationVersions: [],
    };
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      if (String(url).includes('/campaigns/')) {
        return new Response(JSON.stringify([{ customerName: 'Csv Order', lineItems: [], totalAmountCents: 100 }]), {
          status: 200,
        });
      }
      return new Response(JSON.stringify(emptyLive), { status: 200 });
    });

    const ssNode = document.createElement('kw-report-viewer');
    ssNode.setAttribute('data-mode', 'show-and-sell');
    ssNode.setAttribute('data-show-and-sell-id', 'EV2');
    document.body.appendChild(ssNode);
    await vi.waitFor(() => expect(ssNode.querySelectorAll('.kw-report-empty-note')).toHaveLength(2));
    expect(ssNode.querySelectorAll('.kw-table')).toHaveLength(1);
    expect(ssNode.querySelectorAll('[data-snapshot-select] option')).toHaveLength(1);

    const orderNode = document.createElement('kw-report-viewer');
    orderNode.setAttribute('data-campaign-id', 'camp-csv-detach');
    document.body.appendChild(orderNode);
    await vi.waitFor(() => expect(orderNode.textContent).toContain('Csv Order'));
    const csvBtn = buttonByText(orderNode, 'CSV');
    orderNode.remove();
    csvBtn.click();
    expect(reportExport.downloadAsCSV).not.toHaveBeenCalled();
  });

  it('kw:auth-cleared on KwReportViewer aborts all controllers, wipes cached state, and suppresses late writes', async () => {
    const signals: AbortSignal[] = [];
    const pendingResolvers: Array<(r: Response) => void> = [];
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation((_url, init) => {
      if (init?.signal) signals.push(init.signal);
      return new Promise<Response>((resolve) => pendingResolvers.push(resolve));
    });
    const icsErrorSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-campaign-id', 'camp-auth-clear');
    node.setAttribute('data-unit-campaign-id', 'UC-auth-clear');
    document.body.appendChild(node);
    await vi.waitFor(() => expect(pendingResolvers.length).toBeGreaterThanOrEqual(2));

    Object.assign(node, {
      orders: [{ customerName: 'Secret Buyer', lineItems: [] }],
      orderLines: [{ orderId: 'secret-line' }],
      availableVersions: [{ versionNumber: 9, status: 'APPROVED' }],
    });
    const viewer = node as unknown as {
      handleDownloadShiftsIcs(): Promise<void>;
      handleModelXlsx(tables: ReportTableModel[], fileName: string): Promise<void>;
      abortCtrl: AbortController | null;
      scoutAbort: AbortController | null;
      icsAbort: AbortController | null;
      exportAbort: AbortController | null;
    };
    const icsPromise = viewer.handleDownloadShiftsIcs();
    await vi.waitFor(() => expect(signals.length).toBeGreaterThanOrEqual(3));
    expect(viewer.abortCtrl).not.toBeNull();
    expect(viewer.scoutAbort).not.toBeNull();
    expect(viewer.icsAbort).not.toBeNull();

    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));

    expect(viewer.abortCtrl).toBeNull();
    expect(viewer.scoutAbort).toBeNull();
    expect(viewer.icsAbort).toBeNull();
    expect(viewer.exportAbort).toBeNull();
    expect(node.innerHTML).toBe('');
    expect(signals.every((s) => s.aborted)).toBe(true);
    expect(Object.assign(node, {}) && (node as unknown as Record<string, unknown>).orders).toEqual([]);
    expect((node as unknown as Record<string, unknown>).orderLines).toEqual([]);
    expect((node as unknown as Record<string, unknown>).availableVersions).toEqual([]);

    for (const resolve of pendingResolvers) {
      resolve(new Response(JSON.stringify(sampleScoutPayload(null)), { status: 200 }));
    }
    await Promise.all([icsPromise]);
    await new Promise((r) => setTimeout(r, 20));
    expect(node.innerHTML).toBe('');
    expect(readToastText()).not.toContain('Failed to generate calendar invite');

    node.remove();
    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
    expect(icsErrorSpy).not.toHaveBeenCalled();
  });

  it('resets orderLines, orders, ordersError, and availableVersions on connectedCallback', async () => {
    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValue(new Response('[]', { status: 200 }));
    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-campaign-id', 'camp-reset');
    Object.assign(node, {
      orderLines: [{ orderId: 'stale' }],
      orders: [{ customerName: 'Stale', lineItems: [] }],
      ordersError: true,
      availableVersions: [7],
    });
    document.body.appendChild(node);
    await vi.waitFor(() => expect(node.textContent).toContain('No orders found for this campaign.'));
    const internal = node as unknown as Record<string, unknown>;
    expect(internal.orderLines).toEqual([]);
    expect(internal.orders).toEqual([]);
    expect(internal.ordersError).toBe(false);
    expect(internal.availableVersions).toEqual([]);
  });

  it('guards export toasts on epoch change and AbortError, ICS failures after disconnect, and epoch-stale order loads', async () => {
    let epoch = 20;
    const epochSpy = vi.spyOn(bridge, 'getAuthEpoch').mockImplementation(() => epoch);
    const rejectDownload = vi.fn();
    let captureShouldWrite!: (() => boolean) | undefined;
    vi.mocked(reportExport.downloadAsXLSX).mockImplementationOnce(
      (_orders, _cid, shouldWrite) =>
        new Promise((_, rej) => {
          captureShouldWrite = shouldWrite;
          rejectDownload.mockImplementation(rej);
        }),
    );
    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValue(
      new Response(JSON.stringify([{ customerName: 'A', lineItems: [], totalAmountCents: 1 }]), { status: 200 }),
    );

    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-campaign-id', 'camp-export-guard');
    document.body.appendChild(node);
    await vi.waitFor(() => {
      buttonByText(node, 'XLSX');
    });

    buttonByText(node, 'XLSX').click();
    epoch = 21;
    expect(captureShouldWrite?.()).toBe(false);
    rejectDownload(new Error('late export error'));
    await new Promise((r) => setTimeout(r, 10));
    expect(readToastText()).not.toContain('Failed to download Excel file');
    expect((node as unknown as { exportAbort: AbortController | null }).exportAbort).toBeNull();

    vi.mocked(reportExport.downloadAsXLSX).mockRejectedValueOnce(
      Object.assign(new Error('abort'), { name: 'AbortError' }),
    );
    buttonByText(node, 'XLSX').click();
    await new Promise((r) => setTimeout(r, 10));
    expect(readToastText()).not.toContain('Failed to download Excel file');

    let captureModelShouldWrite!: (() => boolean) | undefined;
    vi.mocked(reportExport.downloadTablesAsXLSX).mockImplementationOnce((_tables, _name, shouldWrite) => {
      captureModelShouldWrite = shouldWrite;
      return Promise.reject(new Error('model boom'));
    });
    const ucTables: ReportTableModel[] = [];
    const handleModel = (
      node as unknown as { handleModelXlsx(t: ReportTableModel[], f: string): Promise<void> }
    ).handleModelXlsx(ucTables, 'f');
    expect(captureModelShouldWrite?.()).toBe(true);
    epoch = 22;
    expect(captureModelShouldWrite?.()).toBe(false);
    await handleModel;
    expect(readToastText()).not.toContain('Failed to download Excel file');
    expect((node as unknown as { exportAbort: AbortController | null }).exportAbort).toBeNull();
    epochSpy.mockRestore();

    const deferredOrders = createDeferred<Response>();
    let resolveCalendar!: (r: Response) => void;
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation((url) => {
      const u = String(url);
      if (u.includes('/orders?')) return deferredOrders.promise;
      return new Promise<Response>((res) => (resolveCalendar = res));
    });
    const calNode = document.createElement('kw-report-viewer');
    calNode.setAttribute('data-campaign-id', 'camp-cal-disc');
    document.body.appendChild(calNode);
    const calViewer = calNode as unknown as { handleDownloadShiftsIcs(): Promise<void> };
    const calPromise = calViewer.handleDownloadShiftsIcs();
    calNode.remove();
    resolveCalendar(new Response('bad', { status: 502 }));
    deferredOrders.resolve(
      new Response(JSON.stringify([{ customerName: 'Late Order', lineItems: [], totalAmountCents: 1 }]), {
        status: 200,
      }),
    );
    await calPromise;
    await new Promise((r) => setTimeout(r, 10));
    expect(calNode.textContent).not.toContain('Late Order');
    expect(readToastText()).not.toContain('Failed to generate calendar invite');

    vi.spyOn(bridge, 'authenticatedFetch').mockRejectedValue(Object.assign(new Error('abort'), { name: 'AbortError' }));
    const abortCalNode = document.createElement('kw-report-viewer');
    abortCalNode.setAttribute('data-campaign-id', 'camp-cal-abort');
    document.body.appendChild(abortCalNode);
    const abortCalViewer = abortCalNode as unknown as { handleDownloadShiftsIcs(): Promise<void> };
    await abortCalViewer.handleDownloadShiftsIcs();
    expect(readToastText()).not.toContain('Failed to generate calendar invite');
  });

  it('handles overlapping ICS downloads so superseded downloads do not null newer controllers', async () => {
    let icsCall = 0;
    const signals: AbortSignal[] = [];
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation((url, init) => {
      if (String(url).includes('/orders?')) {
        return Promise.resolve(new Response('[]', { status: 200 }));
      }
      icsCall += 1;
      const thisCall = icsCall;
      if (init?.signal) signals.push(init.signal);
      if (thisCall === 1) {
        return new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () =>
            reject(Object.assign(new Error('abort'), { name: 'AbortError' })),
          );
        });
      }
      return Promise.resolve(
        new Response(
          JSON.stringify({
            profileId: 'me',
            timezone: 'UTC',
            entries: [{ showAndSellId: 'e2', startAt: '2026-07-15T15:00:00Z', endAt: '2026-07-15T16:00:00Z' }],
          }),
          { status: 200 },
        ),
      );
    });
    vi.stubGlobal(
      'URL',
      Object.assign(URL, { createObjectURL: vi.fn(() => 'blob:overlap'), revokeObjectURL: vi.fn() }),
    );
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-campaign-id', 'camp-overlap-ics');
    document.body.appendChild(node);
    const viewer = node as unknown as { handleDownloadShiftsIcs(): Promise<void>; icsAbort: AbortController | null };

    const p1 = viewer.handleDownloadShiftsIcs();
    const p2 = viewer.handleDownloadShiftsIcs();
    await Promise.all([p1, p2]);
    expect(signals[0]!.aborted).toBe(true);
    expect(viewer.icsAbort).toBeNull();
    expect(URL.createObjectURL).toHaveBeenCalledTimes(1);
  });

  it('kw:auth-cleared on KwPrintSheets aborts QR fetches, clears DOM, and wipes cachedConfig', async () => {
    let qrSignal: AbortSignal | undefined;
    vi.spyOn(globalThis, 'fetch').mockImplementation((_url, init) => {
      qrSignal = init?.signal ?? undefined;
      return new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener('abort', () =>
          reject(Object.assign(new Error('abort'), { name: 'AbortError' })),
        );
      });
    });
    const config = {
      locationName: 'Sensitive Booth',
      dateRange: 'July 15',
      products: [],
      paymentMethods: [{ displayName: 'Venmo', qrCodeUrl: 'https://bucket.s3.us-east-1.amazonaws.com/qr.png' }],
    };
    const sheet = document.createElement('kw-print-sheets');
    sheet.setAttribute('data-config', JSON.stringify(config));
    document.body.appendChild(sheet);
    await vi.waitFor(() => expect(qrSignal).toBeDefined());

    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
    expect(qrSignal!.aborted).toBe(true);
    expect(sheet.innerHTML).toBe('');
    expect(sheet.hasAttribute('data-qr-ready')).toBe(false);

    sheet.remove();
    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));

    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), { status: 200 }),
    );
    const sheet2 = document.createElement('kw-print-sheets');
    sheet2.setAttribute('data-config', JSON.stringify({ ...config, paymentMethods: [{ displayName: 'Cash' }] }));
    document.body.appendChild(sheet2);
    await vi.waitFor(() => expect(sheet2.getAttribute('data-qr-ready')).toBe('true'));

    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
    expect(sheet2.innerHTML).toBe('');
    sheet2.removeAttribute('data-config');
    sheet2.remove();
    document.body.appendChild(sheet2);
    expect(sheet2.textContent).toContain('Unable to load print sheet configuration.');
    expect(sheet2.textContent).not.toContain('Sensitive Booth');
  });

  it('covers disconnected populateQrSlot early guard for methods without QR urls', async () => {
    const sheet = document.createElement('kw-print-sheets');
    const slot = document.createElement('div');
    const caller = sheet as unknown as {
      populateQrSlot(
        method: { displayName: string },
        container: HTMLDivElement,
        signal: AbortSignal,
        startEpoch: number,
      ): Promise<void>;
    };
    await caller.populateQrSlot({ displayName: 'Cash' }, slot, new AbortController().signal, getAuthEpochValue());
    expect(slot.innerHTML).toBe('');
  });

  function getAuthEpochValue(): number {
    return bridge.getAuthEpoch();
  }

  function readToastText(): string {
    return document.getElementById('kw-toast-region')?.textContent ?? '';
  }
});

describe('kw-print-sheets 2-tab Printable Sheets parity', () => {
  const pngBuffer = (): ArrayBuffer =>
    new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]).buffer;

  beforeEach(() => {
    document.body.innerHTML = '';
    registerReportIslands();
  });

  afterEach(() => {
    document.body.innerHTML = '';
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  function mountPrint(config: PrintSheetsConfig): KwPrintSheets {
    const sheet = document.createElement('kw-print-sheets') as KwPrintSheets;
    sheet.setAttribute('data-config', JSON.stringify(config));
    document.body.appendChild(sheet);
    return sheet;
  }

  it('renders 2 tabs with role=tablist, clean hidden toggling, and zero inline styles', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(pngBuffer(), { status: 200 }));
    const sheet = mountPrint({
      locationName: 'Booth One',
      dateRange: 'July 15',
      products: [{ productName: 'Choc', priceCents: 2000, allocatedQty: 5 }],
      paymentMethods: [{ displayName: 'Venmo', qrCodeUrl: 'https://bucket.s3.us-east-1.amazonaws.com/v.png' }],
      unitTimezone: 'America/Denver',
    });
    const tablist = sheet.querySelector('[role="tablist"]')!;
    expect(tablist).not.toBeNull();
    const tabs = Array.from(sheet.querySelectorAll<HTMLButtonElement>('[role="tab"]'));
    expect(tabs.map((t) => t.textContent)).toEqual(['Sales Sheet', 'Payment Help Sheet']);
    const salesPanel = sheet.querySelector<HTMLDivElement>('[data-print-panel="sales"]')!;
    const payPanel = sheet.querySelector<HTMLDivElement>('[data-print-panel="payment"]')!;
    expect(salesPanel.getAttribute('role')).toBe('tabpanel');
    expect(payPanel.getAttribute('role')).toBe('tabpanel');
    expect(salesPanel.hidden).toBe(false);
    expect(payPanel.hidden).toBe(true);
    expect(tabs[0].getAttribute('aria-selected')).toBe('true');
    expect(tabs[1].getAttribute('aria-selected')).toBe('false');

    tabs[1].click();
    expect(salesPanel.hidden).toBe(true);
    expect(payPanel.hidden).toBe(false);
    expect(tabs[0].getAttribute('aria-selected')).toBe('false');
    expect(tabs[1].getAttribute('aria-selected')).toBe('true');
    expect(tabs[1].classList.contains('kw-tab--active')).toBe(true);
    expect(tabs[0].classList.contains('kw-tab--active')).toBe(false);

    tabs[0].click();
    expect(salesPanel.hidden).toBe(false);
    expect(payPanel.hidden).toBe(true);

    await vi.waitFor(() => expect(sheet.getAttribute('data-qr-ready')).toBe('true'));
    sheet.remove();
    document.body.appendChild(sheet);
    expect(sheet.querySelector<HTMLDivElement>('[data-print-panel="payment"]')!.hidden).toBe(true);
    await vi.waitFor(() => expect(sheet.getAttribute('data-qr-ready')).toBe('true'));
    expect(sheet.querySelectorAll('[style]')).toHaveLength(0);
    expect(sheet.innerHTML).not.toContain('style=');
  });

  it('renders Sales Sheet catalog price/tally table plus active recorded sales and running Total', async () => {
    const sheet = mountPrint({
      locationName: 'Booth Two',
      dateRange: 'July 15',
      products: [{ productName: 'Choc', priceCents: 2000 }],
      paymentMethods: [],
      activeSales: [
        { saleAt: '2026-07-15T16:00:00Z', buyerName: 'Sam', paymentDisplayName: 'Cash', otherDetails: 'Two twenties', itemsSummary: '1 Choc', totalCents: 2500 },
        { saleAt: '2026-07-15T16:05:00Z', buyerName: '   ', paymentDisplayName: 'Venmo', itemsSummary: '2 Choc', totalCents: 4000 },
        { saleAt: '2026-07-15T16:10:00Z', paymentDisplayName: 'Check', itemsSummary: '1 Choc', totalCents: 1500 },
      ],
    });
    const salesTable = sheet.querySelector('[aria-label="Active recorded sales table"]')!;
    expect(salesTable.textContent).toContain('Sam');
    expect(salesTable.textContent).toContain('Two twenties');
    expect(salesTable.textContent).toContain('Check');
    expect(salesTable.textContent).toContain('$25.00');
    expect(sheet.querySelectorAll('[data-print-sales-total]')).toHaveLength(1);
    expect(sheet.querySelector('[data-print-sales-total]')!.textContent).toBe('Total: $80.00');
    const rows = salesTable.querySelectorAll('tbody tr');
    expect(rows[1].textContent).toContain('Walk-up');
    expect(rows[2].textContent).toContain('Walk-up');
    expect(sheet.querySelector('[data-print-panel="sales"]')!.textContent).toContain('Price & Tally Sheet');

    const emptySales = mountPrint({ locationName: 'Zero', dateRange: 'July 15', products: [], paymentMethods: [] });
    expect(emptySales.querySelector('[data-print-sales-total]')!.textContent).toBe('Total: $0.00');
  });

  it('renders all active payment methods including built-ins cleanly and Generated in unitTimezone', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(pngBuffer(), { status: 200 }));
    const sheet = mountPrint({
      locationName: 'Booth Three',
      dateRange: 'July 15',
      unitTimezone: 'America/Denver',
      products: [],
      paymentMethods: [
        { displayName: 'Cash' },
        { displayName: 'Venmo', qrCodeUrl: 'https://bucket.s3.us-east-1.amazonaws.com/v.png' },
        { displayName: 'InactiveCustom', isActive: false },
        { displayName: 'NoQrCustom' },
      ],
    });
    await vi.waitFor(() => expect(sheet.getAttribute('data-qr-ready')).toBe('true'));
    const cards = Array.from(sheet.querySelectorAll('.kw-print-qr-card'));
    const names = cards.map((c) => c.querySelector('h4')!.textContent);
    expect(names).toEqual(['Cash', 'Check', 'Other', 'Venmo', 'NoQrCustom']);
    expect(sheet.querySelector('[data-print-panel="payment"]')!.textContent).toContain('Payment Help Sheet');
    for (const name of ['Cash', 'Check', 'Other']) {
      const card = cards.find((c) => c.querySelector('h4')!.textContent === name)!;
      expect(card.querySelector('.kw-print-qr-slot')!.textContent).toBe('');
    }
    expect(cards.find((c) => c.querySelector('h4')!.textContent === 'NoQrCustom')!.textContent).toContain('No QR code');
    expect(sheet.querySelectorAll('img.kw-print-qr-img')).toHaveLength(1);
    const ts = sheet.querySelector('[data-print-timestamp]')!;
    expect(ts.textContent).toMatch(/^Generated \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} (MDT|MST|EDT|EST)$/);
    expect(sheet.querySelector('[data-print-panel="payment"]')!.contains(ts)).toBe(true);

    const noTz = mountPrint({ locationName: 'NoTz', dateRange: 'July 15', products: [], paymentMethods: [] });
    await vi.waitFor(() => expect(noTz.getAttribute('data-qr-ready')).toBe('true'));
    expect(noTz.querySelector('[data-print-timestamp]')!.textContent).toMatch(/^Generated \d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/);

    const badTz = mountPrint({ locationName: 'BadTz', dateRange: 'July 15', unitTimezone: 'Bad/Zone', products: [], paymentMethods: [] });
    await vi.waitFor(() => expect(badTz.getAttribute('data-qr-ready')).toBe('true'));
    expect(badTz.querySelector('[data-print-timestamp]')!.textContent).toMatch(/^Generated \d{4}-\d{2}-\d{2}T/);
  });
});

describe('Phase 10 report island modes', () => {
  const origInnerWidth = Object.getOwnPropertyDescriptor(window, 'innerWidth');

  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    registerReportIslands();
    Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true });
    vi.spyOn(reportExport, 'downloadTableAsCSV').mockImplementation(() => {});
    vi.spyOn(reportExport, 'downloadTablesAsCSV').mockImplementation(() => {});
    vi.spyOn(reportExport, 'downloadTablesAsXLSX').mockResolvedValue(undefined);
  });

  afterEach(() => {
    if (origInnerWidth) Object.defineProperty(window, 'innerWidth', origInnerWidth);
    document.body.innerHTML = '';
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  function testIdBtn(root: Element, testId: string): HTMLButtonElement {
    return root.querySelector<HTMLButtonElement>(`[data-testid="${testId}"]`)!;
  }

  function tableHeaders(wrap: Element): string[] {
    return Array.from(wrap.querySelectorAll('thead th')).map((th) => th.textContent ?? '');
  }

  function blobTextAt(spy: ReturnType<typeof vi.fn>, idx: number): Promise<string> {
    const blob = spy.mock.calls[idx][0] as Blob;
    return new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.onerror = () => reject(reader.error);
      reader.readAsText(blob);
    });
  }

  function makeRichUnitDs(): UnitCampaignDataset {
    const base = makeViewerUcDataset('PHYSICAL_STOCK');
    return {
      ...base,
      unit: { ...base.unit, timezone: 'America/Denver' },
      unitCampaign: { unitCampaignId: 'UC#rich', campaignName: 'Fall 2026', campaignYear: 2026 },
      custody: [{ profileId: 'pr-1', productId: 'p1', withScoutQty: 3, campaignId: 'C1' }],
      weOwe: [
        {
          weOweId: 'wo-1',
          showAndSellId: 'EV1',
          productId: 'p1',
          buyerName: 'Pat',
          buyerPhone: '3035550999',
          buyerEmail: 'pat@secret.example',
          originalQty: 3,
          fulfilledQty: 1,
          cancelledQty: 0,
          remainingQty: 2,
          reservedQty: 0,
          status: 'OPEN',
          unitPriceCentsSnapshot: 2000,
        },
        {
          weOweId: 'wo-2',
          showAndSellId: 'EV1',
          productId: 'p1',
          buyerName: 'Lee',
          originalQty: 2,
          fulfilledQty: 2,
          cancelledQty: 0,
          remainingQty: 0,
          reservedQty: 0,
          status: 'CLOSED',
          closeReason: 'Delivered later',
          unitPriceCentsSnapshot: 2000,
        },
      ],
    };
  }

  it('unit-campaign renders 4 complete tabs, exact columns/sheets, PII-free We Owe, and Refresh state retention', async () => {
    let currentDs = makeRichUnitDs();
    let datasetFetches = 0;
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      if (String(url).endsWith('/dataset')) {
        datasetFetches += 1;
        return new Response(JSON.stringify(currentDs), { status: 200 });
      }
      return new Response(
        JSON.stringify({ orderLines: [makeViewerOrderLine('o1'), makeViewerOrderLine('o2')] }),
        { status: 200 },
      );
    });

    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-mode', 'unit-campaign');
    node.setAttribute('data-unit-campaign-id', 'UC#rich');
    document.body.appendChild(node);

    await vi.waitFor(() => expect(node.querySelector('[data-testid="report-generated-at"]')).not.toBeNull());
    expect(node.querySelector('h5.kw-h5')!.textContent).toBe('Fall 2026');
    expect(node.querySelector('[data-testid="report-generated-at"]')!.textContent).toMatch(/^Generated at: .+/);
    expect(testIdBtn(node, 'report-refresh-btn').textContent).toBe('Refresh');
    expect(node.querySelector('.kw-report-empty-note')).toBeNull();

    // Tab 1 Show & Sell
    expect(testIdBtn(node, 'unit-report-tab-show-sell').getAttribute('aria-pressed')).toBe('true');
    const chipsText = node.querySelector('.kw-report-chips')!.textContent ?? '';
    expect(chipsText).toContain('Approved Pool');
    expect(chipsText).toContain('Recorded Sales');
    expect(chipsText).toContain('Confirmed Minutes');
    const ssWrap = node.querySelector('.kw-table-wrap')!;
    expect(ssWrap.classList.contains('kw-table-wrap--wide')).toBe(true);
    expect(ssWrap.querySelector('table')!.classList.contains('kw-table--sticky-first')).toBe(true);
    expect(node.querySelector('.kw-wide-table-hint')?.textContent).toBe(
      'Scroll horizontally to view all columns',
    );
    expect(tableHeaders(ssWrap)).toEqual([
      'Location',
      'Status',
      'Sale Count',
      'Pool',
      'Expected Cash',
      'Actual Cash',
      'Discrepancy',
      'Confirmed Min',
      'Payment Methods',
    ]);
    expect(ssWrap.textContent).toContain('Ended');
    testIdBtn(node, 'download-show-sell-csv').click();
    expect(reportExport.downloadTableAsCSV).toHaveBeenLastCalledWith(
      expect.objectContaining({ headers: expect.any(Array) }),
    );
    const ssCsvArg = vi.mocked(reportExport.downloadTableAsCSV).mock.lastCall![0];
    expect(ssCsvArg.headers).toHaveLength(13);
    testIdBtn(node, 'download-show-sell-xlsx').click();
    await vi.waitFor(() => expect(reportExport.downloadTablesAsXLSX).toHaveBeenCalledTimes(1));
    const ssXlsxTables = vi.mocked(reportExport.downloadTablesAsXLSX).mock.calls[0][0];
    expect(ssXlsxTables.map((t) => t.sheetName)).toEqual(['Show & Sell Summary', 'Event Totals']);

    // Tab 2 Seller Report
    testIdBtn(node, 'unit-report-tab-seller').click();
    const sellerSections = node.querySelectorAll('.kw-report-table-section');
    expect(sellerSections).toHaveLength(2);
    expect(sellerSections[0].querySelector('h6')!.textContent).toBe('Seller summaries');
    expect(sellerSections[1].querySelector('h6')!.textContent).toBe('Order details');
    const orderDetailsHeaderRow = sellerSections[1].querySelector('.kw-row.kw-row--between') as HTMLElement;
    expect(orderDetailsHeaderRow.querySelector('h6')!.textContent).toBe('Order details');
    expect(orderDetailsHeaderRow.querySelector('[data-testid="download-order-details-csv"]')).toBe(
      testIdBtn(node, 'download-order-details-csv'),
    );
    expect(node.querySelectorAll('.kw-report-toolbar')).toHaveLength(1);
    expect(tableHeaders(sellerSections[0])).toHaveLength(6);
    expect(testIdBtn(node, 'download-seller-xlsx').textContent).toBe('Download Seller & Orders XLSX');
    expect(tableHeaders(sellerSections[1])).toEqual([
      'Order',
      'Order Date',
      'Seller',
      'Product',
      'Qty',
      'Fulfilled Qty',
      'Unit Price',
      'Subtotal',
    ]);
    testIdBtn(node, 'download-seller-csv').click();
    const sellerCsvArg = vi.mocked(reportExport.downloadTableAsCSV).mock.lastCall![0];
    expect(sellerCsvArg.headers).toHaveLength(8);
    expect(sellerCsvArg.headers).toContain('Campaign');
    expect(sellerCsvArg.headers).toContain('Product Quantities');
    testIdBtn(node, 'download-order-details-csv').click();
    expect(vi.mocked(reportExport.downloadTableAsCSV).mock.lastCall![0].id).toBe('unit-order-details');
    testIdBtn(node, 'download-seller-xlsx').click();
    await vi.waitFor(() => expect(reportExport.downloadTablesAsXLSX).toHaveBeenCalledTimes(2));
    const sellerXlsxTables = vi.mocked(reportExport.downloadTablesAsXLSX).mock.calls[1][0];
    expect(sellerXlsxTables.map((t) => t.sheetName)).toEqual([
      'Seller Summary',
      'Order Details',
      'Seller Totals',
    ]);

    // Tab 3 Inventory & Council Needs
    testIdBtn(node, 'unit-report-tab-inventory').click();
    expect(node.querySelector('[data-testid="council-need-basis-chip"]')!.textContent).toBe(
      'Primary Basis: Physical Stock',
    );
    const invSections = node.querySelectorAll('.kw-report-table-section');
    expect(invSections).toHaveLength(2);
    expect(tableHeaders(invSections[0])).toHaveLength(14);
    expect(tableHeaders(invSections[1])).toEqual(['Scout', 'Campaign', 'Product', 'In Custody']);
    testIdBtn(node, 'download-inventory-csv').click();
    expect(vi.mocked(reportExport.downloadTableAsCSV).mock.lastCall![0].headers).toHaveLength(18);
    testIdBtn(node, 'download-inventory-xlsx').click();
    await vi.waitFor(() => expect(reportExport.downloadTablesAsXLSX).toHaveBeenCalledTimes(3));
    const invXlsxTables = vi.mocked(reportExport.downloadTablesAsXLSX).mock.calls[2][0];
    expect(invXlsxTables.map((t) => t.sheetName)).toEqual(['Inventory & Council', 'Scout Custody']);

    // Tab 4 We Owe
    testIdBtn(node, 'unit-report-tab-we-owe').click();
    const filter = node.querySelector<HTMLSelectElement>('[data-testid="we-owe-status-filter"]')!;
    expect(filter).not.toBeNull();
    const weOweTable = node.querySelector('.kw-table')!;
    expect(tableHeaders(node.querySelector('.kw-table-wrap')!)).toEqual([
      'Event',
      'Buyer',
      'Product',
      'Original',
      'Fulfilled',
      'Remaining',
      'Reserved',
      'Uncovered',
      'Status',
      'Total',
    ]);
    expect(weOweTable.textContent).not.toContain('3035550999');
    expect(weOweTable.textContent).not.toContain('pat@secret.example');

    filter.value = 'Closed';
    filter.dispatchEvent(new Event('change', { bubbles: true }));
    const filterAfter = node.querySelector<HTMLSelectElement>('[data-testid="we-owe-status-filter"]')!;
    expect(filterAfter.value).toBe('Closed');
    expect(node.querySelectorAll('.kw-table tbody tr')).toHaveLength(1);
    expect(node.querySelector('.kw-report-chips')!.textContent).toContain('Total Value');
    testIdBtn(node, 'download-we-owe-csv').click();
    const weOweCsvArg = vi.mocked(reportExport.downloadTableAsCSV).mock.lastCall![0];
    expect(weOweCsvArg.headers).toHaveLength(12);
    testIdBtn(node, 'download-we-owe-xlsx').click();
    await vi.waitFor(() => expect(reportExport.downloadTablesAsXLSX).toHaveBeenCalledTimes(4));
    const weOweXlsxTables = vi.mocked(reportExport.downloadTablesAsXLSX).mock.calls[3][0];
    expect(weOweXlsxTables.map((t) => t.sheetName)).toEqual(['We-Owe Obligations', 'We-Owe Totals']);

    // Refresh preserves activeTab and weOweStatusFilter.
    testIdBtn(node, 'report-refresh-btn').click();
    await vi.waitFor(() => expect(datasetFetches).toBe(2));
    await vi.waitFor(() =>
      expect(testIdBtn(node, 'unit-report-tab-we-owe').getAttribute('aria-pressed')).toBe('true'),
    );
    expect(node.querySelector<HTMLSelectElement>('[data-testid="we-owe-status-filter"]')!.value).toBe('Closed');

    // When We Owe becomes unavailable on refresh while active, fall back to Show & Sell tab.
    currentDs = { ...makeRichUnitDs(), weOwe: [] };
    testIdBtn(node, 'report-refresh-btn').click();
    await vi.waitFor(() => expect(datasetFetches).toBe(3));
    await vi.waitFor(() =>
      expect(testIdBtn(node, 'unit-report-tab-show-sell').getAttribute('aria-pressed')).toBe('true'),
    );
    expect(node.querySelector('[data-testid="unit-report-tab-we-owe"]')).toBeNull();
    expect(node.querySelectorAll('.kw-callout--info')).toHaveLength(0);
  });

  it('unit-campaign renders quiet empty notes in every tab and We Owe opt-in via weOweEnabled alone', async () => {
    const ds = makeRichUnitDs();
    ds.weOwe = [];
    ds.custody = [];
    ds.products = [];
    ds.members = [];
    ds.balances = [];
    ds.allocations = [];
    ds.events = [{ ...ds.events[0], weOweEnabled: true }];
    ds.sales = [];
    ds.finalizations = [];
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      if (String(url).endsWith('/dataset')) return new Response(JSON.stringify(ds), { status: 200 });
      return new Response(JSON.stringify({ orderLines: [] }), { status: 200 });
    });
    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-mode', 'unit-campaign');
    node.setAttribute('data-unit-campaign-id', 'UC-empty');
    document.body.appendChild(node);

    await vi.waitFor(() => expect(node.querySelector('[data-testid="unit-report-tab-we-owe"]')).not.toBeNull());
    for (const testId of [
      'unit-report-tab-show-sell',
      'unit-report-tab-seller',
      'unit-report-tab-inventory',
      'unit-report-tab-we-owe',
    ]) {
      testIdBtn(node, testId).click();
      const sections = Array.from(node.querySelectorAll('.kw-report-table-section'));
      expect(sections.length).toBeGreaterThan(0);
      for (const sec of sections) {
        expect(sec.querySelector('h6.kw-h6')).not.toBeNull();
        const expectEmptyNote = testId !== 'unit-report-tab-show-sell';
        if (expectEmptyNote) {
          expect(sec.querySelector('p.kw-report-empty-note')).not.toBeNull();
          expect(sec.querySelector('table')).toBeNull();
        }
      }
      expect(node.querySelectorAll('.kw-callout--info')).toHaveLength(0);
      expect(node.querySelectorAll('[role="alert"]')).toHaveLength(0);
    }
    testIdBtn(node, 'download-we-owe-csv').click();
    expect(reportExport.downloadTableAsCSV).toHaveBeenCalled();
  });

  function makeScoutIslandDs(): ScoutCampaignDataset {
    return {
      campaign: {
        campaignId: 'c-scout',
        campaignName: 'Spring Sale',
        campaignYear: 2027,
        profileId: 'prof-1',
        unitCampaignId: 'UC#9',
        unitDisplayName: 'Pack 77',
        timezone: 'America/Denver',
      },
      products: [{ productId: 'p1', productName: 'Caramel Corn', priceCents: 1000 }],
      orders: [
        {
          orderId: 'o1',
          orderDate: '2026-08-01T12:00:00Z',
          customerName: 'SECRET_BUYER',
          lineItems: [
            { productId: 'p1', productName: 'Caramel Corn', quantity: 2, pricePerUnitCents: 1000, subtotalCents: 2000 },
          ],
          totalAmountCents: 2000,
        },
      ],
      custody: [{ profileId: 'prof-1', productId: 'p1', withScoutQty: 5 }],
      creditSummary: {
        approvedAmountCents: 3000,
        byShowAndSellId: {
          'ev-1': { amountCents: 3000, actualMinutes: 60 },
        },
      },
      mySignups: [
        {
          showAndSellId: 'ev-1',
          slotId: 'slot-1',
          profileId: 'prof-1',
          status: 'ACTIVE',
          actualMinutes: 45,
          eventStatus: 'ENDED',
          locationName: 'Storefront',
          startAt: '2026-08-02T15:00:00Z',
          endAt: '2026-08-02T16:30:00Z',
          slotLabel: 'Shift 1',
        },
      ],
    };
  }

  it('scout-report mode fetches PII-free dataset, renders 5 sections with enriched ICS buttons, and exports 5 sheets', async () => {
    const createObjectURL = vi.fn().mockReturnValue('blob:scout-ics');
    const revokeObjectURL = vi.fn();
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL }));
    const downloads: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      downloads.push(this.getAttribute('download') ?? '');
    });
    const urls: string[] = [];
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      urls.push(String(url));
      return new Response(JSON.stringify(makeScoutIslandDs()), { status: 200 });
    });

    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-mode', 'scout-report');
    node.setAttribute('data-campaign-id', 'c-scout');
    document.body.appendChild(node);

    await vi.waitFor(() => expect(node.querySelector('[data-testid="scout-report-generated-at"]')).not.toBeNull());
    expect(urls[0]).toBe('/api/v1/datasets/scout-campaigns/c-scout/dataset');
    expect(node.querySelector('h5.kw-h5')!.textContent).toBe('Spring Sale 2027');
    expect(node.querySelector('[data-testid="scout-report-generated-at"]')!.textContent).toMatch(/^Generated at: /);
    const chipsText = node.querySelector('.kw-report-chips')!.textContent ?? '';
    expect(chipsText).toContain('Individual Sales');
    expect(chipsText).toContain('Approved Show & Sell Credits');
    expect(chipsText).toContain('Combined Total');
    expect(node.textContent).not.toContain('SECRET_BUYER');

    const headings = Array.from(node.querySelectorAll('h6.kw-h6')).map((h) => h.textContent);
    expect(headings).toEqual([
      'Individual Sales Summary',
      'Approved Show & Sell Credits',
      'Pending Show & Sell Hours',
      'Scout Custody',
      'My Show & Sell Shifts',
    ]);
    expect(node.querySelectorAll('table')).toHaveLength(5);
    expect(node.querySelectorAll('.kw-report-empty-note')).toHaveLength(0);

    const icsHost = node.querySelector('kw-ics-button')!;
    expect(icsHost.getAttribute('data-label')).toBe('Download .ics');
    expect(icsHost.getAttribute('data-unit-name')).toBe('Pack 77');
    expect(icsHost.getAttribute('data-campaign-name')).toBe('Spring Sale');
    expect(icsHost.getAttribute('data-slot-label')).toBe('Shift 1');
    expect(icsHost.querySelector('button')!.textContent).toContain('Download .ics');

    icsHost.querySelector<HTMLButtonElement>('button')!.click();
    expect(downloads).toEqual(['show-and-sell-storefront-2026-08-02.ics']);
    const icsText = (await blobTextAt(createObjectURL, 0)).replace(/\r\n /g, '');
    expect(icsText).toContain('METHOD:PUBLISH');
    expect(icsText).toContain('Unit: Pack 77\\nCampaign: Spring Sale\\nSlot:');

    testIdBtn(node, 'download-scout-csv').click();
    expect(reportExport.downloadTablesAsCSV).toHaveBeenCalledTimes(1);
    expect(vi.mocked(reportExport.downloadTablesAsCSV).mock.calls[0][0]).toHaveLength(5);

    testIdBtn(node, 'download-scout-xlsx').click();
    await vi.waitFor(() => expect(reportExport.downloadTablesAsXLSX).toHaveBeenCalledTimes(1));
    const xlsxTables = vi.mocked(reportExport.downloadTablesAsXLSX).mock.calls[0][0];
    expect(xlsxTables.map((t) => t.sheetName)).toEqual([
      'Individual Sales',
      'Approved Credits',
      'Pending Hours',
      'Scout Custody',
      'Show & Sell Shifts',
    ]);

    // Refresh re-fetches and renders again.
    testIdBtn(node, 'scout-report-refresh-btn').click();
    await vi.waitFor(() => expect(urls.length).toBe(2));
    await vi.waitFor(() => expect(node.querySelectorAll('kw-ics-button')).toHaveLength(1));
  });

  it('scout-report mode renders quiet unjoined note and quiet empty notes beneath all 5 headings', async () => {
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async () =>
      new Response(
        JSON.stringify({
          campaign: { campaignId: 'c-unjoined', unitCampaignId: null, timezone: 'UTC' },
          products: [],
          orders: [],
          custody: [],
          creditSummary: null,
          mySignups: [],
        }),
        { status: 200 },
      ),
    );
    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-mode', 'scout-report');
    node.setAttribute('data-campaign-id', 'c-unjoined');
    document.body.appendChild(node);

    await vi.waitFor(() => expect(node.querySelectorAll('.kw-report-empty-note').length).toBe(6));
    expect(node.querySelector('h5.kw-h5')!.textContent).toBe('Scout Campaign');
    const headings = Array.from(node.querySelectorAll('h6.kw-h6')).map((h) => h.textContent);
    expect(headings).toHaveLength(5);
    const sections = Array.from(node.querySelectorAll('.kw-report-table-section'));
    expect(sections).toHaveLength(5);
    for (const sec of sections) {
      expect(sec.querySelector('p.kw-report-empty-note')).not.toBeNull();
      expect(sec.querySelector('table')).toBeNull();
    }
    expect(node.querySelectorAll('.kw-callout--info')).toHaveLength(0);
    expect(node.querySelectorAll('[role="alert"]')).toHaveLength(0);
    testIdBtn(node, 'download-scout-csv').click();
    expect(reportExport.downloadTablesAsCSV).toHaveBeenCalledTimes(1);
  });

  it('scout-report mode handles failure + Retry, AbortError, and superseded loads cleanly', async () => {
    let failFirst = true;
    let fetchCount = 0;
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async () => {
      fetchCount += 1;
      if (failFirst) return new Response('bad', { status: 500 });
      return new Response(JSON.stringify(makeScoutIslandDs()), { status: 200 });
    });
    const errNode = document.createElement('kw-report-viewer');
    errNode.setAttribute('data-mode', 'scout-report');
    errNode.setAttribute('data-campaign-id', 'c-err');
    document.body.appendChild(errNode);

    await vi.waitFor(() => expect(errNode.querySelector('[data-testid="reports-retry"]')).not.toBeNull());
    expect(errNode.textContent).toContain('Unable to load Scout report data.');
    failFirst = false;
    buttonByText(errNode, 'Retry').click();
    await vi.waitFor(() => expect(errNode.querySelector('[data-testid="scout-report-generated-at"]')).not.toBeNull());
    expect(fetchCount).toBeGreaterThanOrEqual(2);

    // AbortError rejection while still current: shouldApplyLoadError false, stays without error banner.
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async () => {
      throw Object.assign(new Error('abort'), { name: 'AbortError' });
    });
    const abNode = document.createElement('kw-report-viewer');
    abNode.setAttribute('data-mode', 'scout-report');
    abNode.setAttribute('data-campaign-id', 'c-abort');
    document.body.appendChild(abNode);
    await new Promise((r) => setTimeout(r, 30));
    expect(abNode.querySelector('[data-testid="reports-retry"]')).toBeNull();
    abNode.remove();

    // Superseded late resolve and late reject after re-append.
    let resolveFirst!: (res: Response) => void;
    let firstCall = true;
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(() => {
      if (firstCall) {
        firstCall = false;
        return new Promise<Response>((res) => {
          resolveFirst = res;
        });
      }
      return Promise.resolve(new Response(JSON.stringify(makeScoutIslandDs()), { status: 200 }));
    });
    const supNode = document.createElement('kw-report-viewer');
    supNode.setAttribute('data-mode', 'scout-report');
    supNode.setAttribute('data-campaign-id', 'c-sup');
    document.body.appendChild(supNode);
    supNode.remove();
    document.body.appendChild(supNode);
    resolveFirst(new Response(JSON.stringify(makeScoutIslandDs()), { status: 200 }));
    await vi.waitFor(() => expect(supNode.querySelector('[data-testid="scout-report-generated-at"]')).not.toBeNull());

    let rejectFirst!: (err: Error) => void;
    let firstRej = true;
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(() => {
      if (firstRej) {
        firstRej = false;
        return new Promise<Response>((_res, rej) => {
          rejectFirst = rej;
        });
      }
      return Promise.resolve(new Response(JSON.stringify(makeScoutIslandDs()), { status: 200 }));
    });
    const supNode2 = document.createElement('kw-report-viewer');
    supNode2.setAttribute('data-mode', 'scout-report');
    supNode2.setAttribute('data-campaign-id', 'c-sup2');
    document.body.appendChild(supNode2);
    supNode2.remove();
    document.body.appendChild(supNode2);
    rejectFirst(new Error('late failure'));
    await vi.waitFor(() => expect(supNode2.querySelector('[data-testid="scout-report-generated-at"]')).not.toBeNull());
  });

  it('kw-ics-button reads enriched attrs, location-name fallback, explicit description, and generated filename', async () => {
    const createObjectURL = vi.fn().mockReturnValue('blob:ics');
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() }));
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    const host = document.createElement('kw-ics-button');
    host.setAttribute('data-location-name', 'Corner Shop');
    host.setAttribute('data-start-at', '2026-09-10T15:00:00Z');
    host.setAttribute('data-end-at', '2026-09-10T16:00:00Z');
    host.setAttribute('data-timezone', 'America/Denver');
    host.setAttribute('data-unit-name', 'Unit Z');
    host.setAttribute('data-campaign-name', 'Camp Z');
    host.setAttribute('data-slot-window', '9:00-10:00');
    host.setAttribute('data-label', 'Download .ics');
    document.body.appendChild(host);
    host.querySelector<HTMLButtonElement>('button')!.click();
    const text1 = (await blobTextAt(createObjectURL, 0)).replace(/\r\n /g, '');
    expect(text1).toContain('DESCRIPTION:Unit: Unit Z\\nCampaign: Camp Z\\nSlot: 9:00-10:00');
    expect(text1).toContain('LOCATION:Corner Shop');

    const host2 = document.createElement('kw-ics-button');
    host2.setAttribute('data-location', 'Explicit Loc');
    host2.setAttribute('data-location-name', 'Other Loc');
    host2.setAttribute('data-description', 'Explicit description');
    host2.setAttribute('data-unit-name', 'Should not override');
    host2.setAttribute('data-start-at', '2026-09-10T15:00:00Z');
    host2.setAttribute('data-end-at', '2026-09-10T16:00:00Z');
    document.body.appendChild(host2);
    host2.querySelector<HTMLButtonElement>('button')!.click();
    const text2 = (await blobTextAt(createObjectURL, 1)).replace(/\r\n /g, '');
    expect(text2).toContain('DESCRIPTION:Explicit description');
    expect(text2).toContain('LOCATION:Explicit Loc');
  });

  it('campaign shifts ICS download enriches unitDisplayName, campaignName, and slotLabel with entry/response fallbacks', async () => {
    const createObjectURL = vi.fn().mockReturnValue('blob:multi-ics');
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() }));
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    const scoutDs = {
      campaign: { campaignId: 'c-enrich' },
      products: [],
      orders: [],
      custody: [],
      creditSummary: null,
      mySignups: [],
    };
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      const u = String(url);
      if (u.includes('/calendar-data')) {
        return new Response(
          JSON.stringify({
            campaignId: 'c-enrich',
            profileId: 'prof-1',
            sellerName: 'Avery',
            unitId: 'u1',
            unitCampaignId: 'UC1',
            timezone: 'America/Denver',
            unitDisplayName: 'Root Unit',
            campaignName: 'Root Campaign',
            entries: [
              {
                showAndSellId: 'ev1',
                slotId: 's1',
                startAt: '2026-07-15T15:00:00Z',
                endAt: '2026-07-15T16:00:00Z',
                locationName: 'Loc 1',
                unitDisplayName: 'Entry Unit',
                campaignName: 'Entry Campaign',
                slotLabel: 'Slot One',
              },
              {
                showAndSellId: 'ev2',
                slotId: 's2',
                startAt: '2026-07-16T15:00:00Z',
                endAt: '2026-07-16T16:00:00Z',
                locationName: 'Loc 2',
              },
            ],
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify(scoutDs), { status: 200 });
    });

    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-campaign-id', 'c-enrich');
    node.setAttribute('data-unit-campaign-id', 'UC1');
    node.setAttribute('data-can-calendar', 'true');
    document.body.appendChild(node);
    await vi.waitFor(() => expect(node.querySelector('[data-shifts-ics]')).not.toBeNull());
    node.querySelector<HTMLButtonElement>('[data-shifts-ics]')!.click();
    await vi.waitFor(() => expect(createObjectURL).toHaveBeenCalledTimes(1));
    const flat = (await blobTextAt(createObjectURL, 0)).replace(/\r\n /g, '');
    expect(flat).toContain('Unit: Entry Unit\\nCampaign: Entry Campaign');
    expect(flat).toContain('Unit: Root Unit\\nCampaign: Root Campaign');
  });

  it('scout-report mode renders "-" instead of kw-ics-button for cancelled or unscheduled shifts', async () => {
    const ds = makeScoutIslandDs();
    ds.mySignups.push(
      {
        showAndSellId: 'ev-cancelled',
        slotId: 'slot-c',
        profileId: 'prof-1',
        status: 'ACTIVE',
        actualMinutes: 0,
        eventStatus: 'CANCELLED',
        locationName: 'Cancelled Booth',
        startAt: '2026-08-03T15:00:00Z',
        endAt: '2026-08-03T16:30:00Z',
      },
      {
        showAndSellId: 'ev-unscheduled',
        slotId: 'slot-u',
        profileId: 'prof-1',
        status: 'ACTIVE',
        actualMinutes: 0,
        locationName: 'Unscheduled Booth',
      },
    );
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(
      async () => new Response(JSON.stringify(ds), { status: 200 }),
    );
    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-mode', 'scout-report');
    node.setAttribute('data-campaign-id', 'c-scout');
    document.body.appendChild(node);

    await vi.waitFor(() => expect(node.querySelector('[data-testid="scout-report-generated-at"]')).not.toBeNull());
    const shiftSection = node.querySelectorAll('section.kw-report-table-section')[4];
    const rows = Array.from(shiftSection.querySelectorAll('tbody tr'));
    expect(rows).toHaveLength(3);
    expect(rows[0].querySelectorAll('kw-ics-button')).toHaveLength(1);
    expect(rows[1].querySelectorAll('kw-ics-button')).toHaveLength(0);
    expect(rows[1].querySelectorAll('td')[4].textContent).toBe('-');
    expect(rows[2].querySelectorAll('kw-ics-button')).toHaveLength(0);
    expect(rows[2].querySelectorAll('td')[4].textContent).toBe('-');
  });
});

describe('Phase-Polish-FE report island behaviors', () => {
  beforeEach(() => {
    registerReportIslands();
  });

  afterEach(() => {
    Object.defineProperty(window, 'innerWidth', { value: 1024, configurable: true });
    document.body.innerHTML = '';
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('expands joined campaign orders by default on mobile without warning and stacks All Orders cells', async () => {
    Object.defineProperty(window, 'innerWidth', { value: 390, configurable: true });
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      const u = String(url);
      if (u.includes('/orders')) {
        return new Response(
          JSON.stringify({
            orders: [
              {
                orderId: 'o1',
                customerName: 'Joined Buyer',
                customerPhone: '3035550100',
                totalAmountCents: 1500,
                lineItems: [{ productId: 'p1', productName: 'Caramel', quantity: 1, pricePerUnitCents: 1500 }],
              },
            ],
          }),
          { status: 200 },
        );
      }
      return new Response(
        JSON.stringify({
          campaign: { campaignId: 'camp-j', unitCampaignId: 'UC-1' },
          products: [],
          orders: [],
          custody: [],
          creditSummary: null,
          mySignups: [],
        }),
        { status: 200 },
      );
    });

    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-mode', 'campaign');
    node.setAttribute('data-campaign-id', 'camp-j');
    node.setAttribute('data-unit-campaign-id', 'UC-1');
    document.body.appendChild(node);

    await vi.waitFor(() => expect(node.textContent).toContain('Joined Buyer'));
    expect(node.querySelector('.kw-reports-mobile-note')).toBeNull();
    expect(node.textContent).not.toContain('please use a larger screen');
    expect(node.textContent).toContain('Hide Order Table');
    const table = node.querySelector('table.kw-table--stack-mobile')!;
    expect(table).not.toBeNull();
    const labels = Array.from(table.querySelectorAll('tbody td')).map((td) => td.getAttribute('data-label'));
    expect(labels).toEqual(['Name', 'Order Date', 'Phone', 'Caramel', 'Total']);

    Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true });
    const unjoined = document.createElement('kw-report-viewer');
    unjoined.setAttribute('data-mode', 'campaign');
    unjoined.setAttribute('data-campaign-id', 'camp-u');
    document.body.appendChild(unjoined);
    await vi.waitFor(() => expect(unjoined.querySelector('table.kw-table--compact')).not.toBeNull());
    expect(unjoined.querySelector('table.kw-table--compact')!.classList.contains('kw-table--stack-mobile')).toBe(false);
    expect(unjoined.querySelector('tbody td')!.hasAttribute('data-label')).toBe(false);
  });

  it('auto-selects the approved snapshot for finalized live datasets and leaves live when none is approved', async () => {
    const finalizedBase = {
      mode: 'live',
      unit: { unitId: 'U1', displayName: 'Pack', councilNeedBasis: 'PHYSICAL_STOCK' },
      unitCampaign: { unitCampaignId: 'UC1', campaignName: 'Fall' },
      event: {
        showAndSellId: 'EVF',
        locationName: 'Final Booth',
        startAt: '2026-07-15T15:00:00Z',
        endAt: '2026-07-15T19:00:00Z',
        status: 'FINALIZED',
        version: 9,
      },
      products: [],
      members: [],
      sales: [],
      signups: [],
      allocations: [],
      finalizations: [
        { versionNumber: 1, status: 'APPROVED', wholePoolCents: 0, showAndSellId: 'EVF', credits: [], returnLines: [] },
      ],
      availableFinalizationVersions: [
        3,
        { versionNumber: 2, status: 'SUSPENDED' },
        { versionNumber: 1, status: 'APPROVED' },
      ],
    };
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      const u = String(url);
      const ds = u.includes('EV-NONE')
        ? { ...finalizedBase, event: { ...finalizedBase.event, showAndSellId: 'EV-NONE' }, availableFinalizationVersions: [{ versionNumber: 2, status: 'SUSPENDED' }] }
        : finalizedBase;
      return new Response(JSON.stringify(ds), { status: 200 });
    });

    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-mode', 'show-and-sell');
    node.setAttribute('data-show-and-sell-id', 'EVF');
    document.body.appendChild(node);

    await vi.waitFor(() => expect(node.querySelectorAll('.kw-report-metric')).toHaveLength(7));
    const select = node.querySelector<HTMLSelectElement>('[data-snapshot-select]')!;
    expect(Array.from(select.options).map((o) => o.textContent)).toEqual([
      'Live / Current',
      'v3',
      'v2 (Suspended)',
      'v1 (Approved)',
    ]);
    expect(select.value).toBe('1');
    expect(node.textContent).toContain('Finalized (Snapshot v1)');
    expect(bridge.authenticatedFetch).toHaveBeenCalledWith(
      '/api/v1/datasets/show-and-sells/EVF/dataset',
      expect.any(Object),
    );

    const noneNode = document.createElement('kw-report-viewer');
    noneNode.setAttribute('data-mode', 'show-and-sell');
    noneNode.setAttribute('data-show-and-sell-id', 'EV-NONE');
    document.body.appendChild(noneNode);
    await vi.waitFor(() => expect(noneNode.querySelectorAll('.kw-report-metric')).toHaveLength(7));
    expect(noneNode.querySelector<HTMLSelectElement>('[data-snapshot-select]')!.value).toBe('');
  });
});

describe('Phase-Polish-R3 joined campaign report polish', () => {
  const origInnerWidth = Object.getOwnPropertyDescriptor(window, 'innerWidth');

  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    registerReportIslands();
    Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true });
    vi.spyOn(reportExport, 'downloadAsCSV').mockImplementation(() => {});
    vi.spyOn(reportExport, 'downloadAsXLSX').mockResolvedValue(undefined);
    vi.spyOn(reportExport, 'downloadTablesAsCSV').mockImplementation(() => {});
    vi.spyOn(reportExport, 'downloadTablesAsXLSX').mockResolvedValue(undefined);
  });

  afterEach(() => {
    if (origInnerWidth) Object.defineProperty(window, 'innerWidth', origInnerWidth);
    document.body.innerHTML = '';
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('consolidates joined exports into the top card and keeps All Orders toggle inside its card header', async () => {
    const ordersDeferred = createDeferred<Response>();
    const scoutDeferred = createDeferred<Response>();
    const scoutDs = {
      campaign: { campaignId: 'camp-p', campaignName: 'Fall', timezone: 'America/Denver' },
      products: [{ productId: 'p1', productName: 'Caramel' }],
      orders: [],
      custody: [{ profileId: 'me', productId: 'p1', productName: 'Caramel', withScoutQty: 2 }],
      creditSummary: { approvedAmountCents: 2500 },
      mySignups: [
        {
          showAndSellId: 'EV1',
          status: 'ACTIVE',
          actualMinutes: 60,
          locationName: 'Market',
          startAt: '2026-07-15T15:00:00Z',
          endAt: '2026-07-15T16:00:00Z',
        },
      ],
    };
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      const u = String(url);
      if (u.includes('/orders?')) return ordersDeferred.promise;
      if (u.includes('includeOrders=false')) return scoutDeferred.promise;
      return new Response(JSON.stringify({ timezone: 'UTC', entries: [] }), { status: 200 });
    });

    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-mode', 'campaign');
    node.setAttribute('data-campaign-id', 'camp-p');
    node.setAttribute('data-unit-campaign-id', 'UC-P');
    node.setAttribute('data-can-calendar', 'true');
    document.body.appendChild(node);

    // Initial loading state: format note and collapsed data placeholders render inside cards.
    const exportsCard = node.querySelector('.kw-reports-exports-card') as HTMLElement;
    expect(exportsCard).not.toBeNull();
    expect(exportsCard.querySelector('h6')!.textContent).toBe('Reports & Exports');
    expect(exportsCard.querySelector('.kw-reports-format-note')!.textContent).toBeTruthy();
    expect(exportsCard.querySelector('[data-testid="download-scout-csv"]')).toBeNull();
    expect(node.textContent).not.toContain('About Reports');

    const ordersCard = node.querySelector('.kw-reports-joined-orders-card') as HTMLElement;
    const initialHeaderActions = ordersCard.querySelector('.kw-reports-table-header-actions')!;
    expect(buttonByText(initialHeaderActions as Element, 'Hide Order Table')).toBeTruthy();
    expect(initialHeaderActions.querySelector('button')).not.toBeNull();

    ordersDeferred.resolve(
      new Response(
        JSON.stringify({
          orders: [
            {
              orderId: 'ord-1',
              customerName: 'Pat Buyer',
              customerPhone: '3035550101',
              orderDate: '2026-12-31',
              totalAmountCents: 1500,
              lineItems: [{ productId: 'p1', productName: 'Caramel', quantity: 1 }],
            },
          ],
        }),
        { status: 200 },
      ),
    );
    scoutDeferred.resolve(new Response(JSON.stringify(scoutDs), { status: 200 }));

    await vi.waitFor(() =>
      expect(
        node.querySelector('.kw-reports-exports-card [data-testid="download-scout-csv"]'),
      ).not.toBeNull(),
    );
    const loadedExportsCard = node.querySelector('.kw-reports-exports-card') as HTMLElement;
    expect(loadedExportsCard.textContent).toContain('Show & Sell, Custody & Shifts');
    expect(loadedExportsCard.querySelector('.kw-report-chips')).not.toBeNull();
    expect(loadedExportsCard.querySelector('[data-testid="download-scout-xlsx"]')).not.toBeNull();
    expect(loadedExportsCard.querySelector('[data-shifts-ics]')).not.toBeNull();

    // Exactly one combined export toolbar, inside the top card; none inside the scout tables section below.
    expect(node.querySelectorAll('[data-testid="download-scout-csv"]')).toHaveLength(1);
    expect(node.querySelectorAll('[data-shifts-ics]')).toHaveLength(1);
    const scoutSection = node.querySelector('.kw-scout-report-section') as HTMLElement;
    expect(scoutSection.querySelector('[data-testid="download-scout-csv"]')).toBeNull();
    const scoutHeadings = Array.from(scoutSection.querySelectorAll('h6.kw-h6')).map((h) => h.textContent);
    expect(scoutHeadings).toEqual([
      'Approved Show & Sell Credits',
      'Pending Show & Sell Hours',
      'Scout Custody',
      'My Show & Sell Shifts',
    ]);

    // All Orders header keeps All Orders, toggle, and CSV/XLSX together inside the card.
    await vi.waitFor(() =>
      expect(node.querySelector('.kw-reports-joined-orders-card')!.textContent).toContain('Pat Buyer'),
    );
    const loadedOrdersCard = node.querySelector('.kw-reports-joined-orders-card') as HTMLElement;
    const headerActions = loadedOrdersCard.querySelector('.kw-reports-table-header')!
      .querySelector('.kw-reports-table-header-actions') as HTMLElement;
    expect(loadedOrdersCard.querySelector('h6')!.textContent).toBe('All Orders');
    expect(buttonByText(headerActions, 'Hide Order Table')).toBeTruthy();
    expect(buttonByText(headerActions, 'CSV')).toBeTruthy();
    expect(buttonByText(headerActions, 'XLSX')).toBeTruthy();
    expect(loadedOrdersCard.querySelector('table')).not.toBeNull();

    buttonByText(headerActions, 'Hide Order Table').click();
    const collapsedCard = node.querySelector('.kw-reports-joined-orders-card') as HTMLElement;
    expect(collapsedCard.querySelector('table')).toBeNull();
    expect(collapsedCard.textContent).toContain('All Orders');
    const collapsedActions = collapsedCard.querySelector('.kw-reports-table-header-actions') as HTMLElement;
    expect(buttonByText(collapsedActions, 'Show Order Table')).toBeTruthy();
    expect(buttonByText(collapsedActions, 'CSV')).toBeTruthy();
    expect(buttonByText(collapsedActions, 'XLSX')).toBeTruthy();

    buttonByText(collapsedActions, 'Show Order Table').click();
    expect((node.querySelector('.kw-reports-joined-orders-card') as HTMLElement).querySelector('table')).not.toBeNull();
  });

  it('omits stacked Phone/Address columns when all rows lack them and keeps unjoined columns unchanged', async () => {
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      if (String(url).includes('/orders?')) {
        return new Response(
          JSON.stringify({
            orders: [
              {
                orderId: 'oa2',
                customerName: 'Alpha',
                customerPhone: '   ',
                orderDate: '2026-12-31',
                customerAddress: {},
                totalAmountCents: 1000,
                lineItems: [{ productId: 'p1', productName: 'Caramel', quantity: 1 }],
              },
              {
                orderId: 'oa1',
                customerName: 'Alpha',
                customerPhone: '',
                orderDate: '2026-12-31',
                customerAddress: { city: '' },
                totalAmountCents: 1500,
                lineItems: [{ productId: 'p1', productName: 'Caramel', quantity: 1 }],
              },
            ],
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify({ campaign: { campaignId: 'camp-min' }, products: [], custody: [], creditSummary: null, mySignups: [] }), { status: 200 });
    });

    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-campaign-id', 'camp-min');
    node.setAttribute('data-unit-campaign-id', 'UC-MIN');
    document.body.appendChild(node);

    await vi.waitFor(() => expect(node.querySelectorAll('table.kw-table--stack-mobile tbody tr').length).toBeGreaterThan(0));
    const table = node.querySelector('.kw-reports-joined-orders-card table') as HTMLTableElement;
    const headers = Array.from(table.querySelectorAll('thead th')).map((th) => th.textContent);
    expect(headers).toEqual(['Name', 'Order Date', 'Caramel', 'Total']);
    const rows = Array.from(table.querySelectorAll('tbody tr'));
    expect(rows[0].querySelectorAll('td')[1].textContent).toBe('Dec 31, 2026');
    expect(rows[0].querySelectorAll('td')[2].textContent).toBe('1');
  });

  it('sorts stacked joined orders newest-first with name/orderId ties, phone/address dashes, and Order Date', async () => {
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementation(async (url) => {
      if (String(url).includes('/orders?')) {
        return new Response(
          JSON.stringify({
            orders: [
              {
                orderId: 'o4',
                customerName: 'Zed',
                customerPhone: '3035550101',
                customerAddress: { street: '10 Oak St', city: 'Denver' },
                orderDate: '2026-12-30T12:00:00Z',
                totalAmountCents: 400,
                lineItems: [{ productId: 'p1', productName: 'Butter', quantity: 1 }],
              },
              {
                orderId: 'o3',
                customerName: 'Beta',
                customerPhone: null,
                customerAddress: null,
                orderDate: '2026-12-31T09:00:00Z',
                totalAmountCents: 300,
                lineItems: [{ productId: 'p1', productName: 'Butter', quantity: 1 }],
              },
              {
                orderId: 'o2',
                customerName: 'Alpha',
                customerPhone: undefined,
                customerAddress: undefined,
                orderDate: '2026-12-31T09:00:00Z',
                totalAmountCents: 200,
                lineItems: [{ productId: 'p1', productName: 'Butter', quantity: 2 }],
              },
              {
                orderId: 'o1',
                customerName: 'Alpha',
                customerPhone: '3035550199',
                customerAddress: { street: '1 Pine St' },
                orderDate: '2026-12-31T09:00:00Z',
                totalAmountCents: 100,
                lineItems: [{ productId: 'p1', productName: 'Butter', quantity: 3 }],
              },
              {
                orderId: 'o5',
                customerName: 'No Date',
                customerPhone: '3035550177',
                customerAddress: { street: '5 Fir St' },
                orderDate: undefined,
                totalAmountCents: 500,
                lineItems: [{ productId: 'p1', productName: 'Butter', quantity: 5 }],
              },
            ],
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify({ campaign: { campaignId: 'camp-sort' }, products: [], custody: [], creditSummary: null, mySignups: [] }), { status: 200 });
    });

    const node = document.createElement('kw-report-viewer');
    node.setAttribute('data-campaign-id', 'camp-sort');
    node.setAttribute('data-unit-campaign-id', 'UC-SORT');
    document.body.appendChild(node);

    await vi.waitFor(() =>
      expect(node.querySelector('.kw-reports-joined-orders-card table tbody')).not.toBeNull(),
    );
    await vi.waitFor(() => {
      const t = node.querySelector('.kw-reports-joined-orders-card table') as HTMLTableElement;
      expect(t.querySelectorAll('tbody tr')).toHaveLength(5);
    });
    const table = node.querySelector('.kw-reports-joined-orders-card table') as HTMLTableElement;
    expect(Array.from(table.querySelectorAll('thead th')).map((th) => th.textContent)).toEqual([
      'Name',
      'Order Date',
      'Phone',
      'Address',
      'Butter',
      'Total',
    ]);
    const rowData = Array.from(table.querySelectorAll('tbody tr')).map((tr) =>
      Array.from(tr.querySelectorAll('td')).map((td) => td.textContent?.trim()),
    );
    expect(rowData.map((r) => r[0])).toEqual(['Alpha', 'Alpha', 'Beta', 'Zed', 'No Date']);
    expect(rowData[0][1]).toBe('Dec 31, 2026');
    expect(rowData[3][1]).toBe('Dec 30, 2026');
    expect(rowData[4][1]).toBe('');
    // Tie-break on customerName localeCompare: o1 and o2 both 'Alpha', then orderId ascending puts o1 first.
    expect(rowData[0]).toEqual(['Alpha', 'Dec 31, 2026', '(303) 555-0199', '1 Pine St', '3', '$1.00']);
    expect(rowData[1][2]).toBe('—');
    expect(rowData[1][3]).toBe('—');
    expect(rowData[2][2]).toBe('—');
    expect(rowData[2][3]).toBe('—');
    expect(rowData[3][2]).toBe('(303) 555-0101');
    expect(rowData[3][3]).toBe('10 Oak StDenver');

    // Unjoined Phase 0 orders table keeps exact Name/Phone/Address/products/Total columns without Order Date.
    const unjoined = document.createElement('kw-report-viewer');
    unjoined.setAttribute('data-campaign-id', 'camp-unjoined-r3');
    document.body.appendChild(unjoined);
    await vi.waitFor(() => {
      const t = unjoined.querySelector('table.kw-table--compact');
      expect(t?.textContent).toContain('Zed');
    });
    const phase0Table = unjoined.querySelector('table.kw-table--compact') as HTMLTableElement;
    expect(phase0Table.classList.contains('kw-table--stack-mobile')).toBe(false);
    expect(Array.from(phase0Table.querySelectorAll('thead th')).map((th) => th.textContent)).toEqual([
      'Name',
      'Phone',
      'Address',
      'Butter',
      'Total',
    ]);
  });
});
