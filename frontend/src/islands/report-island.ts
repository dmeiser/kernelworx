import { buildSignupIcs } from '../lib/buildSignupIcs';
import { downloadAsCSV, downloadAsXLSX, formatCents, formatPhone } from '../lib/reportExport';
import { isSafeQrImageUrl } from '../lib/urlSafety';
import type { GqlAddress, GqlOrder } from '../types';
import { clearEl, createCallout, createIcon, createSpinner, el } from '../shell/dom';
import { authenticatedFetch } from '../shell/htmxBridge';
import { showToast } from '../shell/toast';

type ReportOrder = Pick<GqlOrder, 'customerName' | 'customerPhone' | 'customerAddress' | 'lineItems'> & {
  orderId?: string;
  paymentMethod?: string;
  totalAmount?: number;
  totalAmountCents: number;
};

type RawReportOrder = Omit<ReportOrder, 'lineItems' | 'totalAmountCents'> & {
  lineItems?: ReportOrder['lineItems'];
  totalAmount?: number;
  totalAmountCents?: number;
};

type OrdersPayload = { orders?: RawReportOrder[]; nextToken?: string | null } | RawReportOrder[];

const DESKTOP_BREAKPOINT = 900;

function isAbortError(err: unknown): boolean {
  return err instanceof Error && err.name === 'AbortError';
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
  const totalAmountCents =
    typeof raw.totalAmountCents === 'number'
      ? Math.round(raw.totalAmountCents)
      : Math.round((raw.totalAmount ?? 0) * 100);
  const lineItems = Array.isArray(raw.lineItems) ? raw.lineItems : [];
  return { ...raw, lineItems, totalAmountCents };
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
      el('td', { className: 'kw-text-right kw-font-bold', text: formatCents(order.totalAmountCents) }),
    ],
  });
}

