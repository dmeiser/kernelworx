import { createReadStream } from 'node:fs';
import fs from 'node:fs/promises';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { installNetworkMocks, seedAuthSession } from './fixtures.mjs';
import {
  ACCOUNT_ME_API_RE,
  BUILD_CONFIG,
  FROZEN_TIME,
  PAGE_BOOTSTRAP_OPS,
  shouldFaultLiveRequest,
} from './route_catalog.mjs';

let cachedPlaywright = null;

export function loadPlaywright() {
  if (!cachedPlaywright) {
    const req = createRequire(new URL('../../frontend/package.json', import.meta.url));
    cachedPlaywright = req('playwright');
  }
  return cachedPlaywright;
}

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.ico': 'image/x-icon',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.json': 'application/json; charset=utf-8',
  '.webmanifest': 'application/manifest+json',
};

const DISABLE_ANIMATIONS_CSS = `
  *, *::before, *::after {
    animation-duration: 0s !important;
    animation-delay: 0s !important;
    animation-iteration-count: 1 !important;
    transition-duration: 0s !important;
    transition-delay: 0s !important;
    caret-color: transparent !important;
    scroll-behavior: auto !important;
  }
`;

export async function resolveChromiumExecutable() {
  const browsersRoot = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(os.homedir(), '.cache', 'ms-playwright');
  const candidates = [
    path.join(browsersRoot, 'chromium-1260', 'chrome-linux64', 'chrome'),
    path.join(browsersRoot, 'chromium_headless_shell-1260', 'chrome-headless-shell-linux64', 'chrome-headless-shell'),
  ];
  for (const candidate of candidates) {
    try {
      await fs.access(candidate);
      return candidate;
    } catch {
      // Try next pinned candidate before falling back to Playwright's binary.
    }
  }
  const fallback = loadPlaywright().chromium.executablePath();
  await fs.access(fallback);
  if (!fallback.includes('chromium-1260')) {
    console.warn(`WARNING: pinned chromium-1260 not found; falling back to ${fallback}`);
  }
  return fallback;
}

export function portableBrowserLabel(executablePath) {
  const parts = executablePath.split(/[\\/]/);
  const markerIdx = parts.lastIndexOf('ms-playwright');
  if (markerIdx !== -1 && markerIdx + 1 < parts.length) {
    return parts.slice(markerIdx + 1).join('/');
  }
  return parts.slice(-3).join('/');
}

async function collectJsFiles(dir) {
  const entries = await fs.readdir(dir, { withFileTypes: true });
  const files = [];
  for (const entry of entries) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      files.push(...(await collectJsFiles(full)));
    } else if (entry.isFile() && entry.name.endsWith('.js')) {
      files.push(full);
    }
  }
  return files;
}

