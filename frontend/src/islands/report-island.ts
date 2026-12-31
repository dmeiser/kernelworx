import { downloadSignupsIcs, type SignupIcsInput } from '../lib/buildSignupIcs';
import {
  buildInventoryAndCouncilReport,
  buildScoutCampaignReport,
  buildSellerReport,
  buildShowAndSellReport,
  buildUnitShowAndSellSummaryReport,
  buildWeOweReport,
} from '../lib/reportBuilders';
import {
  downloadAsCSV,
  downloadAsXLSX,
  downloadTableAsCSV,
  downloadTablesAsCSV,
  downloadTablesAsXLSX,
  formatCents,
  formatPhone,
} from '../lib/reportExport';
import { createZoneFormatter, readDateParts } from '../lib/timezone';
import { isSafeQrImageUrl } from '../lib/urlSafety';
import type {
  CalendarDataEntry,
  CalendarDataResponse,
  ReportAddress,
  ReportCell,
  ReportOrder,
  ReportTableModel,
  ScoutCampaignDataset,
  ShowAndSellDataset,
  UnitCampaignDataset,
  UnitCampaignOrderLine,
} from '../types/reports';
import { clearEl, createCallout, createIcon, createSpinner, el } from '../shell/dom';
import { authenticatedFetch, getAuthEpoch } from '../shell/htmxBridge';
import { showToast } from '../shell/toast';

type NormalizedReportOrder = ReportOrder & { totalAmountCents: number };
type RawReportOrder = ReportOrder;
type OrdersPayload = { orders?: RawReportOrder[]; nextToken?: string | null } | RawReportOrder[];

type ViewerMode = 'campaign' | 'unit-campaign' | 'show-and-sell';
type UnitReportTab = 'Show & Sells' | 'Sellers' | 'Inventory & Council Needs' | 'We Owe';

const UNIT_REPORT_TABS: UnitReportTab[] = ['Show & Sells', 'Sellers', 'Inventory & Council Needs', 'We Owe'];

const DESKTOP_BREAKPOINT = 900;
const MAX_FETCH_ATTEMPTS = 3;
const MAX_BACKOFF_MS = 200;

function isAbortError(err: unknown): boolean {
  return err instanceof Error && err.name === 'AbortError';
}

function shouldApplyLoadError(signal: AbortSignal, err: unknown): boolean {
  return !signal.aborted && !isAbortError(err);
}

function advanceNextToken(nextToken: string | undefined, seenTokens: Set<string>): string | undefined {
  if (!nextToken || seenTokens.has(nextToken)) return undefined;
  seenTokens.add(nextToken);
  return nextToken;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function arrOrEmpty<T>(items: T[] | undefined): T[] {
  return items ?? [];
}

function textOr(value: string | undefined | null, fallback: string): string {
  return value ? value : fallback;
}

function parseViewerMode(raw: string | null): ViewerMode {
  if (raw === 'unit-campaign') return 'unit-campaign';
  if (raw === 'show-and-sell') return 'show-and-sell';
  return 'campaign';
}

function readAttrAny(host: HTMLElement, names: string[]): string {
  for (const name of names) {
    const value = host.getAttribute(name);
    if (value && value.trim()) return value.trim();
  }
  return '';
}

function alignClass(table: ReportTableModel, idx: number): string {
  const align = table.align ? table.align[idx] : undefined;
  if (align === 'right') return 'kw-text-right';
  if (align === 'center') return 'kw-text-center';
  return '';
}

function cellText(cell: ReportCell): string {
  return cell == null ? '' : String(cell);
}

function renderCells(
  table: ReportTableModel,
  cells: ReportCell[],
  tag: 'td' | 'th',
  boldIdx: number,
): HTMLTableCellElement[] {
  return cells.map((cell, idx) => {
    const baseClass = alignClass(table, idx);
    const boldClass = idx === boldIdx ? 'kw-font-bold' : '';
    const className = [baseClass, boldClass].filter(Boolean).join(' ');
    return el(tag, { ...(className ? { className } : {}), text: cellText(cell) });
  });
}

export function buildReportTableElement(table: ReportTableModel, boldHeader = ''): HTMLDivElement {
  const boldIdx = table.headers.indexOf(boldHeader);
  const headCells = table.headers.map((header, idx) =>
    el('th', {
      ...(alignClass(table, idx) ? { className: alignClass(table, idx) } : {}),
      text: header,
      attrs: { scope: 'col' },
    }),
  );
  const bodyRows = table.rows.map((row) => el('tr', { children: renderCells(table, row, 'td', boldIdx) }));
  const sections: HTMLTableSectionElement[] = [el('thead', { children: [el('tr', { children: headCells })] })];
  sections.push(el('tbody', { children: bodyRows }));
  const tableChildren: HTMLTableSectionElement[] = [];
  tableChildren.push(sections[0]);
  if (table.footer) {
    tableChildren.push(el('tfoot', { children: [el('tr', { children: renderCells(table, table.footer, 'td', -1) })] }));
  }
  tableChildren.push(sections[1]);
  return el('div', {
    className: 'kw-table-wrap',
    attrs: { tabindex: '0', role: 'region', 'aria-label': table.title },
    children: [el('table', { className: 'kw-table', children: tableChildren })],
  });
}

function tableSection(table: ReportTableModel, boldHeader = ''): HTMLElement {
  return el('section', {
    className: 'kw-report-table-section kw-stack',
    children: [el('h6', { className: 'kw-h6', text: table.title }), buildReportTableElement(table, boldHeader)],
  });
}

function delayBackoff(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    const onAbort = (): void => {
      clearTimeout(timer);
      resolve();
    };
    signal.addEventListener('abort', onAbort, { once: true });
  });
}

