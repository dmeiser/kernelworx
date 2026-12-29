/* cspell:ignore describedby finalizable finalization finalized novalidate tabpanel */
import htmx from 'htmx.org';
import { formatCents, formatCentsDecimal } from '../lib/reportExport';
import { isSafeQrImageUrl } from '../lib/urlSafety';
import { clearEl, createCallout, el } from '../shell/dom';
import { authenticatedFetch, extractErrorMessage } from '../shell/htmxBridge';
import { showToast } from '../shell/toast';

export class WriteIntent {
  private lastPayload: string | null = null;
  private currentKey: string | null = null;

  keyFor(payload: unknown): string {
    const serialized = JSON.stringify(payload);
    if (this.lastPayload !== serialized || !this.currentKey) {
      this.lastPayload = serialized;
      this.currentKey = crypto.randomUUID();
    }
    return this.currentKey;
  }

  reset(): void {
    this.lastPayload = null;
    this.currentKey = null;
  }
}

export interface SalesDeskProduct {
  productId: string;
  productName: string;
  priceCents: number;
  remainingQty?: number;
}

export interface SalesDeskPaymentMethod {
  displayName: string;
  qrCodeUrl?: string | null;
  isActive?: boolean;
}

export interface SalesDeskConfig {
  showAndSellId: string;
  status: string;
  startAt: string;
  endAt: string;
  timezone: string;
  weOweEnabled: boolean;
  eventVersion: number;
  products: SalesDeskProduct[];
  paymentMethods: SalesDeskPaymentMethod[];
}

export interface EditSaleDetail {
  saleId: string;
  saleAt: string;
  paymentMethod: string;
  otherDetails?: string;
  buyerName?: string;
  buyerPhone?: string;
  buyerEmail?: string;
  items: Array<{ productId: string; immediateQty: number; weOweQty: number }>;
}

export interface FinalizationReturnProduct {
  productId: string;
  productName: string;
  allocatedQty: number;
  soldImmediateQty: number;
  expectedReturnQty?: number;
  actualReturnQty?: number;
}

export interface FinalizationEligibleScout {
  profileId: string;
  displayName: string;
  actualMinutes: number;
}

export interface FinalizationFormConfig {
  showAndSellId: string;
  status: string;
  eventVersion: number;
  splitMethod: 'EQUAL' | 'TIME_WORKED';
  wholePoolCents: number;
  calculatedExpectedCashCents: number;
  returnProducts: FinalizationReturnProduct[];
  eligibleScouts: FinalizationEligibleScout[];
  roundingDraftByProfileId: Record<string, number>;
  isReopen: boolean;
  approvedFinalizationVersion?: number;
}

export interface SplitPreviewResult {
  eligible: FinalizationEligibleScout[];
  baseSharesByProfileId: Record<string, number>;
  unassignedCents: number;
}

interface SalesLineState {
  immediateQty: number;
  weOweQty: number;
}

interface FinalizationApiWarning {
  code?: string;
  message?: string;
}

interface FinalizationApiResponse {
  eventVersion?: number;
  warnings?: FinalizationApiWarning[];
}

const OTHER_HELP_TEXT = 'For split payments, select Other and enter each payment method and amount.';
const DEFAULT_VOID_REASON = 'Voided from Sales Desk';
const INVALID_QTY_MSG = 'Enter whole numbers (0 or greater) for all product quantities.';
const INVALID_FINALIZATION_INT_MSG = 'Enter whole numbers (0 or greater) for all return and rounding quantities.';
const BUILTIN_PAYMENT_METHODS = ['Cash', 'Check', 'Other'] as const;
const RECORDABLE_STATUSES = new Set(['ACTIVE', 'ENDED', 'REOPENED']);
const DOLLAR_INPUT_RE = /^(-?)\$?(?:(\d{1,3}(?:,\d{3})+)|(\d+))(?:\.(\d{1,2}))?$/;
const LOCAL_DATETIME_RE = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/;
const IANA_TZ_RE = /^[A-Za-z0-9_+-]+(?:\/[A-Za-z0-9_+-]+)*$/;
const NON_NEGATIVE_INT_RE = /^\d+$/;

