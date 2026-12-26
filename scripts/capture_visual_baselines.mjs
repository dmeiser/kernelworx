import fs from 'node:fs/promises';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { extractDomOracle } from './extract_dom_oracle.mjs';
import {
  AXE_VIEWPORTS,
  FROZEN_TIME,
  ROUTE_CATALOG,
  VIEWPORTS,
  installNetworkMocks,
  seedAuthSession,
} from '../tests/visual/fixtures.mjs';

const require = createRequire(new URL('../frontend/package.json', import.meta.url));
const { chromium } = require('playwright');
const { AxeBuilder } = require('@axe-core/playwright');

const REPO_ROOT = path.resolve(new URL('..', import.meta.url).pathname);
const DIST_DIR = path.join(REPO_ROOT, 'frontend', 'dist');
const BASELINES_DIR = path.join(REPO_ROOT, 'tests', 'visual', 'baselines');
const PNG_DIR = path.join(BASELINES_DIR, 'png');
const DOM_DIR = path.join(BASELINES_DIR, 'dom');
const AXE_DIR = path.join(BASELINES_DIR, 'axe');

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
  const cacheRoot = path.join(os.homedir(), '.cache', 'ms-playwright');
  const candidates = [
    path.join(cacheRoot, 'chromium-1260', 'chrome-linux64', 'chrome'),
    path.join(cacheRoot, 'chromium_headless_shell-1260', 'chrome-headless-shell-linux64', 'chrome-headless-shell'),
  ];
  for (const candidate of candidates) {
    try {
      await fs.access(candidate);
      return candidate;
    } catch {
      // Try next pinned binary.
    }
  }
  throw new Error(`Pinned chromium-1260 binary not found under ${cacheRoot}`);
}

export async function startStaticServer(distDir) {
  const indexHtml = await fs.readFile(path.join(distDir, 'index.html'));
  const resolvedRoot = path.resolve(distDir);

  const server = http.createServer(async (req, res) => {
    const rawPath = (req.url || '/').split('?')[0];
    let decodedPath;
    try {
      decodedPath = decodeURIComponent(rawPath);
    } catch {
      res.writeHead(400);
      res.end('Bad Request');
      return;
    }

    if (decodedPath === '/favicon.ico') {
      const icoPath = path.join(resolvedRoot, 'favicon.ico');
      try {
        const data = await fs.readFile(icoPath);
        res.writeHead(200, { 'Content-Type': 'image/x-icon' });
        res.end(data);
        return;
      } catch {
        res.writeHead(204);
        res.end();
        return;
      }
    }

    const candidate = path.resolve(resolvedRoot, `.${decodedPath}`);
    if (!candidate.startsWith(resolvedRoot + path.sep) && candidate !== resolvedRoot) {
      res.writeHead(403);
      res.end('Forbidden');
      return;
    }

    try {
      const stat = await fs.stat(candidate);
      if (stat.isFile()) {
        const ext = path.extname(candidate).toLowerCase();
        const data = await fs.readFile(candidate);
        res.writeHead(200, { 'Content-Type': MIME_TYPES[ext] || 'application/octet-stream' });
        res.end(data);
        return;
      }
    } catch {
      // Fall back to SPA index.html.
    }

    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
    res.end(indexHtml);
  });

  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const address = server.address();
  return {
    server,
    baseUrl: `http://127.0.0.1:${address.port}`,
    close: () => new Promise((resolve) => server.close(resolve)),
  };
}

export async function waitForSettled(page, state, hasDialog) {
  await page.evaluate(() => document.fonts.ready);
  if (state === 'loading') {
    await page.locator('[role="progressbar"]').first().waitFor({ state: 'visible', timeout: 10000 }).catch(() => {});
  } else {
    const start = Date.now();
    while (Date.now() - start < 10000) {
      const spinnerCount = await page.locator('[role="progressbar"]').count();
      if (spinnerCount === 0) break;
      await page.waitForTimeout(50);
    }
  }
  if (hasDialog) {
    await page.getByRole('dialog').first().waitFor({ state: 'visible', timeout: 10000 });
  }
  await page.evaluate(
    () =>
      new Promise((resolve) => {
        requestAnimationFrame(() => requestAnimationFrame(resolve));
      }),
  );
  await page.waitForTimeout(80);
}

export async function preparePage(context, { baseUrl, route, state, viewport }) {
  const page = await context.newPage();
  const consoleErrors = [];
  const pageErrors = [];
  page.on('console', (msg) => {
    if (msg.type() === 'error') {
      consoleErrors.push(msg.text());
    }
  });
  page.on('pageerror', (err) => {
    pageErrors.push(err.message);
  });

  await page.setViewportSize({ width: viewport.width, height: viewport.height });
  // Freeze Date.now()/new Date() while keeping timers ticking so React/MUI effects settle.
  await page.clock.install({ time: new Date(FROZEN_TIME) });
  await seedAuthSession(page, route.auth);
  const cleanupMocks = await installNetworkMocks(page, {
    state,
    role: route.auth,
    routeSlug: route.slug,
  });

  await page.goto(`${baseUrl}${route.path}`, { waitUntil: 'domcontentloaded' });
  await page.addStyleTag({ content: DISABLE_ANIMATIONS_CSS });

  if (route.dialog) {
    await waitForSettled(page, 'populated', false);
    await route.dialog(page);
  }

  await waitForSettled(page, state, Boolean(route.dialog));

  return { page, consoleErrors, pageErrors, cleanupMocks };
}

