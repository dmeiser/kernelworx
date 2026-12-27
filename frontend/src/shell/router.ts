import { signOut } from 'aws-amplify/auth';
import htmx from 'htmx.org';
import { mountDevFooter, unmountDevFooter } from './devFooter';
import { clearEl, createSpinner, el, setRobotsNoIndex } from './dom';
import {
  clearCachedToken,
  getShellCacheVersion,
  MAIN_CONTENT_ID,
  redirectToLogin,
  refreshIdToken,
  SHELL_FRAME_ID,
} from './htmxBridge';
import { renderAuthPage, renderLandingPage, renderPrivacyPage, renderStoryPage } from './publicPages';

const APP_ROOT_ID = 'app';
const CAMPAIGN_PANEL_ID = 'kw-campaign-tab-panel';
let renderSeq = 0;
const targetRenderSequenceMap = new WeakMap<Element, number>();

export function getCurrentRenderSeq(): number {
  return renderSeq;
}

export function consumeTargetRenderSeq(target: Element | null | undefined): number | undefined {
  if (!target) return undefined;
  const seq = targetRenderSequenceMap.get(target);
  if (seq !== undefined) targetRenderSequenceMap.delete(target);
  return seq;
}

async function ajaxForRender(
  target: HTMLElement,
  url: string,
  seq: number,
  extra?: { headers?: Record<string, string> },
): Promise<void> {
  htmx.trigger?.(target, 'htmx:abort');
  targetRenderSequenceMap.set(target, seq);
  await htmx.ajax('get', url, { target, swap: 'innerHTML', ...extra });
}

export type ResolvedRoute =
  | { kind: 'static'; page: 'landing' | 'privacy' | 'story' | 'login' | 'signup' | 'forgot-password' }
  | { kind: 'public-api'; apiPath: string }
  | { kind: 'authed'; apiPath: string; shellPath?: string; panelId?: string }
  | { kind: 'unknown' };

function safeEncodeSegment(segment: string): string {
  try {
    return encodeURIComponent(decodeURIComponent(segment));
  } catch {
    return encodeURIComponent(segment);
  }
}

function matchRegex(
  pathname: string,
  pattern: RegExp,
  build: (match: RegExpExecArray) => ResolvedRoute,
): ResolvedRoute | null {
  const match = pattern.exec(pathname);
  return match ? build(match) : null;
}

const STATIC_ROUTES: Record<string, ResolvedRoute> = {
  '/': { kind: 'static', page: 'landing' },
  '/privacy': { kind: 'static', page: 'privacy' },
  '/story': { kind: 'static', page: 'story' },
  '/login': { kind: 'static', page: 'login' },
  '/signup': { kind: 'static', page: 'signup' },
  '/forgot-password': { kind: 'static', page: 'forgot-password' },
};

const EXACT_AUTHED_ROUTES: Record<string, string> = {
  '/home': '/api/ui/account/home',
  '/scouts': '/api/ui/profiles',
  '/create-campaign': '/api/ui/campaigns/create',
  '/catalogs': '/api/ui/catalogs',
  '/payment-methods': '/api/ui/payments',
  '/settings': '/api/ui/account/security',
  '/account/settings': '/api/ui/account/settings',
  '/accept-invite': '/api/ui/account/accept-invite',
  '/units': '/api/ui/account/units-placeholder',
  '/join': '/api/ui/account/units-placeholder',
  '/admin': '/api/ui/admin/shell',
};

const CAMPAIGN_TAB_SUFFIXES = new Set(['orders', 'summary', 'reports', 'settings']);

function matchBareCampaignRoute(pathname: string): ResolvedRoute | null {
  const bareMatch = /^\/scouts\/[^/]+\/campaigns\/([^/]+)\/?$/.exec(pathname);
  if (!bareMatch) return null;
  const campId = safeEncodeSegment(bareMatch[1]);
  return {
    kind: 'authed',
    shellPath: `/api/ui/campaigns/${campId}/shell?tab=orders`,
    apiPath: `/api/ui/campaigns/${campId}/orders`,
  };
}

