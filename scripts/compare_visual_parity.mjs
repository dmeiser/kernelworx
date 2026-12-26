import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { parseArgs } from 'node:util';
import { compareDomOracles, extractDomOracle, isIgnoredEntry } from './extract_dom_oracle.mjs';
import {
  AXE_VIEWPORTS,
  ROUTE_CATALOG,
  SMOKE_ROUTE_PATHS,
  SMOKE_VIEWPORTS,
  VIEWPORTS,
} from '../tests/visual/fixtures.mjs';
import {
  preparePage,
  resolveChromiumExecutable,
  runPool,
  startStaticServer,
  verifyDistBuildConfig,
} from '../tests/visual/harness.mjs';

const require = createRequire(new URL('../frontend/package.json', import.meta.url));
const { chromium } = require('playwright');
const { AxeBuilder } = require('@axe-core/playwright');
const { ODiffServer } = require('odiff-bin');
const pixelmatchModule = require('pixelmatch');
const pixelmatch = pixelmatchModule.default || pixelmatchModule;
const { PNG } = require('pngjs');

const REPO_ROOT = path.resolve(import.meta.dirname, '..');
const BASELINES_DIR = path.join(REPO_ROOT, 'tests', 'visual', 'baselines');
const PNG_DIR = path.join(BASELINES_DIR, 'png');
const DOM_DIR = path.join(BASELINES_DIR, 'dom');
const AXE_DIR = path.join(BASELINES_DIR, 'axe');
const DIFF_MANIFEST_PATH = path.join(REPO_ROOT, 'tests', 'visual', 'diff_manifest.json');

const IMPACT_RANK = { unknown: 0, minor: 1, moderate: 2, serious: 3, critical: 4 };

function parseCliArgs(argv) {
  return parseArgs({
    args: argv,
    strict: true,
    allowPositionals: false,
    options: {
      dist: { type: 'string' },
      url: { type: 'string' },
      smoke: { type: 'boolean', default: false },
      route: { type: 'string' },
      state: { type: 'string' },
      viewport: { type: 'string' },
      out: { type: 'string' },
      'storage-state': { type: 'string' },
    },
  }).values;
}

export function getIgnoreSelectorsForRoute(diffManifest, routePath) {
  const selectors = [];
  for (const entry of diffManifest.intentionalChanges || []) {
    if (entry.routes.includes('*') || entry.routes.includes(routePath)) {
      selectors.push(...(entry.selectors || []));
    }
  }
  return selectors;
}

function collectOracleMaskRegions(oracle, maskSelectors, viewport, seen, regions) {
  for (const [key, element] of Object.entries(oracle?.elements || {})) {
    if (!element?.rect) continue;
    if (!isIgnoredEntry(key, element, maskSelectors)) continue;
    const x1 = Math.max(0, Math.floor(element.rect.x));
    const y1 = Math.max(0, Math.floor(element.rect.y));
    const x2 = Math.min(viewport.width, Math.ceil(element.rect.x + element.rect.width));
    const y2 = Math.min(viewport.height, Math.ceil(element.rect.y + element.rect.height));
    if (x2 <= x1 || y2 <= y1) continue;
    const signature = `${x1},${y1},${x2},${y2}`;
    if (seen.has(signature)) continue;
    seen.add(signature);
    regions.push({ x1, y1, x2, y2 });
  }
}

export function getIgnoreRegions(diffManifest, routePath, baseOracle, candidateOracle, viewport) {
  const maskSelectors = [];
  for (const entry of diffManifest.intentionalChanges || []) {
    if (!entry.maskPixels) continue;
    if (!entry.routes.includes('*') && !entry.routes.includes(routePath)) continue;
    maskSelectors.push(...(entry.selectors || []));
  }
  if (maskSelectors.length === 0) return [];
  const seen = new Set();
  const regions = [];
  collectOracleMaskRegions(baseOracle, maskSelectors, viewport, seen, regions);
  collectOracleMaskRegions(candidateOracle, maskSelectors, viewport, seen, regions);
  return regions;
}

export function compareAxeReports(baseReport, candidateReport) {
  const baseById = new Map();
  for (const v of baseReport?.violations || []) {
    baseById.set(v.id, { nodeCount: v.nodeCount ?? 0, impact: v.impact || 'unknown' });
  }
  const regressions = [];
  for (const v of candidateReport?.violations || []) {
    const base = baseById.get(v.id);
    const impact = v.impact || 'unknown';
    const nodeCount = v.nodeCount ?? 0;
    if (!base) {
      regressions.push({ kind: 'new-violation', id: v.id, impact, nodeCount });
      continue;
    }
    if (nodeCount > base.nodeCount) {
      regressions.push({
        kind: 'node-count-increased',
        id: v.id,
        expected: base.nodeCount,
        actual: nodeCount,
      });
    }
    if ((IMPACT_RANK[impact] ?? 0) > (IMPACT_RANK[base.impact] ?? 0)) {
      regressions.push({
        kind: 'impact-increased',
        id: v.id,
        expected: base.impact,
        actual: impact,
      });
    }
  }
  return { pass: regressions.length === 0, regressions };
}

