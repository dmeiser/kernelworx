import fs from 'node:fs/promises';
import path from 'node:path';
import { createRequire } from 'node:module';
import { extractDomOracle } from './extract_dom_oracle.mjs';
import { AXE_VIEWPORTS, FROZEN_TIME, ROUTE_CATALOG, VIEWPORTS } from '../tests/visual/route_catalog.mjs';
import {
  collectDomMaskRects,
  getDomMaskSelectorsForRoute,
  loadPlaywright,
  portableBrowserLabel,
  preparePage,
  resolveChromiumExecutable,
  runPool,
  startStaticServer,
  verifyDistBuildConfig,
} from '../tests/visual/harness.mjs';

let cachedAxeBuilder = null;

function loadAxeBuilder() {
  if (!cachedAxeBuilder) {
    const req = createRequire(new URL('../frontend/package.json', import.meta.url));
    ({ AxeBuilder: cachedAxeBuilder } = req('@axe-core/playwright'));
  }
  return cachedAxeBuilder;
}

const REPO_ROOT = path.resolve(import.meta.dirname, '..');
const DIST_DIR = path.join(REPO_ROOT, 'frontend', 'dist');
const BASELINES_DIR = path.join(REPO_ROOT, 'tests', 'visual', 'baselines');
const DIFF_MANIFEST_PATH = path.join(REPO_ROOT, 'tests', 'visual', 'diff_manifest.json');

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

function recordAxeSummary(axeSummary, violations) {
  axeSummary.reports += 1;
  for (const v of violations) {
    axeSummary.totalViolations += 1;
    const impact = v.impact in axeSummary.byImpact ? v.impact : 'unknown';
    axeSummary.byImpact[impact] += 1;
    axeSummary.byRule[v.id] = (axeSummary.byRule[v.id] || 0) + 1;
  }
}

async function swapStagingDir(stagingDir) {
  const backupDir = `${BASELINES_DIR}.bak-${process.pid}`;
  let movedOld = false;
  try {
    await fs.rm(backupDir, { recursive: true, force: true });
    try {
      await fs.rename(BASELINES_DIR, backupDir);
      movedOld = true;
    } catch (err) {
      if (err.code !== 'ENOENT') throw err;
    }
    await fs.rename(stagingDir, BASELINES_DIR);
    if (movedOld) {
      await fs.rm(backupDir, { recursive: true, force: true });
    }
  } catch (err) {
    if (movedOld) {
      await fs.rename(backupDir, BASELINES_DIR).catch(() => {});
    }
    throw err;
  }
}

async function captureJob({
  context,
  baseUrl,
  route,
  state,
  viewport,
  diffManifest,
  pngDir,
  domDir,
  axeDir,
  axeSummary,
  errors,
}) {
  const key = `${route.slug}__${state}__${viewport.label}`;
  let cleanupMocks = async () => {};
  let page = null;
  let hasAxe = false;

  let consoleErrors = [];
  let pageErrors = [];
  let blockedRequests = [];

  try {
    const prepared = await preparePage(context, { baseUrl, route, state, viewport });
    cleanupMocks = prepared.cleanupMocks;
    page = prepared.page;
    ({ consoleErrors, pageErrors, blockedRequests } = prepared);

    await page.screenshot({
      path: path.join(pngDir, `${key}.png`),
      fullPage: false,
      animations: 'disabled',
    });

    const oracle = await extractDomOracle(page);
    const domMaskSelectors = getDomMaskSelectorsForRoute(diffManifest, route.path);
    if (domMaskSelectors.length > 0) {
      oracle.domMaskRects = await collectDomMaskRects(page, domMaskSelectors);
    }
    await fs.writeFile(path.join(domDir, `${key}.json`), `${JSON.stringify(oracle)}\n`);

    if (AXE_VIEWPORTS.has(viewport.label)) {
      const AxeBuilder = loadAxeBuilder();
      const axeResults = await new AxeBuilder({ page })
        .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag2aaa'])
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
      await fs.writeFile(path.join(axeDir, `${key}.json`), `${JSON.stringify(slimReport, null, 2)}\n`);
      recordAxeSummary(axeSummary, slimReport.violations);
      hasAxe = true;
    }

    const hasRuntimeErrors = consoleErrors.length > 0 || pageErrors.length > 0 || blockedRequests.length > 0;
    if (hasRuntimeErrors) {
      errors.push({ key, consoleErrors, pageErrors, blockedRequests });
    }
    return { ok: !hasRuntimeErrors, hasAxe };
  } catch (err) {
    const entry = { key, fatal: err.message };
    if (consoleErrors.length > 0) entry.consoleErrors = consoleErrors;
    if (pageErrors.length > 0) entry.pageErrors = pageErrors;
    if (blockedRequests.length > 0) entry.blockedRequests = blockedRequests;
    errors.push(entry);
    return { ok: false, hasAxe };
  } finally {
    await cleanupMocks().catch(() => {});
    if (page) await page.close().catch(() => {});
  }
}

