import { fetchAuthSession } from 'aws-amplify/auth';
import { Hub } from 'aws-amplify/utils';
import htmx, { type HtmxBeforeSwapDetails, type HtmxRequestConfig, type HtmxResponseInfo } from 'htmx.org';
import { getSafeRedirect } from '../lib/redirect';
import { clearEl, createCallout, createIcon, el } from './dom';
import { consumeTargetRenderSeq, getCurrentRenderSeq, navigate } from './router';
import { showToast } from './toast';

export const SHELL_FRAME_ID = 'kw-shell-frame';
export const MAIN_CONTENT_ID = 'kw-main-content';
export const GENERIC_ERROR_TOAST = 'An internal error occurred. Please try again.';
export const PUBLIC_UNAVAILABLE_TITLE = 'This order link is not available.';
export const PUBLIC_UNAVAILABLE_BODY =
  'The link may have expired, the seller may have stopped accepting public orders, or the address may be mistyped. Please ask the seller for a new link.';

const RETRY_HEADER = 'X-KW-Retry';
const AUTH_PATH_PREFIXES = ['/api/ui/', '/api/v1/'];

let cachedIdToken: string | null = null;
let shellCacheVersion = 0;

export function getShellCacheVersion(): number {
  return shellCacheVersion;
}

export function bumpShellCacheVersion(): number {
  shellCacheVersion += 1;
  return shellCacheVersion;
}

export function isAuthApiPath(rawPath: string): boolean {
  const pathname = toPathname(rawPath);
  return AUTH_PATH_PREFIXES.some((prefix) => pathname.startsWith(prefix));
}

function toPathname(rawPath: string): string {
  try {
    return new URL(rawPath, window.location.origin).pathname;
  } catch {
    return rawPath;
  }
}

function readIdToken(session: Awaited<ReturnType<typeof fetchAuthSession>>): string | null {
  return session.tokens?.idToken?.toString() ?? null;
}

export function clearCachedToken(): void {
  cachedIdToken = null;
}

export async function refreshIdToken(forceRefresh = false): Promise<string | null> {
  try {
    const session = await fetchAuthSession(forceRefresh ? { forceRefresh: true } : undefined);
    cachedIdToken = readIdToken(session);
    return cachedIdToken;
  } catch {
    cachedIdToken = null;
    return null;
  }
}

export function redirectToLogin(currentPath?: string): void {
  const raw = currentPath ?? `${window.location.pathname}${window.location.search}`;
  const safe = getSafeRedirect(raw, '/home');
  const encoded = encodeURIComponent(safe);
  window.location.assign(`/login?redirect=${encoded}`);
}