function escapeRegExp(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

const DEFAULT_DIST_CHECKS = [
  ['VITE_COGNITO_USER_POOL_ID', BUILD_CONFIG.userPoolId],
  ['VITE_COGNITO_USER_POOL_CLIENT_ID', BUILD_CONFIG.clientId],
  ['VITE_BUILD_TIME', BUILD_CONFIG.buildTime],
  ['VITE_GIT_COMMIT', BUILD_CONFIG.gitCommit],
  ['VITE_GIT_BRANCH', BUILD_CONFIG.gitBranch],
];

export const FLOCI_DIST_CHECKS = [
  ['VITE_BUILD_TIME', BUILD_CONFIG.buildTime],
  ['VITE_GIT_COMMIT', BUILD_CONFIG.gitCommit],
  ['VITE_GIT_BRANCH', BUILD_CONFIG.gitBranch],
  ['VITE_COGNITO_ENDPOINT', '/__floci/cognito'],
];

export async function verifyDistBuildConfig(distDir, { expected = DEFAULT_DIST_CHECKS } = {}) {
  const jsFiles = await collectJsFiles(distDir);
  if (jsFiles.length === 0) {
    throw new Error(`Dist directory ${distDir} contains no .js bundles to verify.`);
  }
  const checks = expected.map(([name, value]) => [name, value, new RegExp(`["'\`]${escapeRegExp(value)}["'\`]`)]);
  const found = new Set();
  for (const fullPath of jsFiles) {
    const content = await fs.readFile(fullPath, 'utf8');
    for (const [name, , pattern] of checks) {
      if (!found.has(name) && pattern.test(content)) {
        found.add(name);
      }
    }
    if (found.size === checks.length) return;
  }
  const missing = checks
    .filter(([name]) => !found.has(name))
    .map(([name, value]) => `${name}=${value}`);
  throw new Error(
    `Dist bundle under ${distDir} is missing expected build config: ${missing.join(', ')}. ` +
      'Rebuild with matching VITE_* env vars.',
  );
}

function isConfinedPath(resolvedRoot, targetPath) {
  return targetPath === resolvedRoot || targetPath.startsWith(resolvedRoot + path.sep);
}

async function sendFile(req, res, filePath, contentType, cacheControl) {
  const stat = await fs.stat(filePath);
  res.writeHead(200, {
    'Content-Type': contentType,
    'Content-Length': stat.size,
    'Cache-Control': cacheControl,
  });
  if (req.method === 'HEAD') {
    res.end();
    return;
  }
  await new Promise((resolve, reject) => {
    const stream = createReadStream(filePath);
    const onClose = () => {
      stream.destroy();
      resolve();
    };
    stream.on('error', reject);
    res.on('close', onClose);
    stream.pipe(res);
  }).catch(() => {
    if (!res.headersSent) {
      res.writeHead(500);
    }
    res.end();
  });
}

function sendHtml(req, res, indexHtml) {
  res.writeHead(200, {
    'Content-Type': 'text/html; charset=utf-8',
    'Content-Length': indexHtml.length,
    'Cache-Control': 'no-cache',
  });
  res.end(req.method === 'HEAD' ? undefined : indexHtml);
}

async function resolveSafeFile(resolvedRoot, decodedPath) {
  const candidate = path.resolve(resolvedRoot, `.${decodedPath}`);
  if (!isConfinedPath(resolvedRoot, candidate)) {
    return { status: 403, filePath: null };
  }
  try {
    const realCandidate = await fs.realpath(candidate);
    if (!isConfinedPath(resolvedRoot, realCandidate)) {
      return { status: 403, filePath: null };
    }
    const stat = await fs.stat(realCandidate);
    if (stat.isFile()) {
      return { status: 200, filePath: realCandidate };
    }
  } catch {
    return { status: 404, filePath: null };
  }
  return { status: 404, filePath: null };
}

export async function startStaticServer(distDir) {
  const resolvedRoot = await fs.realpath(path.resolve(distDir));
  const indexHtml = await fs.readFile(path.join(resolvedRoot, 'index.html'));

  const server = http.createServer(async (req, res) => {
    if (req.method !== 'GET' && req.method !== 'HEAD') {
      res.writeHead(405, { Allow: 'GET, HEAD' });
      res.end('Method Not Allowed');
      return;
    }

    const rawPath = (req.url || '/').split('?')[0];
    let decodedPath;
    try {
      decodedPath = decodeURIComponent(rawPath);
    } catch {
      res.writeHead(400);
      res.end('Bad Request');
      return;
    }

    const resolved = await resolveSafeFile(resolvedRoot, decodedPath);
    if (resolved.status === 403) {
      res.writeHead(403);
      res.end('Forbidden');
      return;
    }
    if (resolved.status === 200 && resolved.filePath) {
      const ext = path.extname(resolved.filePath).toLowerCase();
      const cacheControl = ext === '.html' ? 'no-cache' : 'public, max-age=3600, immutable';
      await sendFile(req, res, resolved.filePath, MIME_TYPES[ext] || 'application/octet-stream', cacheControl);
      return;
    }
    if (decodedPath === '/favicon.ico') {
      res.writeHead(204);
      res.end();
      return;
    }
    const ext = path.extname(decodedPath).toLowerCase();
    if (ext && ext !== '.html') {
      res.writeHead(404);
      res.end('Not Found');
      return;
    }
    sendHtml(req, res, indexHtml);
  });

  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const address = server.address();
  return {
    server,
    baseUrl: `http://127.0.0.1:${address.port}`,
    close: () => new Promise((resolve) => server.close(resolve)),
  };
}

export async function runPool(items, concurrency, worker, { createWorkerState, destroyWorkerState } = {}) {
  let nextIndex = 0;
  const runners = Array.from({ length: concurrency }, async (_, workerIndex) => {
    const workerState = createWorkerState ? await createWorkerState(workerIndex) : undefined;
    try {
      while (nextIndex < items.length) {
        const current = nextIndex;
        nextIndex += 1;
        await worker(items[current], current, workerState);
      }
    } finally {
      if (destroyWorkerState) {
        await destroyWorkerState(workerState);
      }
    }
  });
  await Promise.all(runners);
}

export async function countVisibleBusyIndicators(page) {
  return page.evaluate(() => {
    const isVisible = (el) => {
      const style = window.getComputedStyle(el);
      if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
        return false;
      }
      const rect = el.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0;
    };
    const progressBars = Array.from(document.querySelectorAll('[role="progressbar"]')).filter(isVisible).length;
    // Do not filter by visibility: silent: true applies .htmx-request to <head>, and .htmx-settling may be zero-sized.
    const htmxRequests = document.querySelectorAll('.htmx-request, .htmx-settling').length;
    return { progressBars, htmxRequests };
  });
}