function resolveCampaignSubRoute(pathname: string): ResolvedRoute | null {
  const editMatch = /^\/scouts\/[^/]+\/campaigns\/([^/]+)\/orders\/([^/]+)\/edit\/?$/.exec(pathname);
  if (editMatch) {
    const campId = safeEncodeSegment(editMatch[1]);
    const orderId = safeEncodeSegment(editMatch[2]);
    return {
      kind: 'authed',
      shellPath: `/api/ui/campaigns/${campId}/shell?tab=orders`,
      apiPath: `/api/ui/campaigns/orders/${orderId}/edit?campaignId=${campId}`,
    };
  }
  const newMatch = /^\/scouts\/[^/]+\/campaigns\/([^/]+)\/orders\/new\/?$/.exec(pathname);
  if (newMatch) {
    const campId = safeEncodeSegment(newMatch[1]);
    return {
      kind: 'authed',
      shellPath: `/api/ui/campaigns/${campId}/shell?tab=orders`,
      apiPath: `/api/ui/campaigns/${campId}/orders/new`,
    };
  }
  const tabMatch = /^\/scouts\/[^/]+\/campaigns\/([^/]+)\/([^/]+)\/?$/.exec(pathname);
  if (tabMatch && CAMPAIGN_TAB_SUFFIXES.has(tabMatch[2])) {
    const campId = safeEncodeSegment(tabMatch[1]);
    return {
      kind: 'authed',
      shellPath: `/api/ui/campaigns/${campId}/shell?tab=${tabMatch[2]}`,
      apiPath: `/api/ui/campaigns/${campId}/${tabMatch[2]}`,
    };
  }
  return matchBareCampaignRoute(pathname);
}

const PATTERN_MATCHERS: Array<(pathname: string) => ResolvedRoute | null> = [
  (p) =>
    matchRegex(p, /^\/o\/([^/]+)\/([^/]+)\/?$/, (m) => ({
      kind: 'public-api',
      apiPath: `/api/public/offers/${safeEncodeSegment(m[1])}/${safeEncodeSegment(m[2])}`,
    })),
  (p) =>
    matchRegex(p, /^\/r\/([^/]+)\/([^/]+)\/([^/]+)\/?$/, (m) => ({
      kind: 'public-api',
      apiPath: `/api/public/receipts/${safeEncodeSegment(m[1])}/${safeEncodeSegment(m[2])}/${safeEncodeSegment(m[3])}`,
    })),
  (p) =>
    matchRegex(p, /^\/scouts\/([^/]+)\/campaigns\/?$/, (m) => ({
      kind: 'authed',
      apiPath: `/api/ui/campaigns/by-profile/${safeEncodeSegment(m[1])}`,
    })),
  (p) =>
    matchRegex(p, /^\/scouts\/([^/]+)\/manage\/?$/, (m) => ({
      kind: 'authed',
      apiPath: `/api/ui/profiles/${safeEncodeSegment(m[1])}/manage`,
    })),
  resolveCampaignSubRoute,
  (p) =>
    matchRegex(p, /^\/catalogs\/([^/]+)\/preview\/?$/, (m) => ({
      kind: 'authed',
      apiPath: `/api/ui/catalogs/${safeEncodeSegment(m[1])}/preview`,
    })),
  (p) =>
    matchRegex(p, /^\/units\/.+$/, () => ({
      kind: 'authed',
      apiPath: '/api/ui/account/units-placeholder',
    })),
  (p) =>
    matchRegex(p, /^\/admin\/user-data\/([^/]+)\/?$/, (m) => {
      const id = safeEncodeSegment(m[1]);
      return {
        kind: 'authed',
        shellPath: `/api/ui/admin/users/${id}/shell?defer=1`,
        apiPath: `/api/ui/admin/users/${id}/tab/profiles?counts=1`,
        panelId: 'kw-user-data-tab-panel',
      };
    }),
];

function matchPatternRoutes(pathname: string): ResolvedRoute {
  for (const matcher of PATTERN_MATCHERS) {
    const matched = matcher(pathname);
    if (matched) return matched;
  }
  return { kind: 'unknown' };
}