function isRetryable503(status: number, attempt: number): boolean {
  return status === 503 && attempt < MAX_FETCH_ATTEMPTS;
}

async function fetchJsonWithRetry(url: string, signal: AbortSignal): Promise<unknown> {
  for (let attempt = 1; ; attempt++) {
    if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
    const res = await authenticatedFetch(url, { signal });
    if (res.ok) return res.json() as Promise<unknown>;
    if (!isRetryable503(res.status, attempt)) {
      throw new Error(`Failed to load report data (${res.status})`);
    }
    await delayBackoff(Math.min(25 * attempt * attempt, MAX_BACKOFF_MS), signal);
  }
}

function firstArrayField(rec: Record<string, unknown>, keys: string[]): unknown[] {
  for (const key of keys) {
    const value = rec[key];
    if (Array.isArray(value)) return value;
  }
  return [];
}

function firstCursor(rec: Record<string, unknown>): string | undefined {
  const token = rec.nextToken;
  if (typeof token === 'string' && token) return token;
  const cursor = rec.cursor;
  if (typeof cursor === 'string' && cursor) return cursor;
  return undefined;
}

function parseOrderLinesPage(payload: unknown): { items: UnitCampaignOrderLine[]; nextToken?: string } {
  if (Array.isArray(payload)) return { items: payload as UnitCampaignOrderLine[] };
  const rec = isRecord(payload) ? payload : {};
  const items = firstArrayField(rec, ['items', 'orderLines', 'orders']) as UnitCampaignOrderLine[];
  const nextToken = isRecord(payload) ? firstCursor(rec) : undefined;
  return nextToken ? { items, nextToken } : { items };
}

function buildOrdersSummaryPayload(payload: OrdersPayload): {
  orders: NormalizedReportOrder[];
  nextToken?: string | null;
} {
  return {
    orders: parseOrdersPayload(payload),
    nextToken: Array.isArray(payload) ? null : payload.nextToken,
  };
}

function formatCityStateZip(address?: ReportAddress | null): string {
  return [address?.city, address?.state, address?.zipCode].filter(Boolean).join(' ');
}

function buildAddressLines(address: ReportAddress): HTMLDivElement[] {
  const lines: HTMLDivElement[] = [];
  if (address.street) lines.push(el('div', { text: address.street }));
  const cityStateZip = formatCityStateZip(address);
  if (cityStateZip) lines.push(el('div', { text: cityStateZip }));
  return lines;
}

function buildAddressCellContent(address?: ReportAddress | null): Node | string {
  if (!address) return '-';
  const lines = buildAddressLines(address);
  if (lines.length === 0) return '-';
  return el('div', { className: 'kw-reports-address', children: lines });
}

function normalizeOrder(raw: RawReportOrder): NormalizedReportOrder {
  const totalAmountCents =
    typeof raw.totalAmountCents === 'number'
      ? Math.round(raw.totalAmountCents)
      : Math.round((raw.totalAmount ?? 0) * 100);
  const lineItems = Array.isArray(raw.lineItems) ? raw.lineItems : [];
  return { ...raw, lineItems, totalAmountCents };
}

function parseOrdersPayload(payload: OrdersPayload): NormalizedReportOrder[] {
  const items = Array.isArray(payload) ? payload : (payload.orders ?? []);
  return items.map(normalizeOrder);
}

function getAllProducts(orders: NormalizedReportOrder[]): string[] {
  return Array.from(new Set(orders.flatMap((order) => order.lineItems.map((item) => item.productName)))).sort();
}

function sumProductQuantity(order: NormalizedReportOrder, product: string): number {
  return order.lineItems.filter((item) => item.productName === product).reduce((sum, item) => sum + item.quantity, 0);
}

function buildProductCell(order: NormalizedReportOrder, product: string): HTMLTableCellElement {
  const totalQuantity = sumProductQuantity(order, product);
  return el('td', {
    className: 'kw-text-center',
    text: totalQuantity > 0 ? String(totalQuantity) : '-',
  });
}