const ERROR_PREFIX_RULES: readonly [RegExp, string][] = [
  [/^\/scouts\/[^/]+\/campaigns\/[^/]+\/orders/, 'Failed to load orders'],
  [/^\/scouts\/[^/]+\/campaigns\/[^/]+\/summary/, 'Failed to load summary'],
  [/^\/scouts\/[^/]+\/campaigns\/?$/, 'Failed to load campaigns'],
  [/^\/scouts\/?$/, 'Failed to load profiles'],
  [/^\/catalogs\/[^/]+\/preview/, 'Error loading catalog'],
  [/^\/catalogs/, 'Failed to load catalogs'],
  [/^\/payment-methods/, 'Failed to load payment methods'],
  [/^\/account\/settings/, 'Failed to load account information'],
  [/^\/admin\/user-data\//, 'Error loading profiles'],
];

export function buildErrorPrefix(pathname: string): string {
  return ERROR_PREFIX_RULES.find(([pattern]) => pattern.test(pathname))?.[1] ?? 'Failed to load';
}

function nonEmptyString(value: unknown): string | undefined {
  return typeof value === 'string' && value.trim() ? value.trim() : undefined;
}

export function extractErrorMessage(bodyText: string, status: number): string {
  try {
    const parsed = JSON.parse(bodyText) as { message?: unknown; error?: unknown };
    return nonEmptyString(parsed.message) ?? nonEmptyString(parsed.error) ?? `Request failed (${status})`;
  } catch {
    // Non-JSON response body; fall back to HTTP status.
  }
  return `Request failed (${status})`;
}

export function isMfaRequiredResponse(
  xhr: Pick<XMLHttpRequest, 'status' | 'responseText' | 'getResponseHeader'>,
): boolean {
  if (xhr.status !== 403) return false;
  const trigger = xhr.getResponseHeader('HX-Trigger') ?? '';
  if (trigger.includes('kw:mfa-required')) return true;
  return xhr.responseText.includes('MFA_REQUIRED');
}

export function renderMfaRequiredState(target: Element): void {
  clearEl(target);
  const setupBtn = el('button', {
    className: 'kw-btn kw-btn--primary kw-btn--lg',
    attrs: { type: 'button' },
    children: [createIcon('QrCode2', 'kw-icon--sm'), 'Set Up MFA'],
  });
  setupBtn.addEventListener('click', () => {
    openMfaDialog();
  });
  const content = el('div', {
    className: 'kw-card-content kw-mfa-gate-content kw-stack',
    children: [
      el('div', {
        className: 'kw-row kw-row--center',
        children: [createIcon('Security', 'kw-icon--xl')],
      }),
      el('h2', { className: 'kw-h5', text: 'MFA Setup Required' }),
      createCallout(
        'warning',
        'Administrator Security Policy: Admin operations require Multi-Factor Authentication (MFA).',
      ),
      el('p', {
        className: 'kw-body1 kw-text-muted',
        text: 'Multi-Factor Authentication (MFA) is required to access administrator features and perform administrative operations. Please set up TOTP MFA on your account to continue.',
      }),
      el('div', { className: 'kw-row kw-row--center', children: [setupBtn] }),
    ],
  });
  const card = el('div', {
    className: 'kw-card kw-card--elevated kw-mfa-gate',
    attrs: { 'data-testid': 'mfa-setup-required-state' },
    children: [content],
  });
  target.appendChild(card);
}

export function openMfaDialog(): void {
  let dialog = document.querySelector('kw-mfa-dialog') as (HTMLElement & { open?: () => void }) | null;
  if (!dialog) {
    dialog = document.createElement('kw-mfa-dialog') as HTMLElement & { open?: () => void };
    document.body.appendChild(dialog);
  }
  dialog.open?.();
}

function isPublicBuyerPath(pathname: string): boolean {
  return pathname.startsWith('/o/') || pathname.startsWith('/r/');
}

function renderPublicUnavailable(target: Element): void {
  const alert = createCallout('warning', [
    el('h6', { className: 'kw-callout-title', text: PUBLIC_UNAVAILABLE_TITLE }),
    el('p', { className: 'kw-body2', text: PUBLIC_UNAVAILABLE_BODY }),
  ]);
  const wrap = el('div', {
    className: 'kw-public-unavailable-wrap',
    children: [el('div', { className: 'kw-public-unavailable', children: [alert] })],
  });
  target.appendChild(wrap);
}

function renderReceiptLoadError(target: Element): void {
  const retryBtn = el('button', {
    className: 'kw-btn kw-btn--primary kw-receipt-retry',
    text: 'Try again',
    attrs: { type: 'button', 'data-testid': 'receipt-retry' },
  });
  retryBtn.addEventListener('click', () => {
    window.location.reload();
  });
  const card = el('div', {
    className: 'kw-paper kw-public-receipt-error',
    attrs: { 'data-testid': 'receipt-load-error' },
    children: [
      el('h4', { className: 'kw-h4 kw-receipt-error-title', text: 'We could not load your receipt' }),
      el('p', {
        className: 'kw-body2',
        text: 'That is usually a connection problem rather than a problem with your link — your order is still placed.',
      }),
      retryBtn,
    ],
  });
  const wrap = el('div', {
    className: 'kw-public-receipt-wrap',
    children: [card],
  });
  target.appendChild(wrap);
}

function buildEmptyStateCard(title: string, body: string): HTMLDivElement {
  return el('div', {
    className: 'kw-card',
    children: [
      el('div', {
        className: 'kw-card-content kw-card-body--lg kw-text-center kw-stack kw-stack--sm',
        children: [
          el('h6', { className: 'kw-h6 kw-text-muted', text: title }),
          el('p', { className: 'kw-body2', text: body }),
        ],
      }),
    ],
  });
}

function buildScoutsErrorFallback(alert: HTMLElement): HTMLDivElement {
  const headerCard = el('div', {
    className: 'kw-card kw-page-header-card',
    children: [
      el('div', {
        className: 'kw-card-content kw-page-header-content',
        children: [
          el('div', {
            className: 'kw-page-header__row',
            children: [
              el('div', {
                className: 'kw-page-header__main',
                children: [
                  el('div', {
                    className: 'kw-page-header__title-row',
                    children: [el('h1', { className: 'kw-h4 kw-page-header__title', text: 'My Scouts' })],
                  }),
                ],
              }),
              el('div', {
                className: 'kw-page-header__actions kw-scouts-header-actions',
                children: [
                  el('label', {
                    className: 'kw-check-label',
                    children: [
                      el('span', {
                        className: 'kw-switch',
                        children: [
                          el('input', {
                            attrs: { type: 'checkbox', role: 'switch', 'aria-label': 'Show read-only', checked: true },
                          }),
                          el('span', {
                            className: 'kw-switch-track',
                            children: [el('span', { className: 'kw-switch-thumb' })],
                          }),
                        ],
                      }),
                      'Show read-only',
                    ],
                  }),
                  el('div', {
                    className: 'kw-scouts-header-btns',
                    children: [
                      el('button', {
                        className: 'kw-btn kw-btn--outlined',
                        attrs: { type: 'button', 'data-nav': '/accept-invite' },
                        children: [createIcon('CardGiftcard', 'kw-icon--sm'), 'Accept Invite'],
                      }),
                      el('button', {
                        className: 'kw-btn kw-btn--primary',
                        attrs: { type: 'button' },
                        children: [createIcon('Add', 'kw-icon--sm'), 'Create Scout'],
                      }),
                    ],
                  }),
                ],
              }),
            ],
          }),
        ],
      }),
    ],
  });
  const emptyCard = el('div', {
    className: 'kw-card',
    children: [
      el('div', {
        className: 'kw-card-body--lg kw-empty-card-body kw-text-center',
        children: [
          el('h6', { className: 'kw-h6 kw-gutter-bottom kw-text-muted', text: 'No Scouts Yet' }),
          el('p', {
            className: 'kw-body1 kw-text-muted',
            text: 'Click "Create Scout" to add your first seller profile.',
          }),
        ],
      }),
    ],
  });
  return el('div', {
    className: 'kw-stack kw-stack--lg',
    children: [headerCard, alert, emptyCard],
  });
}

function buildCampaignsErrorFallback(alert: HTMLElement): HTMLDivElement {
  const breadcrumbs = el('nav', {
    className: 'kw-breadcrumbs',
    attrs: { 'aria-label': 'breadcrumb' },
    children: [
      el('ol', {
        className: 'kw-breadcrumbs__list',
        children: [
          el('li', {
            className: 'kw-breadcrumbs__item',
            children: [
              el('button', {
                className: 'kw-breadcrumbs__link',
                text: 'Profiles',
                attrs: { type: 'button', 'data-nav': '/scouts' },
              }),
            ],
          }),
        ],
      }),
    ],
  });
  const headerCard = el('div', {
    className: 'kw-card kw-page-header-card',
    children: [
      el('div', {
        className: 'kw-card-content kw-page-header-content',
        children: [
          el('div', {
            className: 'kw-page-header__row',
            children: [
              el('div', {
                className: 'kw-page-header__main kw-page-header__title-row',
                children: [
                  el('button', {
                    className: 'kw-icon-btn kw-icon-btn--sm kw-page-header__back',
                    attrs: { type: 'button', 'aria-label': 'Back to profiles', 'data-nav': '/scouts' },
                    children: [createIcon('ArrowBack', 'kw-icon--sm')],
                  }),
                  el('h1', { className: 'kw-page-header__title', text: 'Campaigns' }),
                ],
              }),
              el('div', {
                className: 'kw-page-header__actions',
                children: [
                  el('button', {
                    className: 'kw-btn kw-btn--primary',
                    attrs: { type: 'button', 'data-nav': '/create-campaign' },
                    children: [createIcon('Add', 'kw-icon--sm'), 'New Campaign'],
                  }),
                ],
              }),
            ],
          }),
        ],
      }),
    ],
  });
  return el('div', {
    className: 'kw-stack kw-stack--lg',
    children: [
      breadcrumbs,
      headerCard,
      alert,
      buildEmptyStateCard(
        'No Sales Campaigns Yet',
        'Start a new popcorn campaign to track orders, payments, and reports.',
      ),
    ],
  });
}

function buildAdminCatalogsErrorFallback(alert: HTMLElement): HTMLElement {
  return el('section', {
    className: 'kw-stack',
    children: [
      el('div', {
        children: [
          el('h6', { className: 'kw-h6 kw-gutter-bottom', text: 'Shared Product Catalogs' }),
          el('p', {
            className: 'kw-body2 kw-text-muted',
            text: 'Manage admin-created product catalogs shared with all users.',
          }),
        ],
      }),
      alert,
    ],
  });
}

const PATH_FALLBACK_BUILDERS: readonly [RegExp, (alert: HTMLElement) => HTMLElement][] = [
  [/^\/scouts\/?$/, buildScoutsErrorFallback],
  [/^\/scouts\/[^/]+\/campaigns\/?$/, buildCampaignsErrorFallback],
];

function appendStandardError(target: Element, alert: HTMLElement, pathname: string): void {
  if (target.id === 'kw-admin-tab-panel') {
    target.appendChild(buildAdminCatalogsErrorFallback(alert));
    return;
  }
  const fallback = PATH_FALLBACK_BUILDERS.find(([pattern]) => pattern.test(pathname))?.[1];
  target.appendChild(fallback ? fallback(alert) : alert);
  showToast(GENERIC_ERROR_TOAST, 'error');
}

function renderStandardInlineError(target: Element, status: number, bodyText: string, pathname: string): void {
  if (/^\/scouts\/[^/]+\/manage\/?$/.test(pathname)) {
    target.appendChild(createCallout('error', 'Profile not found'));
    showToast(GENERIC_ERROR_TOAST, 'error');
    return;
  }
  if (target.id === 'kw-user-data-tab-panel') {
    target.appendChild(el('h6', { className: 'kw-h6 kw-gutter-bottom', text: 'Seller Profiles' }));
  }
  const alert = createCallout('error', `${buildErrorPrefix(pathname)}: ${extractErrorMessage(bodyText, status)}`);
  appendStandardError(target, alert, pathname);
}

export function renderInlineError(target: Element, status: number, bodyText: string, pathname: string): void {
  clearEl(target);
  if (pathname.startsWith('/r/')) {
    renderReceiptLoadError(target);
    return;
  }
  if (isPublicBuyerPath(pathname)) {
    renderPublicUnavailable(target);
    return;
  }
  renderStandardInlineError(target, status, bodyText, pathname);
}

function handleConfigRequest(evt: Event): void {
  const detail = (evt as CustomEvent<HtmxRequestConfig>).detail;
  if (!isAuthApiPath(detail.path)) return;
  detail.headers['X-Requested-With'] = 'fetch';
  if (cachedIdToken) {
    detail.headers.Authorization = `Bearer ${cachedIdToken}`;
  }
}

const ERROR_TARGET_STATUSES = new Set([409, 422, 429]);
const xhrRenderSequenceMap = new WeakMap<XMLHttpRequest, number>();

type ExtendedBeforeRequestDetails = {
  target?: Element | null;
  xhr?: XMLHttpRequest;
};

type ExtendedBeforeSwapDetails = HtmxBeforeSwapDetails & {
  elt?: Element | null;
  swapOverride?: string;
};

type ExtendedResponseInfo = Omit<HtmxResponseInfo, 'requestConfig'> & {
  elt?: Element | null;
  requestConfig: Omit<HtmxResponseInfo['requestConfig'], 'parameters'> & {
    parameters?: FormData | Record<string, unknown>;
  };
};

function isHtmlXhr(xhr: Pick<XMLHttpRequest, 'getResponseHeader'>): boolean {
  const contentType = xhr.getResponseHeader?.('Content-Type') ?? '';
  return contentType.toLowerCase().includes('text/html');
}

function isPublic404(status: number, pathname: string): boolean {
  return status === 404 && isPublicBuyerPath(pathname);
}

function isHtmlConflictOrLimit(xhr: Pick<XMLHttpRequest, 'status' | 'getResponseHeader'>): boolean {
  return (xhr.status === 409 || xhr.status === 429) && isHtmlXhr(xhr);
}

function isSwappableHtmlStatus(xhr: Pick<XMLHttpRequest, 'status' | 'getResponseHeader'>, pathname: string): boolean {
  if (xhr.status === 422 || isPublic404(xhr.status, pathname)) return true;
  return isHtmlConflictOrLimit(xhr);
}

function readClosestAttr(elt: Element, attr: string): string | null {
  return elt.closest(`[${attr}]`)?.getAttribute(attr) ?? null;
}

function findErrorTargetSelector(elt: Element | null | undefined, status: number): string | null {
  if (!elt) return null;
  return readClosestAttr(elt, `hx-target-${status}`) ?? readClosestAttr(elt, 'hx-target-422');
}

function applyErrorTarget(detail: ExtendedBeforeSwapDetails): void {
  if (!ERROR_TARGET_STATUSES.has(detail.xhr.status)) return;
  const selector = findErrorTargetSelector(detail.elt, detail.xhr.status);
  const targetEl = selector ? document.querySelector(selector) : null;
  if (!targetEl) return;
  detail.target = targetEl;
  detail.swapOverride = 'innerHTML';
}

function handleBeforeRequest(evt: Event): void {
  const detail = (evt as CustomEvent<ExtendedBeforeRequestDetails>).detail;
  const seq = consumeTargetRenderSeq(detail?.target);
  if (seq !== undefined && detail?.xhr) {
    xhrRenderSequenceMap.set(detail.xhr, seq);
  }
}

function isStaleRenderSwap(xhr: XMLHttpRequest): boolean {
  const seq = xhrRenderSequenceMap.get(xhr);
  return seq !== undefined && seq !== getCurrentRenderSeq();
}

function handleBeforeSwap(evt: Event): void {
  const detail = (evt as CustomEvent<ExtendedBeforeSwapDetails>).detail;
  if (isStaleRenderSwap(detail.xhr)) {
    detail.shouldSwap = false;
    detail.isError = false;
    return;
  }
  const pathname = window.location.pathname;
  if (isSwappableHtmlStatus(detail.xhr, pathname)) {
    applyErrorTarget(detail);
    detail.shouldSwap = true;
    detail.isError = false;
    return;
  }
  if (detail.xhr.status >= 500) {
    detail.shouldSwap = false;
    detail.isError = false;
    renderInlineError(detail.target, detail.xhr.status, detail.xhr.responseText, pathname);
  }
}

function appendFormEntry(values: Record<string, unknown>, key: string, value: FormDataEntryValue): void {
  const prev = values[key];
  if (prev === undefined) {
    values[key] = value;
  } else {
    values[key] = Array.isArray(prev) ? [...prev, value] : [prev, value];
  }
}

function nonEmptyValues(values: Record<string, unknown>): Record<string, unknown> | undefined {
  return Object.keys(values).length > 0 ? values : undefined;
}

function extractRetryValues(
  params: FormData | Record<string, unknown> | undefined,
): Record<string, unknown> | undefined {
  if (!params) return undefined;
  if (!(params instanceof FormData)) return nonEmptyValues(params);
  const values: Record<string, unknown> = {};
  for (const [key, value] of params.entries()) appendFormEntry(values, key, value);
  return nonEmptyValues(values);
}

function resolveRetrySwap(elt: Element | null | undefined): string | undefined {
  return elt?.closest('[hx-swap]')?.getAttribute('hx-swap') ?? undefined;
}

function buildRetryOptions(detail: ExtendedResponseInfo, freshToken: string): Record<string, unknown> {
  const values = extractRetryValues(detail.requestConfig.parameters);
  const swap = resolveRetrySwap(detail.elt);
  return {
    target: detail.target,
    ...(detail.elt ? { source: detail.elt } : {}),
    ...(swap ? { swap } : {}),
    ...(values ? { values } : {}),
    headers: {
      Authorization: `Bearer ${freshToken}`,
      'X-Requested-With': 'fetch',
      [RETRY_HEADER]: '1',
    },
  };
}

async function retryWithFreshToken(detail: ExtendedResponseInfo): Promise<void> {
  if (detail.requestConfig.headers[RETRY_HEADER] === '1') {
    redirectToLogin();
    return;
  }
  const fresh = await refreshIdToken(true);
  if (!fresh) {
    redirectToLogin();
    return;
  }
  try {
    await htmx.ajax(detail.requestConfig.verb, detail.requestConfig.path, buildRetryOptions(detail, fresh));
  } catch {
    showToast('Request failed due to a network error. Please try again.', 'error');
  }
}

function handleClientError(_target: Element, xhr: XMLHttpRequest): void {
  showToast(extractErrorMessage(xhr.responseText, xhr.status), 'error');
}

function handleResponseError(evt: Event): void {
  const detail = (evt as CustomEvent<ExtendedResponseInfo>).detail;
  const { xhr, target } = detail;
  if (xhr.status === 401) {
    void retryWithFreshToken(detail);
    return;
  }
  if (isMfaRequiredResponse(xhr)) {
    handleMfaRequired(target);
    return;
  }
  if (xhr.status >= 500) {
    renderInlineError(target, xhr.status, xhr.responseText, window.location.pathname);
    return;
  }
  if (xhr.status >= 400) {
    handleClientError(target, xhr);
  }
}

function handleMfaRequired(target: Element): void {
  if (window.location.pathname.startsWith('/admin')) {
    renderMfaRequiredState(target);
    return;
  }
  openMfaDialog();
}

function liftToastRegionToBody(): HTMLElement | null {
  const region = document.getElementById('kw-toast-region');
  if (region) document.body.appendChild(region);
  return region;
}

function restoreToastRegion(frame: HTMLElement, savedRegion: HTMLElement | null): void {
  if (!savedRegion) return;
  savedRegion.remove();
  const freshRegion = frame.querySelector('#kw-toast-region');
  if (freshRegion) {
    while (savedRegion.firstChild) freshRegion.appendChild(savedRegion.firstChild);
    return;
  }
  document.body.appendChild(savedRegion);
}

export async function refreshShellFrame(): Promise<void> {
  const frame = document.getElementById(SHELL_FRAME_ID);
  if (!frame) return;
  const existingMain = document.getElementById(MAIN_CONTENT_ID);
  const savedRegion = liftToastRegionToBody();
  try {
    const version = bumpShellCacheVersion();
    await refreshIdToken();
    await htmx.ajax('get', `/api/ui/account/shell?_cv=${version}`, {
      target: frame,
      swap: 'innerHTML',
    });
    restoreMainContent(existingMain);
    document.dispatchEvent(new CustomEvent('kw:shell-refreshed'));
  } finally {
    restoreToastRegion(frame, savedRegion);
  }
}

function handleOAuthRedirectComplete(): void {
  void refreshIdToken(true).then(() => {
    const saved = sessionStorage.getItem('oauth_redirect');
    sessionStorage.removeItem('oauth_redirect');
    navigate(getSafeRedirect(saved, '/home'), true);
  });
}

const AUTH_HUB_HANDLERS: Record<string, () => void> = {
  signInWithRedirect: handleOAuthRedirectComplete,
  signedOut: clearCachedToken,
  tokenRefresh_failure: clearCachedToken,
  signedIn: () => {
    void refreshIdToken();
  },
  tokenRefresh: () => {
    void refreshIdToken();
  },
};

export function installAuthHubListener(): () => void {
  return Hub.listen('auth', ({ payload }) => {
    const handler = AUTH_HUB_HANDLERS[payload.event];
    if (handler) handler();
  });
}

function restoreMainContent(existingMain: HTMLElement | null): void {
  if (!existingMain) return;
  const freshMain = document.getElementById(MAIN_CONTENT_ID);
  if (freshMain && freshMain !== existingMain) {
    freshMain.replaceWith(existingMain);
  }
}

function restoreDrawerIfNoOpenDialog(): void {
  if (document.querySelector('dialog[open]')) return;
  const drawer = document.querySelector('.kw-drawer');
  if (!drawer?.hasAttribute('data-kw-modal-aria-hidden')) return;
  const previous = drawer.getAttribute('data-kw-modal-aria-hidden');
  drawer.removeAttribute('data-kw-modal-aria-hidden');
  if (previous) {
    drawer.setAttribute('aria-hidden', previous);
  } else {
    drawer.removeAttribute('aria-hidden');
  }
}

function setOrdersSummaryState(btn: HTMLElement, panel: HTMLElement, expanded: boolean): void {
  panel.hidden = !expanded;
  btn.setAttribute('aria-expanded', expanded ? 'true' : 'false');
  const label = btn.querySelector('span');
  if (label) {
    label.textContent = expanded ? 'Hide Summary' : 'Show Summary';
  }
}

function isCompactViewport(): boolean {
  return window.matchMedia?.('(max-width: 899.95px)')?.matches ?? false;
}

export function initOrdersSummaryToggle(root: ParentNode = document): void {
  const btn = root.querySelector<HTMLElement>('[data-toggle-summary]');
  const panel = root.querySelector<HTMLElement>('#kw-orders-summary-panel');
  if (!btn || !panel) return;
  setOrdersSummaryState(btn, panel, !isCompactViewport());
}

function handleSummaryToggleClick(evt: Event): void {
  const btn = (evt.target as Element | null)?.closest?.<HTMLElement>('[data-toggle-summary]');
  if (!btn) return;
  const panel = document.getElementById('kw-orders-summary-panel');
  if (!panel) return;
  setOrdersSummaryState(btn, panel, panel.hidden);
}

export function installHtmxBridge(): void {
  document.body.addEventListener('htmx:configRequest', handleConfigRequest);
  document.body.addEventListener('htmx:beforeRequest', handleBeforeRequest);
  document.body.addEventListener('htmx:beforeSwap', handleBeforeSwap);
  document.body.addEventListener('htmx:afterSwap', () => {
    initOrdersSummaryToggle(document);
    restoreDrawerIfNoOpenDialog();
  });
  document.body.addEventListener('htmx:responseError', handleResponseError);
  document.body.addEventListener('click', handleSummaryToggleClick);
  document.body.addEventListener('kw:mfa-required', () => {
    const target = document.getElementById(MAIN_CONTENT_ID) ?? document.body;
    handleMfaRequired(target);
  });
  document.body.addEventListener('kw:shell-refresh', () => {
    void refreshShellFrame().catch(() => {});
  });
  initOrdersSummaryToggle(document);
}

function buildAuthHeaders(init: RequestInit | undefined, token: string | null): Headers {
  const headers = new Headers(init?.headers);
  headers.set('X-Requested-With', 'fetch');
  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  }
  return headers;
}

export async function authenticatedFetch(url: string, init?: RequestInit): Promise<Response> {
  const token = cachedIdToken ?? (await refreshIdToken());
  const first = await fetch(url, { ...init, headers: buildAuthHeaders(init, token) });
  if (first.status !== 401) {
    return first;
  }
  const fresh = await refreshIdToken(true);
  if (!fresh) {
    redirectToLogin();
    return first;
  }
  return fetch(url, { ...init, headers: buildAuthHeaders(init, fresh) });
}
