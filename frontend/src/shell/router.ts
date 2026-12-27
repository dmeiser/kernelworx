import htmx from 'htmx.org';
import { clearEl, createSpinner, el, setRobotsNoIndex } from './dom';
import { getShellCacheVersion, MAIN_CONTENT_ID, redirectToLogin, refreshIdToken, SHELL_FRAME_ID } from './htmxBridge';
import { renderAuthPage, renderLandingPage, renderPrivacyPage, renderStoryPage } from './publicPages';

const APP_ROOT_ID = 'app';
const CAMPAIGN_PANEL_ID = 'kw-campaign-tab-panel';

export type ResolvedRoute =
  | { kind: 'static'; page: 'landing' | 'privacy' | 'story' | 'login' | 'signup' | 'forgot-password' }
  | { kind: 'public-api'; apiPath: string }
  | { kind: 'authed'; apiPath: string; shellPath?: string }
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

function resolveCampaignSubRoute(pathname: string): ResolvedRoute | null {
  const editMatch = /^\/scouts\/[^/]+\/campaigns\/([^/]+)\/orders\/([^/]+)\/edit\/?$/.exec(pathname);
  if (editMatch) {
    const campId = safeEncodeSegment(editMatch[1]);
    const orderId = safeEncodeSegment(editMatch[2]);
    return {
      kind: 'authed',
      shellPath: `/api/ui/campaigns/${campId}/shell`,
      apiPath: `/api/ui/campaigns/orders/${orderId}/edit`,
    };
  }
  const newMatch = /^\/scouts\/[^/]+\/campaigns\/([^/]+)\/orders\/new\/?$/.exec(pathname);
  if (newMatch) {
    const campId = safeEncodeSegment(newMatch[1]);
    return {
      kind: 'authed',
      shellPath: `/api/ui/campaigns/${campId}/shell`,
      apiPath: `/api/ui/campaigns/${campId}/orders/new`,
    };
  }
  const tabMatch = /^\/scouts\/[^/]+\/campaigns\/([^/]+)\/([^/]+)\/?$/.exec(pathname);
  if (tabMatch && CAMPAIGN_TAB_SUFFIXES.has(tabMatch[2])) {
    const campId = safeEncodeSegment(tabMatch[1]);
    return {
      kind: 'authed',
      shellPath: `/api/ui/campaigns/${campId}/shell`,
      apiPath: `/api/ui/campaigns/${campId}/${tabMatch[2]}`,
    };
  }
  return null;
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
    matchRegex(p, /^\/admin\/user-data\/([^/]+)\/?$/, (m) => ({
      kind: 'authed',
      apiPath: `/api/ui/admin/users/${safeEncodeSegment(m[1])}/shell`,
    })),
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

async function renderPublicApiPage(root: HTMLElement, apiPath: string): Promise<void> {
  setRobotsNoIndex(true);
  clearEl(root);
  root.appendChild(createSpinner('Loading'));
  await htmx.ajax('get', apiPath, {
    target: root,
    swap: 'innerHTML',
    headers: { 'HX-Request': 'true' },
  });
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

async function renderAuthedRoute(
  root: HTMLElement,
  route: { apiPath: string; shellPath?: string },
  currentPath: string,
): Promise<void> {
  const token = await refreshIdToken();
  if (!token) {
    redirectToLogin(currentPath);
    return;
  }
  const mainEl = await ensureShellFrame(root);
  if (!route.shellPath) {
    clearEl(mainEl);
    mainEl.appendChild(createSpinner('Loading page'));
    await htmx.ajax('get', route.apiPath, { target: mainEl, swap: 'innerHTML' });
    return;
  }
  clearEl(mainEl);
  mainEl.appendChild(createSpinner('Loading campaign'));
  await htmx.ajax('get', route.shellPath, { target: mainEl, swap: 'innerHTML' });
  const bodySlot = document.getElementById(CAMPAIGN_PANEL_ID) ?? mainEl;
  clearEl(bodySlot);
  bodySlot.appendChild(createSpinner('Loading content'));
  await htmx.ajax('get', route.apiPath, { target: bodySlot, swap: 'innerHTML' });
}

async function dispatchRoute(root: HTMLElement, route: ResolvedRoute): Promise<void> {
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
    await renderPublicApiPage(root, route.apiPath);
    return;
  }
  await renderAuthedRoute(root, route, `${window.location.pathname}${window.location.search}`);
}

export async function renderCurrentRoute(pathname = window.location.pathname): Promise<void> {
  const route = resolveRoute(pathname);
  if (route.kind !== 'public-api') {
    setRobotsNoIndex(false);
  }
  await dispatchRoute(getAppRoot(), route);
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

export function installRouterListeners(): () => void {
  const onPopState = () => {
    void renderCurrentRoute(window.location.pathname);
  };
  const onClick = (event: MouseEvent) => {
    const target = event.target instanceof Element ? event.target.closest('a') : null;
    if (!(target instanceof HTMLAnchorElement)) return;
    if (!shouldInterceptAnchor(target, event)) return;
    const url = new URL(target.href, window.location.origin);
    event.preventDefault();
    navigate(`${url.pathname}${url.search}${url.hash}`);
  };
  window.addEventListener('popstate', onPopState);
  document.addEventListener('click', onClick);
  return () => {
    window.removeEventListener('popstate', onPopState);
    document.removeEventListener('click', onClick);
  };
}
