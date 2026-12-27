vi.mock('htmx.org', () => ({
  default: { ajax: vi.fn().mockResolvedValue(undefined), config: {} },
}));

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as reportExport from '../lib/reportExport';
import * as bridge from '../shell/htmxBridge';
import { KwReportViewer, registerReportIslands } from './report-island';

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
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    registerReportIslands();
    vi.spyOn(reportExport, 'downloadAsCSV').mockImplementation(() => {});
    vi.spyOn(reportExport, 'downloadAsXLSX').mockResolvedValue(undefined);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('registers kw-report-viewer idempotently', () => {
    registerReportIslands();
    expect(customElements.get('kw-report-viewer')).toBe(KwReportViewer);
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
    expect(httpErr.textContent).toContain('Failed to load orders. Please try again.');
    const retryBtn = httpErr.querySelector<HTMLButtonElement>('[data-testid="reports-retry"]')!;
    expect(retryBtn).not.toBeNull();
    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          orders: [{ orderId: 'o-retry', customerName: 'Retry Success', totalAmountCents: 1500, lineItems: [] }],
        }),
        { status: 200 },
      ),
    );
    retryBtn.click();
    await vi.waitFor(() => expect(httpErr.textContent).toContain('Retry Success'));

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
});
