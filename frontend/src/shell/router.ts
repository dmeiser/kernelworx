/* cspell:ignore appbar tablist */
import htmx from 'htmx.org';
import { handleSignOutAndRedirect } from '../lib/authUtils';
import { getSafeRedirect, sanitizeRedirect } from '../lib/redirect';
import { mountDevFooter, unmountDevFooter } from './devFooter';
import { clearEl, createSpinner, el, setRobotsNoIndex } from './dom';
import {
  awaitPendingTargetRetry,
  getShellCacheVersion,
  MAIN_CONTENT_ID,
  redirectToLogin,
  refreshIdToken,
  renderInlineError,
  resolveSelectorElement,
  scrollActiveTabIntoView,
  SHELL_FRAME_ID,
} from './htmxBridge';
import { renderAuthPage, renderLandingPage, renderPrivacyPage, renderStoryPage } from './publicPages';

const APP_ROOT_ID = 'app';
const CAMPAIGN_PANEL_ID = 'kw-campaign-tab-panel';
const PROFILE_CAMPAIGNS_PANEL_ID = 'kw-profile-campaigns-panel';
const UNIT_DETAIL_PANEL_ID = 'kw-unit-tab-panel';
const UNIT_CAMPAIGN_PANEL_ID = 'kw-uc-tab-panel';
const SHOW_AND_SELL_PANEL_ID = 'kw-ss-tab-panel';
const SILENT_INDICATOR_ATTR = 'hx-indicator';
const PANEL_SELECTORS_BY_ID: Record<string, string> = {
  'kw-campaign-tab-panel': '[data-kw-campaign-panel]',
  'kw-profile-campaigns-panel': '[data-kw-profile-campaigns-panel]',
  'kw-unit-tab-panel': '[data-kw-unit-panel]',
  'kw-uc-tab-panel': '[data-kw-unit-campaign-panel]',
  'kw-ss-tab-panel': '[data-kw-show-sell-panel]',
  'kw-user-data-tab-panel': '[data-kw-admin-user-panel]',
};
const MOUNTED_PANEL_SELECTOR = Object.entries(PANEL_SELECTORS_BY_ID)
  .map(([id, attr]) => `#${id}, ${attr}`)
  .join(', ');
let renderSeq = 0;
const targetRenderSequenceMap = new WeakMap<Element, number>();

export function getCurrentRenderSeq(): number {
  return renderSeq;
}

export function seedTargetRenderSeq(target: Element, seq: number): void {
  targetRenderSequenceMap.set(target, seq);
}

export function consumeTargetRenderSeq(target: Element | null | undefined): number | undefined {
  if (!target) return undefined;
  const seq = targetRenderSequenceMap.get(target);
  if (seq !== undefined) targetRenderSequenceMap.delete(target);
  return seq;
}

function isAbortErrorObject(err: object): boolean {
  const name = (err as { name?: unknown }).name;
  const message = (err as { message?: unknown }).message;
  return name === 'AbortError' || (typeof message === 'string' && message.toLowerCase().includes('abort'));
}

function isAbortError(err: unknown): boolean {
  if (!err || typeof err !== 'object') return false;
  return isAbortErrorObject(err);
}

function networkErrorMessage(err: unknown): string {
  return err instanceof Error && err.message ? err.message : 'Network error. Please try again.';
}

function setSilentIndicator(target: HTMLElement): () => void {
  const previous = target.getAttribute(SILENT_INDICATOR_ATTR);
  target.setAttribute(SILENT_INDICATOR_ATTR, 'head');
  return () => {
    if (previous === null) {
      target.removeAttribute(SILENT_INDICATOR_ATTR);
    } else {
      target.setAttribute(SILENT_INDICATOR_ATTR, previous);
    }
  };
}

function handleRenderAjaxError(target: HTMLElement, err: unknown, seq: number, sendAborted: boolean): void {
  if (seq !== renderSeq || sendAborted || isAbortError(err)) return;
  renderInlineError(target, 0, JSON.stringify({ message: networkErrorMessage(err) }), window.location.pathname);
}

function abortTarget(target: Element): void {
  htmx.trigger?.(target, 'htmx:abort');
}

function addConnectedNodes(targets: Set<Element>, nodes: NodeListOf<Element>): void {
  for (const node of nodes) {
    if (node.isConnected) targets.add(node);
  }
}

function abortInFlightDescendants(container: Element): void {
  const targets = new Set<Element>();
  addConnectedNodes(targets, container.querySelectorAll('.htmx-request'));
  addConnectedNodes(targets, container.querySelectorAll(MOUNTED_PANEL_SELECTOR));
  for (const node of targets) {
    abortTarget(node);
  }
}

function buildRenderAjaxOptions(
  target: HTMLElement,
  options?: { headers?: Record<string, string>; silent?: boolean },
): Record<string, unknown> {
  const base: Record<string, unknown> = { target, source: target, swap: 'innerHTML' };
  if (options?.headers) base.headers = options.headers;
  return base;
}

function noopRestore(): void {}

function maybeSilentIndicator(target: HTMLElement, silent?: boolean): () => void {
  return silent ? setSilentIndicator(target) : noopRestore;
}

async function ajaxForRender(
  target: HTMLElement,
  url: string,
  seq: number,
  options?: { headers?: Record<string, string>; silent?: boolean },
): Promise<boolean> {
  abortTarget(target);
  seedTargetRenderSeq(target, seq);
  let sendAborted = false;
  const onSendAbort = (evt: Event): void => {
    if (evt.target === target) sendAborted = true;
  };
  target.addEventListener('htmx:sendAbort', onSendAbort);
  const restoreIndicator = maybeSilentIndicator(target, options?.silent);
  try {
    await htmx.ajax('get', url, buildRenderAjaxOptions(target, options));
    await awaitPendingTargetRetry(target);
    return seq === renderSeq;
  } catch (err: unknown) {
    handleRenderAjaxError(target, err, seq, sendAborted);
    return false;
  } finally {
    target.removeEventListener('htmx:sendAbort', onSendAbort);
    restoreIndicator();
  }
}

export type ResolvedRoute =
  | { kind: 'static'; page: 'landing' | 'privacy' | 'story' | 'login' | 'signup' | 'forgot-password' }
  | { kind: 'public-api'; apiPath: string }
  | {
      kind: 'authed';
      apiPath: string;
      shellPath?: string;
      panelId?: string;
      panelBootstrap?: boolean;
      shellKey?: string;
      activeTab?: string;
    }
  | { kind: 'unknown' };

type AuthedRoute = Extract<ResolvedRoute, { kind: 'authed' }>;
type ShellAuthedRoute = AuthedRoute & { shellPath: string };

function safeDecodeSegment(segment: string): string {
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment;
  }
}