async function emitPixelmatchDiff(basePath, candidatePath, diffPath) {
  const [baseBuf, candidateBuf] = await Promise.all([fs.readFile(basePath), fs.readFile(candidatePath)]);
  const imgA = PNG.sync.read(baseBuf);
  const imgB = PNG.sync.read(candidateBuf);
  if (imgA.width !== imgB.width || imgA.height !== imgB.height) {
    return { sizeMismatch: true, base: [imgA.width, imgA.height], candidate: [imgB.width, imgB.height] };
  }
  const diff = new PNG({ width: imgA.width, height: imgA.height });
  const diffPixels = pixelmatch(imgA.data, imgB.data, diff.data, imgA.width, imgA.height, { threshold: 0.1 });
  await fs.writeFile(diffPath, PNG.sync.write(diff));
  return { sizeMismatch: false, diffPixels, diffPath };
}

function splitFilter(value) {
  if (!value) return null;
  return new Set(
    value
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean),
  );
}

function selectJobs(args) {
  const routeFilter = splitFilter(args.route);
  const stateFilter = splitFilter(args.state);
  const viewportFilter = splitFilter(args.viewport);

  let routes = args.smoke
    ? ROUTE_CATALOG.filter((r) => !r.dialog && SMOKE_ROUTE_PATHS.includes(r.path))
    : ROUTE_CATALOG;
  if (routeFilter) {
    routes = routes.filter((r) => routeFilter.has(r.slug) || routeFilter.has(r.path));
  }

  let viewports = args.smoke ? VIEWPORTS.filter((v) => SMOKE_VIEWPORTS.includes(v.label)) : VIEWPORTS;
  if (viewportFilter) {
    viewports = viewports.filter((v) => viewportFilter.has(v.label));
  }

  const jobs = [];
  for (const route of routes) {
    let states = args.smoke ? ['populated'] : route.states;
    if (stateFilter) {
      states = states.filter((s) => stateFilter.has(s));
    }
    for (const state of states) {
      for (const viewport of viewports) {
        jobs.push({ route, state, viewport });
      }
    }
  }
  return jobs;
}

async function runAxeCheck(page, key) {
  const baseAxeReport = JSON.parse(await fs.readFile(path.join(AXE_DIR, `${key}.json`), 'utf8'));
  const axeResults = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag2aaa'])
    .analyze();
  const candidateAxeReport = {
    key,
    violations: axeResults.violations.map((v) => ({
      id: v.id,
      impact: v.impact || 'unknown',
      nodeCount: v.nodes.length,
    })),
  };
  return compareAxeReports(baseAxeReport, candidateAxeReport);
}

async function runComparisonJob({
  context,
  baseUrl,
  liveMode,
  clearCookies,
  route,
  state,
  viewport,
  diffManifest,
  tolerancePx,
  tempDir,
  outDir,
  odiffServer,
}) {
  const key = `${route.slug}__${state}__${viewport.label}`;
  const basePng = path.join(PNG_DIR, `${key}.png`);
  const baseDomPath = path.join(DOM_DIR, `${key}.json`);
  const candidatePng = path.join(tempDir, `${key}.png`);
  const diffPng = path.join(outDir, `${key}.diff.png`);
  const pixelmatchPng = path.join(outDir, `${key}.pixelmatch.png`);

  let cleanupMocks = async () => {};
  let page = null;
  try {
    const prepared = await preparePage(context, {
      baseUrl,
      route,
      state,
      viewport,
      liveMode,
      clearCookies,
    });
    cleanupMocks = prepared.cleanupMocks;
    page = prepared.page;
    const { consoleErrors, pageErrors, blockedRequests } = prepared;

    await page.screenshot({ path: candidatePng, fullPage: false, animations: 'disabled' });
    const candidateOracle = await extractDomOracle(page);

    const baseOracle = JSON.parse(await fs.readFile(baseDomPath, 'utf8'));
    const ignoreSelectors = getIgnoreSelectorsForRoute(diffManifest, route.path);
    const domResult = compareDomOracles(baseOracle, candidateOracle, { tolerancePx, ignoreSelectors });
    const ignoreRegions = getIgnoreRegions(diffManifest, route.path, baseOracle, candidateOracle, viewport);

    const odiffResult = await odiffServer.compare(basePng, candidatePng, diffPng, {
      failOnLayoutDiff: true,
      antialiasing: true,
      ...(ignoreRegions.length > 0 ? { ignoreRegions } : {}),
    });

    let pixelFallback = null;
    // Keep ODiff's diff intact and only emit pixelmatch for non-layout pixel mismatches.
    if (!odiffResult.match && odiffResult.reason === 'pixel-diff') {
      pixelFallback = await emitPixelmatchDiff(basePng, candidatePng, pixelmatchPng);
    }

    const axeCheck = AXE_VIEWPORTS.has(viewport.label) ? await runAxeCheck(page, key) : null;
    const axePass = axeCheck ? axeCheck.pass : true;
    const passed =
      domResult.match &&
      odiffResult.match &&
      axePass &&
      consoleErrors.length === 0 &&
      pageErrors.length === 0 &&
      blockedRequests.length === 0;

    return {
      key,
      passed,
      domDiffCount: domResult.diffCount,
      domIgnoredCount: domResult.ignoredCount,
      odiffMatch: odiffResult.match,
      odiffReason: odiffResult.match ? null : odiffResult.reason,
      pixelFallback,
      axePass,
      axeRegressions: axeCheck ? axeCheck.regressions : [],
      consoleErrorCount: consoleErrors.length,
      pageErrorCount: pageErrors.length,
      blockedRequestCount: blockedRequests.length,
    };
  } catch (err) {
    return { key, passed: false, error: err.message };
  } finally {
    await cleanupMocks().catch(() => {});
    if (page) await page.close().catch(() => {});
  }
}