export function resolveRoute(pathname: string): ResolvedRoute {
  const normalized = pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname;
  if (Object.hasOwn(STATIC_ROUTES, normalized)) {
    return STATIC_ROUTES[normalized];
  }
  if (Object.hasOwn(EXACT_AUTHED_ROUTES, normalized)) {
    return { kind: 'authed', apiPath: EXACT_AUTHED_ROUTES[normalized] };
  }
  return matchPatternRoutes(normalized);
}

function getAppRoot(): HTMLElement {
  const root = document.getElementById(APP_ROOT_ID);
  if (root) return root;
  const created = el('div', { attrs: { id: APP_ROOT_ID } });
  document.body.appendChild(created);
  return created;
}

function renderStaticPage(
  root: HTMLElement,
  page: 'landing' | 'privacy' | 'story' | 'login' | 'signup' | 'forgot-password',
): void {
  clearEl(root);
  if (page === 'landing') {
    root.appendChild(renderLandingPage());
    return;
  }
  if (page === 'privacy') {
    root.appendChild(renderPrivacyPage());
    return;
  }
  if (page === 'story') {
    root.appendChild(renderStoryPage());
    return;
  }
  root.appendChild(renderAuthPage(page));
}

async function renderPublicApiPage(root: HTMLElement, apiPath: string, seq: number): Promise<void> {
  setRobotsNoIndex(true);
  clearEl(root);
  root.appendChild(el('div', { className: 'kw-public-loading', children: [createSpinner('Loading')] }));
  await ajaxForRender(root, apiPath, seq, { headers: { 'HX-Request': 'true' } });
}

async function ensureShellFrame(root: HTMLElement): Promise<HTMLElement> {
  const existingFrame = document.getElementById(SHELL_FRAME_ID);
  const existingMain = document.getElementById(MAIN_CONTENT_ID);
  if (existingFrame && existingMain) {
    return existingMain;
  }
  clearEl(root);
  const frame = el('div', { attrs: { id: SHELL_FRAME_ID } });
  root.appendChild(frame);
  frame.appendChild(createSpinner('Loading application'));
  await htmx.ajax('get', `/api/ui/account/shell?_cv=${getShellCacheVersion()}`, {
    target: frame,
    swap: 'innerHTML',
  });
  const loadedMain = document.getElementById(MAIN_CONTENT_ID);
  if (loadedMain) {
    return loadedMain;
  }
  const fallbackMain = el('main', {
    className: 'kw-main',
    attrs: { id: MAIN_CONTENT_ID },
  });
  frame.appendChild(fallbackMain);
  return fallbackMain;
}