export async function blurActiveElement(page) {
  await page.evaluate(() => {
    const el = document.activeElement;
    if (el && typeof el.blur === 'function' && el !== document.body && el !== document.documentElement) {
      el.blur();
    }
  });
}

async function waitForAuthenticatedShell(page, auth, routeSlug, readySelector) {
  if (readySelector) {
    await page.locator(readySelector).first().waitFor({ state: 'attached', timeout: 10000 });
  }
  if (!auth || auth === 'none') return;
  await page.locator('header').first().waitFor({ state: 'visible', timeout: 10000 });
  await page.locator('main').first().waitFor({ state: 'visible', timeout: 10000 });
  if (PAGE_BOOTSTRAP_OPS[routeSlug]?.has('GetCampaign')) {
    await page.locator('[role="tablist"]').first().waitFor({ state: 'visible', timeout: 10000 });
  }
}

async function waitForTabIndicatorSettled(page) {
  await page.evaluate(() => {
    const ind = document.querySelector('.MuiTabs-indicator');
    const tab = document.querySelector('[role="tab"][aria-selected="true"]');
    if (!ind || !tab || ind.closest('.MuiTabs-vertical')) return;
    // MUI Tabs suppresses indicator updates smaller than 1px (Tabs.js dSize >= 1), leaving a
    // stale fallback-font width when webfonts finish swapping in after initial mount.
    const scroller = ind.parentElement;
    if (!scroller) return;
    const scrollerRect = scroller.getBoundingClientRect();
    const tabRect = tab.getBoundingClientRect();
    ind.style.left = `${tabRect.left - scrollerRect.left + scroller.scrollLeft}px`;
    ind.style.width = `${tabRect.width}px`;
  });
}

const IGNORED_LOADING_PROTOCOLS = new Set(['data:', 'blob:', 'about:']);

function shouldFaultTrackedGraphqlBody(body, { parsedUrl, pathname, routeSlug, liveFaultPattern, nextAccountCallCount }) {
  if (Array.isArray(body)) {
    let fault = false;
    for (const item of body) {
      const graphqlOpName = item?.operationName || '';
      const accountCallCount = graphqlOpName === 'GetMyAccount' ? nextAccountCallCount() : 1;
      if (
        shouldFaultLiveRequest({
          url: parsedUrl,
          pathname,
          routeSlug,
          state: 'loading',
          liveFaultPattern,
          graphqlOpName,
          accountCallCount,
        })
      ) {
        fault = true;
      }
    }
    return fault;
  }
  const graphqlOpName = body?.operationName || '';
  const accountCallCount = graphqlOpName === 'GetMyAccount' ? nextAccountCallCount() : 1;
  return shouldFaultLiveRequest({
    url: parsedUrl,
    pathname,
    routeSlug,
    state: 'loading',
    liveFaultPattern,
    graphqlOpName,
    accountCallCount,
  });
}

