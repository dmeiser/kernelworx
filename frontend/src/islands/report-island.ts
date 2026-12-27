import { downloadAsCSV, downloadAsXLSX, formatPhone } from '../lib/reportExport';
import type { GqlAddress, GqlOrder } from '../types';
import { clearEl, createIcon, createSpinner, el } from '../shell/dom';
import { authenticatedFetch } from '../shell/htmxBridge';
import { showToast } from '../shell/toast';

type ReportOrder = Pick<
  GqlOrder,
  'customerName' | 'customerPhone' | 'customerAddress' | 'lineItems' | 'totalAmount'
> & {
  orderId?: string;
  paymentMethod?: string;
};

type RawReportOrder = Omit<ReportOrder, 'lineItems' | 'totalAmount'> & {
  lineItems?: ReportOrder['lineItems'];
  totalAmount?: number;
  totalAmountCents?: number;
};

type OrdersPayload = { orders?: RawReportOrder[]; nextToken?: string | null } | RawReportOrder[];

const DESKTOP_BREAKPOINT = 900;

function formatCurrency(amount: number): string {
  return `$${amount.toFixed(2)}`;
}

function formatCityStateZip(address?: GqlAddress | null): string {
  return [address?.city, address?.state, address?.zipCode].filter(Boolean).join(' ');
}

function buildAddressLines(address: GqlAddress): HTMLDivElement[] {
  const lines: HTMLDivElement[] = [];
  if (address.street) lines.push(el('div', { text: address.street }));
  const cityStateZip = formatCityStateZip(address);
  if (cityStateZip) lines.push(el('div', { text: cityStateZip }));
  return lines;
}

function buildAddressCellContent(address?: GqlAddress | null): Node | string {
  if (!address) return '-';
  const lines = buildAddressLines(address);
  if (lines.length === 0) return '-';
  return el('div', { className: 'kw-reports-address', children: lines });
}

function normalizeOrder(raw: RawReportOrder): ReportOrder {
  const totalAmount = typeof raw.totalAmountCents === 'number' ? raw.totalAmountCents / 100 : (raw.totalAmount ?? 0);
  const lineItems = Array.isArray(raw.lineItems) ? raw.lineItems : [];
  return { ...raw, lineItems, totalAmount };
}

function parseOrdersPayload(payload: OrdersPayload): ReportOrder[] {
  const items = Array.isArray(payload) ? payload : (payload.orders ?? []);
  return items.map(normalizeOrder);
}

function getAllProducts(orders: ReportOrder[]): string[] {
  return Array.from(new Set(orders.flatMap((order) => order.lineItems.map((item) => item.productName)))).sort();
}

function sumProductQuantity(order: ReportOrder, product: string): number {
  return order.lineItems.filter((item) => item.productName === product).reduce((sum, item) => sum + item.quantity, 0);
}

function buildProductCell(order: ReportOrder, product: string): HTMLTableCellElement {
  const totalQuantity = sumProductQuantity(order, product);
  return el('td', {
    className: 'kw-text-center',
    text: totalQuantity > 0 ? String(totalQuantity) : '-',
  });
}

function buildOrderRow(order: ReportOrder, allProducts: string[]): HTMLTableRowElement {
  return el('tr', {
    children: [
      el('td', { text: order.customerName }),
      el('td', { text: formatPhone(order.customerPhone) }),
      el('td', { children: [buildAddressCellContent(order.customerAddress)] }),
      ...allProducts.map((product) => buildProductCell(order, product)),
      el('td', { className: 'kw-text-right kw-font-bold', text: formatCurrency(order.totalAmount) }),
    ],
  });
}

function buildTableHead(allProducts: string[]): HTMLTableSectionElement {
  const headerCells = [
    el('th', { children: [el('strong', { text: 'Name' })] }),
    el('th', { children: [el('strong', { text: 'Phone' })] }),
    el('th', { children: [el('strong', { text: 'Address' })] }),
    ...allProducts.map((product) =>
      el('th', { className: 'kw-text-center', children: [el('strong', { text: product })] }),
    ),
    el('th', { className: 'kw-text-right', children: [el('strong', { text: 'Total' })] }),
  ];
  return el('thead', {
    children: [el('tr', { className: 'kw-table-head-muted', children: headerCells })],
  });
}

function buildOrdersTable(orders: ReportOrder[]): HTMLDivElement {
  const allProducts = getAllProducts(orders);
  const rows = orders.map((order) => buildOrderRow(order, allProducts));
  return el('div', {
    className: 'kw-table-wrap',
    children: [
      el('table', {
        className: 'kw-table kw-table--compact',
        children: [buildTableHead(allProducts), el('tbody', { children: rows })],
      }),
    ],
  });
}

function buildAboutSection(): HTMLDivElement {
  return el('div', {
    className: 'kw-paper kw-reports-about',
    children: [
      el('h6', { className: 'kw-h6 kw-reports-section-title', text: 'About Reports' }),
      el('ul', {
        className: 'kw-reports-about-list',
        children: [
          el('li', {
            children: [
              el('strong', { text: 'Excel (XLSX):' }),
              ' Formatted spreadsheet with product columns, suitable for further analysis and pivot tables.',
            ],
          }),
          el('li', {
            children: [
              el('strong', { text: 'CSV:' }),
              ' Plain text file, compatible with all spreadsheet programs and databases.',
            ],
          }),
        ],
      }),
    ],
  });
}

