/* cspell:ignore retarget */
import { fetchAuthSession } from 'aws-amplify/auth';
import { Hub } from 'aws-amplify/utils';
import htmx, { type HtmxBeforeSwapDetails, type HtmxRequestConfig, type HtmxResponseInfo } from 'htmx.org';
import { registerSignOutCleanup } from '../lib/authUtils';
import { sanitizeRedirect } from '../lib/redirect';
import { hasAsciiControlChar, hasUrlCredentials, isRootRelativePath } from '../lib/urlSafety';
import { clearEl, createCallout, createIcon, el, type CalloutSeverity } from './dom';
import {
  consumeTargetRenderSeq,
  getCurrentRenderSeq,
  navigate,
  resolveRoute,
  restoreModalDrawerIfNoOpenDialog,
  seedTargetRenderSeq,
} from './router';
import { clearToasts, showToast } from './toast';

export const SHELL_FRAME_ID = 'kw-shell-frame';
export const MAIN_CONTENT_ID = 'kw-main-content';
export const GENERIC_ERROR_TOAST = 'An internal error occurred. Please try again.';
export const PUBLIC_UNAVAILABLE_TITLE = 'This order link is not available.';
export const PUBLIC_UNAVAILABLE_BODY =
  'The link may have expired, the seller may have stopped accepting public orders, or the address may be mistyped. Please ask the seller for a new link.';
export const PUBLIC_BUSY_TITLE = 'Service temporarily busy.';
export const PUBLIC_BUSY_BODY = 'This order page is temporarily busy. Please wait a moment and try again.';

const RETRY_HEADER = 'X-KW-Retry';
const AUTH_PATH_PREFIXES = ['/api/ui/', '/api/v1/'];
const HTTP_SCHEME_RE = /^https?:\/\//i;
const NETWORK_ERROR_TOAST = 'Network error. Please check your connection and try again.';
const TIMEOUT_ERROR_TOAST = 'Request timed out. Please try again.';

let cachedIdToken: string | null = null;
let cachedAccountSub: string | null = null;
let authEpoch = 0;
let lastSubSwitch: { fromEpoch: number; toEpoch: number; sub: string } | null = null;
let shellCacheVersion = 0;
let lastAppliedShellVersion = 0;
let mfaHandledInTurn = false;
const xhrAuthEpochMap = new WeakMap<XMLHttpRequest, number>();
const activeAuthRequests = new Set<XMLHttpRequest>();

export function getShellCacheVersion(): number {
  return shellCacheVersion;
}

export function bumpShellCacheVersion(): number {
  shellCacheVersion += 1;
  return shellCacheVersion;
}

function isAllowedHttpApiUrl(rawPath: string): boolean {
  return HTTP_SCHEME_RE.test(rawPath) && !rawPath.includes('\\') && !hasAsciiControlChar(rawPath);
}

function isAllowedRawApiPath(rawPath: unknown): rawPath is string {
  if (typeof rawPath !== 'string' || !rawPath) return false;
  return isRootRelativePath(rawPath) || isAllowedHttpApiUrl(rawPath);
}

function resolveBaseUrl(): string {
  return document.baseURI || window.location.href;
}

function isSameOriginAuthUrl(url: URL): boolean {
  if (url.origin !== window.location.origin || hasUrlCredentials(url)) return false;
  return AUTH_PATH_PREFIXES.some((prefix) => url.pathname.startsWith(prefix));
}

export function resolveAuthApiUrl(rawPath: unknown): URL | null {
  if (!isAllowedRawApiPath(rawPath)) return null;
  try {
    const url = new URL(rawPath, resolveBaseUrl());
    return isSameOriginAuthUrl(url) ? url : null;
  } catch {
    return null;
  }
}

function canonicalAuthPath(rawPath: unknown): string | null {
  const resolved = resolveAuthApiUrl(rawPath);
  return resolved ? `${resolved.pathname}${resolved.search}` : null;
}

export function isAuthApiPath(rawPath: unknown): boolean {
  return resolveAuthApiUrl(rawPath) !== null;
}

function readIdToken(session: Awaited<ReturnType<typeof fetchAuthSession>>): string | null {
  return session.tokens?.idToken?.toString() ?? null;
}

function readNonEmptyString(value: unknown): string | null {
  return typeof value === 'string' && value.length > 0 ? value : null;
}

function readIdTokenSub(session: Awaited<ReturnType<typeof fetchAuthSession>>): string | null {
  return readNonEmptyString(session.tokens?.idToken?.payload?.sub);
}

function sessionOptions(forceRefresh: boolean): { forceRefresh: true } | undefined {
  return forceRefresh ? { forceRefresh: true } : undefined;
}

function abortActiveAuthRequests(): void {
  const pending = Array.from(activeAuthRequests);
  activeAuthRequests.clear();
  for (const xhr of pending) {
    if (typeof xhr.abort === 'function') xhr.abort();
  }
}

export function getAuthEpoch(): number {
  return authEpoch;
}

export function clearCachedToken(): void {
  authEpoch += 1;
  cachedIdToken = null;
  cachedAccountSub = null;
  lastSubSwitch = null;
  abortActiveAuthRequests();
}