async function main() {
  await verifyDistBuildConfig(DIST_DIR);
  const diffManifest = JSON.parse(await fs.readFile(DIFF_MANIFEST_PATH, 'utf8'));
  const executablePath = await resolveChromiumExecutable();
  const staticServer = await startStaticServer(DIST_DIR);

  // Stage into a sibling directory so an interrupted or failing capture never destroys committed baselines.
  const stagingDir = `${BASELINES_DIR}.tmp-${process.pid}`;
  const pngDir = path.join(stagingDir, 'png');
  const domDir = path.join(stagingDir, 'dom');
  const axeDir = path.join(stagingDir, 'axe');
  await fs.rm(stagingDir, { recursive: true, force: true });
  await Promise.all([
    fs.mkdir(pngDir, { recursive: true }),
    fs.mkdir(domDir, { recursive: true }),
    fs.mkdir(axeDir, { recursive: true }),
  ]);

  const { chromium } = loadPlaywright();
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
    await runPool(
      jobs,
      concurrency,
      async ({ route, state, viewport }, _index, context) => {
        const result = await captureJob({
          context,
          baseUrl: staticServer.baseUrl,
          route,
          state,
          viewport,
          diffManifest,
          pngDir,
          domDir,
          axeDir,
          axeSummary,
          errors,
        });
        if (result.ok) {
          pngCount += 1;
          domCount += 1;
          if (result.hasAxe) {
            axeCount += 1;
          }
        }
        completed += 1;
        if (completed % 50 === 0 || completed === jobs.length) {
          console.log(`Captured ${completed}/${jobs.length}`);
        }
      },
      {
        createWorkerState: () =>
          browser.newContext({
            viewport: { width: 1440, height: 900 },
            deviceScaleFactor: 1,
            reducedMotion: 'reduce',
            timezoneId: 'America/Denver',
            locale: 'en-US',
          }),
        destroyWorkerState: (context) => context.close().catch(() => {}),
      },
    );
  } finally {
    await browser.close();
    await staticServer.close();
  }

  const totalBytes = await dirSizeBytes(stagingDir);
  const manifest = {
    generatedAt: FROZEN_TIME,
    browserExecutable: portableBrowserLabel(executablePath),
    browserVersion,
    captureMode: 'viewport',
    viewports: VIEWPORTS.map((v) => v.label),
    axeViewports: Array.from(AXE_VIEWPORTS),
    routeCount: ROUTE_CATALOG.length,
    counts: { png: pngCount, dom: domCount, axe: axeCount },
    totalBytes,
    totalMB: Math.round((totalBytes / (1024 * 1024)) * 100) / 100,
    axeSummary,
    errorCount: errors.length,
    errors,
  };
  await fs.writeFile(path.join(stagingDir, 'manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`);

  if (errors.length === 0) {
    await swapStagingDir(stagingDir);
  } else {
    console.error(`Capture failed with ${errors.length} error(s); staging dir kept at ${stagingDir}`);
    process.exitCode = 1;
  }

  console.log(
    JSON.stringify(
      { counts: manifest.counts, totalMB: manifest.totalMB, errorCount: errors.length, axeSummary },
      null,
      2,
    ),
  );
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === import.meta.filename;
if (isMain) {
  await main();
}
