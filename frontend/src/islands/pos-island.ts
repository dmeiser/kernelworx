/* cspell:ignore describedby finalizable finalization finalized novalidate tabpanel */
import htmx from 'htmx.org';
import { formatCents, formatCentsDecimal } from '../lib/reportExport';
import { localInputToIso, toLocalInputValue } from '../lib/timezone';
import { isSafeQrImageUrl } from '../lib/urlSafety';
import { clearEl, createCallout, el } from '../shell/dom';
import { authenticatedFetch, awaitPendingTargetRetry, extractErrorMessage, getAuthEpoch } from '../shell/htmxBridge';
import { getCurrentRenderSeq, seedTargetRenderSeq } from '../shell/router';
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
  revision?: number;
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
const INVALID_ROUNDING_INT_MSG = 'Enter whole numbers (0 or greater) for all rounding quantities.';
const NO_ELIGIBLE_SCOUTS_MSG = 'No eligible Scouts with recorded minutes. Record Scout minutes before finalizing.';
const BUILTIN_PAYMENT_METHODS = ['Cash', 'Check', 'Other'] as const;
const RECORDABLE_STATUSES = new Set(['ACTIVE', 'ENDED', 'REOPENED']);
const DOLLAR_INPUT_RE = /^([+-]?)\$?(?:(\d{1,3}(?:,\d{3})+)|(\d+))(?:\.(\d{1,2}))?$/;
const NON_NEGATIVE_INT_RE = /^\d+$/;
const POSITIVE_INT_RE = /^[1-9]\d*$/;

type RefreshResult = 'ok' | 'failed' | 'stale';

interface PendingVoidState {
  url: string;
  saleId: string;
  expectedVersion: number;
  expectedRevision?: number;
}