interface PendingVoidState {
  url: string;
  saleId: string;
  expectedVersion: number;
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function isValidEditSaleDetail(value: unknown): value is EditSaleDetail {
  if (!isPlainObject(value)) return false;
  const hasStrings =
    typeof value.saleId === 'string' && typeof value.saleAt === 'string' && typeof value.paymentMethod === 'string';
  return hasStrings && Array.isArray(value.items);
}

function parseEditSalePayload(raw: string | undefined): EditSaleDetail | null {
  if (!raw) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    return isValidEditSaleDetail(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

function readJsonConfig<T>(host: HTMLElement, scriptSelector: string): T | null {
  const scriptEl = host.querySelector<HTMLScriptElement>(scriptSelector);
  const raw = scriptEl?.textContent ?? host.getAttribute('data-config');
  if (!raw) return null;
  try {
    return JSON.parse(raw) as T;
  } catch {
    return null;
  }
}

function applyDollarSign(magnitude: number, negative: boolean): number {
  return negative && magnitude !== 0 ? -magnitude : magnitude;
}

function convertDollarMatch(match: RegExpExecArray, allowNegative: boolean): number | null {
  const negative = match[1] === '-';
  if (negative && !allowNegative) return null;
  const whole = Number.parseInt((match[2] ?? match[3]).replace(/,/g, ''), 10);
  const frac = Number.parseInt((match[4] ?? '').padEnd(2, '0'), 10);
  return applyDollarSign(whole * 100 + frac, negative);
}

export function parseDollarsToCents(raw: string, allowNegative: boolean, allowBlankAsZero = false): number | null {
  const trimmed = raw.trim();
  if (!trimmed) return allowBlankAsZero ? 0 : null;
  const match = DOLLAR_INPUT_RE.exec(trimmed);
  return match ? convertDollarMatch(match, allowNegative) : null;
}

export function parseNonNegativeInt(raw: string, allowBlankAsZero = false): number | null {
  const trimmed = raw.trim();
  if (trimmed === '') return allowBlankAsZero ? 0 : null;
  if (!NON_NEGATIVE_INT_RE.test(trimmed)) return null;
  return Number.parseInt(trimmed, 10);
}

function parseIntMap(inputs: Map<string, HTMLInputElement>): Record<string, number> | null {
  const out: Record<string, number> = {};
  for (const [id, input] of inputs.entries()) {
    const parsed = parseNonNegativeInt(input.value, false);
    if (parsed === null) return null;
    out[id] = parsed;
  }
  return out;
}

function createWallClockFormatter(timeZone: string): Intl.DateTimeFormat | null {
  if (!IANA_TZ_RE.test(timeZone)) return null;
  try {
    return new Intl.DateTimeFormat('en-US', {
      timeZone,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hourCycle: 'h23',
    });
  } catch {
    return null;
  }
}

function readDateParts(date: Date, formatter: Intl.DateTimeFormat): Record<string, string> {
  const parts: Record<string, string> = {};
  for (const part of formatter.formatToParts(date)) {
    parts[part.type] = part.value;
  }
  return parts;
}

function pad2(value: number): string {
  return String(value).padStart(2, '0');
}

function toUtcLocalValue(date: Date): string {
  const y = String(date.getUTCFullYear()).padStart(4, '0');
  const mo = pad2(date.getUTCMonth() + 1);
  const d = pad2(date.getUTCDate());
  return `${y}-${mo}-${d}T${pad2(date.getUTCHours())}:${pad2(date.getUTCMinutes())}`;
}

function toLocalInputValue(iso: string, timezone: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  const formatter = createWallClockFormatter(timezone);
  if (!formatter) return toUtcLocalValue(date);
  const p = readDateParts(date, formatter);
  return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}`;
}

function computeZoneOffsetMs(epochMs: number, formatter: Intl.DateTimeFormat): number {
  const p = readDateParts(new Date(epochMs), formatter);
  const zonedAsUtc = Date.UTC(
    Number(p.year),
    Number(p.month) - 1,
    Number(p.day),
    Number(p.hour),
    Number(p.minute),
    Number(p.second),
  );
  const roundedEpoch = epochMs - (epochMs % 1000);
  return zonedAsUtc - roundedEpoch;
}

function localInputToIso(localValue: string, timezone: string): string | null {
  const match = LOCAL_DATETIME_RE.exec(localValue.trim());
  if (!match) return null;
  const naiveUtc = Date.UTC(
    Number(match[1]),
    Number(match[2]) - 1,
    Number(match[3]),
    Number(match[4]),
    Number(match[5]),
    0,
  );
  const formatter = createWallClockFormatter(timezone);
  if (!formatter) return new Date(naiveUtc).toISOString();
  const firstGuess = naiveUtc - computeZoneOffsetMs(naiveUtc, formatter);
  const resolved = naiveUtc - computeZoneOffsetMs(firstGuess, formatter);
  return new Date(resolved).toISOString();
}

function clampSaleAtIso(startAt: string, endAt: string, nowMs = Date.now()): string {
  const startMs = Date.parse(startAt);
  const endMs = Date.parse(endAt);
  if (Number.isNaN(startMs) || Number.isNaN(endMs)) {
    return new Date(nowMs).toISOString();
  }
  const clamped = Math.min(Math.max(nowMs, startMs), endMs);
  return new Date(clamped).toISOString();
}

async function refreshShowAndSellPanel(showAndSellId: string, tab: 'sales' | 'finalization'): Promise<boolean> {
  const panel = document.getElementById('kw-ss-tab-panel');
  if (!panel) return false;
  const url = `/api/ui/show-and-sells/${encodeURIComponent(showAndSellId)}/${tab}`;
  try {
    await htmx.ajax('get', url, { target: panel, source: panel, swap: 'innerHTML' });
    return true;
  } catch {
    return false;
  }
}

function renderAlert(slot: HTMLElement, severity: 'error' | 'warning' | 'info', message: string | null): void {
  clearEl(slot);
  if (message) slot.appendChild(createCallout(severity, message));
}

function renderAlertWithReload(
  slot: HTMLElement,
  severity: 'error' | 'warning' | 'info',
  message: string,
  showAndSellId: string,
  tab: 'sales' | 'finalization',
): void {
  clearEl(slot);
  const reloadBtn = el('button', {
    className: 'kw-btn kw-btn--outlined kw-btn--sm',
    text: 'Reload latest data',
    attrs: { type: 'button', 'data-reload-panel': '' },
  });
  reloadBtn.addEventListener('click', () => {
    void refreshShowAndSellPanel(showAndSellId, tab);
  });
  slot.appendChild(createCallout(severity, [el('span', { text: message }), reloadBtn]));
}

function renderApiError(
  slot: HTMLElement,
  res: Response,
  bodyText: string,
  showAndSellId: string,
  tab: 'sales' | 'finalization',
): void {
  const message = readErrorResponseMessage(res, bodyText);
  if (res.status === 409) {
    renderAlertWithReload(slot, 'error', message, showAndSellId, tab);
    return;
  }
  renderAlert(slot, 'error', message);
}

function computeEqualShares(poolCents: number, eligible: FinalizationEligibleScout[]): SplitPreviewResult {
  const base = Math.floor(poolCents / eligible.length);
  const baseSharesByProfileId: Record<string, number> = {};
  for (const scout of eligible) {
    baseSharesByProfileId[scout.profileId] = base;
  }
  return {
    eligible,
    baseSharesByProfileId,
    unassignedCents: poolCents - base * eligible.length,
  };
}

function computeTimeWorkedShares(poolCents: number, eligible: FinalizationEligibleScout[]): SplitPreviewResult {
  const totalMinutes = eligible.reduce((sum, scout) => sum + scout.actualMinutes, 0);
  const baseSharesByProfileId: Record<string, number> = {};
  let assigned = 0;
  for (const scout of eligible) {
    const share = Math.floor((poolCents * scout.actualMinutes) / totalMinutes);
    baseSharesByProfileId[scout.profileId] = share;
    assigned += share;
  }
  return {
    eligible,
    baseSharesByProfileId,
    unassignedCents: poolCents - assigned,
  };
}

export function computeSplitPreview(
  poolCents: number,
  splitMethod: 'EQUAL' | 'TIME_WORKED',
  scouts: FinalizationEligibleScout[],
): SplitPreviewResult {
  const eligible = scouts.filter((scout) => scout.actualMinutes > 0);
  if (eligible.length === 0) {
    return { eligible: [], baseSharesByProfileId: {}, unassignedCents: poolCents };
  }
  return splitMethod === 'EQUAL'
    ? computeEqualShares(poolCents, eligible)
    : computeTimeWorkedShares(poolCents, eligible);
}

function buildPaymentOptionsList(customMethods: SalesDeskPaymentMethod[]): SalesDeskPaymentMethod[] {
  const seen = new Set<string>(BUILTIN_PAYMENT_METHODS);
  const options: SalesDeskPaymentMethod[] = BUILTIN_PAYMENT_METHODS.map((displayName) => ({ displayName }));
  for (const method of customMethods) {
    if (method.isActive === false || seen.has(method.displayName)) continue;
    seen.add(method.displayName);
    options.push(method);
  }
  return options;
}

function buildQtyInput(product: SalesDeskProduct, kind: 'immediate' | 'we-owe', labelSuffix: string): HTMLInputElement {
  return el('input', {
    className: 'kw-input kw-sales-desk__qty-input',
    attrs: {
      type: 'number',
      min: '0',
      step: '1',
      value: '0',
      'data-product-id': product.productId,
      'data-qty-kind': kind,
      'aria-label': `${product.productName} ${labelSuffix}`,
    },
  });
}

function buildProductNameCell(product: SalesDeskProduct): HTMLTableCellElement {
  const children: Node[] = [el('div', { className: 'kw-font-bold', text: product.productName })];
  if (product.remainingQty !== undefined) {
    children.push(el('div', { className: 'kw-body2 kw-text-muted', text: `Remaining: ${product.remainingQty}` }));
  }
  return el('td', { children });
}

function readErrorResponseMessage(res: Response, bodyText: string): string {
  return extractErrorMessage(bodyText, res.status);
}

function buildLabeledField(labelText: string, control: HTMLElement, id: string, extra?: Node): HTMLDivElement {
  const children: Node[] = [el('label', { className: 'kw-label', text: labelText, attrs: { for: id } }), control];
  if (extra) children.push(extra);
  return el('div', { className: 'kw-field', children });
}

export class KwSalesDesk extends HTMLElement {
  private config: SalesDeskConfig | null = null;
  private lines = new Map<string, SalesLineState>();
  private invalidQtyInputs = new Set<HTMLInputElement>();
  private paymentOptions: SalesDeskPaymentMethod[] = [];
  private qrVisible = false;
  private editingSaleId: string | null = null;
  private pendingVoid: PendingVoidState | null = null;
  private initialSaleAtIso = '';
  private initialLocalValue = '';
  private submitting = false;
  private writeIntent = new WriteIntent();
  private voidIntents = new Map<string, WriteIntent>();

  private errorSlot!: HTMLDivElement;
  private editBanner!: HTMLDivElement;
  private editLabel!: HTMLSpanElement;
  private voidConfirmBox!: HTMLDivElement;
  private voidConfirmLabel!: HTMLSpanElement;
  private voidReasonInput!: HTMLInputElement;
  private voidConfirmBtn!: HTMLButtonElement;
  private totalValueEl!: HTMLSpanElement;
  private paymentSelect!: HTMLSelectElement;
  private qrToggleBtn!: HTMLButtonElement;
  private qrWrap!: HTMLDivElement;
  private qrImg!: HTMLImageElement;
  private qrErrorEl!: HTMLParagraphElement;
  private otherGroup!: HTMLDivElement;
  private otherInput!: HTMLInputElement;
  private buyerNameLabel!: HTMLLabelElement;
  private buyerNameInput!: HTMLInputElement;
  private buyerPhoneInput!: HTMLInputElement;
  private buyerEmailInput!: HTMLInputElement;
  private saleAtInput!: HTMLInputElement;
  private submitBtn!: HTMLButtonElement;
  private qtyInputs: HTMLInputElement[] = [];

  private readonly onEditSale = (evt: Event): void => {
    const detail = (evt as CustomEvent<EditSaleDetail | undefined>).detail;
    if (!detail || !this.config) return;
    this.applyEditSale(detail);
  };

  private findEventButton(evt: Event, selector: string, showAndSellId: string): HTMLButtonElement | null {
    const btn = evt.target instanceof Element ? evt.target.closest<HTMLButtonElement>(selector) : null;
    return btn && btn.dataset.showAndSellId === showAndSellId ? btn : null;
  }

  private readonly onEditSaleClick = (evt: Event): void => {
    if (!this.config) return;
    const btn = this.findEventButton(evt, 'button[data-edit-sale]', this.config.showAndSellId);
    const detail = btn ? parseEditSalePayload(btn.dataset.editSale) : null;
    if (detail) this.applyEditSale(detail);
  };

  private extractVoidUrl(btn: HTMLButtonElement | null): string | null {
    const url = btn?.dataset.voidUrl;
    return url && url.startsWith('/api/v1/show-and-sells/') ? url : null;
  }

  private readonly onVoidSaleClick = (evt: Event): void => {
    if (!this.config) return;
    const btn = this.findEventButton(evt, 'button[data-void-sale]', this.config.showAndSellId);
    const url = this.extractVoidUrl(btn);
    if (btn && url) this.openVoidConfirm(this.config, btn, url);
  };

  connectedCallback(): void {
    this.config = readJsonConfig<SalesDeskConfig>(this, 'script[data-kw-sales-desk-config]');
    this.detachEditListeners();
    clearEl(this);
    if (!this.config) {
      this.appendChild(createCallout('error', 'Unable to load sales desk configuration.'));
      return;
    }
    this.initState(this.config);
    this.buildDom(this.config);
    this.bindEvents(this.config);
    this.attachEditListeners();
    this.syncTotalsAndRequirements(this.config);
    this.syncPaymentUi();
  }

  disconnectedCallback(): void {
    this.detachEditListeners();
  }

  private attachEditListeners(): void {
    this.addEventListener('kw:ss-edit-sale', this.onEditSale);
    document.addEventListener('kw:ss-edit-sale', this.onEditSale);
    document.addEventListener('click', this.onEditSaleClick);
    document.addEventListener('click', this.onVoidSaleClick);
  }

  private detachEditListeners(): void {
    this.removeEventListener('kw:ss-edit-sale', this.onEditSale);
    document.removeEventListener('kw:ss-edit-sale', this.onEditSale);
    document.removeEventListener('click', this.onEditSaleClick);
    document.removeEventListener('click', this.onVoidSaleClick);
  }

  private initState(config: SalesDeskConfig): void {
    this.lines.clear();
    this.invalidQtyInputs.clear();
    this.qtyInputs = [];
    for (const product of config.products) {
      this.lines.set(product.productId, { immediateQty: 0, weOweQty: 0 });
    }
    this.paymentOptions = buildPaymentOptionsList(config.paymentMethods);
    this.qrVisible = false;
    this.editingSaleId = null;
    this.pendingVoid = null;
    this.submitting = false;
    this.writeIntent.reset();
    this.voidIntents.clear();
    this.initialSaleAtIso = clampSaleAtIso(config.startAt, config.endAt);
    this.initialLocalValue = toLocalInputValue(this.initialSaleAtIso, config.timezone);
  }

  private buildVoidConfirmBox(): HTMLDivElement {
    this.voidConfirmLabel = el('span', { className: 'kw-body2 kw-font-bold' });
    this.voidReasonInput = el('input', {
      className: 'kw-input',
      attrs: {
        id: 'kw-sd-void-reason',
        name: 'voidReason',
        type: 'text',
        maxlength: '500',
        value: DEFAULT_VOID_REASON,
        'data-void-reason': '',
      },
    });
    this.voidConfirmBtn = el('button', {
      className: 'kw-btn kw-btn--danger kw-btn--sm',
      text: 'Confirm Void',
      attrs: { type: 'button', 'data-confirm-void-sale': '' },
    });
    const cancelBtn = el('button', {
      className: 'kw-btn kw-btn--outlined kw-btn--sm',
      text: 'Cancel',
      attrs: { type: 'button', 'data-cancel-void-sale': '' },
    });
    this.voidConfirmBtn.addEventListener('click', () => {
      void this.handleVoidConfirm(this.config!);
    });
    cancelBtn.addEventListener('click', () => {
      this.clearVoidConfirm();
      renderAlert(this.errorSlot, 'error', null);
    });
    return el('div', {
      className: 'kw-sales-desk__void-confirm kw-stack kw-stack--sm',
      attrs: {
        hidden: true,
        role: 'region',
        'aria-label': 'Confirm void sale',
        'data-void-confirm-box': '',
      },
      children: [
        this.voidConfirmLabel,
        buildLabeledField('Void Reason', this.voidReasonInput, 'kw-sd-void-reason'),
        el('div', { className: 'kw-sales-desk__actions', children: [cancelBtn, this.voidConfirmBtn] }),
      ],
    });
  }

  private buildEditBanner(): HTMLDivElement {
    this.editLabel = el('span', { className: 'kw-body2 kw-font-bold' });
    const cancelBtn = el('button', {
      className: 'kw-btn kw-btn--outlined kw-btn--sm',
      text: 'Cancel Edit',
      attrs: { type: 'button', 'data-cancel-edit-sale': '' },
    });
    cancelBtn.addEventListener('click', () => this.resetForm(this.config!));
    return el('div', {
      className: 'kw-callout kw-callout--info kw-row kw-row--between',
      attrs: { hidden: true, 'data-edit-banner': '' },
      children: [this.editLabel, cancelBtn],
    });
  }

  private buildProductRow(product: SalesDeskProduct, weOweEnabled: boolean): HTMLTableRowElement {
    const immInput = buildQtyInput(product, 'immediate', 'immediate quantity');
    this.qtyInputs.push(immInput);
    const cells: HTMLTableCellElement[] = [
      buildProductNameCell(product),
      el('td', { className: 'kw-text-right', text: formatCents(product.priceCents) }),
      el('td', { children: [immInput] }),
    ];
    if (weOweEnabled) {
      const weOweInput = buildQtyInput(product, 'we-owe', 'We Owe quantity');
      this.qtyInputs.push(weOweInput);
      cells.push(el('td', { children: [weOweInput] }));
    }
    cells.push(
      el('td', {
        className: 'kw-text-right kw-font-bold',
        text: '$0.00',
        attrs: { 'data-line-subtotal': product.productId },
      }),
    );
    return el('tr', { children: cells });
  }

  private buildProductsTable(config: SalesDeskConfig): HTMLDivElement {
    const headers = [
      el('th', { text: 'Product' }),
      el('th', { className: 'kw-text-right', text: 'Price' }),
      el('th', { text: 'Immediate Qty' }),
    ];
    if (config.weOweEnabled) headers.push(el('th', { text: 'We Owe Qty' }));
    headers.push(el('th', { className: 'kw-text-right', text: 'Subtotal' }));
    const rows = config.products.map((product) => this.buildProductRow(product, config.weOweEnabled));
    return el('div', {
      className: 'kw-table-wrap kw-sales-desk__products',
      children: [
        el('table', {
          className: 'kw-table kw-table--compact',
          children: [el('thead', { children: [el('tr', { children: headers })] }), el('tbody', { children: rows })],
        }),
      ],
    });
  }

  private buildPaymentSection(): HTMLDivElement {
    this.paymentSelect = el('select', {
      className: 'kw-input',
      attrs: { id: 'kw-sd-payment-method', name: 'paymentMethod' },
      children: this.paymentOptions.map((opt) =>
        el('option', { text: opt.displayName, attrs: { value: opt.displayName } }),
      ),
    });
    this.qrToggleBtn = el('button', {
      className: 'kw-btn kw-btn--outlined kw-btn--sm',
      text: 'Show QR Code',
      attrs: { type: 'button', hidden: true, 'data-toggle-qr': '' },
    });
    this.qrImg = el('img', {
      className: 'kw-qr-img kw-sales-desk__qr',
      attrs: { alt: 'Payment QR code' },
    });
    this.qrImg.referrerPolicy = 'no-referrer';
    this.qrErrorEl = el('p', {
      className: 'kw-body2 kw-sales-desk__help',
      text: 'QR code image expired or unavailable. Reload the tab to refresh.',
      attrs: { hidden: true, 'data-qr-error': '', role: 'status' },
    });
    this.qrImg.addEventListener('error', () => {
      this.qrImg.hidden = true;
      this.qrErrorEl.hidden = false;
    });
    this.qrWrap = el('div', {
      className: 'kw-sales-desk__qr-wrap',
      attrs: { hidden: true },
      children: [this.qrImg, this.qrErrorEl],
    });
    this.otherInput = el('input', {
      className: 'kw-input',
      attrs: { id: 'kw-sd-other-details', name: 'otherDetails', type: 'text', maxlength: '250' },
    });
    const helpText = el('p', {
      className: 'kw-body2 kw-sales-desk__help',
      text: OTHER_HELP_TEXT,
      attrs: { id: 'kw-sd-other-help' },
    });
    this.otherInput.setAttribute('aria-describedby', 'kw-sd-other-help');
    this.otherGroup = el('div', {
      attrs: { hidden: true, 'data-other-details-group': '' },
      children: [buildLabeledField('Payment Details', this.otherInput, 'kw-sd-other-details', helpText)],
    });
    return el('div', {
      className: 'kw-stack kw-stack--sm',
      children: [
        el('div', {
          className: 'kw-unit-form-grid',
          children: [
            buildLabeledField('Payment Method', this.paymentSelect, 'kw-sd-payment-method'),
            el('div', { children: [this.qrToggleBtn] }),
          ],
        }),
        this.qrWrap,
        this.otherGroup,
      ],
    });
  }

  private buildBuyerAndTimeSection(): HTMLDivElement {
    this.buyerNameInput = el('input', {
      className: 'kw-input',
      attrs: { id: 'kw-sd-buyer-name', name: 'buyerName', type: 'text', maxlength: '200' },
    });
    this.buyerNameLabel = el('label', {
      className: 'kw-label',
      text: 'Buyer Name (optional)',
      attrs: { for: 'kw-sd-buyer-name' },
    });
    this.buyerPhoneInput = el('input', {
      className: 'kw-input',
      attrs: { id: 'kw-sd-buyer-phone', name: 'buyerPhone', type: 'tel' },
    });
    this.buyerEmailInput = el('input', {
      className: 'kw-input',
      attrs: { id: 'kw-sd-buyer-email', name: 'buyerEmail', type: 'email' },
    });
    this.saleAtInput = el('input', {
      className: 'kw-input',
      attrs: { id: 'kw-sd-sale-at', name: 'saleAt', type: 'datetime-local', value: this.initialLocalValue },
    });
    return el('div', {
      className: 'kw-unit-form-grid',
      children: [
        el('div', { className: 'kw-field', children: [this.buyerNameLabel, this.buyerNameInput] }),
        buildLabeledField('Buyer Phone (optional)', this.buyerPhoneInput, 'kw-sd-buyer-phone'),
        buildLabeledField('Buyer Email (optional)', this.buyerEmailInput, 'kw-sd-buyer-email'),
        buildLabeledField('Sale Date & Time', this.saleAtInput, 'kw-sd-sale-at'),
      ],
    });
  }

  private buildDom(config: SalesDeskConfig): void {
    const canRecord = RECORDABLE_STATUSES.has(config.status);
    this.errorSlot = el('div', { attrs: { 'data-sales-desk-error': '' } });
    this.editBanner = this.buildEditBanner();
    this.voidConfirmBox = this.buildVoidConfirmBox();
    this.totalValueEl = el('span', {
      className: 'kw-sales-desk__total',
      text: '$0.00',
      attrs: { 'data-sales-desk-total': '' },
    });
    this.submitBtn = el('button', {
      className: 'kw-btn kw-btn--primary',
      text: 'Record Sale',
      attrs: { type: 'submit', disabled: !canRecord },
    });
    const formChildren: Node[] = [];
    if (!canRecord) {
      formChildren.push(createCallout('info', `Sales cannot be recorded while event is ${config.status}.`));
    }
    formChildren.push(
      this.editBanner,
      this.voidConfirmBox,
      this.errorSlot,
      this.buildProductsTable(config),
      el('div', {
        className: 'kw-sales-desk__summary',
        children: [el('span', { className: 'kw-body1 kw-font-bold', text: 'Grand Total' }), this.totalValueEl],
      }),
      this.buildPaymentSection(),
      this.buildBuyerAndTimeSection(),
      el('div', { className: 'kw-sales-desk__actions', children: [this.submitBtn] }),
    );
    const form = el('form', {
      className: 'kw-sales-desk kw-stack',
      attrs: { novalidate: true },
      children: formChildren,
    });
    this.appendChild(form);
  }

  private bindEvents(config: SalesDeskConfig): void {
    for (const input of this.qtyInputs) {
      input.addEventListener('input', () => this.handleQtyInput(input, config));
    }
    this.paymentSelect.addEventListener('change', () => {
      this.qrVisible = false;
      this.syncPaymentUi();
    });
    this.qrToggleBtn.addEventListener('click', () => {
      this.qrVisible = !this.qrVisible;
      this.syncQrPreview();
    });
    const form = this.querySelector('form') as HTMLFormElement;
    form.addEventListener('submit', (evt) => {
      evt.preventDefault();
      void this.handleSubmit(config);
    });
  }

  private setLineQty(state: SalesLineState, kind: string | null, qty: number): void {
    if (kind === 'we-owe') {
      state.weOweQty = qty;
      return;
    }
    state.immediateQty = qty;
  }

  private handleQtyInput(input: HTMLInputElement, config: SalesDeskConfig): void {
    const productId = input.getAttribute('data-product-id')!;
    const state = this.lines.get(productId)!;
    const qty = parseNonNegativeInt(input.value);
    if (qty === null) {
      this.invalidQtyInputs.add(input);
      this.setLineQty(state, input.getAttribute('data-qty-kind'), 0);
    } else {
      this.invalidQtyInputs.delete(input);
      this.setLineQty(state, input.getAttribute('data-qty-kind'), qty);
    }
    this.syncTotalsAndRequirements(config);
  }

  private syncTotalsAndRequirements(config: SalesDeskConfig): void {
    let grandTotal = 0;
    let totalWeOwe = 0;
    for (const product of config.products) {
      const state = this.lines.get(product.productId)!;
      const lineTotal = (state.immediateQty + state.weOweQty) * product.priceCents;
      grandTotal += lineTotal;
      totalWeOwe += state.weOweQty;
      this.querySelector(`[data-line-subtotal="${product.productId}"]`)!.textContent = formatCents(lineTotal);
    }
    this.totalValueEl.textContent = this.invalidQtyInputs.size > 0 ? '$0.00' : formatCents(grandTotal);
    const needBuyer = totalWeOwe > 0;
    this.buyerNameInput.required = needBuyer;
    this.buyerNameLabel.textContent = needBuyer ? 'Buyer Name (required for We Owe)' : 'Buyer Name (optional)';
  }

  private findSelectedPaymentOption(): SalesDeskPaymentMethod | undefined {
    const selected = this.paymentSelect.value;
    return this.paymentOptions.find((opt) => opt.displayName === selected);
  }

  private resolveSafeQrUrl(option: SalesDeskPaymentMethod | undefined): string | null {
    if (!option?.qrCodeUrl) return null;
    return isSafeQrImageUrl(option.qrCodeUrl) ? option.qrCodeUrl : null;
  }

  private applyQrImage(safeUrl: string | null, option: SalesDeskPaymentMethod | undefined): void {
    const showImg = Boolean(safeUrl && this.qrVisible);
    this.qrWrap.hidden = !showImg;
    this.qrImg.hidden = !showImg;
    this.qrErrorEl.hidden = true;
    if (showImg && safeUrl) {
      this.qrImg.src = safeUrl;
      this.qrImg.alt = `${option!.displayName} QR code`;
      return;
    }
    this.qrImg.removeAttribute('src');
  }

  private syncQrPreview(): void {
    const option = this.findSelectedPaymentOption();
    const safeUrl = this.resolveSafeQrUrl(option);
    this.qrToggleBtn.hidden = !safeUrl;
    this.qrToggleBtn.textContent = this.qrVisible ? 'Hide QR Code' : 'Show QR Code';
    this.applyQrImage(safeUrl, option);
  }

  private syncPaymentUi(): void {
    const isOther = this.paymentSelect.value === 'Other';
    this.otherGroup.hidden = !isOther;
    this.otherInput.required = isOther;
    this.syncQrPreview();
  }

  private removeTempPaymentOptions(): void {
    for (const opt of Array.from(this.paymentSelect.querySelectorAll('option[data-temp-payment-option="true"]'))) {
      opt.remove();
    }
  }

  private ensurePaymentOption(paymentMethod: string): void {
    this.removeTempPaymentOptions();
    const exists = Array.from(this.paymentSelect.options).some((opt) => opt.value === paymentMethod);
    if (!exists) {
      this.paymentSelect.appendChild(
        el('option', {
          text: paymentMethod,
          attrs: { value: paymentMethod, 'data-temp-payment-option': 'true' },
        }),
      );
    }
  }

  private applyEditSale(detail: EditSaleDetail): void {
    this.editingSaleId = detail.saleId;
    this.writeIntent.reset();
    this.editBanner.hidden = false;
    this.editLabel.textContent = `Editing sale ${detail.saleId}`;
    this.submitBtn.textContent = 'Update Sale';
    this.loadEditLines(detail.items);
    this.ensurePaymentOption(detail.paymentMethod);
    this.paymentSelect.value = detail.paymentMethod;
    this.otherInput.value = detail.otherDetails ?? '';
    this.buyerNameInput.value = detail.buyerName ?? '';
    this.buyerPhoneInput.value = detail.buyerPhone ?? '';
    this.buyerEmailInput.value = detail.buyerEmail ?? '';
    this.initialSaleAtIso = detail.saleAt;
    this.initialLocalValue = toLocalInputValue(detail.saleAt, this.config!.timezone);
    this.saleAtInput.value = this.initialLocalValue;
    this.qrVisible = false;
    this.syncPaymentUi();
    this.syncTotalsAndRequirements(this.config!);
    renderAlert(this.errorSlot, 'error', null);
  }

  private clearLineStates(): void {
    this.invalidQtyInputs.clear();
    for (const state of this.lines.values()) {
      state.immediateQty = 0;
      state.weOweQty = 0;
    }
  }

  private applyLineItem(item: EditSaleDetail['items'][number]): void {
    const state = this.lines.get(item.productId);
    if (!state) return;
    state.immediateQty = item.immediateQty;
    state.weOweQty = item.weOweQty;
  }

  private syncQtyInput(input: HTMLInputElement): void {
    const state = this.lines.get(input.getAttribute('data-product-id')!)!;
    const value = input.getAttribute('data-qty-kind') === 'we-owe' ? state.weOweQty : state.immediateQty;
    input.value = String(value);
  }

  private loadEditLines(items: EditSaleDetail['items']): void {
    this.clearLineStates();
    for (const item of items) {
      this.applyLineItem(item);
    }
    for (const input of this.qtyInputs) {
      this.syncQtyInput(input);
    }
  }

  private resetForm(config: SalesDeskConfig): void {
    this.editingSaleId = null;
    this.editBanner.hidden = true;
    this.clearVoidConfirm();
    this.submitBtn.textContent = 'Record Sale';
    this.writeIntent.reset();
    this.loadEditLines([]);
    this.removeTempPaymentOptions();
    this.paymentSelect.value = 'Cash';
    this.otherInput.value = '';
    this.buyerNameInput.value = '';
    this.buyerPhoneInput.value = '';
    this.buyerEmailInput.value = '';
    this.initialSaleAtIso = clampSaleAtIso(config.startAt, config.endAt);
    this.initialLocalValue = toLocalInputValue(this.initialSaleAtIso, config.timezone);
    this.saleAtInput.value = this.initialLocalValue;
    this.qrVisible = false;
    this.syncPaymentUi();
    this.syncTotalsAndRequirements(config);
    renderAlert(this.errorSlot, 'error', null);
  }

  private resolveSaleAtIso(config: SalesDeskConfig): string | null {
    const raw = this.saleAtInput.value.trim();
    if (raw === this.initialLocalValue) {
      return this.editingSaleId !== null ? this.initialSaleAtIso : clampSaleAtIso(config.startAt, config.endAt);
    }
    return localInputToIso(raw, config.timezone);
  }

  private collectLineItems(): Array<{ productId: string; immediateQty: number; weOweQty: number }> {
    const items: Array<{ productId: string; immediateQty: number; weOweQty: number }> = [];
    for (const [productId, state] of this.lines.entries()) {
      if (state.immediateQty + state.weOweQty > 0) {
        items.push({ productId, immediateQty: state.immediateQty, weOweQty: state.weOweQty });
      }
    }
    return items;
  }

  private validatePaymentAndBuyer(
    items: Array<{ productId: string; immediateQty: number; weOweQty: number }>,
  ): string | null {
    if (this.paymentSelect.value === 'Other' && !this.otherInput.value.trim()) {
      return 'Enter payment details for Other payments.';
    }
    const hasWeOwe = items.some((item) => item.weOweQty > 0);
    if (hasWeOwe && !this.buyerNameInput.value.trim()) {
      return 'Buyer name is required when recording a We Owe sale.';
    }
    return null;
  }

  private validatePayload(
    items: Array<{ productId: string; immediateQty: number; weOweQty: number }>,
    saleAt: string | null,
  ): string | null {
    if (this.invalidQtyInputs.size > 0) return INVALID_QTY_MSG;
    if (items.length === 0) return 'Enter at least one product quantity.';
    if (!saleAt) return 'Enter a valid sale date and time.';
    return this.validatePaymentAndBuyer(items);
  }

  private setOptionalPayloadField(payload: Record<string, unknown>, key: string, raw: string): void {
    const trimmed = raw.trim();
    if (trimmed) payload[key] = trimmed;
  }

  private buildRequestPayload(
    config: SalesDeskConfig,
    items: Array<{ productId: string; immediateQty: number; weOweQty: number }>,
    saleAt: string,
  ): Record<string, unknown> {
    const payload: Record<string, unknown> = {
      expectedVersion: config.eventVersion,
      saleAt,
      paymentMethod: this.paymentSelect.value,
      items,
    };
    if (this.paymentSelect.value === 'Other') {
      this.setOptionalPayloadField(payload, 'otherDetails', this.otherInput.value);
    }
    this.setOptionalPayloadField(payload, 'buyerName', this.buyerNameInput.value);
    this.setOptionalPayloadField(payload, 'buyerPhone', this.buyerPhoneInput.value);
    this.setOptionalPayloadField(payload, 'buyerEmail', this.buyerEmailInput.value);
    return payload;
  }

  private resolveSubmitTarget(showAndSellId: string): { url: string; method: 'POST' | 'PUT' } {
    const encoded = encodeURIComponent(showAndSellId);
    if (this.editingSaleId) {
      return {
        url: `/api/v1/show-and-sells/${encoded}/sales/${encodeURIComponent(this.editingSaleId)}`,
        method: 'PUT',
      };
    }
    return { url: `/api/v1/show-and-sells/${encoded}/sales`, method: 'POST' };
  }

  private setSubmissionDisabled(config: SalesDeskConfig, keepDisabled = false): void {
    this.submitBtn.disabled = keepDisabled || this.submitting || !RECORDABLE_STATUSES.has(config.status);
    this.voidConfirmBtn.disabled = keepDisabled || this.submitting;
  }

  private voidIntentFor(url: string): WriteIntent {
    let intent = this.voidIntents.get(url);
    if (!intent) {
      intent = new WriteIntent();
      this.voidIntents.set(url, intent);
    }
    return intent;
  }

  private clearVoidConfirm(): void {
    this.pendingVoid = null;
    this.voidConfirmBox.hidden = true;
    this.voidReasonInput.value = DEFAULT_VOID_REASON;
  }

  private openVoidConfirm(config: SalesDeskConfig, btn: HTMLButtonElement, url: string): void {
    const saleId = btn.dataset.saleId?.trim() || 'selected sale';
    const expectedVersion = Number(btn.dataset.expectedVersion ?? config.eventVersion);
    this.pendingVoid = { url, saleId, expectedVersion };
    this.voidConfirmLabel.textContent = `Confirm voiding sale ${saleId}`;
    this.voidReasonInput.value = DEFAULT_VOID_REASON;
    this.voidConfirmBox.hidden = false;
    renderAlert(this.errorSlot, 'error', null);
    this.voidReasonInput.focus();
  }

  private async finishSaleSuccess(config: SalesDeskConfig, wasEdit: boolean): Promise<boolean> {
    this.writeIntent.reset();
    this.resetForm(config);
    showToast(wasEdit ? 'Sale updated.' : 'Sale recorded.', 'success');
    const refreshed = await refreshShowAndSellPanel(config.showAndSellId, 'sales');
    if (!refreshed) {
      renderAlertWithReload(
        this.errorSlot,
        'warning',
        'Sale saved, but failed to refresh latest data.',
        config.showAndSellId,
        'sales',
      );
    }
    this.dispatchEvent(new CustomEvent('kw:ss-sales-updated', { bubbles: true }));
    return refreshed;
  }

  private async finishVoidSuccess(config: SalesDeskConfig, url: string): Promise<boolean> {
    this.voidIntents.delete(url);
    this.clearVoidConfirm();
    showToast('Sale voided.', 'success');
    const refreshed = await refreshShowAndSellPanel(config.showAndSellId, 'sales');
    if (!refreshed) {
      renderAlertWithReload(
        this.errorSlot,
        'warning',
        'Sale voided, but failed to refresh latest data.',
        config.showAndSellId,
        'sales',
      );
    }
    this.dispatchEvent(new CustomEvent('kw:ss-sales-updated', { bubbles: true }));
    return refreshed;
  }

  private async executeVoidRequest(config: SalesDeskConfig, pending: PendingVoidState, reason: string): Promise<void> {
    const idempotencyKey = this.voidIntentFor(pending.url).keyFor({
      expectedVersion: pending.expectedVersion,
      reason,
    });
    let keepDisabled = false;
    this.submitting = true;
    this.setSubmissionDisabled(config);
    renderAlert(this.errorSlot, 'error', null);
    try {
      const res = await authenticatedFetch(pending.url, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ expectedVersion: pending.expectedVersion, reason, idempotencyKey }),
      });
      if (!res.ok) {
        renderApiError(this.errorSlot, res, await res.text(), config.showAndSellId, 'sales');
        return;
      }
      await res.text();
      keepDisabled = await this.finishVoidSuccess(config, pending.url);
    } catch {
      renderAlert(this.errorSlot, 'error', 'Network error while voiding sale. Please try again.');
    } finally {
      this.submitting = false;
      this.setSubmissionDisabled(config, keepDisabled);
    }
  }

  private async handleVoidConfirm(config: SalesDeskConfig): Promise<void> {
    if (this.submitting || !this.pendingVoid) return;
    const reason = this.voidReasonInput.value.trim();
    if (!reason) {
      renderAlert(this.errorSlot, 'error', 'Enter a reason for voiding this sale.');
      return;
    }
    await this.executeVoidRequest(config, this.pendingVoid, reason);
  }

  private async submitSaleRequest(config: SalesDeskConfig, payload: Record<string, unknown>): Promise<void> {
    const idempotencyKey = this.writeIntent.keyFor(payload);
    const { url, method } = this.resolveSubmitTarget(config.showAndSellId);
    const wasEdit = method === 'PUT';
    let keepDisabled = false;
    this.submitting = true;
    this.setSubmissionDisabled(config);
    renderAlert(this.errorSlot, 'error', null);
    try {
      const res = await authenticatedFetch(url, {
        method,
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ ...payload, idempotencyKey }),
      });
      if (!res.ok) {
        renderApiError(this.errorSlot, res, await res.text(), config.showAndSellId, 'sales');
        return;
      }
      await res.text();
      keepDisabled = await this.finishSaleSuccess(config, wasEdit);
    } catch {
      renderAlert(this.errorSlot, 'error', 'Network error while saving sale. Please try again.');
    } finally {
      this.submitting = false;
      this.setSubmissionDisabled(config, keepDisabled);
    }
  }

  private async handleSubmit(config: SalesDeskConfig): Promise<void> {
    if (this.submitting || !RECORDABLE_STATUSES.has(config.status)) return;
    const items = this.collectLineItems();
    const saleAt = this.resolveSaleAtIso(config);
    const error = this.validatePayload(items, saleAt);
    if (error) {
      renderAlert(this.errorSlot, 'error', error);
      return;
    }
    const payload = this.buildRequestPayload(config, items, saleAt!);
    await this.submitSaleRequest(config, payload);
  }
}

export class KwFinalizationForm extends HTMLElement {
  private config: FinalizationFormConfig | null = null;
  private writeIntent = new WriteIntent();
  private submitting = false;
  private returnInputs = new Map<string, HTMLInputElement>();
  private roundingInputs = new Map<string, HTMLInputElement>();
  private splitPreview!: SplitPreviewResult;

  private errorSlot!: HTMLDivElement;
  private warningsSlot!: HTMLDivElement;
  private manualAdjInput!: HTMLInputElement;
  private manualAdjReasonInput!: HTMLInputElement;
  private actualCashInput!: HTMLInputElement;
  private discrepancyReasonInput!: HTMLInputElement;
  private adjustedExpectedEl!: HTMLSpanElement;
  private discrepancyEl!: HTMLSpanElement;
  private roundingBarEl!: HTMLDivElement;
  private unassignedEl!: HTMLSpanElement;
  private roundingHintEl!: HTMLParagraphElement;
  private saveDraftBtn!: HTMLButtonElement;
  private finalizeBtn!: HTMLButtonElement;
  private reopenReasonInput!: HTMLTextAreaElement;
  private reopenBtn!: HTMLButtonElement;

  connectedCallback(): void {
    this.config = readJsonConfig<FinalizationFormConfig>(this, 'script[data-kw-finalization-config]');
    clearEl(this);
    if (!this.config) {
      this.appendChild(createCallout('error', 'Unable to load finalization configuration.'));
      return;
    }
    this.writeIntent.reset();
    this.submitting = false;
    this.returnInputs.clear();
    this.roundingInputs.clear();
    if (this.config.status === 'FINALIZED') {
      this.renderReopenForm(this.config);
      return;
    }
    this.renderFinalizeForm(this.config);
  }

  private renderReopenForm(config: FinalizationFormConfig): void {
    this.errorSlot = el('div', { attrs: { 'data-finalization-error': '' } });
    this.reopenReasonInput = el('textarea', {
      className: 'kw-input',
      attrs: { id: 'kw-reopen-reason', name: 'reason', rows: '3', required: true },
    });
    this.reopenBtn = el('button', {
      className: 'kw-btn kw-btn--primary',
      text: 'Reopen Event',
      attrs: { type: 'submit' },
    });
    const versionText =
      config.approvedFinalizationVersion !== undefined
        ? `Approved snapshot version ${config.approvedFinalizationVersion}.`
        : 'Approved snapshot is currently active.';
    const form = el('form', {
      className: 'kw-finalization kw-stack',
      attrs: { novalidate: true, 'data-reopen-form': '' },
      children: [
        createCallout('info', `${versionText} Reopening suspends credits without moving stock.`),
        this.errorSlot,
        buildLabeledField('Reason for Reopening', this.reopenReasonInput, 'kw-reopen-reason'),
        el('div', { className: 'kw-sales-desk__actions', children: [this.reopenBtn] }),
      ],
    });
    form.addEventListener('submit', (evt) => {
      evt.preventDefault();
      void this.handleReopenSubmit(config);
    });
    this.appendChild(form);
  }

  private async finishReopenSuccess(config: FinalizationFormConfig): Promise<boolean> {
    this.writeIntent.reset();
    showToast('Event reopened.', 'success');
    const refreshed = await refreshShowAndSellPanel(config.showAndSellId, 'finalization');
    if (!refreshed) {
      renderAlertWithReload(
        this.errorSlot,
        'warning',
        'Event reopened, but failed to refresh latest data.',
        config.showAndSellId,
        'finalization',
      );
    }
    this.dispatchEvent(new CustomEvent('kw:ss-finalization-updated', { bubbles: true }));
    return refreshed;
  }

  private async handleReopenSubmit(config: FinalizationFormConfig): Promise<void> {
    if (this.submitting) return;
    const reason = this.reopenReasonInput.value.trim();
    if (!reason) {
      renderAlert(this.errorSlot, 'error', 'Enter a reason for reopening this event.');
      return;
    }
    const payload = { expectedVersion: config.eventVersion, reason };
    const idempotencyKey = this.writeIntent.keyFor(payload);
    let keepDisabled = false;
    this.submitting = true;
    this.reopenBtn.disabled = true;
    renderAlert(this.errorSlot, 'error', null);
    try {
      const res = await authenticatedFetch(
        `/api/v1/show-and-sells/${encodeURIComponent(config.showAndSellId)}/reopen`,
        {
          method: 'POST',
          headers: { 'content-type': 'application/json' },
          body: JSON.stringify({ ...payload, idempotencyKey }),
        },
      );
      if (!res.ok) {
        renderApiError(this.errorSlot, res, await res.text(), config.showAndSellId, 'finalization');
        return;
      }
      await res.text();
      keepDisabled = await this.finishReopenSuccess(config);
    } catch {
      renderAlert(this.errorSlot, 'error', 'Network error while reopening event. Please try again.');
    } finally {
      this.submitting = false;
      this.reopenBtn.disabled = keepDisabled;
    }
  }

  private buildReturnsSection(config: FinalizationFormConfig): HTMLElement {
    const rows = config.returnProducts.map((product) => {
      const defaultReturn =
        product.actualReturnQty ??
        product.expectedReturnQty ??
        Math.max(0, product.allocatedQty - product.soldImmediateQty);
      const input = el('input', {
        className: 'kw-input kw-sales-desk__qty-input',
        attrs: {
          type: 'number',
          min: '0',
          step: '1',
          value: String(defaultReturn),
          'data-return-product-id': product.productId,
          'aria-label': `${product.productName} actual return quantity`,
        },
      });
      this.returnInputs.set(product.productId, input);
      return el('tr', {
        children: [
          el('td', { text: product.productName }),
          el('td', { className: 'kw-text-right', text: String(product.allocatedQty) }),
          el('td', { className: 'kw-text-right', text: String(product.soldImmediateQty) }),
          el('td', { children: [input] }),
        ],
      });
    });
    return el('section', {
      className: 'kw-finalization__section kw-stack kw-stack--sm',
      children: [
        el('h3', { className: 'kw-h6', text: 'Returned Inventory' }),
        el('div', {
          className: 'kw-table-wrap',
          children: [
            el('table', {
              className: 'kw-table kw-table--compact',
              children: [
                el('thead', {
                  children: [
                    el('tr', {
                      children: [
                        el('th', { text: 'Product' }),
                        el('th', { className: 'kw-text-right', text: 'Allocated' }),
                        el('th', { className: 'kw-text-right', text: 'Sold Immediate' }),
                        el('th', { text: 'Actual Return' }),
                      ],
                    }),
                  ],
                }),
                el('tbody', { children: rows }),
              ],
            }),
          ],
        }),
      ],
    });
  }

  private buildCashSection(config: FinalizationFormConfig): HTMLElement {
    this.manualAdjInput = el('input', {
      className: 'kw-input',
      attrs: { id: 'kw-fin-manual-adj', name: 'manualCashAdjustment', type: 'text', value: '0.00' },
    });
    this.manualAdjReasonInput = el('input', {
      className: 'kw-input',
      attrs: { id: 'kw-fin-manual-adj-reason', name: 'manualCashAdjustmentReason', type: 'text' },
    });
    this.actualCashInput = el('input', {
      className: 'kw-input',
      attrs: {
        id: 'kw-fin-actual-cash',
        name: 'actualCashCounted',
        type: 'text',
        value: formatCentsDecimal(config.calculatedExpectedCashCents),
      },
    });
    this.discrepancyReasonInput = el('input', {
      className: 'kw-input',
      attrs: { id: 'kw-fin-discrepancy-reason', name: 'cashDiscrepancyReason', type: 'text' },
    });
    this.adjustedExpectedEl = el('span', {
      className: 'kw-font-bold',
      text: formatCents(config.calculatedExpectedCashCents),
      attrs: { 'data-adjusted-expected-cash': '' },
    });
    this.discrepancyEl = el('span', {
      className: 'kw-font-bold',
      text: '$0.00',
      attrs: { 'data-cash-discrepancy': '' },
    });
    return el('section', {
      className: 'kw-finalization__section kw-stack kw-stack--sm',
      children: [
        el('h3', { className: 'kw-h6', text: 'Cash Reconciliation' }),
        el('div', {
          className: 'kw-finalization__cash-grid',
          children: [
            el('div', {
              children: [
                el('div', { className: 'kw-body2 kw-text-muted', text: 'Calculated Expected Cash' }),
                el('div', { className: 'kw-font-bold', text: formatCents(config.calculatedExpectedCashCents) }),
              ],
            }),
            buildLabeledField('Manual Cash Adjustment ($)', this.manualAdjInput, 'kw-fin-manual-adj'),
            buildLabeledField('Manual Adjustment Reason', this.manualAdjReasonInput, 'kw-fin-manual-adj-reason'),
            el('div', {
              children: [
                el('div', { className: 'kw-body2 kw-text-muted', text: 'Adjusted Expected Cash' }),
                this.adjustedExpectedEl,
              ],
            }),
            buildLabeledField('Actual Cash Counted ($)', this.actualCashInput, 'kw-fin-actual-cash'),
            el('div', {
              children: [
                el('div', { className: 'kw-body2 kw-text-muted', text: 'Cash Discrepancy' }),
                this.discrepancyEl,
              ],
            }),
            buildLabeledField('Discrepancy Explanation', this.discrepancyReasonInput, 'kw-fin-discrepancy-reason'),
          ],
        }),
      ],
    });
  }

  private buildScoutRoundingRow(scout: FinalizationEligibleScout, config: FinalizationFormConfig): HTMLTableRowElement {
    const baseCents = this.splitPreview.baseSharesByProfileId[scout.profileId];
    const draftCents = config.roundingDraftByProfileId[scout.profileId] ?? 0;
    const input = el('input', {
      className: 'kw-input kw-rounding-input',
      attrs: {
        type: 'number',
        min: '0',
        step: '1',
        value: String(draftCents),
        'data-rounding-profile-id': scout.profileId,
        'aria-label': `${scout.displayName} rounding cents`,
      },
    });
    this.roundingInputs.set(scout.profileId, input);
    return el('tr', {
      children: [
        el('td', { text: scout.displayName }),
        el('td', { className: 'kw-text-right', text: `${scout.actualMinutes}m` }),
        el('td', { className: 'kw-text-right', text: formatCents(baseCents) }),
        el('td', { children: [input] }),
        el('td', {
          className: 'kw-text-right kw-font-bold',
          text: formatCents(baseCents + draftCents),
          attrs: { 'data-scout-final-cents': scout.profileId },
        }),
      ],
    });
  }

  private buildRoundingSection(config: FinalizationFormConfig): HTMLElement {
    this.unassignedEl = el('span', { className: 'kw-rounding-bar__metric', attrs: { 'data-unassigned-cents': '' } });
    this.roundingHintEl = el('p', {
      className: 'kw-rounding-bar__hint',
      attrs: { id: 'kw-finalize-rounding-hint' },
    });
    this.roundingBarEl = el('div', {
      className: 'kw-rounding-bar',
      children: [this.unassignedEl, this.roundingHintEl],
    });
    const rows = this.splitPreview.eligible.map((scout) => this.buildScoutRoundingRow(scout, config));
    return el('section', {
      className: 'kw-finalization__section kw-stack kw-stack--sm',
      children: [
        el('h3', { className: 'kw-h6', text: `Credit Split Preview (${config.splitMethod})` }),
        el('div', { className: 'kw-body2', text: `Event Pool: ${formatCents(config.wholePoolCents)}` }),
        this.roundingBarEl,
        el('div', {
          className: 'kw-table-wrap',
          children: [
            el('table', {
              className: 'kw-table kw-table--compact',
              children: [
                el('thead', {
                  children: [
                    el('tr', {
                      children: [
                        el('th', { text: 'Scout' }),
                        el('th', { className: 'kw-text-right', text: 'Minutes' }),
                        el('th', { className: 'kw-text-right', text: 'Base Share' }),
                        el('th', { text: 'Rounding Cents' }),
                        el('th', { className: 'kw-text-right', text: 'Final Share' }),
                      ],
                    }),
                  ],
                }),
                el('tbody', { children: rows }),
              ],
            }),
          ],
        }),
      ],
    });
  }

  private renderFinalizeForm(config: FinalizationFormConfig): void {
    const canFinalize = RECORDABLE_STATUSES.has(config.status);
    this.splitPreview = computeSplitPreview(config.wholePoolCents, config.splitMethod, config.eligibleScouts);
    this.errorSlot = el('div', { attrs: { 'data-finalization-error': '' } });
    this.warningsSlot = el('div', { className: 'kw-stack kw-stack--sm', attrs: { 'data-finalization-warnings': '' } });
    this.saveDraftBtn = el('button', {
      className: 'kw-btn kw-btn--outlined',
      text: 'Save Rounding Draft',
      attrs: { type: 'button', disabled: !canFinalize, 'data-save-rounding-draft': '' },
    });
    this.finalizeBtn = el('button', {
      className: 'kw-btn kw-btn--primary',
      text: 'Finalize Event',
      attrs: { type: 'submit', 'aria-describedby': 'kw-finalize-rounding-hint' },
    });
    const children: Node[] = [];
    if (!canFinalize) {
      children.push(createCallout('info', `Event cannot be finalized while status is ${config.status}.`));
    }
    children.push(
      this.errorSlot,
      this.warningsSlot,
      this.buildReturnsSection(config),
      this.buildCashSection(config),
      this.buildRoundingSection(config),
      el('div', { className: 'kw-sales-desk__actions', children: [this.saveDraftBtn, this.finalizeBtn] }),
    );
    const form = el('form', { className: 'kw-finalization kw-stack', attrs: { novalidate: true }, children });
    this.bindFinalizeEvents(form, config);
    this.appendChild(form);
    this.syncFinalizeState(config);
  }

  private bindFinalizeEvents(form: HTMLFormElement, config: FinalizationFormConfig): void {
    this.manualAdjInput.addEventListener('input', () => this.syncFinalizeState(config));
    this.actualCashInput.addEventListener('input', () => this.syncFinalizeState(config));
    for (const input of this.returnInputs.values()) {
      input.addEventListener('input', () => this.syncFinalizeState(config));
    }
    for (const input of this.roundingInputs.values()) {
      input.addEventListener('input', () => this.syncFinalizeState(config));
    }
    this.saveDraftBtn.addEventListener('click', () => {
      void this.handleSaveRoundingDraft(config);
    });
    form.addEventListener('submit', (evt) => {
      evt.preventDefault();
      void this.handleFinalizeSubmit(config);
    });
  }

  private computeRemainingUnassigned(assignments: Record<string, number>): number {
    let assignedTotal = 0;
    for (const scout of this.splitPreview.eligible) {
      const extra = assignments[scout.profileId];
      assignedTotal += extra;
      const cell = this.querySelector(`[data-scout-final-cents="${scout.profileId}"]`)!;
      cell.textContent = formatCents(this.splitPreview.baseSharesByProfileId[scout.profileId] + extra);
    }
    return this.splitPreview.unassignedCents - assignedTotal;
  }

  private syncCashDisplay(config: FinalizationFormConfig): boolean {
    const adjCents = parseDollarsToCents(this.manualAdjInput.value, true, true);
    const actualCents = parseDollarsToCents(this.actualCashInput.value, false);
    if (adjCents === null || actualCents === null) {
      this.adjustedExpectedEl.textContent = 'Invalid';
      this.discrepancyEl.textContent = 'Invalid';
      return false;
    }
    const adjustedExpected = config.calculatedExpectedCashCents + adjCents;
    this.adjustedExpectedEl.textContent = formatCents(adjustedExpected);
    this.discrepancyEl.textContent = formatCents(actualCents - adjustedExpected);
    return true;
  }

  private resolveRoundingHint(remaining: number): string {
    if (remaining === 0) return 'All cents assigned. Ready to finalize.';
    if (remaining > 0) return `Assign the remaining ${remaining} cent(s) before finalizing.`;
    return `Rounding exceeds pool by ${Math.abs(remaining)} cent(s).`;
  }

  private applyInvalidIntFinalizeState(): void {
    this.unassignedEl.textContent = 'Unassigned cents: Invalid';
    this.roundingHintEl.textContent = INVALID_FINALIZATION_INT_MSG;
    this.roundingBarEl.classList.add('kw-rounding-bar--blocked');
    this.roundingBarEl.classList.remove('kw-rounding-bar--ready');
    this.finalizeBtn.disabled = true;
    renderAlert(this.errorSlot, 'error', INVALID_FINALIZATION_INT_MSG);
  }

  private applyValidFinalizeState(
    config: FinalizationFormConfig,
    assignments: Record<string, number>,
    cashValid: boolean,
  ): void {
    const remaining = this.computeRemainingUnassigned(assignments);
    this.unassignedEl.textContent = `Unassigned cents: ${remaining}`;
    this.roundingHintEl.textContent = this.resolveRoundingHint(remaining);
    const blocked = remaining !== 0 || !cashValid;
    this.roundingBarEl.classList.toggle('kw-rounding-bar--blocked', remaining !== 0);
    this.roundingBarEl.classList.toggle('kw-rounding-bar--ready', remaining === 0);
    this.finalizeBtn.disabled = this.submitting || !RECORDABLE_STATUSES.has(config.status) || blocked;
  }

  private syncFinalizeState(config: FinalizationFormConfig): void {
    const cashValid = this.syncCashDisplay(config);
    const returns = parseIntMap(this.returnInputs);
    const assignments = parseIntMap(this.roundingInputs);
    if (returns === null || assignments === null) {
      this.applyInvalidIntFinalizeState();
      return;
    }
    this.applyValidFinalizeState(config, assignments, cashValid);
  }

  private async applyRoundingDraftResponse(res: Response, config: FinalizationFormConfig): Promise<void> {
    if (!res.ok) {
      renderApiError(this.errorSlot, res, await res.text(), config.showAndSellId, 'finalization');
      return;
    }
    const data = (await res.json()) as { eventVersion?: number };
    if (typeof data.eventVersion === 'number') config.eventVersion = data.eventVersion;
    showToast('Rounding draft saved.', 'success');
  }

  private readValidatedDraftAssignments(): Record<string, number> | null {
    const returns = parseIntMap(this.returnInputs);
    const assignments = parseIntMap(this.roundingInputs);
    if (returns === null || assignments === null) {
      renderAlert(this.errorSlot, 'error', INVALID_FINALIZATION_INT_MSG);
      return null;
    }
    return assignments;
  }

  private async handleSaveRoundingDraft(config: FinalizationFormConfig): Promise<void> {
    if (this.submitting || !RECORDABLE_STATUSES.has(config.status)) return;
    const roundingAssignments = this.readValidatedDraftAssignments();
    if (!roundingAssignments) return;
    this.submitting = true;
    this.saveDraftBtn.disabled = true;
    renderAlert(this.errorSlot, 'error', null);
    try {
      const res = await authenticatedFetch(
        `/api/v1/show-and-sells/${encodeURIComponent(config.showAndSellId)}/rounding-draft`,
        {
          method: 'PUT',
          headers: { 'content-type': 'application/json' },
          body: JSON.stringify({
            expectedVersion: config.eventVersion,
            roundingAssignments,
          }),
        },
      );
      await this.applyRoundingDraftResponse(res, config);
    } catch {
      renderAlert(this.errorSlot, 'error', 'Network error while saving rounding draft.');
    } finally {
      this.submitting = false;
      this.saveDraftBtn.disabled = !RECORDABLE_STATUSES.has(config.status);
    }
  }

  private validateCashReasons(adjCents: number, discrepancyCents: number): string | null {
    if (adjCents !== 0 && !this.manualAdjReasonInput.value.trim()) {
      return 'Manual adjustment reason is required when adjustment is non-zero.';
    }
    if (discrepancyCents !== 0 && !this.discrepancyReasonInput.value.trim()) {
      return 'Discrepancy explanation is required when cash does not match expected.';
    }
    return null;
  }

  private formatWarningText(warning: FinalizationApiWarning): string {
    return warning.message ?? warning.code ?? 'Allocation warning';
  }

  private surfaceWarnings(warnings: FinalizationApiWarning[] | undefined): void {
    clearEl(this.warningsSlot);
    if (!warnings || warnings.length === 0) return;
    for (const warning of warnings) {
      const text = this.formatWarningText(warning);
      this.warningsSlot.appendChild(createCallout('warning', text));
      showToast(text, 'warning');
    }
  }

  private buildFinalizePayload(
    config: FinalizationFormConfig,
    returnsByProductId: Record<string, number>,
    adjCents: number,
    actualCents: number,
    assignments: Record<string, number>,
  ): Record<string, unknown> {
    return {
      expectedVersion: config.eventVersion,
      returnsByProductId,
      manualCashAdjustmentCents: adjCents,
      manualCashAdjustmentReason: this.manualAdjReasonInput.value.trim(),
      actualCashCents: actualCents,
      cashDiscrepancyReason: this.discrepancyReasonInput.value.trim(),
      roundingAssignments: assignments,
    };
  }

  private async finishFinalizeSuccess(
    config: FinalizationFormConfig,
    warnings: FinalizationApiWarning[] | undefined,
  ): Promise<boolean> {
    this.writeIntent.reset();
    this.surfaceWarnings(warnings);
    showToast('Event finalized.', 'success');
    const refreshed = await refreshShowAndSellPanel(config.showAndSellId, 'finalization');
    if (!refreshed) {
      renderAlertWithReload(
        this.errorSlot,
        'warning',
        'Event finalized, but failed to refresh latest data.',
        config.showAndSellId,
        'finalization',
      );
    }
    this.dispatchEvent(new CustomEvent('kw:ss-finalization-updated', { bubbles: true }));
    return refreshed;
  }

  private finishFinalizeUi(config: FinalizationFormConfig, keepDisabled: boolean): void {
    if (keepDisabled) {
      this.finalizeBtn.disabled = true;
      this.saveDraftBtn.disabled = true;
      return;
    }
    this.syncFinalizeState(config);
  }

  private async submitFinalizeRequest(config: FinalizationFormConfig, payload: Record<string, unknown>): Promise<void> {
    const idempotencyKey = this.writeIntent.keyFor(payload);
    let keepDisabled = false;
    this.submitting = true;
    this.finalizeBtn.disabled = true;
    renderAlert(this.errorSlot, 'error', null);
    try {
      const res = await authenticatedFetch(
        `/api/v1/show-and-sells/${encodeURIComponent(config.showAndSellId)}/finalize`,
        {
          method: 'POST',
          headers: { 'content-type': 'application/json' },
          body: JSON.stringify({ ...payload, idempotencyKey }),
        },
      );
      if (!res.ok) {
        renderApiError(this.errorSlot, res, await res.text(), config.showAndSellId, 'finalization');
        return;
      }
      const data = (await res.json()) as FinalizationApiResponse;
      keepDisabled = await this.finishFinalizeSuccess(config, data.warnings);
    } catch {
      renderAlert(this.errorSlot, 'error', 'Network error while finalizing event. Please try again.');
    } finally {
      this.submitting = false;
      this.finishFinalizeUi(config, keepDisabled);
    }
  }

  private readReadyCashInputs(assignments: Record<string, number>): { adjCents: number; actualCents: number } | null {
    const adjCents = parseDollarsToCents(this.manualAdjInput.value, true, true);
    const actualCents = parseDollarsToCents(this.actualCashInput.value, false);
    if (adjCents === null || actualCents === null) return null;
    if (this.computeRemainingUnassigned(assignments) !== 0) return null;
    return { adjCents, actualCents };
  }

  private prepareFinalizePayload(config: FinalizationFormConfig): Record<string, unknown> | null {
    const returns = parseIntMap(this.returnInputs);
    const assignments = parseIntMap(this.roundingInputs);
    if (returns === null || assignments === null) {
      this.applyInvalidIntFinalizeState();
      return null;
    }
    const cash = this.readReadyCashInputs(assignments);
    if (!cash) {
      this.syncFinalizeState(config);
      return null;
    }
    const discrepancy = cash.actualCents - (config.calculatedExpectedCashCents + cash.adjCents);
    const reasonError = this.validateCashReasons(cash.adjCents, discrepancy);
    if (reasonError) {
      renderAlert(this.errorSlot, 'error', reasonError);
      return null;
    }
    return this.buildFinalizePayload(config, returns, cash.adjCents, cash.actualCents, assignments);
  }

  private async handleFinalizeSubmit(config: FinalizationFormConfig): Promise<void> {
    if (this.submitting || !RECORDABLE_STATUSES.has(config.status)) return;
    const payload = this.prepareFinalizePayload(config);
    if (!payload) return;
    await this.submitFinalizeRequest(config, payload);
  }
}

export function registerPosIslands(): void {
  if (!customElements.get('kw-sales-desk')) {
    customElements.define('kw-sales-desk', KwSalesDesk);
  }
  if (!customElements.get('kw-finalization-form')) {
    customElements.define('kw-finalization-form', KwFinalizationForm);
  }
}