export function createLoadingRequestTracker(page, { routeSlug = '', liveMode = false, liveFaultPattern = null } = {}) {
  const pendingExempt = new Set();
  const stalled = new Set();
  let accountCallCount = 0;

  const nextAccountCallCount = () => {
    accountCallCount += 1;
    return accountCallCount;
  };

  const classifyRequest = (req) => {
    let parsedUrl;
    try {
      parsedUrl = new URL(req.url());
    } catch {
      return null;
    }
    if (IGNORED_LOADING_PROTOCOLS.has(parsedUrl.protocol)) return null;
    if (req.method() === 'OPTIONS') return 'exempt';
    const pathname = parsedUrl.pathname;
    const isGraphql = pathname.endsWith('/graphql');
    const isIntercepted = liveMode
      ? Boolean(liveFaultPattern) || pathname.startsWith('/api/') || isGraphql
      : isGraphql;
    if (!isIntercepted) return 'exempt';
    if (isGraphql) {
      let body = null;
      try {
        body = req.postDataJSON();
      } catch {
        body = null;
      }
      return shouldFaultTrackedGraphqlBody(body, {
        parsedUrl,
        pathname,
        routeSlug,
        liveFaultPattern,
        nextAccountCallCount,
      })
        ? 'stalled'
        : 'exempt';
    }
    const callCount = ACCOUNT_ME_API_RE.test(pathname) ? nextAccountCallCount() : 1;
    return shouldFaultLiveRequest({
      url: parsedUrl,
      pathname,
      routeSlug,
      state: 'loading',
      liveFaultPattern,
      accountCallCount: callCount,
    })
      ? 'stalled'
      : 'exempt';
  };

  const onRequest = (req) => {
    const kind = classifyRequest(req);
    if (kind === 'stalled') {
      stalled.add(req);
    } else if (kind === 'exempt') {
      pendingExempt.add(req);
    }
  };
  const onDone = (req) => {
    pendingExempt.delete(req);
    stalled.delete(req);
  };

  // cspell:ignore requestfinished requestfailed
  page.on('request', onRequest);
  page.on('requestfinished', onDone);
  page.on('requestfailed', onDone);

  return {
    pendingExemptCount: () => pendingExempt.size,
    stalledCount: () => stalled.size,
    detach: () => {
      if (typeof page.off === 'function') {
        page.off('request', onRequest);
        page.off('requestfinished', onDone);
        page.off('requestfailed', onDone);
      }
    },
  };
}

const COGNITO_IDP_HOST_RE = /^cognito-idp\.[a-z0-9-]+\.amazonaws\.com$/i;

export function createNetworkActivityTracker(page) {
  const pending = new Set();

  const shouldTrack = (req) => {
    let parsedUrl;
    try {
      parsedUrl = new URL(req.url());
    } catch {
      return false;
    }
    if (IGNORED_LOADING_PROTOCOLS.has(parsedUrl.protocol)) return false;
    if (COGNITO_IDP_HOST_RE.test(parsedUrl.hostname)) return true;
    const pathname = parsedUrl.pathname;
    return pathname.startsWith('/api/') || pathname.startsWith('/__floci/') || pathname.endsWith('/graphql');
  };

  const onRequest = (req) => {
    if (shouldTrack(req)) pending.add(req);
  };
  const onDone = (req) => {
    pending.delete(req);
  };

  // cspell:ignore requestfinished requestfailed
  page.on('request', onRequest);
  page.on('requestfinished', onDone);
  page.on('requestfailed', onDone);

  return {
    pendingCount: () => pending.size,
    detach: () => {
      if (typeof page.off === 'function') {
        page.off('request', onRequest);
        page.off('requestfinished', onDone);
        page.off('requestfailed', onDone);
      }
    },
  };
}

async function waitForQuietWindow(page, { networkTracker, routeSlug, timeoutMs = 10000, phase = 'initial' }) {
  const deadline = Date.now() + timeoutMs;
  let quietTicks = 0;
  while (true) {
    const { progressBars, htmxRequests } = await countVisibleBusyIndicators(page);
    const pendingNetwork = networkTracker ? networkTracker.pendingCount() : 0;
    if (progressBars === 0 && htmxRequests === 0 && pendingNetwork === 0) {
      quietTicks += 1;
      if (quietTicks >= 2) return;
    } else {
      quietTicks = 0;
    }
    if (Date.now() >= deadline) {
      throw new Error(
        `Timed out waiting for ${phase} quiet window on ${routeSlug || page.url()} ` +
          `(progressBars=${progressBars}, htmxRequests=${htmxRequests}, pendingNetwork=${pendingNetwork})`,
      );
    }
    await page.waitForTimeout(50);
  }
}