interface RefreshContext {
  panel: HTMLElement;
  shellKey: string | null;
  seq: number;
  startEpoch: number;
  signal: AbortSignal;
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function hasStringFields(obj: Record<string, unknown>, keys: string[]): boolean {
  return keys.every((key) => typeof obj[key] === 'string');
}

function parsePositiveIntNumber(raw: number): number | undefined {
  return Number.isInteger(raw) && raw > 0 ? raw : undefined;
}

function parsePositiveIntString(raw: string): number | undefined {
  const trimmed = raw.trim();
  return POSITIVE_INT_RE.test(trimmed) ? Number.parseInt(trimmed, 10) : undefined;
}

function parsePositiveInt(raw: unknown): number | undefined {
  if (typeof raw === 'number') return parsePositiveIntNumber(raw);
  if (typeof raw === 'string') return parsePositiveIntString(raw);
  return undefined;
}

function hasValidSalesDeskCollections(obj: Record<string, unknown>): boolean {
  return Array.isArray(obj.products) && Array.isArray(obj.paymentMethods);
}

function isValidSalesDeskConfig(value: unknown): value is SalesDeskConfig {
  if (!isPlainObject(value)) return false;
  const stringsOk = hasStringFields(value, ['showAndSellId', 'status', 'startAt', 'endAt', 'timezone']);
  const scalarsOk = typeof value.weOweEnabled === 'boolean' && isFiniteNumber(value.eventVersion);
  return stringsOk && scalarsOk && hasValidSalesDeskCollections(value);
}

function hasValidFinalizationNumbers(obj: Record<string, unknown>): boolean {
  return (
    isFiniteNumber(obj.eventVersion) &&
    isFiniteNumber(obj.wholePoolCents) &&
    isFiniteNumber(obj.calculatedExpectedCashCents)
  );
}

function hasValidFinalizationCollections(obj: Record<string, unknown>): boolean {
  return (
    Array.isArray(obj.returnProducts) &&
    Array.isArray(obj.eligibleScouts) &&
    isPlainObject(obj.roundingDraftByProfileId)
  );
}

function isValidSplitMethod(value: unknown): value is 'EQUAL' | 'TIME_WORKED' {
  return value === 'EQUAL' || value === 'TIME_WORKED';
}

function hasValidFinalizationHeader(obj: Record<string, unknown>): boolean {
  return hasStringFields(obj, ['showAndSellId', 'status']) && isValidSplitMethod(obj.splitMethod);
}

function isValidFinalizationConfig(value: unknown): value is FinalizationFormConfig {
  if (!isPlainObject(value)) return false;
  return (
    hasValidFinalizationHeader(value) &&
    hasValidFinalizationNumbers(value) &&
    typeof value.isReopen === 'boolean' &&
    hasValidFinalizationCollections(value)
  );
}

function isValidEditSaleDetail(value: unknown): value is EditSaleDetail {
  if (!isPlainObject(value)) return false;
  return hasStringFields(value, ['saleId', 'saleAt', 'paymentMethod']) && Array.isArray(value.items);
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

function readJsonConfig<T>(host: HTMLElement, guard: (value: unknown) => value is T): T | null {
  const raw = host.getAttribute('data-config');
  if (!raw) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    return guard(parsed) ? parsed : null;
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

function resolveVoidExpectedVersion(rawVersion: string | undefined, configVersion: number): number {
  const btnVer = Number(rawVersion ?? configVersion);
  return Number.isInteger(btnVer) ? Math.max(btnVer, configVersion) : configVersion;
}

function isRequestStale(host: HTMLElement, signal: AbortSignal, startEpoch: number): boolean {
  return signal.aborted || !host.isConnected || getAuthEpoch() !== startEpoch;
}

function isShellKeyMismatch(panel: HTMLElement, shellKey: string | null): boolean {
  if (shellKey === null) return false;
  const currentKey = panel.closest('[data-kw-shell-key]')?.getAttribute('data-kw-shell-key');
  return currentKey !== shellKey;
}

function isPanelRefreshStale(ctx: RefreshContext): boolean {
  const disconnected = ctx.signal.aborted || !ctx.panel.isConnected;
  const superseded = getAuthEpoch() !== ctx.startEpoch || getCurrentRenderSeq() !== ctx.seq;
  return disconnected || superseded || isShellKeyMismatch(ctx.panel, ctx.shellKey);
}

function readShellKey(panel: HTMLElement): string | null {
  return panel.closest('[data-kw-shell-key]')?.getAttribute('data-kw-shell-key') ?? null;
}

function isSignalStale(signal: AbortSignal, startEpoch: number): boolean {
  return signal.aborted || getAuthEpoch() !== startEpoch;
}

function buildRefreshContext(host: HTMLElement, startEpoch: number, signal: AbortSignal): RefreshContext | null {
  const panel = host.closest<HTMLElement>('#kw-ss-tab-panel');
  if (!panel || !panel.isConnected) return null;
  return { panel, shellKey: readShellKey(panel), seq: getCurrentRenderSeq(), startEpoch, signal };
}

async function executePanelSwap(ctx: RefreshContext, showAndSellId: string, tab: 'sales' | 'finalization') {
  seedTargetRenderSeq(ctx.panel, ctx.seq);
  const url = `/api/ui/show-and-sells/${encodeURIComponent(showAndSellId)}/${tab}`;
  try {
    await htmx.ajax('get', url, { target: ctx.panel, source: ctx.panel, swap: 'innerHTML' });
    await awaitPendingTargetRetry(ctx.panel);
    return isPanelRefreshStale(ctx) ? 'stale' : 'ok';
  } catch {
    return isPanelRefreshStale(ctx) ? 'stale' : 'failed';
  }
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

async function refreshShowAndSellPanel(
  host: HTMLElement,
  showAndSellId: string,
  tab: 'sales' | 'finalization',
  startEpoch: number,
  signal: AbortSignal,
): Promise<RefreshResult> {
  const ctx = buildRefreshContext(host, startEpoch, signal);
  return ctx ? executePanelSwap(ctx, showAndSellId, tab) : 'failed';
}

function maybeRenderRefreshWarning(
  result: RefreshResult,
  host: HTMLElement,
  slot: HTMLElement,
  warningText: string,
  onReload: () => void,
): void {
  if (result === 'failed' && host.isConnected) {
    renderAlertWithReload(slot, 'warning', warningText, onReload);
  }
}

function dispatchUpdateEvent(host: HTMLElement, fallback: HTMLElement, eventName: string): void {
  const target = host.isConnected ? host : fallback;
  target.dispatchEvent(new CustomEvent(eventName, { bubbles: true }));
}

function createAuthClearSwapAbort(requestCtrl: AbortController | null): { signal: AbortSignal; cleanup: () => void } {
  const ctrl = new AbortController();
  const onAuthCleared = (): void => {
    ctrl.abort();
    requestCtrl?.abort();
  };
  document.addEventListener('kw:auth-cleared', onAuthCleared, { once: true });
  return {
    signal: ctrl.signal,
    cleanup: () => document.removeEventListener('kw:auth-cleared', onAuthCleared),
  };
}

async function runPanelRefreshAfterWrite(
  host: HTMLElement,
  errorSlot: HTMLElement,
  showAndSellId: string,
  tab: 'sales' | 'finalization',
  startEpoch: number,
  warningText: string,
  requestCtrl: AbortController | null,
  onReload: () => void,
): Promise<RefreshResult> {
  const panel = host.closest<HTMLElement>('#kw-ss-tab-panel');
  const swapAbort = createAuthClearSwapAbort(requestCtrl);
  let result: RefreshResult;
  try {
    result = await refreshShowAndSellPanel(host, showAndSellId, tab, startEpoch, swapAbort.signal);
  } finally {
    swapAbort.cleanup();
  }
  if (result === 'stale' || isSignalStale(swapAbort.signal, startEpoch)) return 'stale';
  maybeRenderRefreshWarning(result, host, errorSlot, warningText, onReload);
  const eventName = tab === 'sales' ? 'kw:ss-sales-updated' : 'kw:ss-finalization-updated';
  dispatchUpdateEvent(host, panel ?? host, eventName);
  return result;
}

function applyEventVersionFromBody(config: { eventVersion: number }, bodyText: string): void {
  if (!bodyText) return;
  try {
    const parsed: unknown = JSON.parse(bodyText);
    if (isPlainObject(parsed) && isFiniteNumber(parsed.eventVersion)) {
      config.eventVersion = parsed.eventVersion;
    }
  } catch {
    // Non-JSON success bodies leave eventVersion unchanged.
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
  onReload: () => void,
): void {
  clearEl(slot);
  const reloadBtn = el('button', {
    className: 'kw-btn kw-btn--outlined kw-btn--sm',
    text: 'Reload latest data',
    attrs: { type: 'button', 'data-reload-panel': '' },
  });
  reloadBtn.addEventListener('click', onReload);
  slot.appendChild(createCallout(severity, [el('span', { text: message }), reloadBtn]));
}

function renderApiError(slot: HTMLElement, res: Response, bodyText: string, onReload: () => void): void {
  const message = readErrorResponseMessage(res, bodyText);
  if (res.status === 409) {
    renderAlertWithReload(slot, 'error', message, onReload);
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

function dedupeEligibleScouts(scouts: FinalizationEligibleScout[]): FinalizationEligibleScout[] {
  const seen = new Set<string>();
  const out: FinalizationEligibleScout[] = [];
  for (const scout of scouts) {
    if (scout.actualMinutes <= 0 || seen.has(scout.profileId)) continue;
    seen.add(scout.profileId);
    out.push(scout);
  }
  return out;
}

export function computeSplitPreview(
  poolCents: number,
  splitMethod: 'EQUAL' | 'TIME_WORKED',
  scouts: FinalizationEligibleScout[],
): SplitPreviewResult {
  const eligible = dedupeEligibleScouts(scouts);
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
  private abortCtrl: AbortController | null = null;
  private lines = new Map<string, SalesLineState>();
  private invalidQtyInputs = new Set<HTMLInputElement>();
  private subtotalCells = new Map<string, HTMLTableCellElement>();
  private paymentOptions: SalesDeskPaymentMethod[] = [];
  private qrVisible = false;
  private editingSaleId: string | null = null;
  private editingSaleRevision: number | undefined = undefined;
  private pendingVoid: PendingVoidState | null = null;
  private initialSaleAtIso = '';
  private initialLocalValue = '';
  private submitting = false;
  private writeIntent = new WriteIntent();
  private voidIntents = new Map<string, WriteIntent>();

  private errorSlot!: HTMLDivElement;
  private editBanner!: HTMLDivElement;
  private editLabel!: HTMLSpanElement;
  private cancelEditBtn!: HTMLButtonElement;
  private voidConfirmBox!: HTMLFormElement;
  private voidConfirmLabel!: HTMLSpanElement;
  private voidReasonInput!: HTMLInputElement;
  private voidCancelBtn!: HTMLButtonElement;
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

  private readonly onAuthCleared = (): void => {
    this.abortPendingRequests();
  };

  private readonly onEditSale = (evt: Event): void => {
    const detail = (evt as CustomEvent<EditSaleDetail | undefined>).detail;
    if (this.submitting || !detail || !this.config) return;
    this.applyEditSale(detail);
  };

  private findEventButton(evt: Event, selector: string, showAndSellId: string): HTMLButtonElement | null {
    const btn = evt.target instanceof Element ? evt.target.closest<HTMLButtonElement>(selector) : null;
    return btn && btn.dataset.showAndSellId === showAndSellId ? btn : null;
  }

  private readonly onEditSaleClick = (evt: Event): void => {
    if (this.submitting || !this.config) return;
    const btn = this.findEventButton(evt, 'button[data-edit-sale]', this.config.showAndSellId);
    const detail = btn ? parseEditSalePayload(btn.dataset.editSale) : null;
    if (detail) this.applyEditSale(detail);
  };

  private buildExpectedVoidUrl(saleId: string): string | null {
    if (!this.config || !saleId) return null;
    return `/api/v1/show-and-sells/${encodeURIComponent(this.config.showAndSellId)}/sales/${encodeURIComponent(saleId)}/void`;
  }

  private extractVoidUrl(btn: HTMLButtonElement | null): string | null {
    if (!btn) return null;
    const expected = this.buildExpectedVoidUrl((btn.dataset.saleId || '').trim());
    return expected === btn.dataset.voidUrl ? expected : null;
  }

  private readonly onVoidSaleClick = (evt: Event): void => {
    if (this.submitting || !this.config) return;
    const btn = this.findEventButton(evt, 'button[data-void-sale]', this.config.showAndSellId);
    const url = this.extractVoidUrl(btn);
    if (btn && url) this.openVoidConfirm(this.config, btn, url);
  };

  private abortPendingRequests(): void {
    this.abortCtrl?.abort();
    this.abortCtrl = null;
  }

  private beginRequest(): { signal: AbortSignal; startEpoch: number } {
    this.abortPendingRequests();
    const ctrl = new AbortController();
    this.abortCtrl = ctrl;
    return { signal: ctrl.signal, startEpoch: getAuthEpoch() };
  }

  private triggerReloadPanel(showAndSellId: string): void {
    const { signal, startEpoch } = this.beginRequest();
    void refreshShowAndSellPanel(this, showAndSellId, 'sales', startEpoch, signal);
  }

  connectedCallback(): void {
    this.abortPendingRequests();
    this.config = readJsonConfig(this, isValidSalesDeskConfig);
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
    this.abortPendingRequests();
    this.detachEditListeners();
  }

  private attachEditListeners(): void {
    this.addEventListener('kw:ss-edit-sale', this.onEditSale);
    document.addEventListener('kw:ss-edit-sale', this.onEditSale);
    document.addEventListener('click', this.onEditSaleClick);
    document.addEventListener('click', this.onVoidSaleClick);
    document.addEventListener('kw:auth-cleared', this.onAuthCleared);
  }

  private detachEditListeners(): void {
    this.removeEventListener('kw:ss-edit-sale', this.onEditSale);
    document.removeEventListener('kw:ss-edit-sale', this.onEditSale);
    document.removeEventListener('click', this.onEditSaleClick);
    document.removeEventListener('click', this.onVoidSaleClick);
    document.removeEventListener('kw:auth-cleared', this.onAuthCleared);
  }

  private initState(config: SalesDeskConfig): void {
    this.lines.clear();
    this.invalidQtyInputs.clear();
    this.subtotalCells.clear();
    this.qtyInputs = [];
    for (const product of config.products) {
      this.lines.set(product.productId, { immediateQty: 0, weOweQty: 0 });
    }
    this.paymentOptions = buildPaymentOptionsList(config.paymentMethods);
    this.qrVisible = false;
    this.editingSaleId = null;
    this.editingSaleRevision = undefined;
    this.pendingVoid = null;
    this.submitting = false;
    this.writeIntent.reset();
    this.voidIntents.clear();
    this.initialSaleAtIso = clampSaleAtIso(config.startAt, config.endAt);
    this.initialLocalValue = toLocalInputValue(this.initialSaleAtIso, config.timezone);
  }

  private buildVoidConfirmBox(): HTMLFormElement {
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
      attrs: { type: 'submit', 'data-confirm-void-sale': '' },
    });
    this.voidCancelBtn = el('button', {
      className: 'kw-btn kw-btn--outlined kw-btn--sm',
      text: 'Cancel',
      attrs: { type: 'button', 'data-cancel-void-sale': '' },
    });
    this.voidCancelBtn.addEventListener('click', () => {
      this.clearVoidConfirm();
      renderAlert(this.errorSlot, 'error', null);
    });
    const form = el('form', {
      className: 'kw-sales-desk__void-confirm kw-stack kw-stack--sm',
      attrs: {
        hidden: true,
        novalidate: true,
        role: 'region',
        'aria-label': 'Confirm void sale',
        'data-void-confirm-box': '',
      },
      children: [
        this.voidConfirmLabel,
        buildLabeledField('Void Reason', this.voidReasonInput, 'kw-sd-void-reason'),
        el('div', { className: 'kw-sales-desk__actions', children: [this.voidCancelBtn, this.voidConfirmBtn] }),
      ],
    });
    form.addEventListener('submit', (evt) => {
      evt.preventDefault();
      void this.handleVoidConfirm(this.config!);
    });
    return form;
  }

  private buildEditBanner(): HTMLDivElement {
    this.editLabel = el('span', { className: 'kw-body2 kw-font-bold' });
    this.cancelEditBtn = el('button', {
      className: 'kw-btn kw-btn--outlined kw-btn--sm',
      text: 'Cancel Edit',
      attrs: { type: 'button', 'data-cancel-edit-sale': '' },
    });
    this.cancelEditBtn.addEventListener('click', () => this.resetForm(this.config!));
    return el('div', {
      className: 'kw-callout kw-callout--info kw-row kw-row--between',
      attrs: { hidden: true, 'data-edit-banner': '' },
      children: [this.editLabel, this.cancelEditBtn],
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
    const subtotalCell = el('td', {
      className: 'kw-text-right kw-font-bold',
      text: '$0.00',
      attrs: { 'data-line-subtotal': product.productId },
    });
    this.subtotalCells.set(product.productId, subtotalCell);
    cells.push(subtotalCell);
    return el('tr', { children: cells });
  }

  private buildProductsTable(config: SalesDeskConfig): HTMLDivElement {
    const headers = [
      el('th', { text: 'Product', attrs: { scope: 'col' } }),
      el('th', { className: 'kw-text-right', text: 'Price', attrs: { scope: 'col' } }),
      el('th', { text: 'Immediate Qty', attrs: { scope: 'col' } }),
    ];
    if (config.weOweEnabled) headers.push(el('th', { text: 'We Owe Qty', attrs: { scope: 'col' } }));
    headers.push(el('th', { className: 'kw-text-right', text: 'Subtotal', attrs: { scope: 'col' } }));
    const rows = config.products.map((product) => this.buildProductRow(product, config.weOweEnabled));
    return el('div', {
      className: 'kw-table-wrap kw-sales-desk__products',
      attrs: { tabindex: '0', role: 'region', 'aria-label': 'Sales desk products table' },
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
      className: 'kw-select',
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
    this.qrImg.crossOrigin = 'anonymous';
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
      attrs: { id: 'kw-sd-buyer-name', name: 'buyerName', type: 'text', maxlength: '200', autocomplete: 'off' },
    });
    this.buyerNameLabel = el('label', {
      className: 'kw-label',
      text: 'Buyer Name (optional)',
      attrs: { for: 'kw-sd-buyer-name' },
    });
    this.buyerPhoneInput = el('input', {
      className: 'kw-input',
      attrs: { id: 'kw-sd-buyer-phone', name: 'buyerPhone', type: 'tel', maxlength: '50', autocomplete: 'off' },
    });
    this.buyerEmailInput = el('input', {
      className: 'kw-input',
      attrs: { id: 'kw-sd-buyer-email', name: 'buyerEmail', type: 'email', maxlength: '254', autocomplete: 'off' },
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
    this.appendChild(this.voidConfirmBox);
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
    const form = this.querySelector('form.kw-sales-desk') as HTMLFormElement;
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
      const subtotalCell = this.subtotalCells.get(product.productId);
      if (subtotalCell) subtotalCell.textContent = formatCents(lineTotal);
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
    this.clearVoidConfirm();
    this.editingSaleId = detail.saleId;
    this.editingSaleRevision = parsePositiveInt(detail.revision);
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
    this.editingSaleRevision = undefined;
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
      return this.initialSaleAtIso;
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
    if (this.editingSaleId !== null && this.editingSaleRevision !== undefined) {
      payload.expectedRevision = this.editingSaleRevision;
    }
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
    const busy = keepDisabled || this.submitting;
    this.submitBtn.disabled = busy || !RECORDABLE_STATUSES.has(config.status);
    this.cancelEditBtn.disabled = busy;
    this.voidConfirmBtn.disabled = busy;
    this.voidCancelBtn.disabled = busy;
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

  private buildPendingVoidState(config: SalesDeskConfig, btn: HTMLButtonElement, url: string): PendingVoidState {
    const saleId = String(btn.dataset.saleId).trim();
    const expectedVersion = resolveVoidExpectedVersion(btn.dataset.expectedVersion, config.eventVersion);
    const expectedRevision = parsePositiveInt(btn.dataset.expectedRevision);
    const state: PendingVoidState = { url, saleId, expectedVersion };
    if (expectedRevision !== undefined) state.expectedRevision = expectedRevision;
    return state;
  }

  private openVoidConfirm(config: SalesDeskConfig, btn: HTMLButtonElement, url: string): void {
    if (this.editingSaleId !== null) this.resetForm(config);
    this.pendingVoid = this.buildPendingVoidState(config, btn, url);
    this.voidConfirmLabel.textContent = `Confirm voiding sale ${this.pendingVoid.saleId}`;
    this.voidReasonInput.value = DEFAULT_VOID_REASON;
    this.voidConfirmBox.hidden = false;
    renderAlert(this.errorSlot, 'error', null);
    this.voidReasonInput.focus();
  }

  private async finishPanelRefresh(
    config: SalesDeskConfig,
    signal: AbortSignal,
    startEpoch: number,
    warningText: string,
  ): Promise<boolean> {
    signal.throwIfAborted();
    const requestCtrl = this.abortCtrl;
    this.abortCtrl = null;
    const result = await runPanelRefreshAfterWrite(
      this,
      this.errorSlot,
      config.showAndSellId,
      'sales',
      startEpoch,
      warningText,
      requestCtrl,
      () => {
        this.triggerReloadPanel(config.showAndSellId);
      },
    );
    return result === 'ok';
  }

  private async finishSaleSuccess(
    config: SalesDeskConfig,
    wasEdit: boolean,
    signal: AbortSignal,
    startEpoch: number,
  ): Promise<boolean> {
    this.writeIntent.reset();
    this.resetForm(config);
    showToast(wasEdit ? 'Sale updated.' : 'Sale recorded.', 'success');
    return this.finishPanelRefresh(config, signal, startEpoch, 'Sale saved, but failed to refresh latest data.');
  }

  private async finishVoidSuccess(
    config: SalesDeskConfig,
    url: string,
    signal: AbortSignal,
    startEpoch: number,
  ): Promise<boolean> {
    this.voidIntents.delete(url);
    this.clearVoidConfirm();
    showToast('Sale voided.', 'success');
    return this.finishPanelRefresh(config, signal, startEpoch, 'Sale voided, but failed to refresh latest data.');
  }

  private finishRequestState(
    config: SalesDeskConfig,
    signal: AbortSignal,
    startEpoch: number,
    keepDisabled: boolean,
  ): void {
    if (this.abortCtrl?.signal === signal) this.abortCtrl = null;
    this.submitting = false;
    if (!isRequestStale(this, signal, startEpoch)) {
      this.setSubmissionDisabled(config, keepDisabled);
    }
  }

  private async sendVoidFetch(
    config: SalesDeskConfig,
    pending: PendingVoidState,
    reason: string,
    signal: AbortSignal,
    startEpoch: number,
  ): Promise<boolean> {
    const intentPayload = {
      expectedVersion: pending.expectedVersion,
      ...(pending.expectedRevision !== undefined ? { expectedRevision: pending.expectedRevision } : {}),
      reason,
    };
    const idempotencyKey = this.voidIntentFor(pending.url).keyFor(intentPayload);
    const res = await authenticatedFetch(pending.url, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ ...intentPayload, idempotencyKey }),
      signal,
    });
    if (isRequestStale(this, signal, startEpoch)) return false;
    const bodyText = await res.text();
    if (isRequestStale(this, signal, startEpoch)) return false;
    if (!res.ok) {
      renderApiError(this.errorSlot, res, bodyText, () => this.triggerReloadPanel(config.showAndSellId));
      return false;
    }
    applyEventVersionFromBody(config, bodyText);
    return this.finishVoidSuccess(config, pending.url, signal, startEpoch);
  }

  private async executeVoidRequest(config: SalesDeskConfig, pending: PendingVoidState, reason: string): Promise<void> {
    const { signal, startEpoch } = this.beginRequest();
    let keepDisabled = false;
    this.submitting = true;
    this.setSubmissionDisabled(config);
    renderAlert(this.errorSlot, 'error', null);
    try {
      keepDisabled = await this.sendVoidFetch(config, pending, reason, signal, startEpoch);
    } catch {
      if (!isRequestStale(this, signal, startEpoch)) {
        renderAlert(this.errorSlot, 'error', 'Network error while voiding sale. Please try again.');
      }
    } finally {
      this.finishRequestState(config, signal, startEpoch, keepDisabled);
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

  private async sendSaleFetch(
    config: SalesDeskConfig,
    payload: Record<string, unknown>,
    signal: AbortSignal,
    startEpoch: number,
  ): Promise<boolean> {
    const idempotencyKey = this.writeIntent.keyFor(payload);
    const { url, method } = this.resolveSubmitTarget(config.showAndSellId);
    const res = await authenticatedFetch(url, {
      method,
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ ...payload, idempotencyKey }),
      signal,
    });
    if (isRequestStale(this, signal, startEpoch)) return false;
    const bodyText = await res.text();
    if (isRequestStale(this, signal, startEpoch)) return false;
    if (!res.ok) {
      renderApiError(this.errorSlot, res, bodyText, () => this.triggerReloadPanel(config.showAndSellId));
      return false;
    }
    applyEventVersionFromBody(config, bodyText);
    return this.finishSaleSuccess(config, method === 'PUT', signal, startEpoch);
  }

  private async submitSaleRequest(config: SalesDeskConfig, payload: Record<string, unknown>): Promise<void> {
    const { signal, startEpoch } = this.beginRequest();
    let keepDisabled = false;
    this.submitting = true;
    this.setSubmissionDisabled(config);
    renderAlert(this.errorSlot, 'error', null);
    try {
      keepDisabled = await this.sendSaleFetch(config, payload, signal, startEpoch);
    } catch {
      if (!isRequestStale(this, signal, startEpoch)) {
        renderAlert(this.errorSlot, 'error', 'Network error while saving sale. Please try again.');
      }
    } finally {
      this.finishRequestState(config, signal, startEpoch, keepDisabled);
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
  private abortCtrl: AbortController | null = null;
  private writeIntent = new WriteIntent();
  private submitting = false;
  private showingInvalidIntError = false;
  private returnInputs = new Map<string, HTMLInputElement>();
  private roundingInputs = new Map<string, HTMLInputElement>();
  private finalShareCells = new Map<string, HTMLTableCellElement>();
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

  private readonly onAuthCleared = (): void => {
    this.abortPendingRequests();
  };

  private abortPendingRequests(): void {
    this.abortCtrl?.abort();
    this.abortCtrl = null;
  }

  private beginRequest(): { signal: AbortSignal; startEpoch: number } {
    this.abortPendingRequests();
    const ctrl = new AbortController();
    this.abortCtrl = ctrl;
    return { signal: ctrl.signal, startEpoch: getAuthEpoch() };
  }

  private triggerReloadPanel(showAndSellId: string): void {
    const { signal, startEpoch } = this.beginRequest();
    void refreshShowAndSellPanel(this, showAndSellId, 'finalization', startEpoch, signal);
  }

  connectedCallback(): void {
    this.abortPendingRequests();
    document.removeEventListener('kw:auth-cleared', this.onAuthCleared);
    this.config = readJsonConfig(this, isValidFinalizationConfig);
    clearEl(this);
    if (!this.config) {
      this.appendChild(createCallout('error', 'Unable to load finalization configuration.'));
      return;
    }
    document.addEventListener('kw:auth-cleared', this.onAuthCleared);
    this.writeIntent.reset();
    this.submitting = false;
    this.showingInvalidIntError = false;
    this.returnInputs.clear();
    this.roundingInputs.clear();
    this.finalShareCells.clear();
    if (this.config.status === 'FINALIZED') {
      this.renderReopenForm(this.config);
      return;
    }
    this.renderFinalizeForm(this.config);
  }

  disconnectedCallback(): void {
    this.abortPendingRequests();
    document.removeEventListener('kw:auth-cleared', this.onAuthCleared);
  }

  private renderReopenForm(config: FinalizationFormConfig): void {
    this.errorSlot = el('div', { attrs: { 'data-finalization-error': '' } });
    this.reopenReasonInput = el('textarea', {
      className: 'kw-textarea',
      attrs: { id: 'kw-reopen-reason', name: 'reason', rows: '3', maxlength: '500', required: true },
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

  private async finishPanelRefresh(
    config: FinalizationFormConfig,
    signal: AbortSignal,
    startEpoch: number,
    warningText: string,
  ): Promise<RefreshResult> {
    signal.throwIfAborted();
    const requestCtrl = this.abortCtrl;
    this.abortCtrl = null;
    return runPanelRefreshAfterWrite(
      this,
      this.errorSlot,
      config.showAndSellId,
      'finalization',
      startEpoch,
      warningText,
      requestCtrl,
      () => {
        this.triggerReloadPanel(config.showAndSellId);
      },
    );
  }

  private async finishReopenSuccess(
    config: FinalizationFormConfig,
    signal: AbortSignal,
    startEpoch: number,
  ): Promise<RefreshResult> {
    this.writeIntent.reset();
    showToast('Event reopened.', 'success');
    return this.finishPanelRefresh(config, signal, startEpoch, 'Event reopened, but failed to refresh latest data.');
  }

  private writeRequestAlert(message: string | null): void {
    this.showingInvalidIntError = false;
    renderAlert(this.errorSlot, 'error', message);
  }

  private writeRequestApiError(config: FinalizationFormConfig, res: Response, bodyText: string): void {
    this.showingInvalidIntError = false;
    renderApiError(this.errorSlot, res, bodyText, () => this.triggerReloadPanel(config.showAndSellId));
  }

  private async sendReopenFetch(
    config: FinalizationFormConfig,
    payload: Record<string, unknown>,
    signal: AbortSignal,
    startEpoch: number,
  ): Promise<boolean> {
    const idempotencyKey = this.writeIntent.keyFor(payload);
    const res = await authenticatedFetch(`/api/v1/show-and-sells/${encodeURIComponent(config.showAndSellId)}/reopen`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ ...payload, idempotencyKey }),
      signal,
    });
    if (isRequestStale(this, signal, startEpoch)) return false;
    const bodyText = await res.text();
    if (isRequestStale(this, signal, startEpoch)) return false;
    if (!res.ok) {
      this.writeRequestApiError(config, res, bodyText);
      return false;
    }
    const result = await this.finishReopenSuccess(config, signal, startEpoch);
    return result !== 'stale';
  }

  private clearActiveAbort(signal: AbortSignal): void {
    if (this.abortCtrl?.signal === signal) this.abortCtrl = null;
    this.submitting = false;
  }

  private finishReopenState(signal: AbortSignal, startEpoch: number, keepDisabled: boolean): void {
    this.clearActiveAbort(signal);
    if (!isRequestStale(this, signal, startEpoch)) this.reopenBtn.disabled = keepDisabled;
  }

  private async runReopenRequest(config: FinalizationFormConfig, reason: string): Promise<void> {
    const { signal, startEpoch } = this.beginRequest();
    let keepDisabled = false;
    this.submitting = true;
    this.reopenBtn.disabled = true;
    this.writeRequestAlert(null);
    try {
      keepDisabled = await this.sendReopenFetch(
        config,
        { expectedVersion: config.eventVersion, reason },
        signal,
        startEpoch,
      );
    } catch {
      if (!isRequestStale(this, signal, startEpoch)) {
        this.writeRequestAlert('Network error while reopening event. Please try again.');
      }
    } finally {
      this.finishReopenState(signal, startEpoch, keepDisabled);
    }
  }

  private async handleReopenSubmit(config: FinalizationFormConfig): Promise<void> {
    if (this.submitting) return;
    const reason = this.reopenReasonInput.value.trim();
    if (!reason) {
      this.writeRequestAlert('Enter a reason for reopening this event.');
      return;
    }
    await this.runReopenRequest(config, reason);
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
          attrs: { tabindex: '0', role: 'region', 'aria-label': 'Returned inventory table' },
          children: [
            el('table', {
              className: 'kw-table kw-table--compact',
              children: [
                el('thead', {
                  children: [
                    el('tr', {
                      children: [
                        el('th', { text: 'Product', attrs: { scope: 'col' } }),
                        el('th', { className: 'kw-text-right', text: 'Allocated', attrs: { scope: 'col' } }),
                        el('th', { className: 'kw-text-right', text: 'Sold Immediate', attrs: { scope: 'col' } }),
                        el('th', { text: 'Actual Return', attrs: { scope: 'col' } }),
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
      attrs: { id: 'kw-fin-manual-adj-reason', name: 'manualCashAdjustmentReason', type: 'text', maxlength: '500' },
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
      attrs: { id: 'kw-fin-discrepancy-reason', name: 'cashDiscrepancyReason', type: 'text', maxlength: '500' },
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
    const finalCell = el('td', {
      className: 'kw-text-right kw-font-bold',
      text: formatCents(baseCents + draftCents),
      attrs: { 'data-scout-final-cents': scout.profileId },
    });
    this.finalShareCells.set(scout.profileId, finalCell);
    return el('tr', {
      children: [
        el('td', { text: scout.displayName }),
        el('td', { className: 'kw-text-right', text: `${scout.actualMinutes}m` }),
        el('td', { className: 'kw-text-right', text: formatCents(baseCents) }),
        el('td', { children: [input] }),
        finalCell,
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
    const tableContent: Node =
      rows.length === 0
        ? el('p', { className: 'kw-body2 kw-text-muted', text: 'No eligible Scouts with positive worked minutes.' })
        : el('div', {
            className: 'kw-table-wrap',
            attrs: { tabindex: '0', role: 'region', 'aria-label': 'Credit split preview table' },
            children: [
              el('table', {
                className: 'kw-table kw-table--compact',
                children: [
                  el('thead', {
                    children: [
                      el('tr', {
                        children: [
                          el('th', { text: 'Scout', attrs: { scope: 'col' } }),
                          el('th', { className: 'kw-text-right', text: 'Minutes', attrs: { scope: 'col' } }),
                          el('th', { className: 'kw-text-right', text: 'Base Share', attrs: { scope: 'col' } }),
                          el('th', { text: 'Rounding Cents', attrs: { scope: 'col' } }),
                          el('th', { className: 'kw-text-right', text: 'Final Share', attrs: { scope: 'col' } }),
                        ],
                      }),
                    ],
                  }),
                  el('tbody', { children: rows }),
                ],
              }),
            ],
          });
    return el('section', {
      className: 'kw-finalization__section kw-stack kw-stack--sm',
      children: [
        el('h3', { className: 'kw-h6', text: `Credit Split Preview (${config.splitMethod})` }),
        el('div', { className: 'kw-body2', text: `Event Pool: ${formatCents(config.wholePoolCents)}` }),
        this.roundingBarEl,
        tableContent,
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
      const cell = this.finalShareCells.get(scout.profileId);
      if (cell) cell.textContent = formatCents(this.splitPreview.baseSharesByProfileId[scout.profileId] + extra);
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
    if (this.splitPreview.eligible.length === 0 && remaining > 0) return NO_ELIGIBLE_SCOUTS_MSG;
    if (remaining > 0) return `Assign the remaining ${remaining} cent(s) before finalizing.`;
    return `Rounding exceeds pool by ${Math.abs(remaining)} cent(s).`;
  }

  private applyInvalidIntFinalizeState(preserveError = false): void {
    this.unassignedEl.textContent = 'Unassigned cents: Invalid';
    this.roundingHintEl.textContent = INVALID_FINALIZATION_INT_MSG;
    this.roundingBarEl.classList.add('kw-rounding-bar--blocked');
    this.roundingBarEl.classList.remove('kw-rounding-bar--ready');
    this.finalizeBtn.disabled = true;
    if (!preserveError) {
      this.showingInvalidIntError = true;
      renderAlert(this.errorSlot, 'error', INVALID_FINALIZATION_INT_MSG);
    }
  }

  private applyValidFinalizeState(
    config: FinalizationFormConfig,
    assignments: Record<string, number>,
    cashValid: boolean,
  ): void {
    if (this.showingInvalidIntError) {
      this.showingInvalidIntError = false;
      renderAlert(this.errorSlot, 'error', null);
    }
    const remaining = this.computeRemainingUnassigned(assignments);
    this.unassignedEl.textContent = `Unassigned cents: ${remaining}`;
    this.roundingHintEl.textContent = this.resolveRoundingHint(remaining);
    const blocked = remaining !== 0 || !cashValid;
    this.roundingBarEl.classList.toggle('kw-rounding-bar--blocked', remaining !== 0);
    this.roundingBarEl.classList.toggle('kw-rounding-bar--ready', remaining === 0);
    this.finalizeBtn.disabled = this.submitting || !RECORDABLE_STATUSES.has(config.status) || blocked;
  }

  private syncFinalizeState(config: FinalizationFormConfig, preserveError = false): void {
    this.saveDraftBtn.disabled = this.submitting || !RECORDABLE_STATUSES.has(config.status);
    const cashValid = this.syncCashDisplay(config);
    const returns = parseIntMap(this.returnInputs);
    const assignments = parseIntMap(this.roundingInputs);
    if (returns === null || assignments === null) {
      this.applyInvalidIntFinalizeState(preserveError);
      return;
    }
    this.applyValidFinalizeState(config, assignments, cashValid);
  }

  private async applyRoundingDraftResponse(
    res: Response,
    config: FinalizationFormConfig,
    signal: AbortSignal,
    startEpoch: number,
  ): Promise<void> {
    if (!res.ok) {
      const bodyText = await res.text();
      if (isRequestStale(this, signal, startEpoch)) return;
      this.writeRequestApiError(config, res, bodyText);
      return;
    }
    const bodyText = await res.text();
    if (isRequestStale(this, signal, startEpoch)) return;
    applyEventVersionFromBody(config, bodyText);
    this.writeRequestAlert(null);
    showToast('Rounding draft saved.', 'success');
  }

  private readValidatedDraftAssignments(): Record<string, number> | null {
    const assignments = parseIntMap(this.roundingInputs);
    if (assignments === null) {
      this.showingInvalidIntError = true;
      renderAlert(this.errorSlot, 'error', INVALID_ROUNDING_INT_MSG);
      return null;
    }
    return assignments;
  }

  private async sendRoundingDraftFetch(
    config: FinalizationFormConfig,
    roundingAssignments: Record<string, number>,
    signal: AbortSignal,
    startEpoch: number,
  ): Promise<void> {
    const res = await authenticatedFetch(
      `/api/v1/show-and-sells/${encodeURIComponent(config.showAndSellId)}/rounding-draft`,
      {
        method: 'PUT',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ expectedVersion: config.eventVersion, roundingAssignments }),
        signal,
      },
    );
    if (!isRequestStale(this, signal, startEpoch)) {
      await this.applyRoundingDraftResponse(res, config, signal, startEpoch);
    }
  }

  private finishRoundingDraftState(config: FinalizationFormConfig, signal: AbortSignal, startEpoch: number): void {
    this.clearActiveAbort(signal);
    if (!isRequestStale(this, signal, startEpoch)) {
      this.syncFinalizeState(config, true);
    }
  }

  private async runSaveRoundingDraft(
    config: FinalizationFormConfig,
    roundingAssignments: Record<string, number>,
  ): Promise<void> {
    const { signal, startEpoch } = this.beginRequest();
    this.submitting = true;
    this.saveDraftBtn.disabled = true;
    this.finalizeBtn.disabled = true;
    this.writeRequestAlert(null);
    try {
      await this.sendRoundingDraftFetch(config, roundingAssignments, signal, startEpoch);
    } catch {
      if (!isRequestStale(this, signal, startEpoch)) {
        this.writeRequestAlert('Network error while saving rounding draft.');
      }
    } finally {
      this.finishRoundingDraftState(config, signal, startEpoch);
    }
  }

  private async handleSaveRoundingDraft(config: FinalizationFormConfig): Promise<void> {
    if (this.submitting || !RECORDABLE_STATUSES.has(config.status)) return;
    const roundingAssignments = this.readValidatedDraftAssignments();
    if (roundingAssignments) await this.runSaveRoundingDraft(config, roundingAssignments);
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
    signal: AbortSignal,
    startEpoch: number,
  ): Promise<RefreshResult> {
    this.writeIntent.reset();
    this.surfaceWarnings(warnings);
    showToast('Event finalized.', 'success');
    return this.finishPanelRefresh(config, signal, startEpoch, 'Event finalized, but failed to refresh latest data.');
  }

  private finishFinalizeUi(config: FinalizationFormConfig, keepDisabled: boolean): void {
    if (keepDisabled) {
      this.finalizeBtn.disabled = true;
      this.saveDraftBtn.disabled = true;
      return;
    }
    this.syncFinalizeState(config, true);
  }

  private async sendFinalizeFetch(
    config: FinalizationFormConfig,
    payload: Record<string, unknown>,
    signal: AbortSignal,
    startEpoch: number,
  ): Promise<boolean> {
    const idempotencyKey = this.writeIntent.keyFor(payload);
    const res = await authenticatedFetch(
      `/api/v1/show-and-sells/${encodeURIComponent(config.showAndSellId)}/finalize`,
      {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ ...payload, idempotencyKey }),
        signal,
      },
    );
    if (isRequestStale(this, signal, startEpoch)) return false;
    if (!res.ok) {
      const bodyText = await res.text();
      if (isRequestStale(this, signal, startEpoch)) return false;
      this.writeRequestApiError(config, res, bodyText);
      return false;
    }
    const data = (await res.json()) as FinalizationApiResponse;
    if (isRequestStale(this, signal, startEpoch)) return false;
    const result = await this.finishFinalizeSuccess(config, data.warnings, signal, startEpoch);
    return result !== 'stale';
  }

  private finishFinalizeRequestState(
    config: FinalizationFormConfig,
    signal: AbortSignal,
    startEpoch: number,
    keepDisabled: boolean,
  ): void {
    this.clearActiveAbort(signal);
    if (!isRequestStale(this, signal, startEpoch)) {
      this.finishFinalizeUi(config, keepDisabled);
    }
  }

  private async submitFinalizeRequest(config: FinalizationFormConfig, payload: Record<string, unknown>): Promise<void> {
    const { signal, startEpoch } = this.beginRequest();
    let keepDisabled = false;
    this.submitting = true;
    this.finalizeBtn.disabled = true;
    this.saveDraftBtn.disabled = true;
    this.writeRequestAlert(null);
    try {
      keepDisabled = await this.sendFinalizeFetch(config, payload, signal, startEpoch);
    } catch {
      if (!isRequestStale(this, signal, startEpoch)) {
        this.writeRequestAlert('Network error while finalizing event. Please try again.');
      }
    } finally {
      this.finishFinalizeRequestState(config, signal, startEpoch, keepDisabled);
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
      this.writeRequestAlert(reasonError);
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