async function main() {
  let args;
  try {
    args = parseCliArgs(process.argv.slice(2));
  } catch (err) {
    console.error(err.message);
    process.exitCode = 2;
    return;
  }
  if (!args.dist && !args.url) {
    console.error(
      'Usage: node scripts/compare_visual_parity.mjs (--dist <dir> | --url <baseUrl>) [--smoke] [--route <slug|path>] [--state <state>] [--viewport <WxH>] [--out <diffDir>] [--storage-state <path>]',
    );
    process.exitCode = 2;
    return;
  }

  if (args.dist) {
    await verifyDistBuildConfig(path.resolve(args.dist));
  }

  const liveMode = Boolean(args.url);
  const storageState = args['storage-state'] ? path.resolve(args['storage-state']) : undefined;
  const diffManifest = JSON.parse(await fs.readFile(DIFF_MANIFEST_PATH, 'utf8'));
  const tolerancePx = diffManifest.tolerancePx ?? 0.5;
  const executablePath = await resolveChromiumExecutable();
  const tempDir = await fs.mkdtemp(path.join(os.tmpdir(), 'kw-visual-parity-'));
  const outDir = args.out ? path.resolve(args.out) : path.join(tempDir, 'diffs');
  await fs.mkdir(outDir, { recursive: true });

  const staticServer = args.dist ? await startStaticServer(path.resolve(args.dist)) : null;
  const baseUrl = staticServer ? staticServer.baseUrl : args.url.replace(/\/+$/, '');
  const browser = await chromium.launch({
    executablePath,
    headless: true,
    args: ['--font-render-hinting=none', '--disable-lcd-text'],
  });
  const odiffServer = new ODiffServer();
  const jobs = selectJobs(args);
  const results = new Array(jobs.length);
  const concurrency = Math.max(1, Math.min(4, Number(process.env.VISUAL_CONCURRENCY) || 4));
  let failures = 0;

  try {
    await runPool(
      jobs,
      concurrency,
      async ({ route, state, viewport }, index, context) => {
        const result = await runComparisonJob({
          context,
          baseUrl,
          liveMode,
          clearCookies: !storageState && !liveMode,
          route,
          state,
          viewport,
          diffManifest,
          tolerancePx,
          tempDir,
          outDir,
          odiffServer,
        });
        if (!result.passed) failures += 1;
        results[index] = result;
      },
      {
        createWorkerState: () =>
          browser.newContext({
            viewport: { width: 1440, height: 900 },
            deviceScaleFactor: 1,
            reducedMotion: 'reduce',
            timezoneId: 'America/Denver',
            locale: 'en-US',
            ...(storageState ? { storageState } : {}),
          }),
        destroyWorkerState: (context) => context.close().catch(() => {}),
      },
    );
  } finally {
    odiffServer.stop();
    await browser.close();
    if (staticServer) await staticServer.close();
    if (failures === 0) {
      await fs.rm(tempDir, { recursive: true, force: true });
    }
  }

  console.log(
    JSON.stringify(
      {
        mode: args.smoke ? 'smoke' : 'full',
        checked: results.length,
        passed: results.length - failures,
        failed: failures,
        tolerancePx,
        results,
      },
      null,
      2,
    ),
  );
  process.exitCode = failures === 0 ? 0 : 1;
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === import.meta.filename;
if (isMain) {
  await main();
}