export async function waitForSettled(
  page,
  state,
  hasDialog,
  {
    auth = 'none',
    routeSlug = '',
    expectLoadingIndicator = true,
    readySelector = null,
    loadingTracker = null,
    networkTracker = null,
  } = {},
) {
  await page.evaluate(() => document.fonts.ready);
  await waitForAuthenticatedShell(page, auth, routeSlug, readySelector);

  const deadline = Date.now() + 10000;
  if (state === 'loading' && loadingTracker) {
    let stableTicks = 0;
    while (true) {
      const { progressBars, htmxRequests } = await countVisibleBusyIndicators(page);
      const pendingExempt = loadingTracker.pendingExemptCount();
      const stalled = loadingTracker.stalledCount();
      const hasIndicator = !expectLoadingIndicator || progressBars > 0 || htmxRequests > 0;
      if (pendingExempt === 0 && stalled > 0 && hasIndicator) {
        stableTicks += 1;
        if (stableTicks >= 2) break;
      } else {
        stableTicks = 0;
      }
      if (Date.now() >= deadline) {
        throw new Error(
          `Timed out waiting for loading state to settle on ${routeSlug || page.url()} ` +
            `(pendingExempt=${pendingExempt}, stalled=${stalled}, progressBars=${progressBars}, htmxRequests=${htmxRequests})`,
        );
      }
      await page.waitForTimeout(50);
    }
  } else if (state === 'loading' && expectLoadingIndicator) {
    while (true) {
      const { progressBars, htmxRequests } = await countVisibleBusyIndicators(page);
      if (progressBars > 0 || htmxRequests > 0) break;
      if (Date.now() >= deadline) {
        throw new Error(`Timed out waiting for loading indicator on ${routeSlug || page.url()}`);
      }
      await page.waitForTimeout(50);
    }
  } else if (state !== 'loading') {
    await waitForQuietWindow(page, { networkTracker, routeSlug, phase: 'initial' });
  }

  if (hasDialog) {
    await page.getByRole('dialog').first().waitFor({ state: 'visible', timeout: 10000 });
  }
  await blurActiveElement(page);
  // Trigger resize and wait past MUI Tabs' default 166ms debounce so indicator geometry matches loaded webfonts.
  const hasTabs = (await page.locator('[role="tablist"]').count()) > 0;
  await page.evaluate(() => {
    window.dispatchEvent(new Event('resize'));
  });
  await page.waitForTimeout(hasTabs || state === 'error' ? 250 : 120);
  if (state !== 'loading') {
    await waitForQuietWindow(page, { networkTracker, routeSlug, phase: 'post-delay' });
  }
  if (hasTabs) {
    await waitForTabIndicatorSettled(page);
  }
  await page.evaluate(
    () =>
      new Promise((resolve) => {
        requestAnimationFrame(() => requestAnimationFrame(resolve));
      }),
  );
}

export async function installDisableAnimations(page) {
  await page.route('**/__kw_disable_animations.css', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'text/css; charset=utf-8',
      body: DISABLE_ANIMATIONS_CSS,
    }),
  );
  await page.addInitScript(() => {
    const inject = () => {
      if (document.getElementById('__kw_disable_animations__')) return;
      const link = document.createElement('link');
      link.id = '__kw_disable_animations__';
      link.rel = 'stylesheet';
      link.href = '/__kw_disable_animations.css';
      (document.head || document.documentElement).appendChild(link);
    };
    if (document.head || document.documentElement) {
      inject();
    }
    document.addEventListener('DOMContentLoaded', inject, { once: true });
  });
}

export function getDomMaskSelectorsForRoute(diffManifest, routePath, viewportLabel = null) {
  const selectors = [];
  for (const entry of diffManifest?.intentionalChanges || []) {
    const masksPixels = entry.maskPixels ?? Boolean(entry.pixelOnly);
    if (masksPixels && (entry.routes.includes('*') || entry.routes.includes(routePath))) {
      selectors.push(...(entry.domMaskSelectors || []));
    }
    for (const rule of entry.reflowRules || []) {
      if (!rule.maskPixels || !rule.domMaskSelector) continue;
      const ruleRoutes = rule.routes || entry.routes;
      if (!ruleRoutes.includes('*') && !ruleRoutes.includes(routePath)) continue;
      if (rule.viewports && (!viewportLabel || !rule.viewports.includes(viewportLabel))) continue;
      selectors.push(rule.domMaskSelector);
    }
  }
  return selectors;
}

