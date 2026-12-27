import { downloadAsCSV, downloadAsXLSX } from '../lib/reportExport';
import type { GqlOrder } from '../types';
import { clearEl, createCallout, createIcon, createSpinner, el } from '../shell/dom';
import { authenticatedFetch } from '../shell/htmxBridge';

type ReportOrder = Pick<
  GqlOrder,
  'customerName' | 'customerPhone' | 'customerAddress' | 'lineItems' | 'totalAmount'
> & {
  orderId?: string;
  paymentMethod?: string;
};

function formatCurrency(amount: number): string {
  return `$${amount.toFixed(2)}`;
}

function summarizeOrders(orders: ReportOrder[]): { totalOrders: number; totalItems: number; totalSales: number } {
  let totalItems = 0;
  let totalSales = 0;
  for (const order of orders) {
    totalSales += order.totalAmount;
    for (const item of order.lineItems) {
      totalItems += item.quantity;
    }
  }
  return { totalOrders: orders.length, totalItems, totalSales };
}

function buildSummaryTile(label: string, value: string): HTMLDivElement {
  return el('div', {
    className: 'kw-card kw-card-body',
    children: [el('div', { className: 'kw-caption', text: label }), el('div', { className: 'kw-h4', text: value })],
  });
}

function buildOrdersTable(orders: ReportOrder[]): HTMLDivElement {
  const rows = orders.map((order) => {
    const qty = order.lineItems.reduce((sum, item) => sum + item.quantity, 0);
    return el('tr', {
      children: [
        el('td', { text: order.customerName }),
        el('td', { text: String(qty) }),
        el('td', { text: order.paymentMethod || '-' }),
        el('td', { text: formatCurrency(order.totalAmount) }),
      ],
    });
  });
  return el('div', {
    className: 'kw-table-wrap',
    children: [
      el('table', {
        className: 'kw-table',
        children: [
          el('thead', {
            children: [
              el('tr', {
                children: [
                  el('th', { text: 'Customer' }),
                  el('th', { text: 'Items' }),
                  el('th', { text: 'Payment' }),
                  el('th', { text: 'Total' }),
                ],
              }),
            ],
          }),
          el('tbody', { children: rows }),
        ],
      }),
    ],
  });
}

function parseOrdersPayload(payload: { orders?: ReportOrder[] } | ReportOrder[]): ReportOrder[] {
  return Array.isArray(payload) ? payload : (payload.orders ?? []);
}

export class KwReportViewer extends HTMLElement {
  private campaignId = '';
  private orders: ReportOrder[] = [];

  connectedCallback(): void {
    this.campaignId = this.getAttribute('data-campaign-id') ?? '';
    void this.loadOrders();
  }

  private async loadOrders(): Promise<void> {
    clearEl(this);
    this.appendChild(createSpinner('Loading report'));
    try {
      const res = await authenticatedFetch(`/api/v1/campaigns/${encodeURIComponent(this.campaignId)}/orders`);
      if (!res.ok) throw new Error(`Failed to load orders (${res.status})`);
      this.orders = parseOrdersPayload((await res.json()) as { orders?: ReportOrder[] } | ReportOrder[]);
      this.renderReport();
    } catch (err: unknown) {
      this.renderLoadError(err);
    }
  }

  private renderLoadError(err: unknown): void {
    clearEl(this);
    const message = err instanceof Error ? err.message : 'Unable to load report';
    this.appendChild(createCallout('error', `Failed to load orders: ${message}`));
  }

  private renderReport(): void {
    clearEl(this);
    const summary = summarizeOrders(this.orders);
    const csvBtn = el('button', {
      className: 'kw-btn kw-btn--outlined',
      attrs: { type: 'button', disabled: this.orders.length === 0 },
      children: [createIcon('Download', 'kw-icon--sm'), 'Download CSV'],
    });
    const xlsxBtn = el('button', {
      className: 'kw-btn kw-btn--primary',
      attrs: { type: 'button', disabled: this.orders.length === 0 },
      children: [createIcon('Download', 'kw-icon--sm'), 'Download Excel'],
    });
    csvBtn.addEventListener('click', () => {
      downloadAsCSV(this.orders, this.campaignId);
    });
    xlsxBtn.addEventListener('click', () => {
      void downloadAsXLSX(this.orders, this.campaignId);
    });
    const isDesktop = window.innerWidth >= 900;
    const tableSection = el('details', {
      className: 'kw-accordion',
      attrs: { open: isDesktop },
      children: [
        el('summary', {
          children: ['All Orders', el('span', { className: 'kw-accordion-icon', children: [createIcon('Add')] })],
        }),
        el('div', {
          className: 'kw-accordion-body',
          children: [
            this.orders.length > 0
              ? buildOrdersTable(this.orders)
              : el('p', { className: 'kw-body2', text: 'No orders recorded for this campaign yet.' }),
          ],
        }),
      ],
    });
    this.append(
      el('div', {
        className: 'kw-stack kw-stack--lg',
        children: [
          el('div', {
            className: 'kw-row kw-row--right kw-no-print',
            children: [csvBtn, xlsxBtn],
          }),
          el('div', {
            className: 'kw-grid-3',
            children: [
              buildSummaryTile('Total Orders', String(summary.totalOrders)),
              buildSummaryTile('Total Items', String(summary.totalItems)),
              buildSummaryTile('Total Sales', formatCurrency(summary.totalSales)),
            ],
          }),
          tableSection,
        ],
      }),
    );
  }
}

export function registerReportIslands(): void {
  if (!customElements.get('kw-report-viewer')) {
    customElements.define('kw-report-viewer', KwReportViewer);
  }
}