function buildOrderRow(order: NormalizedReportOrder, allProducts: string[]): HTMLTableRowElement {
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

function buildOrdersTable(orders: NormalizedReportOrder[]): HTMLDivElement {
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

function buildErrorWithRetry(message: string, onRetry: () => void): HTMLDivElement {
  const retryBtn = el('button', {
    className: 'kw-btn kw-btn--outlined kw-btn--sm',
    text: 'Retry',
    attrs: { type: 'button', 'data-testid': 'reports-retry' },
  });
  retryBtn.addEventListener('click', onRetry);
  return el('div', {
    className: 'kw-report-error kw-stack',
    children: [createCallout('error', message), retryBtn],
  });
}

function entryToSignupIcsInput(entry: CalendarDataEntry, data: CalendarDataResponse): SignupIcsInput {
  const fallbackTz = textOr(data.timezone, 'UTC');
  return {
    uid: entry.uid,
    showAndSellId: entry.showAndSellId,
    slotId: textOr(entry.slotId, 'shift'),
    profileId: data.profileId,
    summary: textOr(entry.summary, 'Show & Sell Shift'),
    locationName: entry.locationName,
    address: entry.address,
    startAt: entry.startAt,
    endAt: entry.endAt,
    timezone: textOr(entry.timezone, fallbackTz),
  };
}

function downloadCalendarEntries(data: CalendarDataResponse): number {
  const entries = arrOrEmpty(data.entries);
  if (entries.length === 0) return 0;
  downloadSignupsIcs(
    entries.map((entry) => entryToSignupIcsInput(entry, data)),
    'show-and-sell-shifts',
  );
  return entries.length;
}

function buildShowAndSellDatasetUrl(showAndSellId: string, selectedVersion: string): string {
  const query = selectedVersion ? `?finalizationVersion=${encodeURIComponent(selectedVersion)}` : '';
  return `/api/v1/datasets/show-and-sells/${encodeURIComponent(showAndSellId)}/dataset${query}`;
}

function primaryCouncilHeader(basis: string): string {
  return basis === 'AFTER_ASSIGNMENTS' ? 'Council Need (After Assignments)' : 'Council Need (Physical Stock)';
}

function versionOptionInfo(item: number | { versionNumber: number; status: string }): { value: string; label: string } {
  if (typeof item === 'number') return { value: String(item), label: `v${item}` };
  return { value: String(item.versionNumber), label: `v${item.versionNumber} (${item.status})` };
}

export class KwReportViewer extends HTMLElement {
  private mode: ViewerMode = 'campaign';
  private campaignId = '';
  private unitCampaignId = '';
  private showAndSellId = '';
  private canCalendar = false;
  private orders: NormalizedReportOrder[] = [];
  private ordersError = false;
  private loading = true;
  private tableExpanded = false;
  private abortCtrl: AbortController | null = null;
  private scoutAbort: AbortController | null = null;
  private icsAbort: AbortController | null = null;
  private exportAbort: AbortController | null = null;

  private scoutDataset: ScoutCampaignDataset | null = null;
  private scoutError = false;

  private ucDataset: UnitCampaignDataset | null = null;
  private orderLines: UnitCampaignOrderLine[] = [];
  private ssDataset: ShowAndSellDataset | null = null;
  private availableVersions: ShowAndSellDataset['availableFinalizationVersions'] = [];
  private selectedVersion = '';
  private datasetError = false;
  private activeTab: UnitReportTab = 'Show & Sells';

  private readonly handleAuthCleared = (): void => {
    this.abortAllControllers();
    this.orders = [];
    this.ordersError = false;
    this.ucDataset = null;
    this.orderLines = [];
    this.ssDataset = null;
    this.scoutDataset = null;
    this.datasetError = false;
    this.scoutError = false;
    this.availableVersions = [];
    this.selectedVersion = '';
    this.loading = false;
    clearEl(this);
  };

  connectedCallback(): void {
    document.addEventListener('kw:auth-cleared', this.handleAuthCleared);
    this.campaignId = this.getAttribute('data-campaign-id') ?? '';
    this.unitCampaignId = (this.getAttribute('data-unit-campaign-id') ?? '').trim();
    this.mode = parseViewerMode(this.getAttribute('data-mode'));
    this.showAndSellId = readAttrAny(this, ['data-show-and-sell-id', 'data-event-id']);
    this.canCalendar = this.getAttribute('data-can-calendar') === 'true';
    this.tableExpanded = window.innerWidth >= DESKTOP_BREAKPOINT;
    this.orders = [];
    this.ordersError = false;
    this.orderLines = [];
    this.availableVersions = [];
    this.loading = true;
    this.datasetError = false;
    this.ucDataset = null;
    this.ssDataset = null;
    this.scoutDataset = null;
    this.scoutError = false;
    this.selectedVersion = (this.getAttribute('data-finalization-version') ?? '').trim();
    this.activeTab = 'Show & Sells';
    this.render();
    this.startLoad();
  }

  disconnectedCallback(): void {
    document.removeEventListener('kw:auth-cleared', this.handleAuthCleared);
    this.abortAllControllers();
  }

  private abortAllControllers(): void {
    for (const controller of [this.abortCtrl, this.scoutAbort, this.icsAbort, this.exportAbort]) {
      controller?.abort();
    }
    this.abortCtrl = null;
    this.scoutAbort = null;
    this.icsAbort = null;
    this.exportAbort = null;
  }

  private startLoad(): void {
    if (this.mode === 'unit-campaign') {
      void this.loadUnitCampaign();
      return;
    }
    if (this.mode === 'show-and-sell') {
      void this.loadShowAndSell();
      return;
    }
    void this.loadOrders();
    if (this.unitCampaignId) void this.loadScoutDataset();
  }

  private beginSignal(): AbortSignal {
    this.abortCtrl?.abort();
    const controller = new AbortController();
    this.abortCtrl = controller;
    return controller.signal;
  }

  private beginExportController(): AbortController {
    this.exportAbort?.abort();
    const controller = new AbortController();
    this.exportAbort = controller;
    return controller;
  }

  private isExportRunCurrent(controller: AbortController, startEpoch: number): boolean {
    return this.exportAbort === controller && this.isRunActive(controller.signal, startEpoch);
  }

  private finishExport(controller: AbortController): void {
    if (this.exportAbort === controller) this.exportAbort = null;
  }

  private isRunActive(signal: AbortSignal, startEpoch: number): boolean {
    return !signal.aborted && this.isConnected && getAuthEpoch() === startEpoch;
  }

  private isMainRunCurrent(signal: AbortSignal, startEpoch: number): boolean {
    return this.abortCtrl?.signal === signal && this.isRunActive(signal, startEpoch);
  }

  private finishMainLoad(): void {
    this.abortCtrl = null;
    this.loading = false;
    this.render();
  }

  private async fetchOrdersPage(
    signal: AbortSignal,
    nextToken?: string,
  ): Promise<{ orders: NormalizedReportOrder[]; nextToken?: string | null }> {
    const qs = new URLSearchParams({ limit: '100' });
    if (nextToken) qs.set('nextToken', nextToken);
    const url = `/api/v1/campaigns/${encodeURIComponent(this.campaignId)}/orders?${qs}`;
    const raw = await fetchJsonWithRetry(url, signal);
    return buildOrdersSummaryPayload(raw as OrdersPayload);
  }

  private async collectAllOrders(signal: AbortSignal): Promise<NormalizedReportOrder[]> {
    const collected: NormalizedReportOrder[] = [];
    const seenTokens = new Set<string>();
    let nextToken: string | undefined;
    do {
      const page = await this.fetchOrdersPage(signal, nextToken);
      collected.push(...page.orders);
      nextToken = advanceNextToken(page.nextToken ?? undefined, seenTokens);
    } while (nextToken && !signal.aborted);
    return collected;
  }

  private handleOrdersFailure(err: unknown, signal: AbortSignal, startEpoch: number): void {
    if (!this.isMainRunCurrent(signal, startEpoch) || !shouldApplyLoadError(signal, err)) return;
    this.orders = [];
    this.ordersError = true;
    showToast('An internal error occurred. Please try again.', 'error');
    this.finishMainLoad();
  }

  private async loadOrders(): Promise<void> {
    const signal = this.beginSignal();
    const startEpoch = getAuthEpoch();
    this.loading = true;
    this.ordersError = false;
    this.render();
    try {
      const collected = await this.collectAllOrders(signal);
      if (!this.isMainRunCurrent(signal, startEpoch)) return;
      this.orders = collected;
      this.finishMainLoad();
    } catch (err: unknown) {
      this.handleOrdersFailure(err, signal, startEpoch);
    }
  }

  private isScoutRunCurrent(controller: AbortController, startEpoch: number): boolean {
    return this.scoutAbort === controller && this.isRunActive(controller.signal, startEpoch);
  }

  private async loadScoutDataset(): Promise<void> {
    this.scoutAbort?.abort();
    const controller = new AbortController();
    const startEpoch = getAuthEpoch();
    this.scoutAbort = controller;
    this.scoutError = false;
    this.render();
    try {
      const url = `/api/v1/datasets/scout-campaigns/${encodeURIComponent(this.campaignId)}/dataset?includeOrders=false`;
      const data = (await fetchJsonWithRetry(url, controller.signal)) as ScoutCampaignDataset;
      if (!this.isScoutRunCurrent(controller, startEpoch)) return;
      this.scoutDataset = data;
      this.scoutAbort = null;
      this.render();
    } catch (err: unknown) {
      this.handleScoutFailure(err, controller, startEpoch);
    }
  }

  private handleScoutFailure(err: unknown, controller: AbortController, startEpoch: number): void {
    if (!this.isScoutRunCurrent(controller, startEpoch) || !shouldApplyLoadError(controller.signal, err)) return;
    this.scoutDataset = null;
    this.scoutError = true;
    this.scoutAbort = null;
    this.render();
  }

  private handleUnitCampaignFailure(err: unknown, signal: AbortSignal, startEpoch: number): void {
    if (!this.isMainRunCurrent(signal, startEpoch) || !shouldApplyLoadError(signal, err)) return;
    this.ucDataset = null;
    this.orderLines = [];
    this.datasetError = true;
    this.finishMainLoad();
  }

  private async loadUnitCampaign(): Promise<void> {
    const signal = this.beginSignal();
    const startEpoch = getAuthEpoch();
    this.loading = true;
    this.datasetError = false;
    this.render();
    const base = `/api/v1/datasets/unit-campaigns/${encodeURIComponent(this.unitCampaignId)}`;
    try {
      const [datasetRaw, lines] = await Promise.all([
        fetchJsonWithRetry(`${base}/dataset`, signal),
        this.collectOrderLines(`${base}/order-lines`, signal),
      ]);
      if (!this.isMainRunCurrent(signal, startEpoch)) return;
      this.ucDataset = datasetRaw as UnitCampaignDataset;
      this.orderLines = lines;
      this.finishMainLoad();
    } catch (err: unknown) {
      this.handleUnitCampaignFailure(err, signal, startEpoch);
    }
  }

  private async collectOrderLines(baseUrl: string, signal: AbortSignal): Promise<UnitCampaignOrderLine[]> {
    const collected: UnitCampaignOrderLine[] = [];
    const seenTokens = new Set<string>();
    let nextToken: string | undefined;
    do {
      const qs = new URLSearchParams({ limit: '100' });
      if (nextToken) qs.set('nextToken', nextToken);
      const raw = await fetchJsonWithRetry(`${baseUrl}?${qs}`, signal);
      const page = parseOrderLinesPage(raw);
      collected.push(...page.items);
      nextToken = advanceNextToken(page.nextToken, seenTokens);
    } while (nextToken && !signal.aborted);
    return collected;
  }

  private applyShowAndSellData(raw: unknown): void {
    const data = raw as ShowAndSellDataset;
    this.ssDataset = data;
    if (!this.selectedVersion || this.availableVersions.length === 0) {
      this.availableVersions = arrOrEmpty(data.availableFinalizationVersions);
    }
  }

  private handleShowAndSellFailure(err: unknown, signal: AbortSignal, startEpoch: number): void {
    if (!this.isMainRunCurrent(signal, startEpoch) || !shouldApplyLoadError(signal, err)) return;
    this.ssDataset = null;
    this.datasetError = true;
    this.finishMainLoad();
  }

  private async loadShowAndSell(): Promise<void> {
    const signal = this.beginSignal();
    const startEpoch = getAuthEpoch();
    this.loading = true;
    this.datasetError = false;
    this.render();
    try {
      if (!this.showAndSellId) throw new Error('Missing Show & Sell id');
      const url = buildShowAndSellDatasetUrl(this.showAndSellId, this.selectedVersion);
      const raw = await fetchJsonWithRetry(url, signal);
      if (!this.isMainRunCurrent(signal, startEpoch)) return;
      this.applyShowAndSellData(raw);
      this.finishMainLoad();
    } catch (err: unknown) {
      this.handleShowAndSellFailure(err, signal, startEpoch);
    }
  }

  private handleExportFailure(err: unknown, signal: AbortSignal, startEpoch: number): void {
    if (!this.isRunActive(signal, startEpoch) || isAbortError(err)) return;
    showToast('Failed to download Excel file. Please try again.', 'error');
  }

  private async handleDownloadXLSX(): Promise<void> {
    const controller = this.beginExportController();
    const startEpoch = getAuthEpoch();
    try {
      await downloadAsXLSX(this.orders, this.campaignId, () => this.isExportRunCurrent(controller, startEpoch));
    } catch (err: unknown) {
      this.handleExportFailure(err, controller.signal, startEpoch);
    } finally {
      this.finishExport(controller);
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
      if (this.isConnected) downloadAsCSV(this.orders, this.campaignId);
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
    // Standalone campaign /reports error state is locked to the Phase 0 visual baseline
    // (which surfaces the error via toast); Unit-joined campaigns render inline Retry.
    if (this.ordersError && this.unitCampaignId) {
      return buildErrorWithRetry('Unable to load orders for this campaign.', () => void this.loadOrders());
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

  private buildScoutSection(): HTMLElement {
    if (this.scoutError) {
      return buildErrorWithRetry('Unable to load Show & Sell credits and shifts.', () => void this.loadScoutDataset());
    }
    if (!this.scoutDataset) {
      return el('section', { className: 'kw-scout-report-section', children: [createSpinner()] });
    }
    const report = buildScoutCampaignReport(this.scoutDataset);
    const sectionChildren: Node[] = [el('h5', { className: 'kw-h5', text: 'Show & Sell, Custody & Shifts' })];
    if (this.canCalendar) {
      const icsBtn = el('button', {
        className: 'kw-btn kw-btn--outlined kw-btn--sm kw-no-print',
        text: 'Download Shifts (.ics)',
        attrs: { type: 'button', 'data-shifts-ics': '' },
      });
      icsBtn.addEventListener('click', () => void this.handleDownloadShiftsIcs());
      sectionChildren.push(el('div', { className: 'kw-report-toolbar kw-no-print', children: [icsBtn] }));
    }
    sectionChildren.push(tableSection(report.creditsTable));
    sectionChildren.push(tableSection(report.custodyTable));
    sectionChildren.push(tableSection(report.shiftsTable));
    return el('section', { className: 'kw-scout-report-section kw-stack', children: sectionChildren });
  }

  private isIcsRunCurrent(controller: AbortController, startEpoch: number): boolean {
    return this.icsAbort === controller && this.isRunActive(controller.signal, startEpoch);
  }

  private handleIcsFailure(err: unknown, controller: AbortController, startEpoch: number): void {
    if (!this.isIcsRunCurrent(controller, startEpoch) || !shouldApplyLoadError(controller.signal, err)) return;
    showToast('Failed to generate calendar invite.', 'error');
  }

  private async fetchCalendarData(signal: AbortSignal): Promise<CalendarDataResponse> {
    const url = `/api/v1/datasets/scout-campaigns/${encodeURIComponent(this.campaignId)}/calendar-data`;
    const res = await authenticatedFetch(url, { signal });
    if (!res.ok) throw new Error(`Calendar data failed (${res.status})`);
    return (await res.json()) as CalendarDataResponse;
  }

  private finishIcsDownload(controller: AbortController): void {
    if (this.icsAbort === controller) this.icsAbort = null;
  }

  private async handleDownloadShiftsIcs(): Promise<void> {
    this.icsAbort?.abort();
    const controller = new AbortController();
    const startEpoch = getAuthEpoch();
    this.icsAbort = controller;
    try {
      const data = await this.fetchCalendarData(controller.signal);
      if (!this.isIcsRunCurrent(controller, startEpoch)) return;
      const count = downloadCalendarEntries(data);
      if (count === 0) showToast('No shifts available for calendar download.', 'info');
    } catch (err: unknown) {
      this.handleIcsFailure(err, controller, startEpoch);
    } finally {
      this.finishIcsDownload(controller);
    }
  }

  private async handleModelXlsx(tables: ReportTableModel[], fileName: string): Promise<void> {
    const controller = this.beginExportController();
    const startEpoch = getAuthEpoch();
    try {
      await downloadTablesAsXLSX(tables, fileName, () => this.isExportRunCurrent(controller, startEpoch));
    } catch (err: unknown) {
      this.handleExportFailure(err, controller.signal, startEpoch);
    } finally {
      this.finishExport(controller);
    }
  }

  private buildModelToolbar(onCsv: () => void, onXlsx: () => Promise<void>): HTMLDivElement {
    const csvBtn = el('button', {
      className: 'kw-btn kw-btn--outlined kw-btn--sm',
      text: 'CSV',
      attrs: { type: 'button', 'data-report-export': 'csv' },
    });
    const xlsxBtn = el('button', {
      className: 'kw-btn kw-btn--outlined kw-btn--sm',
      text: 'XLSX',
      attrs: { type: 'button', 'data-report-export': 'xlsx' },
    });
    const printBtn = el('button', {
      className: 'kw-btn kw-btn--outlined kw-btn--sm',
      text: 'Print',
      attrs: { type: 'button', 'data-report-export': 'print' },
    });
    csvBtn.addEventListener('click', onCsv);
    xlsxBtn.addEventListener('click', () => {
      void onXlsx();
    });
    printBtn.addEventListener('click', () => window.print());
    return el('div', {
      className: 'kw-report-toolbar kw-no-print',
      attrs: { role: 'toolbar', 'aria-label': 'Report export and print actions' },
      children: [csvBtn, xlsxBtn, printBtn],
    });
  }

  private renderUnitCampaign(): void {
    const wrapper = el('div', { className: 'kw-report-viewer kw-report-viewer--printable kw-stack' });
    if (this.loading) {
      wrapper.appendChild(el('div', { className: 'kw-reports-loading', children: [createSpinner()] }));
      this.appendChild(wrapper);
      return;
    }
    if (this.datasetError) {
      wrapper.appendChild(
        buildErrorWithRetry(
          'Unable to load complete Unit Campaign report data. No partial report was generated.',
          () => void this.loadUnitCampaign(),
        ),
      );
      this.appendChild(wrapper);
      return;
    }
    const ds = this.ucDataset!;
    const activeTable = this.buildUnitTabTable(this.activeTab, ds);
    const boldHeader = primaryCouncilHeader(ds.unit.councilNeedBasis);
    const subtabButtons = UNIT_REPORT_TABS.map((tab) =>
      el('button', {
        className: tab === this.activeTab ? 'kw-report-subtab kw-report-subtab--active' : 'kw-report-subtab',
        text: tab,
        attrs: { type: 'button', 'aria-pressed': tab === this.activeTab ? 'true' : 'false' },
      }),
    );
    const subtabWrap = el('div', { className: 'kw-report-subtabs kw-no-print', children: subtabButtons });
    subtabButtons.forEach((btn, idx) => {
      btn.addEventListener('click', () => {
        this.activeTab = UNIT_REPORT_TABS[idx];
        this.render();
      });
    });
    const toolbar = this.buildModelToolbar(
      () => downloadTableAsCSV(activeTable),
      () => this.handleModelXlsx([activeTable], activeTable.fileName),
    );
    const boldForActive = this.activeTab === 'Inventory & Council Needs' ? boldHeader : '';
    this.appendChild(
      el('div', {
        className: 'kw-report-viewer kw-report-viewer--printable kw-stack',
        children: [
          el('h5', { className: 'kw-h5', text: `${textOr(ds.unitCampaign.campaignName, 'Unit Campaign')} Reports` }),
          subtabWrap,
          toolbar,
          tableSection(activeTable, boldForActive),
        ],
      }),
    );
  }

  private buildUnitTabTable(tab: UnitReportTab, ds: UnitCampaignDataset): ReportTableModel {
    if (tab === 'Sellers') return buildSellerReport(ds, this.orderLines);
    if (tab === 'Inventory & Council Needs') return buildInventoryAndCouncilReport(ds, this.orderLines);
    if (tab === 'We Owe') return buildWeOweReport(ds);
    return buildUnitShowAndSellSummaryReport(ds);
  }

  private buildSnapshotSelect(): HTMLLabelElement {
    const ds = this.ssDataset!;
    const select = el('select', {
      className: 'kw-select',
      attrs: { 'data-snapshot-select': '' },
    });
    const liveOption = el('option', { text: 'Live / Current', attrs: { value: '' } });
    liveOption.selected = this.selectedVersion === '';
    select.appendChild(liveOption);
    const versions =
      this.availableVersions.length > 0 ? this.availableVersions : arrOrEmpty(ds.availableFinalizationVersions);
    for (const item of versions) {
      const info = versionOptionInfo(item);
      const option = el('option', { text: info.label, attrs: { value: info.value } });
      option.selected = this.selectedVersion === info.value;
      select.appendChild(option);
    }
    select.addEventListener('change', () => {
      this.selectedVersion = select.value;
      void this.loadShowAndSell();
    });
    return el('label', { className: 'kw-label kw-report-select-label', children: ['Snapshot Version', select] });
  }

  private renderShowAndSell(): void {
    const wrapper = el('div', { className: 'kw-report-viewer kw-report-viewer--printable kw-stack' });
    if (this.loading) {
      wrapper.appendChild(el('div', { className: 'kw-reports-loading', children: [createSpinner()] }));
      this.appendChild(wrapper);
      return;
    }
    if (this.datasetError) {
      wrapper.appendChild(
        buildErrorWithRetry('Unable to load Show & Sell report dataset.', () => void this.loadShowAndSell()),
      );
      this.appendChild(wrapper);
      return;
    }
    const report = buildShowAndSellReport(this.ssDataset!);
    const summaryGrid = el('div', {
      className: 'kw-report-summary-grid',
      children: report.summary.map((metric) =>
        el('div', {
          className: metric.emphasis ? 'kw-report-metric kw-report-metric--emphasized' : 'kw-report-metric',
          children: [
            el('div', { className: 'kw-report-metric__label', text: metric.label }),
            el('div', { className: 'kw-report-metric__value', text: metric.value }),
            ...(metric.detail ? [el('div', { className: 'kw-report-metric__detail', text: metric.detail })] : []),
          ],
        }),
      ),
    });
    const toolbar = this.buildModelToolbar(
      () => downloadTablesAsCSV(report.tables, `show-and-sell-${this.ssDataset!.event.showAndSellId}`),
      () => this.handleModelXlsx(report.tables, `show-and-sell-${this.ssDataset!.event.showAndSellId}`),
    );
    wrapper.appendChild(
      el('div', { className: 'kw-report-controls kw-no-print', children: [this.buildSnapshotSelect(), toolbar] }),
    );
    wrapper.appendChild(summaryGrid);
    for (const table of report.tables) wrapper.appendChild(tableSection(table));
    this.appendChild(wrapper);
  }

  private render(): void {
    clearEl(this);
    if (this.mode === 'unit-campaign') {
      this.renderUnitCampaign();
      return;
    }
    if (this.mode === 'show-and-sell') {
      this.renderShowAndSell();
      return;
    }
    const children: Node[] = [buildAboutSection()];
    if (window.innerWidth < DESKTOP_BREAKPOINT) {
      children.push(buildMobileWarning());
    }
    children.push(this.buildTableSection());
    if (this.unitCampaignId) children.push(this.buildScoutSection());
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
  isActive?: boolean;
}

export interface PrintSheetActiveSale {
  saleAt: string;
  buyerName?: string;
  paymentDisplayName: string;
  otherDetails?: string;
  itemsSummary: string;
  totalCents: number;
}

export interface PrintSheetsConfig {
  locationName: string;
  address?: string | null;
  dateRange: string;
  unitTimezone?: string;
  products: PrintSheetProduct[];
  paymentMethods: PrintSheetPaymentMethod[];
  activeSales?: PrintSheetActiveSale[];
}

type PrintTabKey = 'sales' | 'payment';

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
  const timer = setTimeout(() => controller.abort(), QR_FETCH_TIMEOUT_MS);
  const onOuterAbort = (): void => {
    clearTimeout(timer);
    controller.abort();
  };
  outer.addEventListener('abort', onOuterAbort, { once: true });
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
  const base = raw.replace(/^.*[/\\]/, '');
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

const BUILTIN_PRINT_METHODS = ['Cash', 'Check', 'Other'] as const;

function isBuiltinPrintMethod(name: string): boolean {
  return name === 'Cash' || name === 'Check' || name === 'Other';
}

function buildPrintPaymentMethods(methods: PrintSheetPaymentMethod[]): PrintSheetPaymentMethod[] {
  const candidates: PrintSheetPaymentMethod[] = [
    ...BUILTIN_PRINT_METHODS.map((displayName) => ({ displayName })),
    ...methods.filter((m) => m.isActive !== false),
  ];
  const seen = new Set<string>();
  const out: PrintSheetPaymentMethod[] = [];
  for (const candidate of candidates) {
    if (seen.has(candidate.displayName)) continue;
    seen.add(candidate.displayName);
    out.push(candidate);
  }
  return out;
}

function formatZonedIso(iso: string, timezone?: string): string {
  const formatter = timezone ? createZoneFormatter(timezone) : null;
  if (!formatter) return iso;
  const parts = readDateParts(new Date(iso), formatter);
  return `${parts.year}-${parts.month}-${parts.day} ${parts.hour}:${parts.minute}:${parts.second} ${parts.timeZoneName}`;
}

function buildPrintTable(ariaLabel: string, headers: string[], rows: HTMLTableRowElement[]): HTMLDivElement {
  return el('div', {
    className: 'kw-table-wrap',
    attrs: { tabindex: '0', role: 'region', 'aria-label': ariaLabel },
    children: [
      el('table', {
        className: 'kw-table kw-table--compact',
        children: [
          el('thead', {
            children: [el('tr', { children: headers.map((h) => el('th', { text: h, attrs: { scope: 'col' } })) })],
          }),
          el('tbody', { children: rows }),
        ],
      }),
    ],
  });
}

function buildActiveSaleRow(sale: PrintSheetActiveSale): HTMLTableRowElement {
  return el('tr', {
    children: [
      el('td', { text: sale.saleAt }),
      el('td', { text: sale.buyerName?.trim() ? sale.buyerName : 'Walk-up' }),
      el('td', {
        children: [
          sale.paymentDisplayName,
          sale.otherDetails ? el('div', { className: 'kw-caption kw-text-muted', text: sale.otherDetails }) : null,
        ],
      }),
      el('td', { text: sale.itemsSummary }),
      el('td', { className: 'kw-text-right kw-font-bold', text: formatCents(sale.totalCents) }),
    ],
  });
}

function buildRecordedSalesSection(sales: PrintSheetActiveSale[]): HTMLElement {
  const totalCents = sales.reduce((sum, sale) => sum + sale.totalCents, 0);
  return el('section', {
    className: 'kw-print-section',
    children: [
      el('h3', { className: 'kw-h6', text: 'Active Recorded Sales' }),
      buildPrintTable(
        'Active recorded sales table',
        ['Sale Time', 'Buyer', 'Payment Method', 'Items', 'Total'],
        sales.map(buildActiveSaleRow),
      ),
      el('p', {
        className: 'kw-body1 kw-font-bold',
        text: `Total: ${formatCents(totalCents)}`,
        attrs: { 'data-print-sales-total': '' },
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

  private downloadIcs(): void {
    try {
      downloadSignupsIcs([this.buildIcsInput()], this.buildFileName());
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
  private tabs: Array<{ key: PrintTabKey; btn: HTMLButtonElement; panel: HTMLDivElement }> = [];

  private readonly handleAuthCleared = (): void => {
    this.abortController?.abort();
    this.abortController = null;
    this.cachedConfig = null;
    this.qrSlots = [];
    this.tabs = [];
    this.removeAttribute('data-qr-ready');
    clearEl(this);
  };

  connectedCallback(): void {
    document.addEventListener('kw:auth-cleared', this.handleAuthCleared);
    this.abortController?.abort();
    this.removeAttribute('data-qr-ready');
    const parsed = readPrintConfig(this);
    if (parsed) this.cachedConfig = parsed;
    const config = this.cachedConfig;
    clearEl(this);
    this.qrSlots = [];
    this.tabs = [];
    if (!config) {
      this.appendChild(createCallout('error', 'Unable to load print sheet configuration.'));
      return;
    }
    this.renderSheet(config);
    void this.embedQrCodes();
  }

  disconnectedCallback(): void {
    document.removeEventListener('kw:auth-cleared', this.handleAuthCleared);
    this.abortController?.abort();
    this.abortController = null;
  }

  private buildHeader(config: PrintSheetsConfig): HTMLElement {
    const metaChildren: Node[] = [el('p', { className: 'kw-body1 kw-font-bold', text: config.dateRange })];
    if (config.address?.trim()) {
      metaChildren.push(el('p', { className: 'kw-body2', text: config.address.trim() }));
    }
    return el('header', {
      className: 'kw-print-sheets__header',
      children: [
        el('h2', { className: 'kw-h5', text: config.locationName }),
        el('div', { className: 'kw-print-sheets__meta', children: metaChildren }),
      ],
    });
  }

  private buildPaymentQrSection(methods: PrintSheetPaymentMethod[]): HTMLElement {
    const cards = buildPrintPaymentMethods(methods).map((method) => {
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
        el('h3', { className: 'kw-h6', text: 'Payment Help Sheet' }),
        el('div', { className: 'kw-print-qr-grid', children: cards }),
      ],
    });
  }

  private buildSalesPanel(config: PrintSheetsConfig): HTMLDivElement {
    return el('div', {
      className: 'kw-print-sheets__panel kw-stack',
      attrs: { role: 'tabpanel', id: 'kw-print-panel-sales', 'aria-labelledby': 'kw-print-tab-sales', 'data-print-panel': 'sales' },
      children: [
        buildPrintProductsSection(config.products),
        buildRecordedSalesSection(config.activeSales ?? []),
      ],
    });
  }

  private buildPaymentPanel(config: PrintSheetsConfig): HTMLDivElement {
    const generatedAt = formatZonedIso(new Date().toISOString(), config.unitTimezone);
    return el('div', {
      className: 'kw-print-sheets__panel kw-stack',
      attrs: {
        role: 'tabpanel',
        id: 'kw-print-panel-payment',
        'aria-labelledby': 'kw-print-tab-payment',
        'data-print-panel': 'payment',
        hidden: true,
      },
      children: [
        this.buildPaymentQrSection(config.paymentMethods),
        el('p', {
          className: 'kw-body2 kw-text-muted',
          text: `Generated ${generatedAt}`,
          attrs: { 'data-print-timestamp': '' },
        }),
      ],
    });
  }

  private buildTabbedPanels(config: PrintSheetsConfig): HTMLDivElement {
    const salesBtn = el('button', {
      className: 'kw-tab kw-tab--active',
      text: 'Sales Sheet',
      attrs: {
        type: 'button',
        role: 'tab',
        id: 'kw-print-tab-sales',
        'aria-selected': 'true',
        'aria-controls': 'kw-print-panel-sales',
        'data-print-tab': 'sales',
      },
    });
    const paymentBtn = el('button', {
      className: 'kw-tab',
      text: 'Payment Help Sheet',
      attrs: {
        type: 'button',
        role: 'tab',
        id: 'kw-print-tab-payment',
        'aria-selected': 'false',
        'aria-controls': 'kw-print-panel-payment',
        'data-print-tab': 'payment',
      },
    });
    const salesPanel = this.buildSalesPanel(config);
    const paymentPanel = this.buildPaymentPanel(config);
    this.tabs = [
      { key: 'sales', btn: salesBtn, panel: salesPanel },
      { key: 'payment', btn: paymentBtn, panel: paymentPanel },
    ];
    salesBtn.addEventListener('click', () => this.setActiveTab('sales'));
    paymentBtn.addEventListener('click', () => this.setActiveTab('payment'));
    const tablist = el('div', {
      className: 'kw-tabs kw-no-print',
      attrs: { role: 'tablist', 'aria-label': 'Printable sheets' },
      children: [salesBtn, paymentBtn],
    });
    return el('div', { className: 'kw-print-sheets__body kw-stack', children: [tablist, salesPanel, paymentPanel] });
  }

  private setActiveTab(activeKey: PrintTabKey): void {
    for (const tab of this.tabs) {
      const isActive = tab.key === activeKey;
      tab.btn.classList.toggle('kw-tab--active', isActive);
      tab.btn.setAttribute('aria-selected', String(isActive));
      tab.panel.hidden = !isActive;
    }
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
      children: [toolbar, this.buildHeader(config), this.buildTabbedPanels(config)],
    });
    this.appendChild(root);
  }

  private isQrSignalActive(signal: AbortSignal, startEpoch: number): boolean {
    return !signal.aborted && this.isConnected && getAuthEpoch() === startEpoch;
  }

  private renderMissingQrSlot(
    method: PrintSheetPaymentMethod,
    container: HTMLDivElement,
    signal: AbortSignal,
    startEpoch: number,
  ): void {
    if (!this.isQrSignalActive(signal, startEpoch)) return;
    if (!isBuiltinPrintMethod(method.displayName)) {
      container.appendChild(el('p', { className: 'kw-body2 kw-text-muted', text: 'No QR code' }));
    }
  }

  private async populateQrSlot(
    method: PrintSheetPaymentMethod,
    container: HTMLDivElement,
    signal: AbortSignal,
    startEpoch: number,
  ): Promise<void> {
    if (!method.qrCodeUrl) {
      this.renderMissingQrSlot(method, container, signal, startEpoch);
      return;
    }
    const dataUrl = await fetchQrDataUrl(method.qrCodeUrl, signal);
    if (!this.isQrSignalActive(signal, startEpoch)) return;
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
    const startEpoch = getAuthEpoch();
    this.abortController = controller;
    await Promise.all(
      this.qrSlots.map(({ method, container }) =>
        this.populateQrSlot(method, container, controller.signal, startEpoch),
      ),
    );
    if (this.abortController !== controller || !this.isQrSignalActive(controller.signal, startEpoch)) return;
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
