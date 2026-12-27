vi.mock('htmx.org', () => ({
  default: { ajax: vi.fn().mockResolvedValue(undefined), config: {} },
}));

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as reportExport from '../lib/reportExport';
import * as bridge from '../shell/htmxBridge';
import { KwReportViewer, registerReportIslands } from './report-island';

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

  it('fetches orders, renders summary tiles + table open on desktop, and exports CSV/XLSX', async () => {
    Object.defineProperty(window, 'innerWidth', { value: 1280, configurable: true });
    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          orders: [
            {
              orderId: 'o1',
              customerName: 'Alice',
              paymentMethod: 'Cash',
              totalAmount: 25,
              lineItems: [{ productId: 'p1', productName: 'Kettle Corn', quantity: 2, unitPrice: 12.5 }],
            },
          ],
        }),
        { status: 200 },
      ),
    );

    const el = document.createElement('kw-report-viewer');
    el.setAttribute('data-campaign-id', 'camp-1');
    document.body.appendChild(el);

    await vi.waitFor(() => expect(el.textContent).toContain('Alice'));
    expect(el.textContent).toContain('$25.00');
    expect(el.querySelector('details')?.hasAttribute('open')).toBe(true);

    const csvBtn = Array.from(el.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Download CSV'),
    ) as HTMLButtonElement;
    const xlsxBtn = Array.from(el.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Download Excel'),
    ) as HTMLButtonElement;
    csvBtn.click();
    xlsxBtn.click();

    expect(reportExport.downloadAsCSV).toHaveBeenCalledTimes(1);
    expect(reportExport.downloadAsXLSX).toHaveBeenCalledTimes(1);
  });

  it('collapses orders table on mobile and handles empty/error responses', async () => {
    Object.defineProperty(window, 'innerWidth', { value: 390, configurable: true });
    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(new Response(JSON.stringify([]), { status: 200 }));

    const empty = document.createElement('kw-report-viewer');
    empty.setAttribute('data-campaign-id', 'camp-2');
    document.body.appendChild(empty);

    await vi.waitFor(() => expect(empty.textContent).toContain('No orders recorded'));
    expect(empty.querySelector('details')?.hasAttribute('open')).toBe(false);

    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(new Response(null, { status: 500 }));
    const errored = document.createElement('kw-report-viewer');
    errored.setAttribute('data-campaign-id', 'camp-3');
    document.body.appendChild(errored);

    await vi.waitFor(() => expect(errored.querySelector('[role="alert"]')?.textContent).toContain('500'));

    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          orders: [
            {
              customerName: 'Bob',
              totalAmount: 10,
              lineItems: [{ productId: 'p2', productName: 'Caramel', quantity: 1, unitPrice: 10 }],
            },
          ],
        }),
        { status: 200 },
      ),
    );
    const noMethod = document.createElement('kw-report-viewer');
    noMethod.setAttribute('data-campaign-id', 'camp-4');
    document.body.appendChild(noMethod);
    await vi.waitFor(() => expect(noMethod.textContent).toContain('Bob'));

    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(new Response(JSON.stringify({}), { status: 200 }));
    const noOrdersKey = document.createElement('kw-report-viewer');
    noOrdersKey.setAttribute('data-campaign-id', 'camp-5');
    document.body.appendChild(noOrdersKey);
    await vi.waitFor(() => expect(noOrdersKey.textContent).toContain('No orders recorded'));

    vi.spyOn(bridge, 'authenticatedFetch').mockRejectedValueOnce('network failure');
    const nonErrorReject = document.createElement('kw-report-viewer');
    document.body.appendChild(nonErrorReject);
    await vi.waitFor(() => expect(nonErrorReject.textContent).toContain('Unable to load report'));
  });
});