function safeEncodeSegment(segment: string): string {
  return encodeURIComponent(safeDecodeSegment(segment));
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
  '/accept-invite': '/api/ui/account/accept-invite?mode=profile',
  '/units': '/api/ui/units',
  '/join': '/api/ui/units/join',
  '/show-sells': '/api/ui/show-and-sells/hub',
  '/show-sells/past': '/api/ui/show-and-sells/hub?past=1',
  '/campaign-reports': '/api/ui/datasets/campaign-reports',
  '/admin': '/api/ui/admin/shell',
};

const UNIT_DETAIL_TABS = new Set(['settings', 'access', 'payments', 'campaigns']);
const ACCEPT_INVITE_MODES = new Set(['profile', 'unit', 'unit-campaign']);

const CAMPAIGN_TAB_SUFFIXES = new Set(['orders', 'summary', 'reports', 'settings']);
const BOOTSTRAP_TAB_SUFFIXES = new Set(['reports', 'settings']);

function encodeBareId(raw: string): string {
  return encodeURIComponent(stripIdPrefix(raw));
}

function matchBareCampaignRoute(pathname: string): ResolvedRoute | null {
  const bareMatch = /^\/scouts\/[^/]+\/campaigns\/([^/]+)\/?$/.exec(pathname);
  if (!bareMatch) return null;
  const campId = encodeBareId(bareMatch[1]);
  return {
    kind: 'authed',
    shellPath: `/api/ui/campaigns/${campId}/shell?tab=orders`,
    apiPath: `/api/ui/campaigns/${campId}/orders`,
  };
}

function buildCampaignTabRoute(campIdRaw: string, tab: string): ResolvedRoute {
  const campId = encodeBareId(campIdRaw);
  return {
    kind: 'authed',
    shellPath: `/api/ui/campaigns/${campId}/shell?tab=${tab}`,
    apiPath: `/api/ui/campaigns/${campId}/${tab}`,
    ...(BOOTSTRAP_TAB_SUFFIXES.has(tab) ? { panelBootstrap: true } : {}),
  };
}

function resolveCampaignSubRoute(pathname: string): ResolvedRoute | null {
  const editMatch = /^\/scouts\/[^/]+\/campaigns\/([^/]+)\/orders\/([^/]+)\/edit\/?$/.exec(pathname);
  if (editMatch) {
    const campId = encodeBareId(editMatch[1]);
    const orderId = encodeBareId(editMatch[2]);
    return {
      kind: 'authed',
      shellPath: `/api/ui/campaigns/${campId}/shell?tab=orders`,
      apiPath: `/api/ui/campaigns/orders/${orderId}/edit?campaignId=${campId}`,
    };
  }
  const newMatch = /^\/scouts\/[^/]+\/campaigns\/([^/]+)\/orders\/new\/?$/.exec(pathname);
  if (newMatch) {
    const campId = encodeBareId(newMatch[1]);
    return {
      kind: 'authed',
      shellPath: `/api/ui/campaigns/${campId}/shell?tab=orders`,
      apiPath: `/api/ui/campaigns/${campId}/orders/new`,
    };
  }
  const tabMatch = /^\/scouts\/[^/]+\/campaigns\/([^/]+)\/([^/]+)\/?$/.exec(pathname);
  if (tabMatch && CAMPAIGN_TAB_SUFFIXES.has(tabMatch[2])) {
    return buildCampaignTabRoute(tabMatch[1], tabMatch[2]);
  }
  return matchBareCampaignRoute(pathname);
}

function normalizePrefix(prefix: string, raw: string): string {
  const decoded = safeDecodeSegment(raw);
  if (!decoded || decoded.includes('#')) return decoded;
  return `${prefix}#${decoded}`;
}

const ENTITY_ID_PREFIXES = [
  'UNIT#',
  'UC#',
  'EVENT#',
  'CAMPAIGN#',
  'PROFILE#',
  'CATALOG#',
  'ACCOUNT#',
  'ORDER#',
  'WE_OWE#',
  'PM#',
];

export function stripIdPrefix(raw: string): string {
  const decoded = safeDecodeSegment(raw);
  const prefix = ENTITY_ID_PREFIXES.find((candidate) => decoded.startsWith(candidate));
  const unprefixed = prefix ? decoded.slice(prefix.length) : decoded;
  return unprefixed.slice(unprefixed.lastIndexOf('#') + 1);
}

function trimTrailingSlashes(pathname: string): string {
  return pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname;
}