export function syncActiveNav(pathname: string): void {
  const clean = pathname.split(/[?#]/)[0] ?? pathname;
  const items = document.querySelectorAll('.kw-nav-item[data-nav]');
  for (const item of items) {
    const nav = item.getAttribute('data-nav');
    const isActive = Boolean(nav && (clean === nav || clean.startsWith(`${nav}/`)));
    item.classList.toggle('kw-nav-item--active', isActive);
  }
}

function resolvePanelSlot(panelId: string | undefined, mainEl: HTMLElement): HTMLElement {
  const id = panelId ?? CAMPAIGN_PANEL_ID;
  return document.getElementById(id) ?? mainEl;
}

function preparePanelSlot(bodySlot: HTMLElement): void {
  if (bodySlot.querySelector('[role="progressbar"]')) return;
  clearEl(bodySlot);
  const spinner = createSpinner('Loading content');
  if (bodySlot.id === CAMPAIGN_PANEL_ID) {
    spinner.classList.add('kw-loading-center--sm');
  }
  bodySlot.appendChild(spinner);
}

function appendQueryString(apiPath: string, currentPath: string): string {
  const qIndex = currentPath.indexOf('?');
  if (qIndex === -1) return apiPath;
  const query = currentPath.slice(qIndex + 1);
  if (!query) return apiPath;
  const sep = apiPath.includes('?') ? '&' : '?';
  return `${apiPath}${sep}${query}`;
}

async function loadSimpleAuthedPage(
  mainEl: HTMLElement,
  apiPath: string,
  currentPath: string,
  seq: number,
): Promise<void> {
  clearEl(mainEl);
  const spinner = createSpinner('Loading page');
  if (apiPath === '/api/ui/catalogs') {
    spinner.classList.add('kw-loading-center--sm');
  }
  mainEl.appendChild(spinner);
  await ajaxForRender(mainEl, appendQueryString(apiPath, currentPath), seq);
}

async function loadShellAuthedPage(
  mainEl: HTMLElement,
  route: { apiPath: string; shellPath: string; panelId?: string },
  seq: number,
): Promise<void> {
  clearEl(mainEl);
  mainEl.appendChild(createSpinner('Loading campaign'));
  await ajaxForRender(mainEl, route.shellPath, seq);
  if (seq !== renderSeq) return;
  const bodySlot = resolvePanelSlot(route.panelId, mainEl);
  preparePanelSlot(bodySlot);
  await ajaxForRender(bodySlot, route.apiPath, seq);
}

async function renderAuthedRoute(
  root: HTMLElement,
  route: { apiPath: string; shellPath?: string; panelId?: string },
  currentPath: string,
  seq: number,
): Promise<void> {
  const token = await refreshIdToken();
  if (seq !== renderSeq) return;
  if (!token) {
    redirectToLogin(currentPath);
    return;
  }
  const mainEl = await ensureShellFrame(root);
  if (seq !== renderSeq) return;
  syncActiveNav(currentPath);
  if (!route.shellPath) {
    await loadSimpleAuthedPage(mainEl, route.apiPath, currentPath, seq);
    return;
  }
  await loadShellAuthedPage(mainEl, { ...route, shellPath: route.shellPath }, seq);
}

async function dispatchRoute(root: HTMLElement, route: ResolvedRoute, seq: number): Promise<void> {
  if (route.kind === 'unknown') {
    window.history.replaceState({}, '', '/');
    renderStaticPage(root, 'landing');
    return;
  }
  if (route.kind === 'static') {
    renderStaticPage(root, route.page);
    return;
  }
  if (route.kind === 'public-api') {
    await renderPublicApiPage(root, route.apiPath, seq);
    return;
  }
  await renderAuthedRoute(root, route, `${window.location.pathname}${window.location.search}`, seq);
}

function scrollToCurrentHash(): void {
  const rawHash = window.location.hash;
  if (!rawHash || rawHash.length < 2) return;
  const target = document.getElementById(rawHash.slice(1));
  target?.scrollIntoView?.();
}

export async function renderCurrentRoute(pathname = window.location.pathname): Promise<void> {
  const seq = ++renderSeq;
  const route = resolveRoute(pathname);
  if (route.kind === 'public-api') {
    unmountDevFooter();
  } else {
    setRobotsNoIndex(false);
    mountDevFooter();
  }
  await dispatchRoute(getAppRoot(), route, seq);
  if (seq === renderSeq) scrollToCurrentHash();
}

export function navigate(path: string, replace = false): void {
  if (replace) {
    window.history.replaceState({}, '', path);
  } else {
    window.history.pushState({}, '', path);
  }
  void renderCurrentRoute(window.location.pathname);
}

function hasModifierKey(event: MouseEvent): boolean {
  return event.metaKey || event.ctrlKey || event.shiftKey || event.altKey;
}

function isPlainPrimaryClick(event: MouseEvent): boolean {
  return !event.defaultPrevented && event.button === 0 && !hasModifierKey(event);
}

function isNavigableHref(href: string | null): href is string {
  if (!href) return false;
  return !['#', 'mailto:', 'tel:'].some((prefix) => href.startsWith(prefix));
}

function isSameOriginAppPath(href: string): boolean {
  try {
    const url = new URL(href, window.location.origin);
    return url.origin === window.location.origin && !url.pathname.startsWith('/api/');
  } catch {
    return false;
  }
}

function isAnchorExcluded(anchor: HTMLAnchorElement): boolean {
  return anchor.target === '_blank' || anchor.hasAttribute('download');
}

function shouldInterceptAnchor(anchor: HTMLAnchorElement, event: MouseEvent): boolean {
  if (!isPlainPrimaryClick(event) || isAnchorExcluded(anchor)) return false;
  const href = anchor.getAttribute('href');
  if (!isNavigableHref(href)) return false;
  return anchor.hasAttribute('data-nav') || isSameOriginAppPath(href);
}

function resolveNavTarget(navEl: Element): string | null {
  const attr = navEl.getAttribute('data-nav');
  if (attr && attr.startsWith('/')) return attr;
  if (navEl instanceof HTMLAnchorElement) {
    const url = new URL(navEl.href, window.location.origin);
    return `${url.pathname}${url.search}${url.hash}`;
  }
  return null;
}

async function handleSignOut(): Promise<void> {
  try {
    await signOut();
  } catch {
    // Clear local session state even if remote sign-out fails.
  }
  clearCachedToken();
  document.getElementById(SHELL_FRAME_ID)?.remove();
  navigate('/login', true);
}

function canInterceptNavElement(navEl: Element, event: MouseEvent): boolean {
  if (!isPlainPrimaryClick(event)) return false;
  if (navEl instanceof HTMLAnchorElement) return shouldInterceptAnchor(navEl, event);
  return true;
}

function handleDataNavClick(navEl: Element, event: MouseEvent): void {
  if (!canInterceptNavElement(navEl, event)) return;
  const target = resolveNavTarget(navEl);
  if (!target) return;
  if (navEl.hasAttribute('hx-get')) {
    syncActiveNav(target);
    return;
  }
  event.preventDefault();
  navigate(target);
}

function tryHandleAnchorClick(target: Element, event: MouseEvent): void {
  const anchor = target.closest('a');
  if (!(anchor instanceof HTMLAnchorElement) || !shouldInterceptAnchor(anchor, event)) return;
  const url = new URL(anchor.href, window.location.origin);
  event.preventDefault();
  navigate(`${url.pathname}${url.search}${url.hash}`);
}

const MODAL_HIDDEN_DRAWER_ATTR = 'data-kw-modal-aria-hidden';

function hideDrawerForModal(drawer: Element): void {
  if (!drawer.hasAttribute(MODAL_HIDDEN_DRAWER_ATTR)) {
    const current = drawer.getAttribute('aria-hidden');
    drawer.setAttribute(MODAL_HIDDEN_DRAWER_ATTR, current ?? '');
  }
  drawer.setAttribute('aria-hidden', 'true');
}

function restoreDrawerAfterModal(drawer: Element, dialog: HTMLDialogElement): void {
  const openModal = document.querySelector('dialog[open]');
  if (openModal && openModal !== dialog) return;
  if (!drawer.hasAttribute(MODAL_HIDDEN_DRAWER_ATTR)) return;
  const previous = drawer.getAttribute(MODAL_HIDDEN_DRAWER_ATTR);
  drawer.removeAttribute(MODAL_HIDDEN_DRAWER_ATTR);
  if (previous) {
    drawer.setAttribute('aria-hidden', previous);
  } else {
    drawer.removeAttribute('aria-hidden');
  }
}

export function setModalDrawerHidden(dialog: HTMLDialogElement, hidden: boolean): void {
  const drawer = document.querySelector('.kw-drawer');
  if (!drawer || drawer.contains(dialog)) return;
  if (hidden) {
    hideDrawerForModal(drawer);
    return;
  }
  restoreDrawerAfterModal(drawer, dialog);
}

function bindDialogCloseRestore(node: HTMLDialogElement): void {
  if (node.dataset.kwCloseBound === '1') return;
  node.dataset.kwCloseBound = '1';
  node.addEventListener('close', () => {
    setModalDrawerHidden(node, false);
  });
}

function openDialogElement(node: HTMLDialogElement): void {
  bindDialogCloseRestore(node);
  setModalDrawerHidden(node, true);
  if (typeof node.showModal !== 'function') {
    node.setAttribute('open', '');
    return;
  }
  if (!node.open) node.showModal();
}

function closeDialogElement(node: HTMLDialogElement): void {
  if (typeof node.close !== 'function') {
    node.removeAttribute('open');
    setModalDrawerHidden(node, false);
    return;
  }
  node.close();
  setModalDrawerHidden(node, false);
}

function handleDialogToggle(dialogId: string, open: boolean): void {
  const node = document.getElementById(dialogId);
  if (!(node instanceof HTMLDialogElement)) return;
  if (open) {
    openDialogElement(node);
    return;
  }
  closeDialogElement(node);
}

function tryHandleDialogClick(target: Element, event: MouseEvent): boolean {
  const openId = target.closest('[data-dialog-open]')?.getAttribute('data-dialog-open');
  if (openId) {
    event.preventDefault();
    handleDialogToggle(openId, true);
    return true;
  }
  const closeId = target.closest('[data-dialog-close]')?.getAttribute('data-dialog-close');
  if (closeId) {
    event.preventDefault();
    handleDialogToggle(closeId, false);
    return true;
  }
  return false;
}

function tryHandleSignOutClick(target: Element, event: MouseEvent): boolean {
  if (!target.closest('[data-action="signout"]')) return false;
  event.preventDefault();
  void handleSignOut();
  return true;
}

function tryHandleNavClick(target: Element, event: MouseEvent): void {
  const navEl = target.closest('[data-nav]');
  if (navEl) {
    handleDataNavClick(navEl, event);
    return;
  }
  tryHandleAnchorClick(target, event);
}

function prepareAdminTabLoading(tab: Element): void {
  if (tab.getAttribute('hx-get') !== '/api/ui/admin/catalogs') return;
  const targetSelector = tab.getAttribute('hx-target');
  const panel = targetSelector ? document.querySelector(targetSelector) : null;
  if (!panel) return;
  clearEl(panel);
  panel.appendChild(
    el('section', {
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
        createSpinner('Loading catalogs'),
      ],
    }),
  );
}

function syncClickedTab(target: Element): void {
  const tab = target.closest('[role="tab"]');
  if (!tab) return;
  const tablist = tab.closest('[role="tablist"]');
  if (!tablist) return;
  for (const item of tablist.querySelectorAll('[role="tab"]')) {
    const active = item === tab;
    item.setAttribute('aria-selected', String(active));
    item.classList.toggle('kw-tab--active', active);
  }
  prepareAdminTabLoading(tab);
}

function handleDocumentClick(event: MouseEvent): void {
  const target = event.target instanceof Element ? event.target : null;
  if (!target) return;
  if (tryHandleDialogClick(target, event) || tryHandleSignOutClick(target, event)) return;
  syncClickedTab(target);
  tryHandleNavClick(target, event);
}

function updateSubmitMinState(input: HTMLInputElement): void {
  const rawMin = input.getAttribute('data-enable-submit-min');
  const submit = rawMin ? input.form?.querySelector<HTMLButtonElement>('button[type="submit"]') : null;
  if (submit) {
    submit.disabled = input.value.trim().length < Number(rawMin);
  }
}

function handleDocumentInput(event: Event): void {
  const target = event.target;
  if (!(target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement)) return;
  target.closest('.kw-field--floating')?.classList.toggle('kw-field--filled', target.value.length > 0);
  if (target instanceof HTMLInputElement) updateSubmitMinState(target);
}

export function installRouterListeners(): () => void {
  const onPopState = () => {
    void renderCurrentRoute(window.location.pathname);
  };
  const onShellRefreshed = () => {
    syncActiveNav(window.location.pathname);
  };
  window.addEventListener('popstate', onPopState);
  document.addEventListener('click', handleDocumentClick);
  document.addEventListener('input', handleDocumentInput);
  document.addEventListener('kw:shell-refreshed', onShellRefreshed);
  return () => {
    window.removeEventListener('popstate', onPopState);
    document.removeEventListener('click', handleDocumentClick);
    document.removeEventListener('input', handleDocumentInput);
    document.removeEventListener('kw:shell-refreshed', onShellRefreshed);
  };
}