export async function collectDomMaskRects(page, domMaskSelectors) {
  if (domMaskSelectors.length === 0) return {};
  return page.evaluate((selectors) => {
    const round2 = (n) => Math.round(n * 100) / 100;
    const bySelector = {};
    for (const sel of selectors) {
      const rects = [];
      for (const el of document.querySelectorAll(sel)) {
        const rect = el.getBoundingClientRect();
        if (rect.width > 0 && rect.height > 0) {
          rects.push({
            x: round2(rect.x),
            y: round2(rect.y),
            width: round2(rect.width),
            height: round2(rect.height),
          });
        }
      }
      bySelector[sel] = rects;
    }
    return bySelector;
  }, domMaskSelectors);
}

export async function preparePage(
  context,
  { baseUrl, route, state, viewport, liveMode = false, clearCookies = !liveMode, allowedLiveOrigins = [] },
) {
  const page = await context.newPage();
  const consoleErrors = [];
  const pageErrors = [];
  const faultedUrls = new Set();
  page.on('console', (msg) => {
    if (msg.type() !== 'error') return;
    const text = msg.text();
    const locUrl = msg.location()?.url || '';
    if (
      liveMode &&
      state === 'error' &&
      /^Failed to load resource: the server responded with a status of (?:422|500)\b/.test(text) &&
      locUrl &&
      faultedUrls.has(locUrl)
    ) {
      return;
    }
    consoleErrors.push(text);
  });
  page.on('pageerror', (err) => {
    pageErrors.push(err.message);
  });

  let cleanupMocks = async () => {};
  let loadingTracker = null;
  try {
    if (clearCookies) {
      await context.clearCookies();
    }
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    // Freeze Date.now()/new Date() while keeping timers ticking so React/MUI effects settle.
    await page.clock.install({ time: new Date(FROZEN_TIME) });
    await installDisableAnimations(page);
    if (!liveMode) {
      await seedAuthSession(page, route.auth);
    }

    const mocks = await installNetworkMocks(context, {
      state,
      role: route.auth,
      routeSlug: route.slug,
      candidateOrigin: new URL(baseUrl).origin,
      liveMode,
      allowedLiveOrigins,
      liveFaultPattern: route.liveFaultPattern || null,
      faultedUrls,
    });
    cleanupMocks = mocks.cleanup;

    const networkTracker = createNetworkActivityTracker(page);
    if (state === 'loading') {
      loadingTracker = createLoadingRequestTracker(page, {
        routeSlug: route.slug,
        liveMode,
        liveFaultPattern: route.liveFaultPattern || null,
      });
    }

    try {
      await page.goto(`${baseUrl}${route.path}`, { waitUntil: 'domcontentloaded' });

      if (route.setup) {
        await route.setup(page, state);
      }

      const expectLoadingIndicator = route.expectLoadingIndicator ? route.expectLoadingIndicator(viewport) : true;
      const settleOpts = {
        auth: route.auth,
        routeSlug: route.slug,
        expectLoadingIndicator,
        readySelector: route.readySelector || null,
        loadingTracker,
        networkTracker,
      };
      if (route.dialog) {
        await waitForSettled(page, 'populated', false, settleOpts);
        await route.dialog(page);
      }

      await waitForSettled(page, state, Boolean(route.dialog), settleOpts);
    } finally {
      networkTracker.detach();
      loadingTracker?.detach();
      loadingTracker = null;
    }

    const actualPath = new URL(page.url()).pathname;
    if (actualPath !== route.path) {
      throw new Error(`Route ${route.slug} (${state}) redirected to ${actualPath} instead of ${route.path}`);
    }

    return {
      page,
      consoleErrors,
      pageErrors,
      blockedRequests: mocks.blockedRequests,
      cleanupMocks,
    };
  } catch (err) {
    await cleanupMocks().catch(() => {});
    await page.close().catch(() => {});
    throw err;
  }
}