function buildTableHead(allProducts: string[]): HTMLTableSectionElement {
  const headerCells = [
    el('th', { attrs: { scope: 'col' }, children: [el('strong', { text: 'Name' })] }),
    el('th', { attrs: { scope: 'col' }, children: [el('strong', { text: 'Phone' })] }),
    el('th', { attrs: { scope: 'col' }, children: [el('strong', { text: 'Address' })] }),
    ...allProducts.map((product) =>
      el('th', { className: 'kw-text-center', attrs: { scope: 'col' }, children: [el('strong', { text: product })] }),
    ),
    el('th', { className: 'kw-text-right', attrs: { scope: 'col' }, children: [el('strong', { text: 'Total' })] }),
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
    attrs: { tabindex: '0', role: 'region', 'aria-label': 'Campaign orders table' },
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
  private abortController: AbortController | null = null;

  connectedCallback(): void {
    this.campaignId = this.getAttribute('data-campaign-id') ?? '';
    this.tableExpanded = window.innerWidth >= DESKTOP_BREAKPOINT;
    this.orders = [];
    this.loading = true;
    this.render();
    void this.loadOrders();
  }

  disconnectedCallback(): void {
    this.abortController?.abort();
    this.abortController = null;
  }

  private async fetchOrdersPage(
    signal: AbortSignal,
    nextToken?: string,
  ): Promise<{ orders: ReportOrder[]; nextToken?: string | null }> {
    const qs = new URLSearchParams({ limit: '100' });
    if (nextToken) qs.set('nextToken', nextToken);
    const res = await authenticatedFetch(`/api/v1/campaigns/${encodeURIComponent(this.campaignId)}/orders?${qs}`, {
      signal,
    });
    if (!res.ok) throw new Error(`Failed to load orders (${res.status})`);
    const payload = (await res.json()) as OrdersPayload;
    return {
      orders: parseOrdersPayload(payload),
      nextToken: Array.isArray(payload) ? null : payload.nextToken,
    };
  }

  private async collectAllOrders(signal: AbortSignal): Promise<ReportOrder[]> {
    const collected: ReportOrder[] = [];
    let nextToken: string | undefined;
    do {
      const page = await this.fetchOrdersPage(signal, nextToken);
      collected.push(...page.orders);
      nextToken = page.nextToken ?? undefined;
    } while (nextToken && !signal.aborted);
    return collected;
  }

  private handleLoadFailure(err: unknown, signal: AbortSignal): void {
    if (signal.aborted || isAbortError(err)) return;
    this.orders = [];
    showToast('An internal error occurred. Please try again.', 'error');
  }

  private finishLoad(signal: AbortSignal): void {
    if (this.abortController?.signal !== signal) return;
    this.abortController = null;
    if (signal.aborted) return;
    this.loading = false;
    this.render();
  }

  private async loadOrders(): Promise<void> {
    this.abortController?.abort();
    const controller = new AbortController();
    this.abortController = controller;
    this.loading = true;
    this.render();
    try {
      const collected = await this.collectAllOrders(controller.signal);
      if (!controller.signal.aborted) {
        this.orders = collected;
      }
    } catch (err: unknown) {
      this.handleLoadFailure(err, controller.signal);
    } finally {
      this.finishLoad(controller.signal);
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

export interface PrintSheetProduct {
  productName: string;
  priceCents: number;
  allocatedQty?: number;
}

export interface PrintSheetPaymentMethod {
  displayName: string;
  qrCodeUrl?: string | null;
}

export interface PrintSheetsConfig {
  locationName: string;
  address?: string | null;
  dateRange: string;
  products: PrintSheetProduct[];
  paymentMethods: PrintSheetPaymentMethod[];
}

const QR_FETCH_TIMEOUT_MS = 10_000;
const MAX_QR_BYTES = 5 * 1024 * 1024;
const BASE64_CHUNK_SIZE = 8192;

function hasBytesAt(bytes: Uint8Array, offset: number, signature: number[]): boolean {
  if (bytes.length < offset + signature.length) return false;
  return signature.every((byte, idx) => bytes[offset + idx] === byte);
}

function sniffImageMime(bytes: Uint8Array): string | null {
  if (hasBytesAt(bytes, 0, [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])) return 'image/png';
  if (hasBytesAt(bytes, 0, [0xff, 0xd8, 0xff])) return 'image/jpeg';
  if (hasBytesAt(bytes, 0, [0x52, 0x49, 0x46, 0x46]) && hasBytesAt(bytes, 8, [0x57, 0x45, 0x42, 0x50])) {
    return 'image/webp';
  }
  return null;
}

function exceedsMaxQrContentLength(res: Response): boolean {
  const rawLen = res.headers?.get?.('content-length');
  if (!rawLen) return false;
  const parsed = Number.parseInt(rawLen, 10);
  return Number.isFinite(parsed) && parsed > MAX_QR_BYTES;
}

function bytesToBase64(bytes: Uint8Array): string {
  const chunks: string[] = [];
  for (let i = 0; i < bytes.length; i += BASE64_CHUNK_SIZE) {
    chunks.push(String.fromCharCode(...bytes.subarray(i, i + BASE64_CHUNK_SIZE)));
  }
  return btoa(chunks.join(''));
}

function createLinkedTimeoutController(outer: AbortSignal): { controller: AbortController; cleanup: () => void } {
  const controller = new AbortController();
  const onOuterAbort = (): void => controller.abort();
  if (outer.aborted) {
    controller.abort();
  } else {
    outer.addEventListener('abort', onOuterAbort, { once: true });
  }
  const timer = setTimeout(() => controller.abort(), QR_FETCH_TIMEOUT_MS);
  const cleanup = (): void => {
    clearTimeout(timer);
    outer.removeEventListener('abort', onOuterAbort);
  };
  return { controller, cleanup };
}

function bytesToQrDataUrl(buffer: ArrayBuffer): string | null {
  if (buffer.byteLength === 0 || buffer.byteLength > MAX_QR_BYTES) return null;
  const bytes = new Uint8Array(buffer);
  const mime = sniffImageMime(bytes);
  return mime ? `data:${mime};base64,${bytesToBase64(bytes)}` : null;
}

async function decodeQrResponse(res: Response): Promise<string | null> {
  if (!res.ok || exceedsMaxQrContentLength(res)) return null;
  return bytesToQrDataUrl(await res.arrayBuffer());
}

async function fetchQrDataUrl(url: string, signal: AbortSignal): Promise<string | null> {
  if (!isSafeQrImageUrl(url)) return null;
  const { controller, cleanup } = createLinkedTimeoutController(signal);
  try {
    const res = await fetch(url, { referrerPolicy: 'no-referrer', credentials: 'omit', signal: controller.signal });
    return await decodeQrResponse(res);
  } catch {
    return null;
  } finally {
    cleanup();
  }
}

function sanitizeIcsFilename(raw: string): string | null {
  const base = raw.split(/[/\\]/).pop() ?? '';
  const cleaned = base
    .replace(/[^A-Za-z0-9._-]/g, '-')
    .replace(/^\.+/, '')
    .replace(/-+/g, '-')
    .replace(/^-+|-+$/g, '');
  if (!cleaned || cleaned.toLowerCase() === 'ics') return null;
  return cleaned.toLowerCase().endsWith('.ics') ? cleaned : `${cleaned}.ics`;
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function isValidPrintConfig(value: unknown): value is PrintSheetsConfig {
  if (!isPlainObject(value)) return false;
  const hasStrings = typeof value.locationName === 'string' && typeof value.dateRange === 'string';
  return hasStrings && Array.isArray(value.products) && Array.isArray(value.paymentMethods);
}

function parsePrintConfigJson(raw: string): PrintSheetsConfig | null {
  try {
    const parsed: unknown = JSON.parse(raw);
    return isValidPrintConfig(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

function readPrintConfig(host: HTMLElement): PrintSheetsConfig | null {
  const raw = host.getAttribute('data-config');
  return raw ? parsePrintConfigJson(raw) : null;
}

function buildPrintProductRow(product: PrintSheetProduct): HTMLTableRowElement {
  return el('tr', {
    children: [
      el('td', { text: product.productName }),
      el('td', { className: 'kw-text-right', text: formatCents(product.priceCents) }),
      el('td', {
        className: 'kw-text-right',
        text: product.allocatedQty !== undefined ? String(product.allocatedQty) : '-',
      }),
      el('td', { className: 'kw-print-tally-cell', text: '' }),
    ],
  });
}

function buildPrintProductsSection(products: PrintSheetProduct[]): HTMLElement {
  if (products.length === 0) {
    return el('section', {
      className: 'kw-print-section',
      children: [
        el('h3', { className: 'kw-h6', text: 'Price & Tally Sheet' }),
        el('p', { className: 'kw-body2 kw-text-muted', text: 'No products configured for this event.' }),
      ],
    });
  }
  return el('section', {
    className: 'kw-print-section',
    children: [
      el('h3', { className: 'kw-h6', text: 'Price & Tally Sheet' }),
      el('div', {
        className: 'kw-table-wrap',
        attrs: { tabindex: '0', role: 'region', 'aria-label': 'Price and tally sheet table' },
        children: [
          el('table', {
            className: 'kw-table kw-table--compact',
            children: [
              el('thead', {
                children: [
                  el('tr', {
                    children: [
                      el('th', { text: 'Product', attrs: { scope: 'col' } }),
                      el('th', { className: 'kw-text-right', text: 'Price', attrs: { scope: 'col' } }),
                      el('th', { className: 'kw-text-right', text: 'Allocated', attrs: { scope: 'col' } }),
                      el('th', { text: 'Tally', attrs: { scope: 'col' } }),
                    ],
                  }),
                ],
              }),
              el('tbody', { children: products.map(buildPrintProductRow) }),
            ],
          }),
        ],
      }),
    ],
  });
}

export class KwIcsButton extends HTMLElement {
  connectedCallback(): void {
    clearEl(this);
    const label = this.getAttribute('data-label') || 'Add to Calendar';
    const btn = el('button', {
      className: 'kw-btn kw-btn--outlined kw-btn--sm',
      attrs: { type: 'button', 'data-ics-download': '' },
      children: [createIcon('Download', 'kw-icon--sm'), label],
    });
    btn.addEventListener('click', () => this.downloadIcs());
    this.appendChild(btn);
  }

  private buildFileName(): string {
    const explicit = this.getAttribute('data-filename')?.trim();
    if (explicit) {
      const sanitized = sanitizeIcsFilename(explicit);
      if (sanitized) return sanitized;
    }
    const slotId = (this.getAttribute('data-slot-id') || 'shift').replace(/[^A-Za-z0-9._-]/g, '-');
    return `show-and-sell-${slotId}.ics`;
  }

  private readAttr(name: string, fallback = ''): string {
    return this.getAttribute(name) ?? fallback;
  }

  private buildIcsInput() {
    return {
      uid: this.getAttribute('data-uid'),
      showAndSellId: this.readAttr('data-show-and-sell-id'),
      slotId: this.readAttr('data-slot-id'),
      profileId: this.readAttr('data-profile-id'),
      summary: this.readAttr('data-summary', 'Show & Sell Shift'),
      locationName: this.getAttribute('data-location'),
      address: this.getAttribute('data-address'),
      startAt: this.readAttr('data-start-at'),
      endAt: this.readAttr('data-end-at'),
      timezone: this.readAttr('data-timezone', 'UTC'),
    };
  }

  private triggerBlobDownload(ics: string): void {
    const blob = new Blob([ics], { type: 'text/calendar;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    try {
      const link = el('a', { attrs: { href: url, download: this.buildFileName(), hidden: true } });
      document.body.appendChild(link);
      link.click();
      link.remove();
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  private downloadIcs(): void {
    try {
      this.triggerBlobDownload(buildSignupIcs(this.buildIcsInput()));
    } catch {
      showToast('Failed to generate calendar invite.', 'error');
    }
  }
}

export class KwPrintSheets extends HTMLElement {
  private abortController: AbortController | null = null;
  private cachedConfig: PrintSheetsConfig | null = null;
  private printBtn!: HTMLButtonElement;
  private qrSlots: Array<{ method: PrintSheetPaymentMethod; container: HTMLDivElement }> = [];

  connectedCallback(): void {
    this.abortController?.abort();
    this.removeAttribute('data-qr-ready');
    const parsed = readPrintConfig(this);
    if (parsed) this.cachedConfig = parsed;
    const config = this.cachedConfig;
    clearEl(this);
    this.qrSlots = [];
    if (!config) {
      this.appendChild(createCallout('error', 'Unable to load print sheet configuration.'));
      return;
    }
    this.renderSheet(config);
    void this.embedQrCodes();
  }

  disconnectedCallback(): void {
    this.abortController?.abort();
    this.abortController = null;
  }

  private buildHeader(config: PrintSheetsConfig): HTMLElement {
    const metaChildren: Node[] = [el('p', { className: 'kw-body1 kw-font-bold', text: config.dateRange })];
    if (config.address?.trim()) {
      metaChildren.push(el('p', { className: 'kw-body2', text: config.address.trim() }));
    }
    metaChildren.push(
      el('p', {
        className: 'kw-body2 kw-text-muted',
        text: `Generated ${new Date().toLocaleString()}`,
        attrs: { 'data-print-timestamp': '' },
      }),
    );
    return el('header', {
      className: 'kw-print-sheets__header',
      children: [
        el('h2', { className: 'kw-h5', text: config.locationName }),
        el('div', { className: 'kw-print-sheets__meta', children: metaChildren }),
      ],
    });
  }

  private buildPaymentQrSection(methods: PrintSheetPaymentMethod[]): HTMLElement {
    const cards = methods.map((method) => {
      const container = el('div', { className: 'kw-print-qr-slot' });
      this.qrSlots.push({ method, container });
      return el('article', {
        className: 'kw-print-qr-card',
        children: [el('h4', { className: 'kw-subtitle2', text: method.displayName }), container],
      });
    });
    return el('section', {
      className: 'kw-print-section',
      children: [
        el('h3', { className: 'kw-h6', text: 'Payment QR Codes' }),
        el('div', { className: 'kw-print-qr-grid', children: cards }),
      ],
    });
  }

  private renderSheet(config: PrintSheetsConfig): void {
    this.printBtn = el('button', {
      className: 'kw-btn kw-btn--primary kw-no-print',
      text: 'Preparing QR codes...',
      attrs: { type: 'button', 'data-print-sheets-btn': '', disabled: true, 'aria-busy': 'true' },
    });
    this.printBtn.addEventListener('click', () => window.print());
    const toolbar = el('div', { className: 'kw-print-sheets__toolbar kw-no-print', children: [this.printBtn] });
    const root = el('div', {
      className: 'kw-print-sheets kw-stack',
      children: [
        toolbar,
        this.buildHeader(config),
        buildPrintProductsSection(config.products),
        this.buildPaymentQrSection(config.paymentMethods),
      ],
    });
    this.appendChild(root);
  }

  private async populateQrSlot(
    method: PrintSheetPaymentMethod,
    container: HTMLDivElement,
    signal: AbortSignal,
  ): Promise<void> {
    if (!method.qrCodeUrl) {
      container.appendChild(el('p', { className: 'kw-body2 kw-text-muted', text: 'No QR code' }));
      return;
    }
    const dataUrl = await fetchQrDataUrl(method.qrCodeUrl, signal);
    if (signal.aborted) return;
    if (!dataUrl) {
      container.appendChild(el('p', { className: 'kw-body2 kw-text-muted', text: 'QR unavailable offline' }));
      return;
    }
    const img = el('img', {
      className: 'kw-print-qr-img',
      attrs: { src: dataUrl, alt: `${method.displayName} QR code` },
    });
    img.referrerPolicy = 'no-referrer';
    container.appendChild(img);
  }

  private async embedQrCodes(): Promise<void> {
    const controller = new AbortController();
    this.abortController = controller;
    await Promise.all(
      this.qrSlots.map(({ method, container }) => this.populateQrSlot(method, container, controller.signal)),
    );
    if (controller.signal.aborted) return;
    this.abortController = null;
    this.printBtn.disabled = false;
    this.printBtn.setAttribute('aria-busy', 'false');
    this.printBtn.textContent = 'Print Sheets';
    this.setAttribute('data-qr-ready', 'true');
    this.dispatchEvent(new CustomEvent('kw:print-qr-ready', { bubbles: true }));
  }
}

export function registerReportIslands(): void {
  if (!customElements.get('kw-report-viewer')) {
    customElements.define('kw-report-viewer', KwReportViewer);
  }
  if (!customElements.get('kw-ics-button')) {
    customElements.define('kw-ics-button', KwIcsButton);
  }
  if (!customElements.get('kw-print-sheets')) {
    customElements.define('kw-print-sheets', KwPrintSheets);
  }
}