function matchesLastSubSwitch(startEpoch: number, nextSub: string): boolean {
  return (
    lastSubSwitch !== null &&
    lastSubSwitch.fromEpoch === startEpoch &&
    lastSubSwitch.toEpoch === authEpoch &&
    lastSubSwitch.sub === nextSub
  );
}

function syncAccountSub(nextSub: string | null, startEpoch: number): boolean {
  if (!nextSub) return false;
  const switched = Boolean(cachedAccountSub && nextSub !== cachedAccountSub);
  if (switched) {
    clearCachedToken();
    lastSubSwitch = { fromEpoch: startEpoch, toEpoch: authEpoch, sub: nextSub };
    teardownPreviousAccountDom();
  }
  cachedAccountSub = nextSub;
  return switched;
}

function maybeRerenderAfterSwitch(switched: boolean): void {
  if (!switched || resolveRoute(window.location.pathname).kind !== 'authed') return;
  navigate(`${window.location.pathname}${window.location.search}`, true);
}

function resolveStaleRefresh(nextSub: string | null, nextToken: string | null, startEpoch: number): string | null {
  if (!nextSub || !matchesLastSubSwitch(startEpoch, nextSub)) return null;
  cachedIdToken = nextToken;
  return cachedIdToken;
}

function applyRefreshedSession(
  session: Awaited<ReturnType<typeof fetchAuthSession>>,
  startEpoch: number,
): string | null {
  const nextSub = readIdTokenSub(session);
  const nextToken = readIdToken(session);
  if (startEpoch !== authEpoch) {
    return resolveStaleRefresh(nextSub, nextToken, startEpoch);
  }
  const switched = syncAccountSub(nextSub, startEpoch);
  cachedIdToken = nextToken;
  maybeRerenderAfterSwitch(switched);
  return cachedIdToken;
}

export async function refreshIdToken(forceRefresh = false): Promise<string | null> {
  const epoch = authEpoch;
  try {
    const session = await fetchAuthSession(sessionOptions(forceRefresh));
    return applyRefreshedSession(session, epoch);
  } catch {
    if (epoch === authEpoch) cachedIdToken = null;
    return null;
  }
}

type MfaDialogElement = HTMLElement & {
  open?: () => void;
  close?: () => void;
  wipeSensitiveContent?: () => void;
};

export function wipeMfaDialogs(): void {
  for (const node of document.querySelectorAll<MfaDialogElement>('kw-mfa-dialog')) {
    node.wipeSensitiveContent?.();
    node.close?.();
    node.remove();
  }
}

function clearHtmxHistoryStorage(): void {
  try {
    sessionStorage.removeItem('htmx-history-cache');
    sessionStorage.removeItem('htmx-current-path-for-history');
  } catch {
    return;
  }
}

function teardownPreviousAccountDom(): void {
  wipeMfaDialogs();
  bumpShellCacheVersion();
  lastAppliedShellVersion = shellCacheVersion;
  clearToasts();
  clearHtmxHistoryStorage();
  document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
  document.getElementById(SHELL_FRAME_ID)?.remove();
}

export function clearAuthShellState(): void {
  clearCachedToken();
  teardownPreviousAccountDom();
}

function completeShellSignOut(): void {
  clearAuthShellState();
  navigate('/login', true);
}

registerSignOutCleanup(completeShellSignOut);

function buildLoginRedirectPath(safePath: string): string {
  if (safePath === '/login' || safePath.startsWith('/login?')) return safePath;
  return `/login?redirect=${encodeURIComponent(safePath)}`;
}

export function redirectToLogin(currentPath?: string): void {
  clearAuthShellState();
  if (currentPath === undefined && window.location.pathname === '/login') return;
  const raw = currentPath ?? `${window.location.pathname}${window.location.search}`;
  const safe = sanitizeRedirect(raw, '/home');
  navigate(buildLoginRedirectPath(safe), true);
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
  restoreModalDrawerIfNoOpenDialog();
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
  let dialog = document.querySelector<MfaDialogElement>('kw-mfa-dialog');
  if (!dialog) {
    dialog = document.createElement('kw-mfa-dialog') as MfaDialogElement;
    document.body.appendChild(dialog);
  }
  if (dialog.querySelector('dialog[open]')) return;
  dialog.open?.();
}

function isPublicBuyerPath(pathname: string): boolean {
  return pathname.startsWith('/o/') || pathname.startsWith('/r/');
}