function buildMobileWarning(): HTMLDivElement {
  return el('div', {
    className: 'kw-reports-mobile-note',
    children: [
      el('p', {
        className: 'kw-body2',
        children: [
          '💡 ',
          el('strong', { text: 'Note:' }),
          ' The order table below is designed for desktop viewing. For the best experience viewing and editing detailed order data, please use a larger screen.',
        ],
      }),
    ],
  });
}

export class KwReportViewer extends HTMLElement {
  private campaignId = '';
  private orders: ReportOrder[] = [];
  private loading = true;
  private tableExpanded = false;

  connectedCallback(): void {
    this.campaignId = this.getAttribute('data-campaign-id') ?? '';
    this.tableExpanded = window.innerWidth >= DESKTOP_BREAKPOINT;
    this.loading = true;
    this.orders = [];
    this.render();
    void this.loadOrders();
  }

  private async fetchOrdersPage(nextToken?: string): Promise<{ orders: ReportOrder[]; nextToken?: string | null }> {
    const qs = new URLSearchParams({ limit: '100' });
    if (nextToken) qs.set('nextToken', nextToken);
    const res = await authenticatedFetch(`/api/v1/campaigns/${encodeURIComponent(this.campaignId)}/orders?${qs}`);
    if (!res.ok) throw new Error(`Failed to load orders (${res.status})`);
    const payload = (await res.json()) as OrdersPayload;
    return {
      orders: parseOrdersPayload(payload),
      nextToken: Array.isArray(payload) ? null : payload.nextToken,
    };
  }

  private async loadOrders(): Promise<void> {
    try {
      const collected: ReportOrder[] = [];
      let nextToken: string | undefined;
      do {
        const page = await this.fetchOrdersPage(nextToken);
        collected.push(...page.orders);
        nextToken = page.nextToken ?? undefined;
      } while (nextToken);
      this.orders = collected;
    } catch {
      this.orders = [];
      showToast('An internal error occurred. Please try again.', 'error');
    } finally {
      this.loading = false;
      this.render();
    }
  }

  private async handleDownloadXLSX(): Promise<void> {
    try {
      await downloadAsXLSX(this.orders, this.campaignId);
    } catch {
      showToast('Failed to download Excel file. Please try again.', 'error');
    }
  }

  private buildDownloadButtons(): HTMLDivElement | null {
    if (this.loading || this.orders.length === 0) return null;
    const csvBtn = el('button', {
      className: 'kw-btn kw-btn--outlined kw-btn--sm',
      attrs: { type: 'button' },
      children: [createIcon('Download', 'kw-icon--sm'), 'CSV'],
    });
    const xlsxBtn = el('button', {
      className: 'kw-btn kw-btn--outlined kw-btn--sm',
      attrs: { type: 'button' },
      children: [createIcon('Download', 'kw-icon--sm'), 'XLSX'],
    });
    csvBtn.addEventListener('click', () => {
      downloadAsCSV(this.orders, this.campaignId);
    });
    xlsxBtn.addEventListener('click', () => {
      void this.handleDownloadXLSX();
    });
    return el('div', { className: 'kw-row kw-row--sm', children: [csvBtn, xlsxBtn] });
  }

  private buildTableContent(): HTMLElement {
    if (this.loading) {
      return el('div', { className: 'kw-reports-loading', children: [createSpinner()] });
    }
    if (this.orders.length === 0) {
      return el('p', { className: 'kw-body2 kw-text-muted', text: 'No orders found for this campaign.' });
    }
    return buildOrdersTable(this.orders);
  }

  private buildTableSection(): HTMLDivElement {
    const toggleBtn = el('button', {
      className: 'kw-btn kw-btn--text kw-btn--sm kw-reports-toggle',
      attrs: { type: 'button' },
      children: [
        createIcon(this.tableExpanded ? 'ExpandLess' : 'ExpandMore', 'kw-icon--sm'),
        this.tableExpanded ? 'Hide Order Table' : 'Show Order Table',
      ],
    });
    toggleBtn.addEventListener('click', () => {
      this.tableExpanded = !this.tableExpanded;
      this.render();
    });
    const children: Node[] = [toggleBtn];
    if (this.tableExpanded) {
      const header = el('div', {
        className: 'kw-row kw-row--between kw-reports-table-header',
        children: [el('h6', { className: 'kw-h6', text: 'All Orders' }), this.buildDownloadButtons()],
      });
      children.push(
        el('div', {
          className: 'kw-reports-table-scroll',
          children: [
            el('div', {
              className: 'kw-paper kw-reports-table-paper',
              children: [header, this.buildTableContent()],
            }),
          ],
        }),
      );
    }
    return el('div', { className: 'kw-reports-table-section', children });
  }

  private render(): void {
    clearEl(this);
    const children: Node[] = [buildAboutSection()];
    if (window.innerWidth < DESKTOP_BREAKPOINT) {
      children.push(buildMobileWarning());
    }
    children.push(this.buildTableSection());
    this.appendChild(el('div', { className: 'kw-reports-root', children }));
  }
}

export function registerReportIslands(): void {
  if (!customElements.get('kw-report-viewer')) {
    customElements.define('kw-report-viewer', KwReportViewer);
  }
}