function stripUrlExtras(pathname: string): string {
  const cut = pathname.search(/[?#]/);
  return cut === -1 ? pathname : pathname.slice(0, cut);
}

function extractEmbeddedSearch(pathname: string): string {
  const qIndex = pathname.indexOf('?');
  if (qIndex === -1) return '';
  const hIndex = pathname.indexOf('#', qIndex);
  return hIndex === -1 ? pathname.slice(qIndex) : pathname.slice(qIndex, hIndex);
}

const DYNAMIC_ID_INDEX_RULES: ReadonlyArray<readonly [RegExp, readonly number[]]> = [
  [/^\/units\/[^/]+\/campaigns\/[^/]+\/show-sells\//, [2, 4, 6]],
  [/^\/units\/[^/]+\/campaigns\//, [2, 4]],
  [/^\/units\//, [2]],
  [/^\/scouts\/[^/]+\/campaigns\/[^/]+\/orders\/[^/]+\/edit/, [2, 4, 6]],
  [/^\/scouts\/[^/]+\/campaigns\//, [2, 4]],
  [/^\/scouts\//, [2]],
  [/^\/catalogs\//, [2]],
  [/^\/admin\/user-data\//, [3]],
  [/^\/campaign-reports\/unit\//, [3, 4]],
  [/^\/campaign-reports\/scout\//, [3, 4]],
  [/^\/show-sells\/(?!past(?:\/|$))/, [2]],
  [/^\/campaigns\//, [2]],
];

function normalizeDynamicIds(pathname: string): string {
  const rule = DYNAMIC_ID_INDEX_RULES.find(([pattern]) => pattern.test(pathname));
  if (!rule) return pathname;
  const segments = pathname.split('/');
  for (const idx of rule[1]) {
    if (segments[idx]) segments[idx] = encodeBareId(segments[idx]);
  }
  return segments.join('/');
}

const UC_LEGACY_TAB_MAP = new Map<string, string>([
  ['stock', 'stock'],
  ['inventory', 'stock'],
  ['show-sells', 'show-sells'],
  ['showSells', 'show-sells'],
  ['custody', 'custody'],
  ['orders', 'orders'],
  ['fulfillment', 'orders'],
  ['credits', 'credits'],
  ['movements', 'movements'],
  ['we-owe', 'we-owe'],
  ['weOwe', 'we-owe'],
]);

const UC_LEGACY_SEGMENT_MAP = new Map<string, string>([
  ['inventory', 'stock'],
  ['fulfillment', 'orders'],
]);

function legacyUnitTabPath(segments: string[], tab: string): string | null {
  if (segments.length !== 2) return null;
  return UNIT_DETAIL_TABS.has(tab) ? `/units/${segments[1]}/${tab}` : null;
}

function legacyUcSpecialTarget(unitId: string, ucId: string, tab: string): string | null {
  if (tab === 'overview') return `/units/${unitId}/campaigns`;
  if (tab === 'reports') return `/campaign-reports/unit/${unitId}/${ucId}`;
  return null;
}

function legacyUcTabPath(segments: string[], tab: string): string | null {
  if (segments.length !== 4 || segments[2] !== 'campaigns') return null;
  const special = legacyUcSpecialTarget(segments[1], segments[3], tab);
  if (special) return special;
  const mapped = UC_LEGACY_TAB_MAP.get(tab);
  return mapped ? `/units/${segments[1]}/campaigns/${segments[3]}/${mapped}` : null;
}

function legacyUcSegmentPath(segments: string[]): string | null {
  if (segments.length !== 5 || segments[0] !== 'units' || segments[2] !== 'campaigns') return null;
  const suffix = segments[4];
  return (
    legacyUcSpecialTarget(segments[1], segments[3], suffix) ??
    legacyUcMappedPath(segments[1], segments[3], UC_LEGACY_SEGMENT_MAP.get(suffix))
  );
}

function legacyUcMappedPath(unitId: string, ucId: string, mapped: string | undefined): string | null {
  return mapped ? `/units/${unitId}/campaigns/${ucId}/${mapped}` : null;
}

function ssLegacyTabName(tab: string): string {
  return tab === 'print' ? 'sales' : tab;
}

function legacySsTabPath(segments: string[], tab: string): string | null {
  if (segments.length !== 6 || segments[2] !== 'campaigns' || segments[4] !== 'show-sells') return null;
  const mapped = ssLegacyTabName(tab);
  return SHOW_AND_SELL_TABS.has(mapped)
    ? `/units/${segments[1]}/campaigns/${segments[3]}/show-sells/${segments[5]}/${mapped}`
    : null;
}

function legacySsPrintPath(pathname: string): string | null {
  const match = /^(\/units\/[^/]+\/campaigns\/[^/]+\/show-sells\/[^/]+)\/print$/.exec(pathname);
  return match ? `${match[1]}/sales` : null;
}

function isSsPrintPath(pathname: string): boolean {
  return legacySsPrintPath(trimTrailingSlashes(stripUrlExtras(pathname))) !== null;
}

function legacyTabRoute(pathname: string, segments: string[], params: URLSearchParams): string | null {
  const tab = params.get('tab');
  if (tab === null || !pathname.startsWith('/units/')) return null;
  return legacyUnitTabPath(segments, tab) ?? legacyUcTabPath(segments, tab) ?? legacySsTabPath(segments, tab);
}

function legacyJoinRoute(pathname: string, params: URLSearchParams): string | null {
  if (pathname !== '/join') return null;
  const code = (params.get('code') ?? '').trim();
  return JOIN_CODE_RE.test(code) ? `/join/${encodeURIComponent(code)}` : null;
}

function buildAcceptInviteCanonicalPath(rawMode: string | null, rawCode: string | null): string {
  const mode = rawMode && ACCEPT_INVITE_MODES.has(rawMode) ? rawMode : 'profile';
  const code = (rawCode ?? '').trim();
  return code ? `/accept-invite/${mode}/${encodeURIComponent(code)}` : `/accept-invite/${mode}`;
}

function legacyAcceptInviteRoute(pathname: string, params: URLSearchParams): string | null {
  if (pathname !== '/accept-invite') return null;
  const rawMode = params.get('mode');
  const rawCode = params.get('code');
  if (rawMode === null && rawCode === null) return null;
  return buildAcceptInviteCanonicalPath(rawMode, rawCode);
}

function legacyCampaignReportUnitPath(params: URLSearchParams): string | null {
  const unitId = stripIdPrefix((params.get('unitId') ?? '').trim());
  const ucId = stripIdPrefix((params.get('unitCampaignId') ?? '').trim());
  if (!unitId) return null;
  return ucId
    ? `/campaign-reports/unit/${encodeURIComponent(unitId)}/${encodeURIComponent(ucId)}`
    : `/campaign-reports/unit/${encodeURIComponent(unitId)}`;
}

function legacyCampaignReportsRoute(pathname: string, params: URLSearchParams): string | null {
  if (pathname !== '/campaign-reports') return null;
  if (params.get('mode') === 'scout') return '/campaign-reports/scout';
  return legacyCampaignReportUnitPath(params);
}

function normalizeLegacyQueryRoute(pathname: string, search: string): string | null {
  if (!search) return null;
  const params = new URLSearchParams(search);
  const segments = pathname.split('/').filter((s) => s.length > 0);
  return (
    legacyTabRoute(pathname, segments, params) ??
    legacyJoinRoute(pathname, params) ??
    legacyAcceptInviteRoute(pathname, params) ??
    legacyCampaignReportsRoute(pathname, params)
  );
}

function stripIdQueryParam(params: URLSearchParams, key: string): void {
  const value = params.get(key);
  if (value !== null) params.set(key, stripIdPrefix(value));
}

function normalizeCreateCampaignSearch(pathname: string, search: string): string {
  if (pathname !== '/create-campaign' || !search) return search;
  const params = new URLSearchParams(search);
  for (const key of ['profileId', 'catalogId']) stripIdQueryParam(params, key);
  const next = params.toString();
  return next ? `?${next}` : '';
}

function normalizeLegacyUcRoute(pathname: string, search: string): string | null {
  const segments = pathname.split('/').filter((s) => s.length > 0);
  return legacyUcSegmentPath(segments) ?? legacySsPrintPath(pathname) ?? normalizeLegacyQueryRoute(pathname, search);
}

export function normalizeCanonicalUrl(pathname: string, search: string, hash: string): string {
  const cleanInputPath = trimTrailingSlashes(stripUrlExtras(pathname));
  if (/^\/campaigns\/[^/]+\/opportunities$/.test(cleanInputPath)) return '/show-sells';
  const legacyPath = normalizeLegacyUcRoute(cleanInputPath, search);
  const finalPath = normalizeDynamicIds(legacyPath ?? cleanInputPath);
  const finalSearch = legacyPath ? '' : normalizeCreateCampaignSearch(cleanInputPath, search);
  return `${finalPath}${finalSearch}${hash}`;
}

function normalizeShellKey(rawKey: string): string {
  if (rawKey.startsWith('unit|')) {
    return `unit|${normalizePrefix('UNIT', stripIdPrefix(rawKey.slice(5)))}`;
  }
  const parts = rawKey.split('|');
  if (parts.length === 2) {
    return `${normalizePrefix('UNIT', parts[0])}|${normalizePrefix('UC', parts[1])}`;
  }
  if (parts.length === 4 && parts[0] === 'ss') {
    return `ss|${normalizePrefix('UNIT', parts[1])}|${normalizePrefix('UC', parts[2])}|${normalizePrefix('EVENT', parts[3])}`;
  }
  return rawKey;
}

const UNIT_CAMPAIGN_TAB_ROUTES = {
  stock: (_uid: string, ucId: string) => `/api/ui/inventory/unit-campaigns/${ucId}/stock`,
  'show-sells': (_uid: string, ucId: string) => `/api/ui/show-and-sells/unit-campaigns/${ucId}`,
  custody: (_uid: string, ucId: string) => `/api/ui/inventory/unit-campaigns/${ucId}/custody`,
  orders: (_uid: string, ucId: string) => `/api/ui/inventory/unit-campaigns/${ucId}/fulfillment`,
  credits: (uid: string, ucId: string) => `/api/ui/units/${uid}/campaigns/${ucId}/credits`,
  movements: (_uid: string, ucId: string) => `/api/ui/inventory/unit-campaigns/${ucId}/movements`,
  'we-owe': (_uid: string, ucId: string) => `/api/ui/show-and-sells/unit-campaigns/${ucId}/we-owe`,
} satisfies Record<string, (uid: string, ucId: string) => string>;

type UnitCampaignTab = keyof typeof UNIT_CAMPAIGN_TAB_ROUTES;

function isUnitCampaignTab(value: string): value is UnitCampaignTab {
  return Object.hasOwn(UNIT_CAMPAIGN_TAB_ROUTES, value);
}

function buildUnitCampaignRoute(uidRaw: string, ucIdRaw: string, tab: UnitCampaignTab): ResolvedRoute {
  const bareUid = stripIdPrefix(uidRaw);
  const bareUcId = stripIdPrefix(ucIdRaw);
  const uid = encodeURIComponent(bareUid);
  const ucId = encodeURIComponent(bareUcId);
  return {
    kind: 'authed',
    shellPath: `/api/ui/units/${uid}/campaigns/${ucId}/shell?tab=${tab}`,
    apiPath: UNIT_CAMPAIGN_TAB_ROUTES[tab](uid, ucId),
    panelId: UNIT_CAMPAIGN_PANEL_ID,
    shellKey: `${normalizePrefix('UNIT', bareUid)}|${normalizePrefix('UC', bareUcId)}`,
    activeTab: tab,
  };
}

function matchUnitCampaignTabRoute(pathname: string): ResolvedRoute | null {
  const match = /^\/units\/([^/]+)\/campaigns\/([^/]+)\/([^/]+)\/?$/.exec(pathname);
  if (!match || !isUnitCampaignTab(match[3])) return null;
  return buildUnitCampaignRoute(match[1], match[2], match[3]);
}

const SHOW_AND_SELL_TABS = new Set(['allocations', 'slots', 'work', 'sales', 'finalization', 'report']);

function buildShowAndSellApiPath(ssId: string, tab: string, tenancy: string, version?: string): string {
  if (tab === 'report') {
    const versionParam = version ? `version=${encodeURIComponent(version)}&` : '';
    return `/api/ui/datasets/show-and-sells/${ssId}/report?${versionParam}${tenancy}`;
  }
  return `/api/ui/show-and-sells/${ssId}/${tab}?${tenancy}`;
}

function buildShowAndSellRoute(uidRaw: string, ucIdRaw: string, ssIdRaw: string, tab: string, version?: string): ResolvedRoute {
  const bareUid = stripIdPrefix(uidRaw);
  const bareUcId = stripIdPrefix(ucIdRaw);
  const bareSsId = stripIdPrefix(ssIdRaw);
  const ssId = encodeURIComponent(bareSsId);
  const tenancy = `unitId=${encodeURIComponent(bareUid)}&unitCampaignId=${encodeURIComponent(bareUcId)}`;
  return {
    kind: 'authed',
    shellPath: `/api/ui/show-and-sells/${ssId}/shell?tab=${tab}&${tenancy}`,
    apiPath: buildShowAndSellApiPath(ssId, tab, tenancy, version),
    panelId: SHOW_AND_SELL_PANEL_ID,
    shellKey: `ss|${normalizePrefix('UNIT', bareUid)}|${normalizePrefix('UC', bareUcId)}|${normalizePrefix('EVENT', bareSsId)}`,
    activeTab: tab,
  };
}

function buildUnitDetailRoute(uidRaw: string, tab: string): ResolvedRoute {
  const bareUid = stripIdPrefix(uidRaw);
  const uid = encodeURIComponent(bareUid);
  return {
    kind: 'authed',
    shellPath: `/api/ui/units/${uid}/shell?tab=${tab}`,
    apiPath: `/api/ui/units/${uid}/tab/${tab}`,
    panelId: UNIT_DETAIL_PANEL_ID,
    shellKey: `unit|${normalizePrefix('UNIT', bareUid)}`,
    activeTab: tab,
  };
}

function matchUnitDetailTabRoute(pathname: string): ResolvedRoute | null {
  const match = /^\/units\/([^/]+)\/([^/]+)\/?$/.exec(pathname);
  if (!match || !UNIT_DETAIL_TABS.has(match[2])) return null;
  return buildUnitDetailRoute(match[1], match[2]);
}

function matchAcceptInviteRoute(pathname: string): ResolvedRoute | null {
  const match = /^\/accept-invite\/([^/]+)(?:\/([^/]+))?\/?$/.exec(pathname);
  if (!match || !ACCEPT_INVITE_MODES.has(match[1])) return null;
  const codePart = match[2] ? `&code=${safeEncodeSegment(match[2])}` : '';
  return { kind: 'authed', apiPath: `/api/ui/account/accept-invite?mode=${match[1]}${codePart}` };
}

function matchShowAndSellVersionRoute(pathname: string): ResolvedRoute | null {
  const match = /^\/units\/([^/]+)\/campaigns\/([^/]+)\/show-sells\/([^/]+)\/report\/v\/([^/]+)\/?$/.exec(pathname);
  if (!match) return null;
  return buildShowAndSellRoute(match[1], match[2], match[3], 'report', safeDecodeSegment(match[4]));
}

function matchShowAndSellRoute(pathname: string): ResolvedRoute | null {
  const versionRoute = matchShowAndSellVersionRoute(pathname);
  if (versionRoute) return versionRoute;
  const match = /^\/units\/([^/]+)\/campaigns\/([^/]+)\/show-sells\/([^/]+)(?:\/([^/]+))?\/?$/.exec(pathname);
  if (!match) return null;
  const tab = match[4] ?? 'allocations';
  if (!SHOW_AND_SELL_TABS.has(tab)) return null;
  return buildShowAndSellRoute(match[1], match[2], match[3], tab);
}

function matchShowSellHubDetailRoute(pathname: string): ResolvedRoute | null {
  return matchRegex(pathname, /^\/show-sells\/(?!past(?:\/|$))([^/]+)\/?$/, (m) => ({
    kind: 'authed',
    apiPath: `/api/ui/show-and-sells/hub/${encodeBareId(m[1])}`,
  }));
}

function matchCampaignReportsUnitRoute(pathname: string): ResolvedRoute | null {
  const match = /^\/campaign-reports\/unit(?:\/([^/]+)(?:\/([^/]+))?)?\/?$/.exec(pathname);
  if (!match) return null;
  const unitParam = match[1] ? `&unitId=${encodeBareId(match[1])}` : '';
  const ucParam = match[2] ? `&unitCampaignId=${encodeBareId(match[2])}` : '';
  return { kind: 'authed', apiPath: `/api/ui/datasets/campaign-reports?mode=unit${unitParam}${ucParam}` };
}

function matchCampaignReportsScoutRoute(pathname: string): ResolvedRoute | null {
  const match = /^\/campaign-reports\/scout(?:\/([^/]+)(?:\/([^/]+))?)?\/?$/.exec(pathname);
  if (!match) return null;
  const profileParam = match[1] ? `&profileId=${encodeBareId(match[1])}` : '';
  const campaignParam = match[2] ? `&campaignId=${encodeBareId(match[2])}` : '';
  return { kind: 'authed', apiPath: `/api/ui/datasets/campaign-reports?mode=scout${profileParam}${campaignParam}` };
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
    matchRegex(p, /^\/scouts\/([^/]+)\/campaigns\/?$/, (m) => {
      const pid = encodeBareId(m[1]);
      return {
        kind: 'authed',
        shellPath: `/api/ui/profiles/${pid}/campaigns-shell`,
        apiPath: `/api/ui/campaigns/by-profile/${pid}`,
        panelId: PROFILE_CAMPAIGNS_PANEL_ID,
      };
    }),
  (p) =>
    matchRegex(p, /^\/scouts\/([^/]+)\/manage\/?$/, (m) => ({
      kind: 'authed',
      apiPath: `/api/ui/profiles/${encodeBareId(m[1])}/manage`,
    })),
  resolveCampaignSubRoute,
  (p) =>
    matchRegex(p, /^\/catalogs\/([^/]+)\/preview\/?$/, (m) => ({
      kind: 'authed',
      apiPath: `/api/ui/catalogs/${encodeBareId(m[1])}/preview`,
    })),
  matchShowSellHubDetailRoute,
  matchCampaignReportsUnitRoute,
  matchCampaignReportsScoutRoute,
  (p) =>
    matchRegex(p, /^\/campaign-reports\/[^/]+(?:\/.*)?$/, () => ({
      kind: 'authed',
      apiPath: '/api/ui/datasets/campaign-reports',
    })),
  (p) =>
    matchRegex(p, /^\/join\/([^/]+)\/?$/, (m) => ({
      kind: 'authed',
      apiPath: `/api/ui/units/join?code=${safeEncodeSegment(m[1])}`,
    })),
  matchAcceptInviteRoute,
  matchShowAndSellRoute,
  matchUnitCampaignTabRoute,
  (p) =>
    matchRegex(p, /^\/units\/([^/]+)\/campaigns\/([^/]+)\/?$/, (m) => buildUnitCampaignRoute(m[1], m[2], 'stock')),
  matchUnitDetailTabRoute,
  (p) =>
    matchRegex(p, /^\/units\/([^/]+)\/?$/, (m) => buildUnitDetailRoute(m[1], 'settings')),
  (p) =>
    matchRegex(p, /^\/admin\/user-data\/([^/]+)\/?$/, (m) => {
      const id = encodeBareId(m[1]);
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
  abortInFlightDescendants(root);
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
  abortInFlightDescendants(root);
  clearEl(root);
  root.appendChild(el('div', { className: 'kw-public-loading', children: [createSpinner('Loading')] }));
  await ajaxForRender(root, apiPath, seq, { headers: { 'HX-Request': 'true' } });
}

function findReadyShellMain(): HTMLElement | null {
  const frame = document.getElementById(SHELL_FRAME_ID);
  if (!frame || !frame.querySelector('.kw-appbar')) return null;
  return frame.querySelector<HTMLElement>(`#${MAIN_CONTENT_ID}`);
}

async function ensureShellFrame(root: HTMLElement, seq: number): Promise<HTMLElement | null> {
  const existingMain = findReadyShellMain();
  if (existingMain) {
    return existingMain;
  }
  abortInFlightDescendants(root);
  clearEl(root);
  const frame = el('div', { attrs: { id: SHELL_FRAME_ID } });
  root.appendChild(frame);
  frame.appendChild(createSpinner('Loading application'));
  const ok = await ajaxForRender(frame, `/api/ui/account/shell?_cv=${getShellCacheVersion()}`, seq, { silent: true });
  if (!ok || seq !== renderSeq) return null;
  return findReadyShellMain();
}

const SETTINGS_ALIAS_PATH_RE = /^\/account\/settings(?:\/|$)/;

function isAliasNavActive(nav: string, clean: string): boolean {
  return nav === '/settings' && SETTINGS_ALIAS_PATH_RE.test(clean);
}

function isNavItemActive(nav: string | null, clean: string): boolean {
  if (!nav) return false;
  if (clean === nav || clean.startsWith(`${nav}/`)) return true;
  return isAliasNavActive(nav, clean);
}

export function syncActiveNav(pathname: string): void {
  const clean = pathname.split(/[?#]/)[0] ?? pathname;
  const items = document.querySelectorAll('.kw-nav-item[data-nav]');
  for (const item of items) {
    const isActive = isNavItemActive(item.getAttribute('data-nav'), clean);
    item.classList.toggle('kw-nav-item--active', isActive);
  }
}

function findMountedPanelSlot(mainEl: HTMLElement, panelId?: string): HTMLElement | null {
  const id = panelId ?? CAMPAIGN_PANEL_ID;
  const byId = mainEl.querySelector<HTMLElement>(`#${id}`);
  if (byId) return byId;
  const attrSelector = PANEL_SELECTORS_BY_ID[id];
  return attrSelector ? mainEl.querySelector<HTMLElement>(attrSelector) : null;
}

function preparePanelSlot(bodySlot: HTMLElement): void {
  abortInFlightDescendants(bodySlot);
  if (bodySlot.querySelector('[role="progressbar"]')) return;
  clearEl(bodySlot);
  const spinner = createSpinner('Loading content');
  if (bodySlot.id === CAMPAIGN_PANEL_ID) {
    spinner.classList.add('kw-loading-center--sm');
  }
  bodySlot.appendChild(spinner);
}

const JOIN_CODE_RE = /^[A-Za-z0-9_-]{1,64}$/;

function extractQueryString(currentPath: string): string {
  const qIndex = currentPath.indexOf('?');
  return qIndex === -1 ? '' : currentPath.slice(qIndex + 1);
}

function buildJoinApiUrl(apiPath: string, query: string): string {
  const code = (new URLSearchParams(query).get('code') ?? '').trim();
  if (!code || !JOIN_CODE_RE.test(code)) return apiPath;
  return `${apiPath}?code=${encodeURIComponent(code)}`;
}

function appendQueryString(apiPath: string, currentPath: string): string {
  const query = extractQueryString(currentPath);
  if (!query) return apiPath;
  if (apiPath === '/api/ui/units/join') return buildJoinApiUrl(apiPath, query);
  const sep = apiPath.includes('?') ? '&' : '?';
  return `${apiPath}${sep}${query}`;
}

async function loadSimpleAuthedPage(
  mainEl: HTMLElement,
  apiPath: string,
  currentPath: string,
  seq: number,
): Promise<void> {
  abortInFlightDescendants(mainEl);
  clearEl(mainEl);
  restoreModalDrawerIfNoOpenDialog();
  const spinner = createSpinner('Loading page');
  if (apiPath === '/api/ui/catalogs') {
    spinner.classList.add('kw-loading-center--sm');
  }
  mainEl.appendChild(spinner);
  const ok = await ajaxForRender(mainEl, appendQueryString(apiPath, currentPath), seq);
  if (!ok || seq !== renderSeq) return;
  applyReplaceUrlDirective(mainEl);
}

function applyReplaceUrlDirective(mainEl: HTMLElement): void {
  const replaceUrl = mainEl.querySelector('[data-kw-replace-url]')?.getAttribute('data-kw-replace-url');
  if (!replaceUrl || !replaceUrl.trim()) return;
  const safe = sanitizeRedirect(replaceUrl, '');
  if (!safe) return;
  const target = toCanonicalNavigationTarget(safe);
  window.history.replaceState({}, '', target);
  syncActiveNav(target);
}

async function loadPanelIntoSlot(
  bodySlot: HTMLElement,
  route: { apiPath: string; panelBootstrap?: boolean },
  seq: number,
): Promise<void> {
  if (!route.panelBootstrap) {
    preparePanelSlot(bodySlot);
  }
  await ajaxForRender(bodySlot, route.apiPath, seq, route.panelBootstrap ? { silent: true } : undefined);
}

function readTabKeyAttr(tab: Element): string | null {
  return tab.getAttribute('data-kw-tab');
}

function queryMountedTabs(shellRoot: Element): NodeListOf<Element> {
  return shellRoot.querySelectorAll('[role="tab"][data-kw-tab]');
}

function setPanelLabelledBy(panel: HTMLElement | null, activeTabEl: Element | null): void {
  if (panel && activeTabEl?.id) {
    panel.setAttribute('aria-labelledby', activeTabEl.id);
  }
}

function syncMountedShellTabs(shellRoot: Element, activeTab: string | undefined, bodySlot: HTMLElement): void {
  let activeTabEl: Element | null = null;
  for (const tab of queryMountedTabs(shellRoot)) {
    const active = readTabKeyAttr(tab) === activeTab;
    tab.setAttribute('aria-selected', String(active));
    tab.classList.toggle('kw-tab--active', active);
    if (active) activeTabEl = tab;
  }
  setPanelLabelledBy(bodySlot, activeTabEl);
}

function readShellKeyAttr(shellRoot: Element): string | null {
  return shellRoot.getAttribute('data-kw-shell-key');
}

function shellKeyMatches(shellRoot: Element, expectedKey: string): boolean {
  const raw = readShellKeyAttr(shellRoot);
  return raw !== null && normalizeShellKey(raw) === normalizeShellKey(expectedKey);
}

function findMountedShell(mainEl: HTMLElement, shellKey: string | undefined): Element | null {
  if (!shellKey) return null;
  const shellRoot = mainEl.querySelector('[data-kw-shell-key]');
  return shellRoot && shellKeyMatches(shellRoot, shellKey) ? shellRoot : null;
}

function shellHasTargetTab(shellRoot: Element, activeTab: string | undefined): boolean {
  if (!activeTab) return true;
  const tabs = Array.from(queryMountedTabs(shellRoot));
  return tabs.length === 0 || tabs.some((tab) => readTabKeyAttr(tab) === activeTab);
}

function resolveReusableShell(
  mainEl: HTMLElement,
  route: ShellAuthedRoute,
): { shellRoot: Element; bodySlot: HTMLElement } | null {
  const shellRoot = findMountedShell(mainEl, route.shellKey);
  if (!shellRoot || !shellHasTargetTab(shellRoot, route.activeTab)) return null;
  const bodySlot = findMountedPanelSlot(mainEl, route.panelId);
  return bodySlot ? { shellRoot, bodySlot } : null;
}

async function tryReuseMountedShell(mainEl: HTMLElement, route: ShellAuthedRoute, seq: number): Promise<boolean> {
  const reusable = resolveReusableShell(mainEl, route);
  if (!reusable) return false;
  syncMountedShellTabs(reusable.shellRoot, route.activeTab, reusable.bodySlot);
  await loadPanelIntoSlot(reusable.bodySlot, route, seq);
  return true;
}

async function mountShellAndPanel(mainEl: HTMLElement, route: ShellAuthedRoute, seq: number): Promise<void> {
  abortInFlightDescendants(mainEl);
  clearEl(mainEl);
  restoreModalDrawerIfNoOpenDialog();
  mainEl.appendChild(createSpinner('Loading page'));
  const shellOk = await ajaxForRender(mainEl, route.shellPath, seq, { silent: true });
  if (!shellOk || seq !== renderSeq) return;
  const bodySlot = findMountedPanelSlot(mainEl, route.panelId);
  if (bodySlot) await loadPanelIntoSlot(bodySlot, route, seq);
}

async function loadShellAuthedPage(mainEl: HTMLElement, route: ShellAuthedRoute, seq: number): Promise<void> {
  if (await tryReuseMountedShell(mainEl, route, seq)) return;
  await mountShellAndPanel(mainEl, route, seq);
}

async function requireAuthenticatedShell(
  root: HTMLElement,
  currentPath: string,
  seq: number,
): Promise<HTMLElement | null> {
  const token = await refreshIdToken();
  if (seq !== renderSeq) return null;
  if (!token) {
    redirectToLogin(currentPath);
    return null;
  }
  const mainEl = await ensureShellFrame(root, seq);
  return mainEl && seq === renderSeq ? mainEl : null;
}

async function renderAuthedRoute(
  root: HTMLElement,
  route: AuthedRoute,
  currentPath: string,
  seq: number,
): Promise<void> {
  const mainEl = await requireAuthenticatedShell(root, currentPath, seq);
  if (!mainEl) return;
  syncActiveNav(currentPath);
  if (!route.shellPath) {
    await loadSimpleAuthedPage(mainEl, route.apiPath, currentPath, seq);
    return;
  }
  await loadShellAuthedPage(mainEl, { ...route, shellPath: route.shellPath }, seq);
}

async function dispatchRoute(
  root: HTMLElement,
  route: ResolvedRoute,
  seq: number,
  currentPath: string,
): Promise<void> {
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
  await renderAuthedRoute(root, route, currentPath, seq);
}

function scrollToCurrentHash(): void {
  const rawHash = window.location.hash;
  if (!rawHash || rawHash.length < 2) return;
  const target = document.getElementById(rawHash.slice(1));
  target?.scrollIntoView?.();
}

function resolveRenderTarget(pathname: string): { pathname: string; currentPath: string } {
  const explicitPath = stripUrlExtras(pathname);
  if (explicitPath === window.location.pathname) {
    const current = `${window.location.pathname}${window.location.search}${window.location.hash}`;
    const canonical = normalizeCanonicalUrl(window.location.pathname, window.location.search, window.location.hash);
    if (canonical !== current) window.history.replaceState({}, '', canonical);
    return { pathname: window.location.pathname, currentPath: `${window.location.pathname}${window.location.search}` };
  }
  const canonical = normalizeCanonicalUrl(explicitPath, extractEmbeddedSearch(pathname), '');
  return { pathname: stripUrlExtras(canonical), currentPath: canonical };
}

export async function renderCurrentRoute(
  pathname = window.location.pathname,
  openPrintModal = isSsPrintPath(pathname),
): Promise<void> {
  const seq = ++renderSeq;
  restoreModalDrawerIfNoOpenDialog();
  const target = resolveRenderTarget(pathname);
  const route = resolveRoute(target.pathname);
  if (route.kind === 'public-api') {
    unmountDevFooter();
  } else {
    setRobotsNoIndex(false);
    mountDevFooter();
  }
  await dispatchRoute(getAppRoot(), route, seq, target.currentPath);
  if (seq === renderSeq) finishRouteRender(openPrintModal);
}

function finishRouteRender(openPrintModal: boolean): void {
  scrollActiveTabIntoView(document);
  scrollToCurrentHash();
  if (openPrintModal) window.dispatchEvent(new CustomEvent('kw:open-print-sheets'));
}

function updateHistoryState(safePath: string, replace: boolean): void {
  const currentPath = `${window.location.pathname}${window.location.search}${window.location.hash}`;
  if (replace || safePath === currentPath) {
    window.history.replaceState({}, '', safePath);
    return;
  }
  window.history.pushState({}, '', safePath);
}

function toCanonicalNavigationTarget(safePath: string): string {
  const url = new URL(safePath, window.location.origin);
  return normalizeCanonicalUrl(url.pathname, url.search, url.hash);
}

export function navigate(path: string, replace = false): void {
  const safeTarget = sanitizeRedirect(path, '/home');
  const safePath = toCanonicalNavigationTarget(safeTarget);
  const openPrintModal = isSsPrintPath(new URL(safeTarget, window.location.origin).pathname);
  updateHistoryState(safePath, replace);
  if (!window.location.hash) {
    window.scrollTo?.(0, 0);
  }
  void renderCurrentRoute(window.location.pathname, openPrintModal);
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

function resolveAnchorNavTarget(anchor: HTMLAnchorElement): string | null {
  const url = new URL(anchor.href, window.location.origin);
  if (url.origin !== window.location.origin) return null;
  return getSafeRedirect(`${url.pathname}${url.search}${url.hash}`, '') || null;
}

function resolveNavTarget(navEl: Element): string | null {
  const attr = navEl.getAttribute('data-nav');
  if (attr) return getSafeRedirect(attr, '') || null;
  if (navEl instanceof HTMLAnchorElement) return resolveAnchorNavTarget(navEl);
  return null;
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

function clearDrawerModalHiddenAttr(drawer: Element): void {
  if (!drawer.hasAttribute(MODAL_HIDDEN_DRAWER_ATTR)) return;
  const previous = drawer.getAttribute(MODAL_HIDDEN_DRAWER_ATTR);
  drawer.removeAttribute(MODAL_HIDDEN_DRAWER_ATTR);
  if (previous) {
    drawer.setAttribute('aria-hidden', previous);
  } else {
    drawer.removeAttribute('aria-hidden');
  }
}

export function restoreModalDrawerIfNoOpenDialog(): void {
  if (document.querySelector('dialog[open]')) return;
  const drawer = document.querySelector('.kw-drawer');
  if (drawer) clearDrawerModalHiddenAttr(drawer);
}

function restoreDrawerAfterModal(drawer: Element, dialog: HTMLDialogElement): void {
  const openModal = document.querySelector('dialog[open]');
  if (openModal && openModal !== dialog) return;
  clearDrawerModalHiddenAttr(drawer);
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

const dialogInitialSnapshots = new WeakMap<HTMLDialogElement, DocumentFragment>();

function snapshotResettableDialog(node: HTMLDialogElement): void {
  if (node.dataset.resetOnClose !== 'true' || dialogInitialSnapshots.has(node)) return;
  const form = node.querySelector('form');
  if (!form) return;
  const fragment = document.createDocumentFragment();
  for (const child of Array.from(form.childNodes)) {
    fragment.appendChild(child.cloneNode(true));
  }
  dialogInitialSnapshots.set(node, fragment);
}

function clearDialogErrorSlots(node: HTMLDialogElement): void {
  if (node.dataset.resetOnClose !== 'true') return;
  for (const slot of Array.from(node.querySelectorAll('.kw-error-slot'))) {
    clearEl(slot);
  }
}

export function rotateFormIdempotencyKey(form: HTMLFormElement): void {
  delete form.dataset.idemRotated;
  const input = form.querySelector('input[name="idempotencyKey"]');
  if (input instanceof HTMLInputElement && typeof crypto?.randomUUID === 'function') {
    input.value = crypto.randomUUID();
  }
}

function restoreResettableDialog(node: HTMLDialogElement): void {
  clearDialogErrorSlots(node);
  const snapshot = dialogInitialSnapshots.get(node);
  const form = node.querySelector('form');
  if (!snapshot || !form) return;
  form.replaceChildren(snapshot.cloneNode(true));
  rotateFormIdempotencyKey(form);
  htmx.process?.(form);
}

function cleanupClosedDialog(node: HTMLDialogElement): void {
  if (node.open) return;
  setModalDrawerHidden(node, false);
  restoreResettableDialog(node);
  if (node.dataset.kwRemoveOnClose === '1') {
    node.remove();
  }
}

function bindDialogCloseRestore(node: HTMLDialogElement, removeOnClose: boolean): void {
  if (removeOnClose) {
    node.dataset.kwRemoveOnClose = '1';
  } else {
    delete node.dataset.kwRemoveOnClose;
  }
  if (node.dataset.kwCloseBound === '1') return;
  node.dataset.kwCloseBound = '1';
  node.addEventListener('close', () => cleanupClosedDialog(node));
  node.addEventListener('cancel', () => {
    if (typeof node.close !== 'function') {
      node.removeAttribute('open');
      cleanupClosedDialog(node);
    }
  });
}

export function openModalDialog(node: HTMLDialogElement, removeOnClose = false): void {
  snapshotResettableDialog(node);
  bindDialogCloseRestore(node, removeOnClose);
  setModalDrawerHidden(node, true);
  if (typeof node.showModal !== 'function') {
    node.setAttribute('open', '');
    return;
  }
  if (!node.open) node.showModal();
}

export function closeModalDialog(node: HTMLDialogElement): void {
  if (typeof node.close !== 'function') {
    node.removeAttribute('open');
    cleanupClosedDialog(node);
    return;
  }
  node.close();
  setModalDrawerHidden(node, false);
}

function handleDialogToggle(dialogId: string, open: boolean): void {
  const node = document.getElementById(dialogId);
  if (!(node instanceof HTMLDialogElement)) return;
  if (open) {
    openModalDialog(node);
    return;
  }
  closeModalDialog(node);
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
  void handleSignOutAndRedirect();
  return true;
}

function tryHandleNavClick(target: Element, event: MouseEvent): void {
  const navEl = target.closest('[data-nav]');
  if (navEl) {
    const interactive = target.closest(
      'button, a, input, select, textarea, label, [role="button"], kw-account-purge-stepper',
    );
    if (interactive && interactive !== navEl && navEl.contains(interactive)) return;
    handleDataNavClick(navEl, event);
    return;
  }
  tryHandleAnchorClick(target, event);
}

function prepareAdminTabLoading(tab: Element): void {
  if (tab.getAttribute('hx-get') !== '/api/ui/admin/catalogs') return;
  const panel = resolveSelectorElement(tab.getAttribute('hx-target'));
  if (!panel) return;
  abortInFlightDescendants(panel);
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

function syncControlledPanelLabel(tab: Element): void {
  const panelId = tab.getAttribute('aria-controls');
  if (!panelId || !tab.id) return;
  setPanelLabelledBy(document.getElementById(panelId), tab);
}

function syncTablistSelection(tablist: Element, tab: Element): void {
  for (const item of tablist.querySelectorAll('[role="tab"]')) {
    const active = item === tab;
    item.setAttribute('aria-selected', String(active));
    item.classList.toggle('kw-tab--active', active);
  }
  syncControlledPanelLabel(tab);
}

function resolveTabAndList(target: Element): { tab: Element; tablist: Element } | null {
  const tab = target.closest('[role="tab"]');
  const tablist = tab?.closest('[role="tablist"]');
  return tab && tablist ? { tab, tablist } : null;
}

function syncClickedTab(target: Element, event: MouseEvent): void {
  if (!isPlainPrimaryClick(event)) return;
  const pair = resolveTabAndList(target);
  if (!pair) return;
  syncTablistSelection(pair.tablist, pair.tab);
  scrollActiveTabIntoView(pair.tablist.parentNode ?? document);
  prepareAdminTabLoading(pair.tab);
}

function tryHandleTabScrollClick(target: Element): boolean {
  const scrollBtn = target.closest('.kw-tabs-scroll-next');
  if (!scrollBtn) return false;
  const tablist = scrollBtn.closest('.kw-tabs-scrollable')?.querySelector<HTMLElement>('.kw-tabs');
  if (tablist) {
    tablist.scrollLeft += Math.max(120, Math.floor(tablist.clientWidth * 0.6));
  }
  return true;
}

function tryHandleSpecialClick(target: Element, event: MouseEvent): boolean {
  return tryHandleDialogClick(target, event) || tryHandleSignOutClick(target, event) || tryHandleTabScrollClick(target);
}

function handleDocumentClick(event: MouseEvent): void {
  const target = event.target instanceof Element ? event.target : null;
  if (!target || tryHandleSpecialClick(target, event)) return;
  syncClickedTab(target, event);
  tryHandleNavClick(target, event);
}

function computeSubmitMinDisabled(input: HTMLInputElement, rawMin: string): boolean {
  if (input.form?.dataset.submitLocked === '1') return true;
  return input.value.trim().length < Number(rawMin);
}

function updateSubmitMinState(input: HTMLInputElement): void {
  const rawMin = input.getAttribute('data-enable-submit-min');
  const submit = rawMin ? input.form?.querySelector<HTMLButtonElement>('button[type="submit"]') : null;
  if (submit && rawMin) {
    submit.disabled = computeSubmitMinDisabled(input, rawMin);
  }
}

function handleDocumentInput(event: Event): void {
  const target = event.target;
  if (!(target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement)) return;
  target.closest('.kw-field--floating')?.classList.toggle('kw-field--filled', target.value.length > 0);
  if (target instanceof HTMLInputElement) updateSubmitMinState(target);
}

export function isSelectFilled(select: HTMLSelectElement): boolean {
  if (select.value.length > 0) return true;
  const selected = select.selectedOptions[0];
  return Boolean(selected?.textContent?.trim());
}

function handleDocumentChange(event: Event): void {
  const target = event.target;
  if (!(target instanceof HTMLSelectElement)) return;
  target.closest('.kw-field--floating')?.classList.toggle('kw-field--filled', isSelectFilled(target));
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
  document.addEventListener('change', handleDocumentChange);
  document.addEventListener('kw:shell-refreshed', onShellRefreshed);
  return () => {
    window.removeEventListener('popstate', onPopState);
    document.removeEventListener('click', handleDocumentClick);
    document.removeEventListener('input', handleDocumentInput);
    document.removeEventListener('change', handleDocumentChange);
    document.removeEventListener('kw:shell-refreshed', onShellRefreshed);
  };
}