function renderPublicBusy(target: Element): void {
  const retryBtn = el('button', {
    className: 'kw-btn kw-btn--primary kw-receipt-retry',
    text: 'Try again',
    attrs: { type: 'button' },
  });
  retryBtn.addEventListener('click', () => {
    window.location.reload();
  });
  const alert = createCallout('warning', [
    el('h6', { className: 'kw-callout-title', text: PUBLIC_BUSY_TITLE }),
    el('p', { className: 'kw-body2', text: PUBLIC_BUSY_BODY }),
    retryBtn,
  ]);
  const wrap = el('div', {
    className: 'kw-public-unavailable-wrap',
    children: [el('div', { className: 'kw-public-unavailable', children: [alert] })],
  });
  target.appendChild(wrap);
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
        className: 'kw-empty-card-body kw-text-center',
        children: [
          el('h6', { className: 'kw-h6 kw-text-muted kw-gutter-bottom', text: title }),
          el('p', { className: 'kw-body1 kw-text-muted', text: body }),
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
                      el('span', { className: 'kw-body2 kw-text-muted', text: 'Show read-only' }),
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
        'Click "New Campaign" to create your first campaign for this Scout.',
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

function buildProfileCampaignsPanelError(alert: HTMLElement): HTMLDivElement {
  return el('div', {
    className: 'kw-stack kw-stack--lg',
    children: [
      alert,
      buildEmptyStateCard(
        'No Sales Campaigns Yet',
        'Click "New Campaign" to create your first campaign for this Scout.',
      ),
    ],
  });
}

function appendStandardError(target: Element, alert: HTMLElement, pathname: string): void {
  if (target.id === 'kw-admin-tab-panel') {
    target.appendChild(buildAdminCatalogsErrorFallback(alert));
    return;
  }
  if (target.id === 'kw-profile-campaigns-panel') {
    target.appendChild(buildProfileCampaignsPanelError(alert));
    showToast(GENERIC_ERROR_TOAST, 'error');
    return;
  }
  const fallback = PATH_FALLBACK_BUILDERS.find(([pattern]) => pattern.test(pathname))?.[1];
  target.appendChild(fallback ? fallback(alert) : alert);
  showToast(GENERIC_ERROR_TOAST, 'error');
}

function isCampaignsAccessError(status: number, pathname: string): boolean {
  return (status === 403 || status === 404) && /^\/scouts\/[^/]+\/campaigns\/?$/.test(pathname);
}

function renderPathSpecificError(target: Element, status: number, pathname: string): boolean {
  if (/^\/scouts\/[^/]+\/manage\/?$/.test(pathname)) {
    target.appendChild(createCallout('error', 'Profile not found'));
    showToast(GENERIC_ERROR_TOAST, 'error');
    return true;
  }
  if (isCampaignsAccessError(status, pathname)) {
    target.appendChild(createCallout('error', "Profile not found or you don't have access to this profile."));
    showToast(GENERIC_ERROR_TOAST, 'error');
    return true;
  }
  return false;
}

function renderStandardInlineError(target: Element, status: number, bodyText: string, pathname: string): void {
  if (renderPathSpecificError(target, status, pathname)) return;
  if (target.id === 'kw-user-data-tab-panel') {
    target.appendChild(el('h6', { className: 'kw-h6 kw-gutter-bottom', text: 'Seller Profiles' }));
  }
  const alert = createCallout('error', `${buildErrorPrefix(pathname)}: ${extractErrorMessage(bodyText, status)}`);
  appendStandardError(target, alert, pathname);
}

const SIMPLE_ID_SELECTOR_RE = /^#[^\s>+~[\]:.,()]+$/;

export function resolveSelectorElement(selector: string | null): Element | null {
  if (!selector) return null;
  if (SIMPLE_ID_SELECTOR_RE.test(selector)) {
    const byId = document.getElementById(selector.slice(1));
    if (byId) return byId;
  }
  try {
    return document.querySelector(selector);
  } catch {
    return null;
  }
}

function findSelectErrorTarget(target: Element): Element | null {
  const selector = target.getAttribute('hx-target-error') ?? target.closest('form')?.getAttribute('hx-target-422');
  return resolveSelectorElement(selector ?? null);
}

function findSourceInlineErrorTarget(source: Element | null | undefined): Element | null {
  const selector = source ? readClosestAttr(source, 'hx-target-error') : null;
  return resolveSelectorElement(selector);
}

function resolveInlineErrorTarget(target: Element, source?: Element | null): Element | null {
  const sourceSelector = source ? readClosestAttr(source, 'hx-target-error') : null;
  if (sourceSelector !== null) {
    return resolveSelectorElement(sourceSelector);
  }
  return target.tagName === 'SELECT' ? findSelectErrorTarget(target) : target;
}

function renderPublicInlineError(target: Element, status: number, pathname: string): void {
  if (pathname.startsWith('/r/')) {
    renderReceiptLoadError(target);
    return;
  }
  if (status === 503) {
    renderPublicBusy(target);
    return;
  }
  renderPublicUnavailable(target);
}

export function renderInlineError(
  target: Element,
  status: number,
  bodyText: string,
  pathname: string,
  source?: Element | null,
): void {
  const resolved = resolveInlineErrorTarget(target, source);
  if (!resolved) {
    showToast(GENERIC_ERROR_TOAST, 'error');
    return;
  }
  clearEl(resolved);
  restoreModalDrawerIfNoOpenDialog();
  if (isPublicBuyerPath(pathname)) {
    renderPublicInlineError(resolved, status, pathname);
    return;
  }
  renderStandardInlineError(resolved, status, bodyText, pathname);
}

function handleConfigRequest(evt: Event): void {
  const detail = (evt as CustomEvent<HtmxRequestConfig>).detail;
  const canonical = canonicalAuthPath(detail.path);
  if (!canonical) return;
  detail.path = canonical;
  detail.headers['X-Requested-With'] = 'fetch';
  if (cachedIdToken) {
    detail.headers.Authorization = `Bearer ${cachedIdToken}`;
  }
}

const ERROR_TARGET_STATUSES = new Set([404, 409, 422, 429, 503]);
const SWAPPABLE_HTML_STATUSES = new Set([409, 422, 429]);
const MUTATING_VERBS = new Set(['post', 'put', 'patch', 'delete']);
const xhrRenderSequenceMap = new WeakMap<XMLHttpRequest, number>();

interface PendingTargetRetry {
  seq: number;
  promise: Promise<void>;
}

const pendingTargetRetries = new WeakMap<Element, PendingTargetRetry>();

export async function awaitPendingTargetRetry(target: Element): Promise<void> {
  const pending = pendingTargetRetries.get(target);
  if (!pending || pending.seq !== getCurrentRenderSeq()) return;
  await pending.promise;
}

type ExtendedBeforeRequestDetails = {
  elt?: Element | null;
  target?: Element | null;
  xhr?: XMLHttpRequest;
  requestConfig?: { path?: unknown; elt?: Element | null };
  pathInfo?: { requestPath?: unknown; finalRequestPath?: unknown };
};

type ExtendedBeforeSwapDetails = Omit<HtmxBeforeSwapDetails, 'requestConfig'> & {
  elt?: Element | null;
  selectOverride?: string;
  swapOverride?: string;
  requestConfig?: { verb?: string; elt?: Element | null };
};

type ExtendedResponseInfo = Omit<HtmxResponseInfo, 'requestConfig'> & {
  elt?: Element | null;
  etc?: { swapOverride?: string };
  select?: string;
  requestConfig: Omit<HtmxResponseInfo['requestConfig'], 'parameters' | 'elt'> & {
    elt?: Element | null;
    parameters?: FormData | Record<string, unknown>;
  };
};

function resolveSourceElement(detail: {
  elt?: Element | null;
  requestConfig?: { elt?: Element | null };
}): Element | null {
  return detail.requestConfig?.elt ?? detail.elt ?? null;
}

function isMutatingVerb(verb: string | undefined): boolean {
  return Boolean(verb && MUTATING_VERBS.has(verb.toLowerCase()));
}

function isHtmlXhr(xhr: Pick<XMLHttpRequest, 'getResponseHeader'>): boolean {
  const contentType = xhr.getResponseHeader?.('Content-Type') ?? '';
  return contentType.toLowerCase().includes('text/html');
}

function readClosestAttr(elt: Element, attr: string): string | null {
  return elt.closest(`[${attr}]`)?.getAttribute(attr) ?? null;
}

function resolveErrorSlotSelector(elt: Element | null | undefined, status?: number): string | null {
  if (!elt) return null;
  const byStatus = status !== undefined ? readClosestAttr(elt, `hx-target-${status}`) : null;
  return byStatus ?? readClosestAttr(elt, 'hx-target-error') ?? readClosestAttr(elt, 'hx-target-422');
}

function hasSwap404Header(xhr: Pick<XMLHttpRequest, 'getResponseHeader'>): boolean {
  return xhr.getResponseHeader?.('X-KW-Swap-404') === '1';
}

function hasExplicit404OptIn(detail: ExtendedBeforeSwapDetails, pathname: string): boolean {
  const source = resolveSourceElement(detail);
  return isPublicBuyerPath(pathname) || Boolean(source && readClosestAttr(source, 'hx-target-404'));
}

function isSwappable404(detail: ExtendedBeforeSwapDetails, pathname: string): boolean {
  if (detail.xhr.status !== 404) return false;
  return hasSwap404Header(detail.xhr) || hasExplicit404OptIn(detail, pathname);
}

function isSwappablePublic503(detail: ExtendedBeforeSwapDetails, pathname: string): boolean {
  if (detail.xhr.status !== 503 || !isPublicBuyerPath(pathname)) return false;
  if (pathname.startsWith('/r/')) return true;
  return isMutatingVerb(detail.requestConfig?.verb);
}

function isSwappableHtmlStatus(detail: ExtendedBeforeSwapDetails, pathname: string): boolean {
  if (!isHtmlXhr(detail.xhr)) return false;
  if (SWAPPABLE_HTML_STATUSES.has(detail.xhr.status)) return true;
  return isSwappable404(detail, pathname) || isSwappablePublic503(detail, pathname);
}

function hasServerRetargetHeader(xhr: Pick<XMLHttpRequest, 'getResponseHeader'>): boolean {
  return Boolean(xhr.getResponseHeader?.('HX-Retarget'));
}

function applyErrorTarget(detail: ExtendedBeforeSwapDetails): void {
  if (!ERROR_TARGET_STATUSES.has(detail.xhr.status) || hasServerRetargetHeader(detail.xhr)) return;
  const targetEl = resolveSelectorElement(resolveErrorSlotSelector(resolveSourceElement(detail), detail.xhr.status));
  if (!targetEl) return;
  detail.target = targetEl;
  detail.swapOverride = 'innerHTML';
  detail.selectOverride = 'unset';
}

function readPathInfo(pathInfo: ExtendedBeforeRequestDetails['pathInfo']): unknown {
  return pathInfo?.finalRequestPath ?? pathInfo?.requestPath;
}

function extractBeforeRequestPath(detail: ExtendedBeforeRequestDetails | undefined): unknown {
  if (!detail) return undefined;
  return detail.requestConfig?.path ?? readPathInfo(detail.pathInfo);
}

function trackActiveAuthXhr(xhr: XMLHttpRequest): void {
  activeAuthRequests.add(xhr);
  if (typeof xhr.addEventListener !== 'function') return;
  const cleanup = () => {
    activeAuthRequests.delete(xhr);
  };
  xhr.addEventListener('loadend', cleanup, { once: true });
  xhr.addEventListener('abort', cleanup, { once: true });
}

function recordRequestRenderSeq(detail: ExtendedBeforeRequestDetails | undefined, xhr: XMLHttpRequest): void {
  const seq = consumeTargetRenderSeq(detail?.target);
  if (seq !== undefined) {
    xhrRenderSequenceMap.set(xhr, seq);
  }
}

function recordRequestAuthEpoch(detail: ExtendedBeforeRequestDetails | undefined, xhr: XMLHttpRequest): void {
  if (!isAuthApiPath(extractBeforeRequestPath(detail))) return;
  xhrAuthEpochMap.set(xhr, authEpoch);
  trackActiveAuthXhr(xhr);
}

function clearSourceErrorSlot(detail: ExtendedBeforeRequestDetails): void {
  const slot = findSourceInlineErrorTarget(resolveSourceElement(detail));
  if (slot) clearEl(slot);
}

function handleBeforeRequest(evt: Event): void {
  const detail = (evt as CustomEvent<ExtendedBeforeRequestDetails | undefined>).detail;
  const xhr = detail?.xhr;
  if (!xhr) return;
  recordRequestRenderSeq(detail, xhr);
  recordRequestAuthEpoch(detail, xhr);
  clearSourceErrorSlot(detail);
}

export function isStaleAuthXhr(xhr: XMLHttpRequest | undefined): boolean {
  const recorded = xhr ? xhrAuthEpochMap.get(xhr) : undefined;
  return recorded !== undefined && recorded !== authEpoch;
}

function isStaleRenderSwap(xhr: XMLHttpRequest): boolean {
  const seq = xhrRenderSequenceMap.get(xhr);
  return seq !== undefined && seq !== getCurrentRenderSeq();
}

function handleServerErrorBeforeSwap(detail: ExtendedBeforeSwapDetails, pathname: string): void {
  detail.shouldSwap = false;
  if (isMutatingVerb(detail.requestConfig?.verb)) {
    return;
  }
  detail.isError = false;
  renderInlineError(detail.target, detail.xhr.status, detail.xhr.responseText, pathname, resolveSourceElement(detail));
}

function handleBeforeSwap(evt: Event): void {
  const detail = (evt as CustomEvent<ExtendedBeforeSwapDetails>).detail;
  if (isStaleRenderSwap(detail.xhr) || isStaleAuthXhr(detail.xhr)) {
    detail.shouldSwap = false;
    detail.isError = false;
    evt.stopImmediatePropagation();
    return;
  }
  const pathname = window.location.pathname;
  if (isSwappableHtmlStatus(detail, pathname)) {
    applyErrorTarget(detail);
    detail.shouldSwap = true;
    detail.isError = false;
    return;
  }
  if (detail.xhr.status >= 500) {
    handleServerErrorBeforeSwap(detail, pathname);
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

function readElementSwap(elt: Element | null | undefined): string | undefined {
  return elt?.closest('[hx-swap]')?.getAttribute('hx-swap') ?? undefined;
}

function resolveRetrySwap(detail: ExtendedResponseInfo, elt: Element | null | undefined): string | undefined {
  return nonEmptyString(detail.etc?.swapOverride) ?? readElementSwap(elt);
}

function resolveRetrySelect(detail: ExtendedResponseInfo): string | undefined {
  return nonEmptyString(detail.select);
}

function buildRetryOptions(detail: ExtendedResponseInfo, freshToken: string): Record<string, unknown> {
  const source = resolveSourceElement(detail);
  const options: Record<string, unknown> = {
    target: detail.target,
    headers: {
      Authorization: `Bearer ${freshToken}`,
      'X-Requested-With': 'fetch',
      [RETRY_HEADER]: '1',
    },
  };
  const optionalEntries: readonly [string, unknown][] = [
    ['source', source],
    ['swap', resolveRetrySwap(detail, source)],
    ['select', resolveRetrySelect(detail)],
    ['values', extractRetryValues(detail.requestConfig.parameters)],
  ];
  for (const [key, value] of optionalEntries) {
    if (value) options[key] = value;
  }
  return options;
}

function isStaleRetrySeq(prevSeq: number | undefined): boolean {
  return prevSeq !== undefined && prevSeq !== getCurrentRenderSeq();
}

async function runDeclarativeAuthRetry(detail: ExtendedResponseInfo, path: string, fresh: string): Promise<void> {
  try {
    await htmx.ajax(detail.requestConfig.verb, path, buildRetryOptions(detail, fresh));
  } catch {
    showToast('Request failed due to a network error. Please try again.', 'error');
  }
}

async function executeAuthRetryAjax(
  detail: ExtendedResponseInfo,
  fresh: string,
  prevSeq: number | undefined,
): Promise<void> {
  const canonical = isStaleRetrySeq(prevSeq) ? null : canonicalAuthPath(detail.requestConfig.path);
  if (!canonical) return;
  if (prevSeq !== undefined) {
    seedTargetRenderSeq(detail.target, prevSeq);
    await htmx.ajax(detail.requestConfig.verb, canonical, buildRetryOptions(detail, fresh));
    return;
  }
  await runDeclarativeAuthRetry(detail, canonical, fresh);
}

async function retryWithFreshToken(detail: ExtendedResponseInfo, prevSeq?: number): Promise<void> {
  if (detail.requestConfig.headers[RETRY_HEADER] === '1') {
    redirectToLogin();
    return;
  }
  const startEpoch = authEpoch;
  const fresh = await refreshIdToken(true);
  if (startEpoch !== authEpoch) return;
  if (!fresh) {
    redirectToLogin();
    return;
  }
  await executeAuthRetryAjax(detail, fresh, prevSeq);
}

function startAuthRetry(detail: ExtendedResponseInfo): void {
  if (isStaleRenderSwap(detail.xhr)) return;
  const prevSeq = xhrRenderSequenceMap.get(detail.xhr);
  const target = detail.target;
  const entry: PendingTargetRetry = {
    seq: prevSeq ?? getCurrentRenderSeq(),
    promise: Promise.resolve(),
  };
  const tracked = retryWithFreshToken(detail, prevSeq).finally(() => {
    if (target && pendingTargetRetries.get(target) === entry) {
      pendingTargetRetries.delete(target);
    }
  });
  entry.promise = tracked;
  if (target) pendingTargetRetries.set(target, entry);
  tracked.catch(() => {});
}

function handleMutationError(detail: ExtendedResponseInfo): void {
  const { xhr } = detail;
  const message = xhr.status >= 500 ? GENERIC_ERROR_TOAST : extractErrorMessage(xhr.responseText, xhr.status);
  const errorSlot = resolveSelectorElement(resolveErrorSlotSelector(resolveSourceElement(detail), xhr.status));
  if (errorSlot) {
    clearEl(errorSlot);
    errorSlot.appendChild(createCallout('error', message));
  }
  showToast(message, 'error');
}

function dispatchHttpError(detail: ExtendedResponseInfo): void {
  if (isMutatingVerb(detail.requestConfig.verb)) {
    handleMutationError(detail);
    return;
  }
  renderInlineError(
    detail.target,
    detail.xhr.status,
    detail.xhr.responseText,
    window.location.pathname,
    resolveSourceElement(detail),
  );
}

function isRetryableAuthError(detail: ExtendedResponseInfo): boolean {
  return detail.xhr.status === 401 && isAuthApiPath(detail.requestConfig.path);
}

function handleResponseError(evt: Event): void {
  const detail = (evt as CustomEvent<ExtendedResponseInfo>).detail;
  if (isStaleAuthXhr(detail.xhr)) return;
  if (isRetryableAuthError(detail)) {
    startAuthRetry(detail);
    return;
  }
  if (isMfaRequiredResponse(detail.xhr)) {
    handleMfaRequired(detail.target);
    return;
  }
  if (detail.xhr.status >= 400) {
    dispatchHttpError(detail);
  }
}

export function isRetryRequest(detail: { requestConfig?: { headers?: Record<string, string> } } | undefined): boolean {
  const headers = detail?.requestConfig?.headers;
  return Boolean(headers && headers[RETRY_HEADER] === '1');
}

function isManagedHtmxRequest(detail: Partial<ExtendedResponseInfo> | undefined): boolean {
  if (detail?.xhr && xhrRenderSequenceMap.has(detail.xhr)) return true;
  return isRetryRequest(detail);
}

function findNetworkErrorSlot(source: Element | null): Element | null {
  return resolveSelectorElement(resolveErrorSlotSelector(source));
}

function shouldIgnoreTransportError(detail: Partial<ExtendedResponseInfo> | undefined): boolean {
  return isStaleAuthXhr(detail?.xhr) || isManagedHtmxRequest(detail);
}

function handleDeclarativeTransportError(evt: Event, message: string): void {
  const detail = (evt as CustomEvent<Partial<ExtendedResponseInfo> | undefined>).detail;
  if (shouldIgnoreTransportError(detail)) return;
  const slot = findNetworkErrorSlot(detail ? resolveSourceElement(detail) : null);
  if (slot) {
    clearEl(slot);
    slot.appendChild(createCallout('error', message));
  }
  showToast(message, 'error');
}

function handleSendError(evt: Event): void {
  handleDeclarativeTransportError(evt, NETWORK_ERROR_TOAST);
}

function handleTimeoutError(evt: Event): void {
  handleDeclarativeTransportError(evt, TIMEOUT_ERROR_TOAST);
}

function handleMfaRequired(target: Element): void {
  if (mfaHandledInTurn) return;
  mfaHandledInTurn = true;
  queueMicrotask(() => {
    mfaHandledInTurn = false;
  });
  if (window.location.pathname.startsWith('/admin')) {
    renderMfaRequiredState(target);
    return;
  }
  openMfaDialog();
}

function splicePreservedNode(fragment: DocumentFragment, existing: HTMLElement | null, id: string): void {
  if (!existing) return;
  const placeholder = fragment.querySelector(`#${id}`);
  if (placeholder && placeholder !== existing) {
    placeholder.replaceWith(existing);
  }
}

function ensureNodeMounted(existing: HTMLElement | null, fallbackParent: HTMLElement): void {
  if (!existing || document.body.contains(existing)) return;
  fallbackParent.appendChild(existing);
}

function applyRefreshedShellHtml(frame: HTMLElement, html: string): void {
  const existingMain = document.getElementById(MAIN_CONTENT_ID);
  const existingRegion = document.getElementById('kw-toast-region');
  const template = document.createElement('template');
  // Same-origin /api/ui/account/shell HTML rendered server-side.
  template.innerHTML = html;
  splicePreservedNode(template.content, existingMain, MAIN_CONTENT_ID);
  template.content.querySelector('#kw-toast-region')?.remove();
  frame.replaceChildren(template.content);
  ensureNodeMounted(existingMain, frame);
  ensureNodeMounted(existingRegion, document.body);
  htmx.process?.(frame);
  document.dispatchEvent(new CustomEvent('kw:shell-refreshed'));
}

function shouldApplyShellRefresh(startEpoch: number, version: number, frame: HTMLElement): boolean {
  return startEpoch === authEpoch && version >= lastAppliedShellVersion && document.body.contains(frame);
}

export async function refreshShellFrame(): Promise<void> {
  const frame = document.getElementById(SHELL_FRAME_ID);
  if (!frame) return;
  const startEpoch = authEpoch;
  const version = bumpShellCacheVersion();
  const res = await authenticatedFetch(`/api/ui/account/shell?_cv=${version}`, {
    headers: { 'HX-Request': 'true' },
  });
  if (!res.ok) return;
  const html = await res.text();
  if (!shouldApplyShellRefresh(startEpoch, version, frame)) return;
  lastAppliedShellVersion = version;
  applyRefreshedShellHtml(frame, html);
}

function handleOAuthRedirectComplete(): void {
  void refreshIdToken(true).then((token) => {
    const saved = sessionStorage.getItem('oauth_redirect');
    sessionStorage.removeItem('oauth_redirect');
    if (!token) {
      redirectToLogin('/login');
      return;
    }
    navigate(sanitizeRedirect(saved, '/home'), true);
  });
}

function handleAuthSessionLoss(): void {
  if (resolveRoute(window.location.pathname).kind === 'authed') {
    redirectToLogin();
    return;
  }
  clearAuthShellState();
}

const AUTH_HUB_HANDLERS: Record<string, () => void> = {
  signInWithRedirect: handleOAuthRedirectComplete,
  signedOut: handleAuthSessionLoss,
  tokenRefresh_failure: handleAuthSessionLoss,
  signedIn: () => {
    cachedIdToken = null;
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

function updateOrdersSummaryButton(btn: HTMLElement, expanded: boolean): void {
  const [iconName, text] = expanded
    ? (['ExpandLess', 'Hide Summary'] as const)
    : (['ExpandMore', 'Show Summary'] as const);
  const icon = btn.querySelector('svg');
  if (icon) icon.replaceWith(createIcon(iconName, 'kw-icon--sm'));
  const label = btn.querySelector('span');
  if (label) label.textContent = text;
}

function setOrdersSummaryState(btn: HTMLElement, panel: HTMLElement, expanded: boolean): void {
  panel.hidden = !expanded;
  btn.setAttribute('aria-expanded', String(expanded));
  updateOrdersSummaryButton(btn, expanded);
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

function isNarrowTabViewport(): boolean {
  const media = window.matchMedia?.('(max-width: 599.95px)');
  if (media) return media.matches;
  return window.innerWidth < 600;
}

function scrollTablistActive(tablist: HTMLElement): void {
  if (tablist.scrollWidth <= tablist.clientWidth) return;
  const activeTab = tablist.querySelector<HTMLElement>('.kw-tab--active');
  if (!activeTab) return;
  const listRect = tablist.getBoundingClientRect();
  const tabRect = activeTab.getBoundingClientRect();
  if (tabRect.left < listRect.left) {
    tablist.scrollLeft += tabRect.left - listRect.left;
  } else if (tabRect.right > listRect.right) {
    tablist.scrollLeft += tabRect.right - listRect.right;
  }
}

export function scrollActiveTabIntoView(root: ParentNode = document): void {
  if (!isNarrowTabViewport()) return;
  for (const tablist of root.querySelectorAll<HTMLElement>('.kw-tabs')) {
    scrollTablistActive(tablist);
  }
}

interface KwNavigateDetail {
  path?: unknown;
  replace?: unknown;
  toast?: unknown;
  severity?: unknown;
  refreshShell?: unknown;
}

const VALID_TOAST_SEVERITIES = new Set<string>(['error', 'success', 'info', 'warning']);

function parseToastSeverity(value: unknown): CalloutSeverity {
  return typeof value === 'string' && VALID_TOAST_SEVERITIES.has(value) ? (value as CalloutSeverity) : 'success';
}

function readNavigateDetail(evt: Event): KwNavigateDetail {
  return (evt as CustomEvent<KwNavigateDetail | undefined>).detail ?? {};
}

function applyNavigateEffects(detail: KwNavigateDetail): void {
  const toastMsg = nonEmptyString(detail.toast);
  if (toastMsg) showToast(toastMsg, parseToastSeverity(detail.severity));
  if (detail.refreshShell === true) void refreshShellFrame().catch(() => {});
}

function handleKwNavigate(evt: Event): void {
  const detail = readNavigateDetail(evt);
  const rawPath = typeof detail.path === 'string' ? detail.path : undefined;
  navigate(sanitizeRedirect(rawPath, '/home'), Boolean(detail.replace));
  applyNavigateEffects(detail);
}

function handleAfterSwap(): void {
  initOrdersSummaryToggle(document);
  restoreModalDrawerIfNoOpenDialog();
  scrollActiveTabIntoView(document);
}

function handleMfaRequiredEvent(): void {
  const target = document.getElementById(MAIN_CONTENT_ID) ?? document.body;
  handleMfaRequired(target);
}

function handleShellRefreshEvent(): void {
  void refreshShellFrame().catch(() => {});
}

export function installHtmxBridge(): () => void {
  registerSignOutCleanup(completeShellSignOut);
  document.body.addEventListener('htmx:configRequest', handleConfigRequest);
  document.body.addEventListener('htmx:beforeRequest', handleBeforeRequest);
  document.body.addEventListener('htmx:beforeSwap', handleBeforeSwap);
  document.body.addEventListener('htmx:afterSwap', handleAfterSwap);
  document.body.addEventListener('htmx:responseError', handleResponseError);
  document.body.addEventListener('htmx:sendError', handleSendError);
  document.body.addEventListener('htmx:timeout', handleTimeoutError);
  document.body.addEventListener('click', handleSummaryToggleClick);
  document.body.addEventListener('kw:mfa-required', handleMfaRequiredEvent);
  document.body.addEventListener('kw:shell-refresh', handleShellRefreshEvent);
  document.body.addEventListener('kw:navigate', handleKwNavigate);
  initOrdersSummaryToggle(document);
  scrollActiveTabIntoView(document);
  return () => {
    document.body.removeEventListener('htmx:configRequest', handleConfigRequest);
    document.body.removeEventListener('htmx:beforeRequest', handleBeforeRequest);
    document.body.removeEventListener('htmx:beforeSwap', handleBeforeSwap);
    document.body.removeEventListener('htmx:afterSwap', handleAfterSwap);
    document.body.removeEventListener('htmx:responseError', handleResponseError);
    document.body.removeEventListener('htmx:sendError', handleSendError);
    document.body.removeEventListener('htmx:timeout', handleTimeoutError);
    document.body.removeEventListener('click', handleSummaryToggleClick);
    document.body.removeEventListener('kw:mfa-required', handleMfaRequiredEvent);
    document.body.removeEventListener('kw:shell-refresh', handleShellRefreshEvent);
    document.body.removeEventListener('kw:navigate', handleKwNavigate);
  };
}

function buildAuthHeaders(init: RequestInit | undefined, token: string | null): Headers {
  const headers = new Headers(init?.headers);
  headers.set('X-Requested-With', 'fetch');
  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  }
  return headers;
}

async function retryAuthenticatedFetch(
  href: string,
  init: RequestInit | undefined,
  first: Response,
  startEpoch: number,
): Promise<Response> {
  if (startEpoch !== authEpoch) return first;
  const fresh = await refreshIdToken(true);
  if (startEpoch !== authEpoch) return first;
  if (!fresh) {
    redirectToLogin();
    return first;
  }
  return fetch(href, { ...init, headers: buildAuthHeaders(init, fresh) });
}

export async function authenticatedFetch(url: string, init?: RequestInit): Promise<Response> {
  const resolved = resolveAuthApiUrl(url);
  if (!resolved) {
    throw new Error('Refusing authenticated request to disallowed URL');
  }
  const startEpoch = authEpoch;
  const token = cachedIdToken ?? (await refreshIdToken());
  if (startEpoch !== authEpoch) {
    return new Response(null, { status: 401 });
  }
  const first = await fetch(resolved.href, { ...init, headers: buildAuthHeaders(init, token) });
  if (first.status !== 401) {
    return first;
  }
  return retryAuthenticatedFetch(resolved.href, init, first, startEpoch);
}