async function dirSizeBytes(dirPath) {
  let total = 0;
  let entries;
  try {
    entries = await fs.readdir(dirPath, { withFileTypes: true });
  } catch {
    return 0;
  }
  for (const entry of entries) {
    const full = path.join(dirPath, entry.name);
    if (entry.isDirectory()) {
      total += await dirSizeBytes(full);
    } else {
      const stat = await fs.stat(full);
      total += stat.size;
    }
  }
  return total;
}

function buildJobs() {
  const jobs = [];
  for (const route of ROUTE_CATALOG) {
    for (const state of route.states) {
      for (const viewport of VIEWPORTS) {
        jobs.push({ route, state, viewport });
      }
    }
  }
  return jobs;
}

async function runPool(items, concurrency, worker) {
  let nextIndex = 0;
  const runners = Array.from({ length: concurrency }, async () => {
    while (nextIndex < items.length) {
      const current = nextIndex;
      nextIndex += 1;
      await worker(items[current], current);
    }
  });
  await Promise.all(runners);
}

async function main() {
  const executablePath = await resolveChromiumExecutable();
  const staticServer = await startStaticServer(DIST_DIR);

  await fs.rm(BASELINES_DIR, { recursive: true, force: true });
  await fs.mkdir(PNG_DIR, { recursive: true });
  await fs.mkdir(DOM_DIR, { recursive: true });
  await fs.mkdir(AXE_DIR, { recursive: true });

  const browser = await chromium.launch({
    executablePath,
    headless: true,
    args: ['--font-render-hinting=none', '--disable-lcd-text'],
  });
  const browserVersion = browser.version();
  const jobs = buildJobs();

  const concurrency = Math.max(1, Math.min(6, Number(process.env.VISUAL_CONCURRENCY) || 6));
  const errors = [];
  const axeSummary = {
    reports: 0,
    totalViolations: 0,
    byImpact: { critical: 0, serious: 0, moderate: 0, minor: 0, unknown: 0 },
    byRule: {},
  };
  let pngCount = 0;
  let domCount = 0;
  let axeCount = 0;
  let completed = 0;

  try {
    await runPool(jobs, concurrency, async ({ route, state, viewport }) => {
      const key = `${route.slug}__${state}__${viewport.label}`;
      const context = await browser.newContext({
        viewport: { width: viewport.width, height: viewport.height },
        deviceScaleFactor: 1,
        reducedMotion: 'reduce',
        timezoneId: 'America/Denver',
        locale: 'en-US',
      });

      let cleanupMocks = () => {};
      try {
        const prepared = await preparePage(context, {
          baseUrl: staticServer.baseUrl,
          route,
          state,
          viewport,
        });
        cleanupMocks = prepared.cleanupMocks;
        const { page, consoleErrors, pageErrors } = prepared;

        if (consoleErrors.length > 0 || pageErrors.length > 0) {
          errors.push({ key, consoleErrors, pageErrors });
        }

        const pngPath = path.join(PNG_DIR, `${key}.png`);
        await page.screenshot({
          path: pngPath,
          fullPage: false,
          animations: 'disabled',
        });
        pngCount += 1;

        const oracle = await extractDomOracle(page);
        await fs.writeFile(path.join(DOM_DIR, `${key}.json`), JSON.stringify(oracle, null, 2));
        domCount += 1;

        if (AXE_VIEWPORTS.has(viewport.label)) {
          const axeResults = await new AxeBuilder({ page })
            .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
            .analyze();
          const slimReport = {
            key,
            route: route.path,
            state,
            viewport: viewport.label,
            violations: axeResults.violations.map((v) => ({
              id: v.id,
              impact: v.impact || 'unknown',
              help: v.help,
              nodeCount: v.nodes.length,
              targets: v.nodes.slice(0, 5).map((n) => n.target),
            })),
          };
          await fs.writeFile(path.join(AXE_DIR, `${key}.json`), JSON.stringify(slimReport, null, 2));
          axeCount += 1;
          axeSummary.reports += 1;
          for (const v of slimReport.violations) {
            axeSummary.totalViolations += 1;
            const impact = v.impact in axeSummary.byImpact ? v.impact : 'unknown';
            axeSummary.byImpact[impact] += 1;
            axeSummary.byRule[v.id] = (axeSummary.byRule[v.id] || 0) + 1;
          }
        }
      } catch (err) {
        errors.push({ key, fatal: err.message });
      } finally {
        cleanupMocks();
        await context.close().catch(() => {});
        completed += 1;
        if (completed % 50 === 0 || completed === jobs.length) {
          console.log(`Captured ${completed}/${jobs.length}`);
        }
      }
    });
  } finally {
    await browser.close();
    await staticServer.close();
  }

  const totalBytes = await dirSizeBytes(BASELINES_DIR);
  const manifest = {
    generatedAt: FROZEN_TIME,
    browserExecutable: executablePath,
    browserVersion,
    captureMode: 'viewport',
    viewports: VIEWPORTS.map((v) => v.label),
    axeViewports: Array.from(AXE_VIEWPORTS),
    routeCount: ROUTE_CATALOG.length,
    counts: {
      png: pngCount,
      dom: domCount,
      axe: axeCount,
    },
    totalBytes,
    totalMB: Math.round((totalBytes / (1024 * 1024)) * 100) / 100,
    axeSummary,
    errorCount: errors.length,
    errors,
  };
  await fs.writeFile(path.join(BASELINES_DIR, 'manifest.json'), JSON.stringify(manifest, null, 2));

  console.log(JSON.stringify({ counts: manifest.counts, totalMB: manifest.totalMB, errorCount: errors.length, axeSummary }, null, 2));
  if (errors.length > 0) {
    process.exitCode = 1;
  }
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === path.resolve(new URL(import.meta.url).pathname);
if (isMain) {
  await main();
}
