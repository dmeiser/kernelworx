import { buildSignupIcsFilename, downloadSignupsIcs, type SignupIcsInput } from '../lib/buildSignupIcs';
import {
  buildScoutReportTables,
  buildShowAndSellReport,
  buildUnitInventoryTabReport,
  buildUnitSellerTabReport,
  buildUnitShowSellTabReport,
  buildUnitWeOweTabReport,
  formatReportDate,
  formatReportTitle,
  titleCaseStatus,
  type ScoutReportTablesModel,
  type WeOweFilterValue,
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
import { createZoneFormatter, formatTimestampInTimezone, readDateParts } from '../lib/timezone';
import { isSafeQrImageUrl } from '../lib/urlSafety';
import type {
  CalendarDataEntry,
  CalendarDataResponse,
  ReportAddress,
  ReportCell,
  ReportOrder,
  ReportSummaryMetric,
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

type ViewerMode = 'campaign' | 'unit-campaign' | 'show-and-sell' | 'scout-report';
type UnitReportTab = 'show-sell' | 'seller' | 'inventory' | 'we-owe';

const UNIT_REPORT_TAB_DEFS: ReadonlyArray<{ key: UnitReportTab; label: string; testId: string }> = [
  { key: 'show-sell', label: 'Show & Sell', testId: 'unit-report-tab-show-sell' },
  { key: 'seller', label: 'Seller Report', testId: 'unit-report-tab-seller' },
  { key: 'inventory', label: 'Inventory & Council Needs', testId: 'unit-report-tab-inventory' },
  { key: 'we-owe', label: 'We Owe', testId: 'unit-report-tab-we-owe' },
];

const EMPTY_TABLE_NOTE = 'No entries to display for this section.';
const WE_OWE_FILTER_OPTIONS: readonly WeOweFilterValue[] = ['All', 'Open', 'Closed'];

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
  if (raw === 'scout-report') return 'scout-report';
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
  boldIdx: number,
): HTMLTableCellElement[] {
  return cells.map((cell, idx) => {
    const baseClass = alignClass(table, idx);
    const boldClass = idx === boldIdx ? 'kw-font-bold' : '';
    const className = [baseClass, boldClass].filter(Boolean).join(' ');
    return el('td', {
      ...(className ? { className } : {}),
      text: cellText(cell),
      attrs: { 'data-label': table.headers[idx] },
    });
  });
}

function buildReportFooterSection(table: ReportTableModel): HTMLTableSectionElement | null {
  const footer = table.footer;
  if (!footer) return null;
  const cells = renderCells(table, footer, -1).map((cellEl, idx) => {
    const classes: string[] = [];
    if (idx === 0) classes.push('kw-report-footer-title');
    if (cellText(footer[idx]).trim() === '') classes.push('kw-report-footer-empty');
    if (classes.length > 0) cellEl.classList.add(...classes);
    return cellEl;
  });
  return el('tfoot', { children: [el('tr', { className: 'kw-report-summary-row', children: cells })] });
}

export function buildReportTableElement(table: ReportTableModel, boldHeader = ''): HTMLDivElement {
  const boldIdx = table.headers.indexOf(boldHeader);
  const isWide = table.headers.length >= 9;
  const headCells = table.headers.map((header, idx) =>
    el('th', {
      ...(alignClass(table, idx) ? { className: alignClass(table, idx) } : {}),
      text: header,
      attrs: { scope: 'col' },
    }),
  );
  const bodyRows = table.rows.map((row) => el('tr', { children: renderCells(table, row, boldIdx) }));
  const tableChildren: HTMLTableSectionElement[] = [
    el('thead', { children: [el('tr', { children: headCells })] }),
    el('tbody', { children: bodyRows }),
  ];
  const footerSection = buildReportFooterSection(table);
  if (footerSection) tableChildren.push(footerSection);
  return el('div', {
    className: isWide ? 'kw-table-wrap kw-table-wrap--wide' : 'kw-table-wrap',
    attrs: { tabindex: '0', role: 'region', 'aria-label': table.title },
    children: [
      el('table', {
        className: isWide ? 'kw-table kw-table--stack-mobile kw-table--sticky-first' : 'kw-table kw-table--stack-mobile',
        children: tableChildren,
      }),
    ],
  });
}

function buildQuietEmptyNote(text: string = EMPTY_TABLE_NOTE): HTMLParagraphElement {
  return el('p', { className: 'kw-report-empty-note', text });
}

function appendWideTableHint(children: Node[], table: ReportTableModel): void {
  if (table.headers.length < 9) return;
  children.push(
    el('p', {
      className: 'kw-caption kw-text-muted kw-wide-table-hint',
      text: 'Scroll horizontally to view all columns',
    }),
  );
}

function tableEmptyNoteText(table: ReportTableModel): string {
  return table.emptyNote ?? EMPTY_TABLE_NOTE;
}

function buildTableSectionHeading(table: ReportTableModel, headerActions?: HTMLElement): Node {
  const titleEl = el('h6', { className: 'kw-h6', text: table.title });
  if (!headerActions) return titleEl;
  return el('div', { className: 'kw-row kw-row--between', children: [titleEl, headerActions] });
}

export function tableSection(
  table: ReportTableModel,
  boldHeader = '',
  quietEmpty = false,
  headerActions?: HTMLElement,
): HTMLElement {
  const children: Node[] = [buildTableSectionHeading(table, headerActions)];
  if (quietEmpty && table.rows.length === 0) {
    children.push(buildQuietEmptyNote(tableEmptyNoteText(table)));
  } else {
    appendWideTableHint(children, table);
    children.push(buildReportTableElement(table, boldHeader));
  }
  return el('section', {
    className: 'kw-report-table-section kw-stack',
    children,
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

function stackDataLabel(label: string, stackMobile: boolean): Record<string, string> | undefined {
  return stackMobile ? { 'data-label': label } : undefined;
}

function buildProductCell(
  order: NormalizedReportOrder,
  product: string,
  stackMobile: boolean,
): HTMLTableCellElement {
  const totalQuantity = sumProductQuantity(order, product);
  return el('td', {
    className: 'kw-text-center',
    text: totalQuantity > 0 ? String(totalQuantity) : '-',
    attrs: stackDataLabel(product, stackMobile),
  });
}

function buildOrderRow(
  order: NormalizedReportOrder,
  allProducts: string[],
  stackMobile: boolean,
): HTMLTableRowElement {
  return el('tr', {
    children: [
      el('td', { text: order.customerName, attrs: stackDataLabel('Name', stackMobile) }),
      el('td', { text: formatPhone(order.customerPhone), attrs: stackDataLabel('Phone', stackMobile) }),
      el('td', { children: [buildAddressCellContent(order.customerAddress)], attrs: stackDataLabel('Address', stackMobile) }),
      ...allProducts.map((product) => buildProductCell(order, product, stackMobile)),
      el('td', {
        className: 'kw-text-right kw-font-bold',
        text: formatCents(order.totalAmountCents),
        attrs: stackDataLabel('Total', stackMobile),
      }),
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

type StackedOrdersSpec = {
  showPhone: boolean;
  showAddress: boolean;
  allProducts: string[];
  sortedOrders: NormalizedReportOrder[];
};

function orderHasPhone(order: NormalizedReportOrder): boolean {
  return (order.customerPhone || '').trim().length > 0;
}

function orderHasAddress(order: NormalizedReportOrder): boolean {
  return order.customerAddress != null && buildAddressLines(order.customerAddress).length > 0;
}

function compareStackedOrders(a: NormalizedReportOrder, b: NormalizedReportOrder): number {
  const dateA = textOr(a.orderDate, '');
  const dateB = textOr(b.orderDate, '');
  if (dateA !== dateB) return dateA < dateB ? 1 : -1;
  const nameCmp = a.customerName.localeCompare(b.customerName);
  if (nameCmp !== 0) return nameCmp;
  return textOr(a.orderId, '').localeCompare(textOr(b.orderId, ''));
}

function buildStackedOrdersSpec(orders: NormalizedReportOrder[]): StackedOrdersSpec {
  return {
    showPhone: orders.some(orderHasPhone),
    showAddress: orders.some(orderHasAddress),
    allProducts: getAllProducts(orders),
    sortedOrders: [...orders].sort(compareStackedOrders),
  };
}

function buildStackedHeaderCell(label: string, extraClass = ''): HTMLTableCellElement {
  return el('th', {
    ...(extraClass ? { className: extraClass } : {}),
    attrs: { scope: 'col' },
    children: [el('strong', { text: label })],
  });
}

function buildStackedOrdersHead(spec: StackedOrdersSpec): HTMLTableSectionElement {
  const headerCells: HTMLTableCellElement[] = [
    buildStackedHeaderCell('Name'),
    buildStackedHeaderCell('Order Date'),
  ];
  if (spec.showPhone) headerCells.push(buildStackedHeaderCell('Phone'));
  if (spec.showAddress) headerCells.push(buildStackedHeaderCell('Address'));
  for (const product of spec.allProducts) headerCells.push(buildStackedHeaderCell(product, 'kw-text-center'));
  headerCells.push(buildStackedHeaderCell('Total', 'kw-text-right'));
  return el('thead', {
    children: [el('tr', { className: 'kw-table-head-muted', children: headerCells })],
  });
}

function buildStackedPhoneCell(order: NormalizedReportOrder): HTMLTableCellElement {
  const phone = order.customerPhone || '';
  return el('td', {
    text: phone.trim() ? formatPhone(phone) : '—',
    attrs: { 'data-label': 'Phone' },
  });
}

function buildStackedAddressCell(order: NormalizedReportOrder): HTMLTableCellElement {
  return el('td', {
    children: [orderHasAddress(order) ? buildAddressCellContent(order.customerAddress) : '—'],
    attrs: { 'data-label': 'Address' },
  });
}

function buildStackedOrderRow(order: NormalizedReportOrder, spec: StackedOrdersSpec): HTMLTableRowElement {
  const cells: HTMLTableCellElement[] = [
    el('td', { text: order.customerName, attrs: { 'data-label': 'Name' } }),
    el('td', { text: formatReportDate(order.orderDate), attrs: { 'data-label': 'Order Date' } }),
  ];
  if (spec.showPhone) cells.push(buildStackedPhoneCell(order));
  if (spec.showAddress) cells.push(buildStackedAddressCell(order));
  for (const product of spec.allProducts) cells.push(buildProductCell(order, product, true));
  cells.push(
    el('td', {
      className: 'kw-text-right kw-font-bold',
      text: formatCents(order.totalAmountCents),
      attrs: { 'data-label': 'Total' },
    }),
  );
  return el('tr', { children: cells });
}

function buildStackedOrdersTable(orders: NormalizedReportOrder[]): HTMLDivElement {
  const spec = buildStackedOrdersSpec(orders);
  const rows = spec.sortedOrders.map((order) => buildStackedOrderRow(order, spec));
  return el('div', {
    className: 'kw-table-wrap',
    attrs: { tabindex: '0', role: 'region', 'aria-label': 'Campaign orders table' },
    children: [
      el('table', {
        className: 'kw-table kw-table--compact kw-table--stack-mobile',
        children: [buildStackedOrdersHead(spec), el('tbody', { children: rows })],
      }),
    ],
  });
}

function buildOrdersTable(orders: NormalizedReportOrder[], stackMobile: boolean): HTMLDivElement {
  if (stackMobile) return buildStackedOrdersTable(orders);
  const allProducts = getAllProducts(orders);
  const rows = orders.map((order) => buildOrderRow(order, allProducts, stackMobile));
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
    unitDisplayName: entry.unitDisplayName ?? data.unitDisplayName,
    campaignName: entry.campaignName ?? data.campaignName,
    slotLabel: entry.slotLabel,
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

function unitTimezoneOrUtc(unitTz?: string): string {
  return textOr(unitTz, 'UTC');
}

function buildReportTimestamp(timezone: string): string {
  const stamp = formatTimestampInTimezone(new Date(), timezone);
  return `Generated at: ${textOr(stamp, new Date().toISOString())}`;
}

function showWeOweTab(ds: UnitCampaignDataset): boolean {
  return ds.weOwe.length > 0 || ds.events.some((event) => Boolean(event.weOweEnabled));
}

function buildSummaryChips(metrics: ReportSummaryMetric[]): HTMLDivElement {
  return el('div', {
    className: 'kw-report-chips',
    children: metrics.map((metric) =>
      el('div', {
        className: metric.emphasis ? 'kw-report-chip kw-report-chip--emphasized' : 'kw-report-chip',
        children: [
          el('span', { className: 'kw-report-chip__label', text: metric.label }),
          ' ',
          el('strong', { className: 'kw-report-chip__value', text: metric.value }),
        ],
      }),
    ),
  });
}

function buildReportHeader(options: {
  title: string;
  generatedAtText: string;
  generatedAtTestId: string;
  refreshTestId: string;
  onRefresh: () => void;
}): HTMLElement {
  const refreshBtn = el('button', {
    className: 'kw-btn kw-btn--outlined kw-btn--sm kw-no-print',
    text: 'Refresh',
    attrs: { type: 'button', 'data-testid': options.refreshTestId },
  });
  refreshBtn.addEventListener('click', options.onRefresh);
  return el('div', {
    className: 'kw-report-header',
    children: [
      el('div', {
        className: 'kw-report-header__meta',
        children: [
          el('h5', { className: 'kw-h5', text: options.title }),
          el('p', {
            className: 'kw-body2 kw-report-generated-at',
            text: options.generatedAtText,
            attrs: { 'data-testid': options.generatedAtTestId },
          }),
        ],
      }),
      el('div', { className: 'kw-report-header__actions kw-no-print', children: [refreshBtn] }),
    ],
  });
}

function buildActionButton(label: string, testId: string, onClick: () => void): HTMLButtonElement {
  const btn = el('button', {
    className: 'kw-btn kw-btn--outlined kw-btn--sm',
    text: label,
    attrs: { type: 'button', 'data-testid': testId },
  });
  btn.addEventListener('click', onClick);
  return btn;
}

function buildExportToolbar(buttons: HTMLButtonElement[]): HTMLDivElement {
  return el('div', { className: 'kw-report-toolbar kw-no-print', children: buttons });
}

function createIcsButtonElement(attrs: Record<string, string>): HTMLElement {
  const host = document.createElement('kw-ics-button');
  for (const [key, value] of Object.entries(attrs)) {
    host.setAttribute(key, value);
  }
  return host;
}

function buildShiftCalendarCell(icsAttrs: Record<string, string> | null): HTMLTableCellElement {
  return icsAttrs
    ? el('td', { attrs: { 'data-label': 'Calendar' }, children: [createIcsButtonElement(icsAttrs)] })
    : el('td', { text: '-', attrs: { 'data-label': 'Calendar' } });
}

function scoutShiftStatusSlug(status: string): string {
  const lower = status.toLowerCase();
  if (lower === 'active') return 'active';
  if (lower === 'cancelled') return 'cancelled';
  return 'default';
}

function buildScoutShiftCell(cell: ReportCell, idx: number, label: string): HTMLTableCellElement {
  const text = cellText(cell);
  if (idx === 2) {
    return el('td', {
      attrs: { 'data-label': label },
      children: [
        el('span', {
          className: `kw-status-chip kw-status-chip--${scoutShiftStatusSlug(text)}`,
          text,
        }),
      ],
    });
  }
  return el('td', { text, attrs: { 'data-label': label } });
}

function buildScoutShiftsTable(report: ScoutReportTablesModel): HTMLDivElement {
  const headers = [...report.shiftsTable.headers, 'Calendar'];
  const headRow = el('tr', {
    children: headers.map((header) => el('th', { text: header, attrs: { scope: 'col' } })),
  });
  const rows = report.shiftRows.map((shiftRow) => {
    const cells = shiftRow.cells.map((cell, idx) => buildScoutShiftCell(cell, idx, headers[idx]));
    cells.push(buildShiftCalendarCell(shiftRow.icsAttrs));
    return el('tr', { children: cells });
  });
  return el('div', {
    className: 'kw-table-wrap',
    attrs: { tabindex: '0', role: 'region', 'aria-label': report.shiftsTable.title },
    children: [
      el('table', {
        className: 'kw-table kw-table--stack-mobile',
        children: [el('thead', { children: [headRow] }), el('tbody', { children: rows })],
      }),
    ],
  });
}

export function buildScoutShiftsSection(report: ScoutReportTablesModel): HTMLElement {
  const heading = el('h6', { className: 'kw-h6', text: report.shiftsTable.title });
  if (report.shiftRows.length === 0) {
    const note = report.shiftsTable.emptyNote ?? EMPTY_TABLE_NOTE;
    return el('section', { className: 'kw-report-table-section kw-stack', children: [heading, buildQuietEmptyNote(note)] });
  }
  return el('section', {
    className: 'kw-report-table-section kw-stack',
    children: [heading, buildScoutShiftsTable(report)],
  });
}

function versionOptionInfo(item: number | { versionNumber: number; status: string }): { value: string; label: string } {
  if (typeof item === 'number') return { value: String(item), label: `v${item}` };
  return { value: String(item.versionNumber), label: `v${item.versionNumber} (${titleCaseStatus(item.status)})` };
}

function approvedVersionValue(versions: ShowAndSellDataset['availableFinalizationVersions']): string | null {
  for (const item of arrOrEmpty(versions)) {
    if (typeof item !== 'number' && item.status === 'APPROVED') return String(item.versionNumber);
  }
  return null;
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
  private scoutReportDataset: ScoutCampaignDataset | null = null;
  private availableVersions: ShowAndSellDataset['availableFinalizationVersions'] = [];
  private selectedVersion = '';
  private datasetError = false;
  private activeTab: UnitReportTab = 'show-sell';
  private weOweStatusFilter: WeOweFilterValue = 'All';

  private readonly handleAuthCleared = (): void => {
    this.abortAllControllers();
    this.orders = [];
    this.ordersError = false;
    this.ucDataset = null;
    this.orderLines = [];
    this.ssDataset = null;
    this.scoutDataset = null;
    this.scoutReportDataset = null;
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
    this.tableExpanded = Boolean(this.unitCampaignId) || window.innerWidth >= DESKTOP_BREAKPOINT;
    this.orders = [];
    this.ordersError = false;
    this.orderLines = [];
    this.availableVersions = [];
    this.loading = true;
    this.datasetError = false;
    this.ucDataset = null;
    this.ssDataset = null;
    this.scoutDataset = null;
    this.scoutReportDataset = null;
    this.scoutError = false;
    this.selectedVersion = (this.getAttribute('data-finalization-version') ?? '').trim();
    this.activeTab = 'show-sell';
    this.weOweStatusFilter = 'All';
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
    if (this.mode === 'scout-report') {
      void this.loadScoutReportDataset();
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

  private async collectOrderLines(baseUrl: string, signal: AbortSignal): Promise<UnitCampaignOrderLine[]> {    const collected: UnitCampaignOrderLine[] = [];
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
    this.autoSelectApprovedVersion(data);
  }

  private autoSelectApprovedVersion(data: ShowAndSellDataset): void {
    if (this.selectedVersion || data.event.status !== 'FINALIZED') return;
    const approved = approvedVersionValue(data.availableFinalizationVersions);
    if (approved !== null) this.selectedVersion = approved;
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

  private handleScoutReportFailure(err: unknown, signal: AbortSignal, startEpoch: number): void {
    if (!this.isMainRunCurrent(signal, startEpoch) || !shouldApplyLoadError(signal, err)) return;
    this.scoutReportDataset = null;
    this.datasetError = true;
    this.finishMainLoad();
  }

  private async loadScoutReportDataset(): Promise<void> {
    const signal = this.beginSignal();
    const startEpoch = getAuthEpoch();
    this.loading = true;
    this.datasetError = false;
    this.render();
    try {
      const url = `/api/v1/datasets/scout-campaigns/${encodeURIComponent(this.campaignId)}/dataset`;
      const raw = await fetchJsonWithRetry(url, signal);
      if (!this.isMainRunCurrent(signal, startEpoch)) return;
      this.scoutReportDataset = raw as ScoutCampaignDataset;
      this.finishMainLoad();
    } catch (err: unknown) {
      this.handleScoutReportFailure(err, signal, startEpoch);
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
    return buildOrdersTable(this.orders, Boolean(this.unitCampaignId));
  }

  private buildTableToggleButton(): HTMLButtonElement {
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
    return toggleBtn;
  }

  private buildTableSection(): HTMLDivElement {
    const children: Node[] = [this.buildTableToggleButton()];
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

  private buildScoutToolbar(report: ScoutReportTablesModel): HTMLDivElement {
    const csvBtn = buildActionButton('Download Combined CSV', 'download-scout-csv', () =>
      downloadTablesAsCSV(report.csvTables, report.fileName),
    );
    const xlsxBtn = buildActionButton('Download Combined XLSX', 'download-scout-xlsx', () =>
      void this.handleModelXlsx(report.xlsxTables, report.fileName),
    );
    const buttons: HTMLButtonElement[] = [csvBtn, xlsxBtn];
    if (this.canCalendar) {
      const icsBtn = el('button', {
        className: 'kw-btn kw-btn--outlined kw-btn--sm kw-no-print',
        text: 'Download Shifts (.ics)',
        attrs: { type: 'button', 'data-shifts-ics': '' },
      });
      icsBtn.addEventListener('click', () => void this.handleDownloadShiftsIcs());
      buttons.push(icsBtn);
    }
    return buildExportToolbar(buttons);
  }

  private buildScoutSection(): HTMLElement {
    if (this.scoutError) {
      return buildErrorWithRetry('Unable to load Show & Sell credits and shifts.', () => void this.loadScoutDataset());
    }
    if (!this.scoutDataset) {
      return el('section', { className: 'kw-scout-report-section', children: [createSpinner()] });
    }
    const merged: ScoutCampaignDataset = { ...this.scoutDataset, orders: this.orders };
    const report = buildScoutReportTables(merged);
    return el('section', {
      className: 'kw-scout-report-section kw-stack',
      children: [
        tableSection(report.approvedCreditsTable, '', true),
        tableSection(report.pendingHoursTable, '', true),
        tableSection(report.custodyTable, '', true),
        buildScoutShiftsSection(report),
      ],
    });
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
    const weOweAvailable = showWeOweTab(ds);
    if (this.activeTab === 'we-owe' && !weOweAvailable) this.activeTab = 'show-sell';
    const unitTz = unitTimezoneOrUtc(ds.unit.timezone);
    wrapper.appendChild(
      buildReportHeader({
        title: formatReportTitle(ds.unitCampaign.campaignName, ds.unitCampaign.campaignYear, 'Unit Campaign'),
        generatedAtText: buildReportTimestamp(unitTz),
        generatedAtTestId: 'report-generated-at',
        refreshTestId: 'report-refresh-btn',
        onRefresh: () => void this.loadUnitCampaign(),
      }),
    );
    wrapper.appendChild(this.buildUnitSubtabs(weOweAvailable));
    wrapper.appendChild(this.buildUnitTabContent(this.activeTab, ds));
    this.appendChild(wrapper);
  }

  private buildUnitSubtabs(weOweAvailable: boolean): HTMLDivElement {
    const defs = UNIT_REPORT_TAB_DEFS.filter((def) => def.key !== 'we-owe' || weOweAvailable);
    const subtabWrap = el('div', {
      className: 'kw-report-subtabs kw-no-print',
      attrs: { role: 'group', 'aria-label': 'Report sections' },
    });
    for (const def of defs) {
      const isActive = def.key === this.activeTab;
      const btn = el('button', {
        className: isActive ? 'kw-report-subtab kw-report-subtab--active' : 'kw-report-subtab',
        text: def.label,
        attrs: { type: 'button', 'aria-pressed': isActive ? 'true' : 'false', 'data-testid': def.testId },
      });
      btn.addEventListener('click', () => {
        this.activeTab = def.key;
        this.render();
      });
      subtabWrap.appendChild(btn);
    }
    return subtabWrap;
  }

  private buildUnitTabContent(tab: UnitReportTab, ds: UnitCampaignDataset): HTMLElement {
    if (tab === 'seller') return this.buildUnitSellerTabContent(ds);
    if (tab === 'inventory') return this.buildUnitInventoryTabContent(ds);
    if (tab === 'we-owe') return this.buildUnitWeOweTabContent(ds);
    return this.buildUnitShowSellTabContent(ds);
  }

  private buildUnitShowSellTabContent(ds: UnitCampaignDataset): HTMLElement {
    const model = buildUnitShowSellTabReport(ds);
    const csvBtn = buildActionButton('Download CSV', 'download-show-sell-csv', () =>
      downloadTableAsCSV(model.csvTable),
    );
    const xlsxBtn = buildActionButton('Download XLSX', 'download-show-sell-xlsx', () =>
      void this.handleModelXlsx(model.xlsxTables, model.fileName),
    );
    return el('div', {
      className: 'kw-stack',
      children: [buildSummaryChips(model.summary), buildExportToolbar([csvBtn, xlsxBtn]), tableSection(model.screenTable, '', true)],
    });
  }

  private buildUnitSellerTabContent(ds: UnitCampaignDataset): HTMLElement {
    const model = buildUnitSellerTabReport(ds, this.orderLines);
    const sellerCsvBtn = buildActionButton('Download Seller CSV', 'download-seller-csv', () =>
      downloadTableAsCSV(model.summaryCsvTable),
    );
    const sellerXlsxBtn = buildActionButton('Download Seller & Orders XLSX', 'download-seller-xlsx', () =>
      void this.handleModelXlsx(model.xlsxTables, model.fileName),
    );
    const orderCsvBtn = buildActionButton('Download Order Details CSV', 'download-order-details-csv', () =>
      downloadTableAsCSV(model.orderDetailsTable),
    );
    return el('div', {
      className: 'kw-stack',
      children: [
        buildSummaryChips(model.summary),
        buildExportToolbar([sellerCsvBtn, sellerXlsxBtn]),
        tableSection(model.summaryTable, '', true),
        tableSection(model.orderDetailsTable, '', true, orderCsvBtn),
      ],
    });
  }

  private buildUnitInventoryTabContent(ds: UnitCampaignDataset): HTMLElement {
    const model = buildUnitInventoryTabReport(ds, this.orderLines);
    const basisChip = el('div', {
      className: 'kw-report-chip kw-report-chip--basis',
      text: `Primary Basis: ${model.basisShortLabel}`,
      attrs: { 'data-testid': 'council-need-basis-chip' },
    });
    const csvBtn = buildActionButton('Download CSV', 'download-inventory-csv', () =>
      downloadTableAsCSV(model.inventoryCsvTable),
    );
    const xlsxBtn = buildActionButton('Download XLSX', 'download-inventory-xlsx', () =>
      void this.handleModelXlsx(model.xlsxTables, model.fileName),
    );
    return el('div', {
      className: 'kw-stack',
      children: [
        el('div', { className: 'kw-report-chips', children: [basisChip] }),
        buildExportToolbar([csvBtn, xlsxBtn]),
        tableSection(model.inventoryTable, `${model.basisLabel} (Primary)`, true),
        tableSection(model.custodyTable, '', true),
      ],
    });
  }

  private buildWeOweFilterSelect(): HTMLLabelElement {
    const select = el('select', {
      className: 'kw-select',
      attrs: { 'data-testid': 'we-owe-status-filter', 'aria-label': 'We Owe Status' },
    });
    for (const value of WE_OWE_FILTER_OPTIONS) {
      const option = el('option', { text: value, attrs: { value } });
      option.selected = value === this.weOweStatusFilter;
      select.appendChild(option);
    }
    select.addEventListener('change', () => {
      this.weOweStatusFilter = select.value as WeOweFilterValue;
      this.render();
    });
    return el('label', { className: 'kw-label kw-report-select-label', children: ['We Owe Status', select] });
  }

  private buildUnitWeOweTabContent(ds: UnitCampaignDataset): HTMLElement {
    const model = buildUnitWeOweTabReport(ds, this.weOweStatusFilter);
    const csvBtn = buildActionButton('Download CSV', 'download-we-owe-csv', () =>
      downloadTableAsCSV(model.csvTable),
    );
    const xlsxBtn = buildActionButton('Download XLSX', 'download-we-owe-xlsx', () =>
      void this.handleModelXlsx(model.xlsxTables, model.fileName),
    );
    return el('div', {
      className: 'kw-stack',
      children: [
        this.buildWeOweFilterSelect(),
        buildSummaryChips(model.summary),
        buildExportToolbar([csvBtn, xlsxBtn]),
        tableSection(model.screenTable, '', true),
      ],
    });
  }

  private renderScoutReport(): void {
    const wrapper = el('div', { className: 'kw-report-viewer kw-report-viewer--printable kw-stack' });
    if (this.loading) {
      wrapper.appendChild(el('div', { className: 'kw-reports-loading', children: [createSpinner()] }));
      this.appendChild(wrapper);
      return;
    }
    if (this.datasetError) {
      wrapper.appendChild(
        buildErrorWithRetry('Unable to load Scout report data.', () => void this.loadScoutReportDataset()),
      );
      this.appendChild(wrapper);
      return;
    }
    const ds = this.scoutReportDataset!;
    const report = buildScoutReportTables(ds);
    const unitTz = unitTimezoneOrUtc(ds.campaign.timezone);
    wrapper.appendChild(
      buildReportHeader({
        title: formatReportTitle(ds.campaign.campaignName, ds.campaign.campaignYear, 'Scout Campaign'),
        generatedAtText: buildReportTimestamp(unitTz),
        generatedAtTestId: 'scout-report-generated-at',
        refreshTestId: 'scout-report-refresh-btn',
        onRefresh: () => void this.loadScoutReportDataset(),
      }),
    );
    wrapper.appendChild(buildSummaryChips(report.summary));
    if (!ds.campaign.unitCampaignId) {
      wrapper.appendChild(
        buildQuietEmptyNote(
          'This campaign is not linked to a Unit campaign. Show & Sell credits, custody, and shifts appear once linked.',
        ),
      );
    }
    const csvBtn = buildActionButton('Download CSV', 'download-scout-csv', () =>
      downloadTablesAsCSV(report.csvTables, report.fileName),
    );
    const xlsxBtn = buildActionButton('Download XLSX', 'download-scout-xlsx', () =>
      void this.handleModelXlsx(report.xlsxTables, report.fileName),
    );
    wrapper.appendChild(buildExportToolbar([csvBtn, xlsxBtn]));
    wrapper.appendChild(tableSection(report.individualSalesTable, '', true));
    wrapper.appendChild(tableSection(report.approvedCreditsTable, '', true));
    wrapper.appendChild(tableSection(report.pendingHoursTable, '', true));
    wrapper.appendChild(tableSection(report.custodyTable, '', true));
    wrapper.appendChild(buildScoutShiftsSection(report));
    this.appendChild(wrapper);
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
    for (const table of report.tables) wrapper.appendChild(tableSection(table, '', true));
    this.appendChild(wrapper);
  }

  private buildJoinedExportsCard(): HTMLElement {
    const children: Node[] = [el('h6', { className: 'kw-h6', text: 'Reports & Exports' })];
    if (this.scoutDataset) {
      const report = buildScoutReportTables({ ...this.scoutDataset, orders: this.orders });
      children.push(
        el('p', { className: 'kw-subtitle2 kw-reports-exports-subtitle', text: 'Show & Sell, Custody & Shifts' }),
        buildSummaryChips(report.summary),
        this.buildScoutToolbar(report),
      );
    }
    children.push(
      el('p', {
        className: 'kw-body2 kw-text-muted kw-reports-format-note',
        text: 'Combined CSV and XLSX include sales, credits, hours, custody, and shifts; Download Shifts (.ics) saves your shifts to a calendar app.',
      }),
    );
    return el('section', { className: 'kw-paper kw-paper--padded kw-stack kw-reports-exports-card', children });
  }

  private buildJoinedOrdersCard(): HTMLElement {
    const downloadButtons = this.buildDownloadButtons();
    const actionChildren: Node[] = [this.buildTableToggleButton()];
    if (downloadButtons) actionChildren.push(downloadButtons);
    const header = el('div', {
      className: 'kw-row kw-row--between kw-reports-table-header',
      children: [
        el('h6', { className: 'kw-h6', text: 'All Orders' }),
        el('div', { className: 'kw-reports-table-header-actions', children: actionChildren }),
      ],
    });
    const cardChildren: Node[] = [header];
    if (this.tableExpanded) {
      cardChildren.push(
        el('div', { className: 'kw-reports-table-scroll', children: [this.buildTableContent()] }),
      );
    }
    return el('section', {
      className: 'kw-paper kw-reports-table-paper kw-reports-joined-orders-card',
      children: cardChildren,
    });
  }

  private renderJoinedCampaignMode(): void {
    this.appendChild(
      el('div', {
        className: 'kw-reports-root kw-reports-joined-root kw-stack',
        children: [this.buildJoinedExportsCard(), this.buildJoinedOrdersCard(), this.buildScoutSection()],
      }),
    );
  }

  private renderCampaignMode(): void {
    if (this.unitCampaignId) {
      this.renderJoinedCampaignMode();
      return;
    }
    const children: Node[] = [buildAboutSection()];
    if (window.innerWidth < DESKTOP_BREAKPOINT) {
      children.push(buildMobileWarning());
    }
    children.push(this.buildTableSection());
    this.appendChild(el('div', { className: 'kw-reports-root', children }));
  }

  private render(): void {
    clearEl(this);
    if (this.mode === 'unit-campaign') {
      this.renderUnitCampaign();
      return;
    }
    if (this.mode === 'scout-report') {
      this.renderScoutReport();
      return;
    }
    if (this.mode === 'show-and-sell') {
      this.renderShowAndSell();
      return;
    }
    this.renderCampaignMode();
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
    const locationName = this.getAttribute('data-location') ?? this.getAttribute('data-location-name');
    return buildSignupIcsFilename(locationName, this.readAttr('data-start-at'), this.readAttr('data-timezone', 'UTC'));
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
      locationName: this.getAttribute('data-location') ?? this.getAttribute('data-location-name'),
      address: this.getAttribute('data-address'),
      startAt: this.readAttr('data-start-at'),
      endAt: this.readAttr('data-end-at'),
      timezone: this.readAttr('data-timezone', 'UTC'),
      unitDisplayName: this.getAttribute('data-unit-name'),
      campaignName: this.getAttribute('data-campaign-name'),
      slotLabel: this.getAttribute('data-slot-label'),
      slotWindow: this.getAttribute('data-slot-window'),
      description: this.getAttribute('data-description'),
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
